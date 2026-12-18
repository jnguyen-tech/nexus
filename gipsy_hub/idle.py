"""
Idle unloading and game mode: give the graphics card back when Nexus isn't in use.

Why: John games on the same PC (RTX 3060, 12 GB). A loaded qwen3:8b holds
about 7 GB of video memory even when nobody is talking to it, and a game that
can't get that memory stutters. So Nexus now keeps models loaded ONLY while
it's actually being used.

How it works, in three layers:

  1. Short keep_alive on every request. keep_alive tells Ollama how long to
     keep a model in the graphics card after a request finishes. Every chat
     now sends at most `idle_minutes` (10 minutes by default), so even if the
     hub crashed, Ollama would still unload the model by itself.

  2. An activity tracker. A chat, hearing (speech-to-text), speaking
     (text-to-speech) or a scheduled task wraps its work in
     `async with IDLE.busy("chat"):`. While anything is busy, nothing is
     unloaded. When the last one finishes, the idle clock starts.

  3. A watcher. Every few seconds it checks: nothing busy, and the idle clock
     is past `idle_minutes`? Then it asks Ollama what's loaded (/api/ps) and
     unloads all of it (keep_alive 0), including the small embedding model.

Game mode ("Hey Gipsy, game mode on"):
  * unloads everything straight away,
  * every reply after that uses keep_alive 0, so the model leaves the
    graphics card the moment the answer is finished,
  * the hub doesn't preload or reload models on its own,
  * background (scheduled) tasks are told not to use a model until game mode
    is off. "Game mode off" turns it back to normal.

Scheduled tasks (Crimson's future reminders, a morning briefing...):
    async with IDLE.busy("task: morning briefing", background=True) as ok:
        if ok:      # False in game mode
            ...ask the model...
  The model loads, does the job, and the watcher unloads it afterwards.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Optional

log = logging.getLogger("gipsy")

GAME_ON = re.compile(
    r"\b(game mode on|turn on game mode|start game mode|enable game mode|gaming mode on|"
    r"i'?m (about to |going to |gonna )?(start )?gaming|time to game)\b", re.I)
GAME_OFF = re.compile(
    r"\b(game mode off|turn off game mode|stop game mode|end game mode|disable game mode|exit game mode|"
    r"gaming mode off|(i'?m )?done gaming|finished gaming)\b", re.I)


def game_command(text: str) -> Optional[bool]:
    """True = turn game mode on, False = off, None = not a game-mode command.
    Only short messages count, so "tell me about game mode on consoles" in a
    long question doesn't flip it."""
    t = text.strip().replace("’", "'")
    if len(t.split()) > 8:
        return None
    if GAME_OFF.search(t):
        return False
    if GAME_ON.search(t):
        return True
    return None


class IdleWatch:
    """Tracks whether Nexus is in use and unloads models when it isn't."""

    def __init__(self, nexus: Any) -> None:
        self.nexus = nexus  # agents.Nexus: knows Ollama's address and how to unload
        self.busy_now: dict[int, str] = {}  # what's running right now
        self._next_id = 0
        self.last_active = time.time()
        self.game_mode = False
        self.last_unload: Optional[float] = None
        self._task: Optional[asyncio.Task] = None

    # ---------------------------------------------------------- settings --

    @property
    def settings(self) -> dict[str, Any]:
        v = self.nexus.vram
        return {
            "unload_when_idle": bool(v.get("unload_when_idle", True)),
            "idle_minutes": float(v.get("idle_minutes", 10)),
            "check_seconds": float(v.get("idle_check_seconds", 10)),
        }

    @property
    def enabled(self) -> bool:
        return self.game_mode or self.settings["unload_when_idle"]

    def cap(self, keep_alive: Any) -> Any:
        """The keep_alive to send to Ollama: the agent's own, but never longer
        than the idle window (and 0 in game mode)."""
        if self.game_mode:
            return 0
        if not self.settings["unload_when_idle"]:
            return keep_alive
        from agents import seconds_of  # here to avoid a circular import

        window = self.settings["idle_minutes"] * 60
        own = seconds_of(keep_alive)
        if own is not None and own <= window:
            return keep_alive
        return f"{int(window)}s"

    # ---------------------------------------------------------- activity --

    @property
    def is_busy(self) -> bool:
        return bool(self.busy_now)

    def idle_seconds(self) -> float:
        return 0.0 if self.is_busy else time.time() - self.last_active

    def background_allowed(self) -> bool:
        """May a scheduled/background job load a model right now?"""
        return not self.game_mode

    @asynccontextmanager
    async def busy(self, what: str, background: bool = False) -> AsyncIterator[bool]:
        """Mark Nexus as in use for the length of the `async with` block.
        Yields False for a background job in game mode (it should skip the
        model then)."""
        if background and not self.background_allowed():
            log.info("Game mode: %s skipped the model", what)
            yield False
            return
        self._next_id += 1
        me = self._next_id
        self.busy_now[me] = what
        try:
            yield True
        finally:
            self.busy_now.pop(me, None)
            self.last_active = time.time()

    def touch(self) -> None:
        """Something happened that counts as use (without a start and end)."""
        self.last_active = time.time()

    # ----------------------------------------------------------- unload ---

    async def unload_all(self, why: str) -> list[str]:
        """Unload every model Ollama has in the graphics card."""
        gone: list[str] = []
        for m in await self.nexus.loaded():
            name = m.get("name") or m.get("model") or ""
            if not name:
                continue
            try:
                await self.nexus.unload(name)
                gone.append(name.removesuffix(":latest"))
            except Exception as e:
                log.warning("Couldn't unload %s: %s", name, e)
        self.nexus.cancel_return_home()
        if gone:
            self.last_unload = time.time()
            log.info("VRAM: unloaded %s (%s)", ", ".join(gone), why)
        return gone

    async def set_game_mode(self, on: bool) -> list[str]:
        self.game_mode = on
        log.info("Game mode %s", "ON" if on else "off")
        if on:
            return await self.unload_all("game mode on")
        return []

    async def check(self) -> list[str]:
        """One look: unload everything if Nexus has been idle long enough."""
        if not self.enabled or self.is_busy:
            return []
        window = 0.0 if self.game_mode else self.settings["idle_minutes"] * 60
        if self.idle_seconds() < window:
            return []
        if not await self.nexus.loaded():
            return []
        return await self.unload_all(f"idle for {self.idle_seconds() / 60:.1f} min")

    async def run(self) -> None:
        """The watcher loop. Started once when the hub starts."""
        while True:
            await asyncio.sleep(max(2.0, self.settings["check_seconds"]))
            try:
                await self.check()
            except Exception as e:  # never let the watcher die
                log.warning("Idle check failed: %s", e)

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self.run())

    def describe(self) -> dict[str, Any]:
        return {
            **self.settings,
            "game_mode": self.game_mode,
            "busy": sorted(self.busy_now.values()),
            "idle_seconds": round(self.idle_seconds()),
            "last_unload": self.last_unload,
        }
