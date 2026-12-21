"""
Ollama start-up and model warm-up: make Nexus answer fast the moment you use it.

Why the first answer used to be slow
------------------------------------
Two separate waits stacked up:

  1. Ollama not running yet. Ollama is its own program (the llama icon in the
     tray). At login the hub and Ollama both start at about the same time.
     If the hub asked Ollama for something before Ollama was listening, the
     request failed: the hub's "preload" gave up, and the knowledge pack fell
     back to keyword search until the next restart. If Ollama wasn't set to
     start at login at all, nothing worked until you opened it by hand.

  2. The model loading into the graphics card ("cold start"). A model like
     qwen3:8b is a ~5 GB file on D:. Before it can answer, Ollama reads the
     whole file from disk and copies it into the RTX 3060's video memory, then
     sets up its working memory (the "KV cache" for the 16k-token context).
     That takes several seconds from an SSD and much longer from a hard drive.
     Since game mode / idle unload (PR 19) empties the graphics card after 2
     idle minutes, almost every new conversation paid this cost again.

What this file does about it
----------------------------
  * ensure_running(): at hub start, checks whether Ollama answers. If not, and
    Ollama is on this same PC, it starts Ollama itself (hidden, no window) and
    waits until it answers. Only then does the hub preload the model and build
    the knowledge index, so neither fails just because Ollama was slow.

  * Warmer: loads a model in the background when the app says "John is about
    to use me" (app opened, "Hey Gipsy" heard, visor tapped, typing started).
    The load then happens WHILE you're still talking or typing, instead of
    after you hit send. It never loads anything in game mode.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

import httpx

log = logging.getLogger("gipsy")

IS_WINDOWS = os.name == "nt"


def is_local(url: str) -> bool:
    """Is this Ollama address on this same computer? (Only then can we start it.)"""
    host = (urlparse(url).hostname or "").lower()
    return host in ("127.0.0.1", "localhost", "::1", "0.0.0.0")


async def ollama_up(url: str, timeout: float = 2.0) -> bool:
    """True if Ollama answers at `url`."""
    try:
        async with httpx.AsyncClient(timeout=timeout) as c:
            r = await c.get(f"{url}/api/version")
            return r.status_code == 200
    except Exception:
        return False


def find_ollama() -> Optional[list[str]]:
    """The command that starts Ollama on this PC, or None if it isn't installed.

    On Windows we prefer "ollama app.exe": it's what the Ollama installer puts
    in the Start menu. It shows the tray icon and runs the server, exactly as
    if you had opened Ollama yourself. Otherwise we run "ollama serve".
    """
    if IS_WINDOWS:
        local = os.environ.get("LOCALAPPDATA", "")
        for p in (Path(local) / "Programs" / "Ollama" / "ollama app.exe",
                  Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Ollama" / "ollama app.exe"):
            if local and p.exists():
                return [str(p)]
    exe = shutil.which("ollama")
    return [exe, "serve"] if exe else None


def start_ollama(cmd: list[str]) -> bool:
    """Start Ollama in the background, detached from the hub, so it keeps
    running even if the hub stops. No console window on Windows."""
    kwargs: dict[str, Any] = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if IS_WINDOWS:
        kwargs["creationflags"] = (
            getattr(subprocess, "DETACHED_PROCESS", 0x8)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        )
    else:
        kwargs["start_new_session"] = True
    try:
        subprocess.Popen(cmd, **kwargs)
        return True
    except Exception as e:
        log.warning("Couldn't start Ollama (%s): %s", " ".join(cmd), e)
        return False


class OllamaKeeper:
    """Makes sure Ollama is running. Shared by start-up, /api/health and /api/warm."""

    def __init__(self, cfg: dict[str, Any]) -> None:
        self.cfg = cfg
        self.started_by_hub = False
        self.last_try = 0.0
        self.starting = False
        self._lock = asyncio.Lock()

    @property
    def url(self) -> str:
        return self.cfg["ollama_url"]

    @property
    def may_start(self) -> bool:
        # Docker can't start a program on the PC, and another computer's
        # Ollama isn't ours to start.
        return bool(self.cfg.get("start_ollama", True)) and is_local(self.url) \
            and os.environ.get("GIPSY_IN_DOCKER") != "1"

    async def ensure_running(self, wait: float = 60.0) -> bool:
        """True once Ollama answers. Starts it if needed (at most once a minute)."""
        if await ollama_up(self.url):
            return True
        async with self._lock:  # two callers at once start it only once
            if await ollama_up(self.url):
                return True
            if not self.may_start or time.time() - self.last_try < 60:
                return False
            self.last_try = time.time()
            cmd = find_ollama()
            if not cmd:
                log.warning("Ollama isn't running and I can't find it on this PC. Install it from ollama.com.")
                return False
            log.info("Ollama isn't running. Starting it: %s", " ".join(cmd))
            if not start_ollama(cmd):
                return False
            self.started_by_hub = True
            self.starting = True
            try:
                t = time.perf_counter()
                while time.perf_counter() - t < wait:
                    await asyncio.sleep(1)
                    if await ollama_up(self.url):
                        log.info("Ollama is up (%.1f s)", time.perf_counter() - t)
                        return True
                log.warning("Started Ollama, but it didn't answer within %d s", wait)
                return False
            finally:
                self.starting = False

    def kick(self) -> None:
        """Start Ollama in the background without waiting (used by /api/health)."""
        if self.may_start and not self.starting and time.time() - self.last_try >= 60:
            asyncio.get_running_loop().create_task(self.ensure_running())


class Warmer:
    """Loads a model into the graphics card ahead of time, without blocking.

    Calling warm() twice for the same model while it's still loading doesn't
    start a second load. Nothing happens in game mode.
    """

    def __init__(self, nexus: Any, idle: Any, keeper: OllamaKeeper) -> None:
        self.nexus = nexus  # agents.Nexus: which model each agent uses, VRAM budget
        self.idle = idle  # idle.IdleWatch: game mode, keep_alive cap, activity clock
        self.keeper = keeper
        self.loading: dict[str, asyncio.Task] = {}
        self.last_ready: dict[str, float] = {}  # model -> seconds the last load took

    async def is_loaded(self, model: str) -> bool:
        from agents import tag  # here to avoid importing agents at module load

        return any(tag(m.get("name") or m.get("model") or "") == tag(model) for m in await self.nexus.loaded())

    async def warm(self, model: str, keep_alive: Any, why: str) -> str:
        """Start loading `model`. Returns "game_mode", "ollama_down", "ready"
        (already loaded) or "loading" (load started in the background)."""
        if self.idle.game_mode:
            return "game_mode"
        # Wanting to use Nexus counts as use: restart the idle clock so the
        # watcher doesn't unload the model we're about to load.
        self.idle.touch()
        if model in self.loading and not self.loading[model].done():
            return "loading"
        if not await ollama_up(self.keeper.url):
            self.keeper.kick()
            return "ollama_down"
        if await self.is_loaded(model):
            return "ready"
        self.loading[model] = asyncio.get_running_loop().create_task(self._load(model, keep_alive, why))
        return "loading"

    async def _load(self, model: str, keep_alive: Any, why: str) -> None:
        try:
            await self.nexus.make_room(model)  # unload a big specialist first if it won't fit
            t = time.perf_counter()
            # An empty /api/generate (no prompt) just loads the model and returns.
            async with httpx.AsyncClient(timeout=httpx.Timeout(180, connect=5)) as c:
                r = await c.post(f"{self.keeper.url}/api/generate", json={"model": model, "keep_alive": keep_alive})
                r.raise_for_status()
            took = time.perf_counter() - t
            self.last_ready[model] = took
            self.idle.touch()  # the idle window starts once it's actually loaded
            log.info("Warmed %s in %.1f s (%s)", model, took, why)
        except Exception as e:
            log.warning("Couldn't warm %s: %s", model, e)
        finally:
            self.loading.pop(model, None)
