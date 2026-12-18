"""Tests for starting Ollama and warming models ahead of time (ollama_boot.py).

Run from gipsy_hub/:   python -m unittest discover tests
A fake Ollama runs on a local port; nothing real is started.
"""

import asyncio
import os
import socket
import sys
import threading
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import uvicorn  # noqa: E402
from fastapi import FastAPI, HTTPException, Request  # noqa: E402

import agents  # noqa: E402
import idle  # noqa: E402
import ollama_boot  # noqa: E402

fake = FastAPI()
STATE = {"up": True, "loaded": [], "load_seconds": 0.0}
GENERATES: list[dict] = []


@fake.get("/api/version")
async def version():
    if not STATE["up"]:
        raise HTTPException(503)
    return {"version": "0.13.0"}


@fake.get("/api/tags")
async def tags():
    return {"models": [{"name": "qwen3:8b"}, {"name": "nomic-embed-text:latest"}]}


@fake.get("/api/ps")
async def ps():
    return {"models": STATE["loaded"]}


@fake.post("/api/generate")
async def generate(req: Request):
    body = await req.json()
    GENERATES.append(body)
    await asyncio.sleep(STATE["load_seconds"])
    if body.get("keep_alive") == 0:
        STATE["loaded"] = [m for m in STATE["loaded"] if m["name"] != body["model"]]
    else:
        STATE["loaded"].append({"name": body["model"], "size_vram": 6.8e9})
    return {"done": True}


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


PORT = free_port()
URL = f"http://127.0.0.1:{PORT}"
server = uvicorn.Server(uvicorn.Config(fake, host="127.0.0.1", port=PORT, log_level="error"))
threading.Thread(target=server.run, daemon=True).start()
for _ in range(100):
    if server.started:
        break
    time.sleep(0.05)


def run(coro):
    return asyncio.run(coro)


class StartOllamaTests(unittest.TestCase):
    def setUp(self):
        STATE["up"] = True
        self.keeper = ollama_boot.OllamaKeeper({"ollama_url": URL, "start_ollama": True})
        self._find, self._start = ollama_boot.find_ollama, ollama_boot.start_ollama
        # The CI runs these tests inside the hub's Docker image, which sets
        # GIPSY_IN_DOCKER=1 (and there the hub must never start Ollama).
        self._docker = os.environ.pop("GIPSY_IN_DOCKER", None)

    def tearDown(self):
        ollama_boot.find_ollama, ollama_boot.start_ollama = self._find, self._start
        STATE["up"] = True
        if self._docker is not None:
            os.environ["GIPSY_IN_DOCKER"] = self._docker

    def test_never_starts_ollama_from_docker(self):
        STATE["up"] = False
        os.environ["GIPSY_IN_DOCKER"] = "1"
        try:
            ollama_boot.start_ollama = lambda cmd: self.fail("Docker can't start Ollama on the PC")
            self.assertFalse(self.keeper.may_start)
            self.assertFalse(run(self.keeper.ensure_running(wait=1)))
        finally:
            os.environ.pop("GIPSY_IN_DOCKER", None)

    def test_is_local(self):
        self.assertTrue(ollama_boot.is_local("http://127.0.0.1:11434"))
        self.assertTrue(ollama_boot.is_local("http://localhost:11434"))
        self.assertFalse(ollama_boot.is_local("http://host.docker.internal:11434"))
        self.assertFalse(ollama_boot.is_local("http://100.101.102.103:11434"))

    def test_already_running(self):
        ollama_boot.start_ollama = lambda cmd: self.fail("must not start a second Ollama")
        self.assertTrue(run(self.keeper.ensure_running()))
        self.assertFalse(self.keeper.started_by_hub)

    def test_starts_ollama_when_down(self):
        STATE["up"] = False
        started = []

        def fake_start(cmd):
            started.append(cmd)
            STATE["up"] = True  # "Ollama" comes up a moment later
            return True

        ollama_boot.find_ollama = lambda: ["ollama", "serve"]
        ollama_boot.start_ollama = fake_start
        self.assertTrue(run(self.keeper.ensure_running(wait=10)))
        self.assertEqual(started, [["ollama", "serve"]])
        self.assertTrue(self.keeper.started_by_hub)
        # Down again right away: no second start within a minute.
        STATE["up"] = False
        self.assertFalse(run(self.keeper.ensure_running(wait=1)))
        self.assertEqual(len(started), 1)

    def test_never_starts_another_computers_ollama(self):
        keeper = ollama_boot.OllamaKeeper({"ollama_url": "http://100.64.0.9:1", "start_ollama": True})
        ollama_boot.start_ollama = lambda cmd: self.fail("not ours to start")
        self.assertFalse(keeper.may_start)
        self.assertFalse(run(keeper.ensure_running(wait=1)))

    def test_switch_off(self):
        STATE["up"] = False
        self.keeper.cfg["start_ollama"] = False
        ollama_boot.start_ollama = lambda cmd: self.fail("start_ollama is false")
        self.assertFalse(run(self.keeper.ensure_running(wait=1)))

    def test_not_installed(self):
        STATE["up"] = False
        ollama_boot.find_ollama = lambda: None
        self.assertFalse(run(self.keeper.ensure_running(wait=1)))


class WarmerTests(unittest.TestCase):
    def setUp(self):
        STATE.update(up=True, loaded=[], load_seconds=0.0)
        GENERATES.clear()
        self.nx = agents.Nexus(HERE / "agents.json", {"ollama_url": URL, "daily_model": "qwen3:8b"})
        self.watch = idle.IdleWatch(self.nx)
        self.nx.idle = self.watch
        self.warmer = ollama_boot.Warmer(self.nx, self.watch, ollama_boot.OllamaKeeper(self.nx.cfg))

    def test_loads_in_background_then_ready(self):
        async def go():
            first = await self.warmer.warm("qwen3:8b", "600s", "test")
            await asyncio.gather(*self.warmer.loading.values())
            second = await self.warmer.warm("qwen3:8b", "600s", "test")
            return first, second

        self.assertEqual(run(go()), ("loading", "ready"))
        self.assertEqual(GENERATES, [{"model": "qwen3:8b", "keep_alive": "600s"}])
        self.assertIn("qwen3:8b", self.warmer.last_ready)

    def test_two_warms_load_once(self):
        STATE["load_seconds"] = 0.3

        async def go():
            a = await self.warmer.warm("qwen3:8b", "600s", "app opened")
            b = await self.warmer.warm("qwen3:8b", "600s", "typing")
            await asyncio.gather(*self.warmer.loading.values())
            return a, b

        self.assertEqual(run(go()), ("loading", "loading"))
        self.assertEqual(len(GENERATES), 1)

    def test_game_mode_loads_nothing(self):
        self.watch.game_mode = True
        self.assertEqual(run(self.warmer.warm("qwen3:8b", 0, "test")), "game_mode")
        self.assertEqual(GENERATES, [])

    def test_warm_restarts_idle_clock(self):
        self.watch.last_active = 0
        STATE["loaded"] = [{"name": "qwen3:8b", "size_vram": 6.8e9}]
        self.assertEqual(run(self.warmer.warm("qwen3:8b", "600s", "test")), "ready")
        self.assertLess(self.watch.idle_seconds(), 5)
        self.assertEqual(run(self.watch.check()), [])  # so the watcher leaves it loaded

    def test_ollama_down(self):
        STATE["up"] = False
        self.warmer.keeper.cfg["start_ollama"] = False
        self.assertEqual(run(self.warmer.warm("qwen3:8b", "600s", "test")), "ollama_down")


if __name__ == "__main__":
    unittest.main()
