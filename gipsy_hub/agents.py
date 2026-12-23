"""
Nexus agents: one hub, several specialists, one voice.

Before this file, every question went to the same model with the same prompt
and every tool. Now each question is first given to a ROUTER, which decides
which AGENT should answer it. An agent is just a role:

  * its own system prompt (who it is and how it should behave)
  * its own tools (Striker gets market tools, Crimson gets the to-do list...)
  * its own model (Striker uses the bigger qwen3:14b, Crimson the small 4b)

All of them speak through Gipsy's voice. When Gipsy hands a question to a
specialist it says "Drifting to Striker Eureka." so you can hear the switch,
and the hub tells the apps who answered so they can show a badge.

Everything is set in agents.json, so you can swap models or edit prompts
without touching code.

How the router decides (cheapest first):
  1. You named an agent: "ask Striker...", "Cherno, what did I say..." -> that one.
  2. Keywords: each agent has a keyword list. The best score wins.
  3. A tie, or no keyword at all: ask the model that's already loaded to pick
     one (a tiny JSON answer, about half a second). Short follow-ups like
     "why?" or "look into that for me" stay with the agent you were just
     talking to.
  4. Anything else: Gipsy answers itself.

VRAM: the RTX 3060 has 12 GB. qwen3:8b (~7 GB with its context) and
qwen3:14b (~10 GB) can't both stay loaded. Before using a model the hub asks
Ollama what's loaded (/api/ps) and unloads what won't fit (keep_alive 0).
Specialists on big models get a short keep_alive, and afterwards the home
model is loaded again so Gipsy is quick for the next question.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import httpx

log = logging.getLogger("gipsy")

FOLLOW_UP = re.compile(r"^(and|but|so|why|how come|what about|how about|really|ok|okay|more|go on|explain)\b", re.I)
# Short asks that point back at the last answer: "look into that for me",
# "can you check it?", "find out more about this". Nothing in them says which
# agent, so they belong to whoever answered last.
REFERS_BACK = re.compile(r"\b(that|it|this|those|them|these|more)\b(\s+for\s+me)?(\s+please)?\s*[?.!]*$", re.I)


@dataclass
class Agent:
    key: str
    name: str
    short: str
    role: str
    models: list[str]
    prompt: str = ""
    tools: list[str] = field(default_factory=lambda: ["*"])
    keep_alive: str = "15m"
    think: bool = False
    knowledge: bool = False
    memory: bool = False
    enabled: bool = True
    names: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    ollama_url: str = ""  # another computer's Ollama (Coyote Tango on the mini PC)
    voice: str = ""  # voice preset for this agent's replies ("" = Gipsy's own voice)
    # Short rules repeated right next to John's newest message on every turn.
    # Small models follow a rule much better when it's close to the question
    # than when it's only at the top of a long chat.
    reminder: str = ""

    def public(self) -> dict[str, Any]:
        return {
            "key": self.key, "name": self.name, "short": self.short, "role": self.role,
            "models": self.models, "tools": self.tools, "enabled": self.enabled,
            "keep_alive": self.keep_alive, "think": self.think, "voice": self.voice,
        }


@dataclass
class Route:
    agent: Agent
    how: str  # "named", "keywords", "model", "follow-up", "home", "forced", "off"
    detail: str = ""


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower().replace("’", "'")).strip()


def has_phrase(text: str, phrase: str) -> bool:
    """Whole-word match, so 'fed' doesn't match 'feed' and 'eth' not 'method'."""
    return re.search(r"(?<![a-z0-9])" + re.escape(phrase) + r"(?![a-z0-9])", text) is not None


def seconds_of(keep_alive: Any) -> Optional[float]:
    """Ollama keep_alive ("4m", "30s", "1h", 300, "-1") -> seconds. None = forever."""
    s = str(keep_alive).strip().lower()
    if s.startswith("-"):
        return None
    m = re.fullmatch(r"([\d.]+)\s*(ms|s|m|h)?", s)
    if not m:
        return 300.0
    n = float(m.group(1))
    return n * {"ms": 0.001, "s": 1, "m": 60, "h": 3600, None: 1}[m.group(2)]


def tag(model: str) -> str:
    """Ollama names "nomic-embed-text" and "nomic-embed-text:latest" the same."""
    return model if ":" in model else model + ":latest"


class Nexus:
    """Loads agents.json and does the routing and model juggling."""

    def __init__(self, path: Path, cfg: dict[str, Any]) -> None:
        self.path = path
        self.cfg = cfg  # the hub's config.json settings (ollama_url, daily_model)
        self.last_agent: Optional[str] = None
        self.last_time = 0.0
        self._installed: list[str] = []
        self._installed_at = 0.0
        self._home_task: Optional[asyncio.Task] = None
        # idle.IdleWatch, set by the hub: caps keep_alive and unloads models
        # when Nexus isn't in use (so games get the graphics card back).
        self.idle: Any = None
        self.load()

    @property
    def ollama_url(self) -> str:
        return self.cfg["ollama_url"]

    @property
    def fallback_model(self) -> str:
        return self.cfg.get("daily_model", "qwen3:8b")

    # ---------------------------------------------------------- config ----

    def load(self) -> None:
        raw = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        self.raw = raw
        self.router = {"enabled": True, "home": "gipsy", "use_model": True, "handoff_line": "Drifting to {name}.",
                       "handoff_back_line": "", "handoff_in_reply": True, "sticky_minutes": 5, **raw.get("router", {})}
        self.vram = {"manage": True, "budget_gb": 11.0, "sizes_gb": {}, "keep": [], "return_home": True,
                     "unload_when_idle": True, "idle_minutes": 2, "idle_check_seconds": 10, **raw.get("vram", {})}
        self.common_prompt = raw.get("common_prompt", "")
        self.agents: dict[str, Agent] = {}
        for key, a in (raw.get("agents") or {}).items():
            fields = {k: v for k, v in a.items() if k in Agent.__dataclass_fields__ and k != "key"}
            fields.setdefault("name", key.title())
            fields.setdefault("short", fields["name"].split()[0])
            fields.setdefault("role", "")
            fields.setdefault("models", [self.fallback_model])
            self.agents[key] = Agent(key=key, **fields)
        if not self.agents:
            self.router["enabled"] = False
        log.info("Nexus agents: %s (router %s)", ", ".join(a.name for a in self.active()),
                 "on" if self.enabled else "off")

    @property
    def enabled(self) -> bool:
        return bool(self.router.get("enabled")) and bool(self.agents)

    @property
    def home(self) -> Agent:
        return self.agents.get(self.router.get("home", "gipsy")) or next(iter(self.agents.values()))

    def active(self) -> list[Agent]:
        return [a for a in self.agents.values() if a.enabled]

    def get(self, key: Optional[str]) -> Optional[Agent]:
        if not key:
            return None
        key = key.lower().strip()
        for a in self.active():
            if key in (a.key, a.short.lower(), a.name.lower()):
                return a
        return None

    # --------------------------------------------------------- handoff ----

    def handoff_line(self, agent: Agent, previous: Optional[str]) -> str:
        """What Gipsy says when switching agents ("Drifting to Striker Eureka.")."""
        if agent.key == self.home.key:
            if previous and previous != agent.key:
                return (self.router.get("handoff_back_line") or "").replace("{name}", agent.name)
            return ""
        if previous == agent.key:
            return ""  # already talking to this agent; don't announce it every time
        return (self.router.get("handoff_line") or "").replace("{name}", agent.name)

    def strip_handoff(self, text: str) -> str:
        """Remove the handoff line from old replies the app sends back as
        history, so the models don't start copying it."""
        lines = {self.router.get("handoff_line") or "", self.router.get("handoff_back_line") or ""}
        for a in self.agents.values():
            for line in lines:
                said = line.replace("{name}", a.name).strip()
                if said and text.startswith(said):
                    text = text[len(said):].lstrip()
        return text

    # --------------------------------------------------------- routing ----

    def by_name(self, text: str) -> Optional[Agent]:
        t = norm(text)
        best: Optional[tuple[int, Agent]] = None
        for a in self.active():
            for n in a.names:
                m = re.search(r"(?<![a-z0-9])" + re.escape(n.lower()) + r"(?![a-z0-9])", t)
                if m and (best is None or m.start() < best[0]):
                    best = (m.start(), a)
        return best[1] if best else None

    def keyword_scores(self, text: str) -> dict[str, float]:
        """Each matching keyword scores 1, plus 0.5 per extra word in a phrase
        (so "remind me" counts for more than "me" would)."""
        t = norm(text)
        scores: dict[str, float] = {}
        for a in self.active():
            s = sum(1 + 0.5 * (len(k.split()) - 1) for k in a.keywords if has_phrase(t, k.lower()))
            if s:
                scores[a.key] = s
        return scores

    async def route(self, text: str, previous_user: str = "", forced: Optional[str] = None,
                    loaded_model: Optional[str] = None) -> Route:
        # The app's agent menu. "auto" lets the router decide. Picking one
        # specialist (e.g. Striker) always asks that agent. Picking Gipsy
        # counts as "auto": Gipsy is the front door that hands questions to
        # the others, so pinning Gipsy would silently switch drifting off.
        if forced and forced.lower().strip() != "auto":
            a = self.get(forced)
            if a and a.key != self.home.key:
                return Route(a, "forced")
        a = self.by_name(text)
        if a:
            return Route(a, "named")
        scores = self.keyword_scores(text)
        ranked = sorted(scores.items(), key=lambda kv: -kv[1])
        if ranked and (len(ranked) == 1 or ranked[0][1] > ranked[1][1]):
            return Route(self.agents[ranked[0][0]], "keywords", ", ".join(f"{k} {v:g}" for k, v in ranked))

        recent = self.last_agent and (time.time() - self.last_time) < float(self.router.get("sticky_minutes", 5)) * 60
        last = self.agents.get(self.last_agent or "")
        short = len(text.split()) <= 3
        points_back = len(text.split()) <= 8 and bool(REFERS_BACK.search(text.strip()))
        if not ranked and recent and last and last.enabled and (short or points_back or FOLLOW_UP.match(text.strip())):
            return Route(last, "follow-up")
        if not ranked and short:
            return Route(self.home, "home", "small talk")

        if self.router.get("use_model", True):
            choices = [k for k, _ in ranked] or [a.key for a in self.active()]
            picked = await self.ask_model(text, previous_user, last.key if recent and last else None, choices, loaded_model)
            if picked:
                return Route(picked, "model", "tie: " + ", ".join(choices) if ranked else "")
        if ranked:
            return Route(self.agents[ranked[0][0]], "keywords", "tie, first listed")
        if recent and last and last.enabled:
            return Route(last, "follow-up")
        return Route(self.home, "home")

    async def ask_model(self, text: str, previous_user: str, last: Optional[str], choices: list[str],
                        loaded_model: Optional[str]) -> Optional[Agent]:
        """Let a model pick the agent. Uses whichever chat model is already in
        the graphics card, so routing never causes a model swap."""
        if self.home.key not in choices:
            choices = choices + [self.home.key]
        menu = "\n".join(f"- {k}: {self.agents[k].name}. {self.agents[k].role}" for k in choices)
        system = (
            "You are the router inside Nexus, John's AI hub. Pick the ONE agent best suited to answer "
            "John's latest message. If nothing fits a specialist, pick " + self.home.key + ".\n"
            f"Agents:\n{menu}\nAnswer with JSON only."
        )
        user = ""
        if previous_user:
            user += f"John's previous message: {previous_user[-300:]}\n"
        if last:
            user += f"The previous answer came from: {last}\n"
        user += f"John's latest message: {text[-600:]}"
        home_model = await self.pick_model(self.home)
        model = loaded_model or home_model
        payload: dict[str, Any] = {
            "model": model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "stream": False,
            "think": False,
            # A JSON schema: Ollama makes the model answer with exactly this shape.
            "format": {"type": "object", "properties": {"agent": {"type": "string", "enum": choices}}, "required": ["agent"]},
            "options": {"temperature": 0, "num_predict": 24},
        }
        if model == home_model:
            payload["keep_alive"] = self.keep_alive_for(self.home)
        t = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(20, connect=3)) as c:
                r = await c.post(f"{self.ollama_url}/api/chat", json=payload)
                r.raise_for_status()
                content = r.json().get("message", {}).get("content", "")
            key = json.loads(content).get("agent", "")
        except Exception as e:
            log.info("Router model didn't answer (%s); using keywords", e)
            return None
        log.info("Router model (%s) picked %s in %.1f s", model, key, time.perf_counter() - t)
        return self.get(key)

    def remember_route(self, agent: Agent) -> None:
        self.last_agent = agent.key
        self.last_time = time.time()

    # ---------------------------------------------------------- models ----

    def url_for(self, agent: Optional[Agent]) -> str:
        return (agent.ollama_url if agent and agent.ollama_url else "") or self.ollama_url

    async def installed(self) -> list[str]:
        """Models Ollama has downloaded (cached for a minute)."""
        if time.time() - self._installed_at < 60 and self._installed:
            return self._installed
        try:
            async with httpx.AsyncClient(timeout=3) as c:
                r = await c.get(f"{self.ollama_url}/api/tags")
                r.raise_for_status()
                self._installed = [m["name"] for m in r.json().get("models", [])]
                self._installed_at = time.time()
        except Exception:
            self._installed = []
        return self._installed

    async def pick_model(self, agent: Agent) -> str:
        """The first of the agent's models that's actually installed.
        Striker asks for qwen3:14b; if you haven't pulled it, it uses 8b."""
        have = {tag(m) for m in await self.installed()}
        if not have or agent.ollama_url:
            return agent.models[0] if agent.models else self.fallback_model
        for m in agent.models:
            if tag(m) in have:
                return m
        log.warning("%s: none of %s is installed; using %s", agent.name, agent.models, self.fallback_model)
        return self.fallback_model

    def size_of(self, model: str) -> float:
        sizes = {tag(k): float(v) for k, v in (self.vram.get("sizes_gb") or {}).items()}
        return sizes.get(tag(model), 7.0)

    async def loaded(self) -> list[dict[str, Any]]:
        """What's in the graphics card right now (Ollama's /api/ps)."""
        try:
            async with httpx.AsyncClient(timeout=3) as c:
                r = await c.get(f"{self.ollama_url}/api/ps")
                r.raise_for_status()
                return r.json().get("models", []) or []
        except Exception:
            return []

    async def loaded_chat_model(self) -> Optional[str]:
        keep = {tag(k) for k in self.vram.get("keep", [])}
        for m in await self.loaded():
            name = m.get("name") or m.get("model") or ""
            if tag(name) not in keep:
                return name
        return None

    async def unload(self, model: str) -> None:
        async with httpx.AsyncClient(timeout=httpx.Timeout(30, connect=3)) as c:
            await c.post(f"{self.ollama_url}/api/generate", json={"model": model, "keep_alive": 0})

    async def make_room(self, model: str) -> list[str]:
        """Unload models so `model` fits in the VRAM budget. Returns what was
        unloaded (empty if it was already loaded or everything fits)."""
        if not self.vram.get("manage", True):
            return []
        running = await self.loaded()
        names = [tag(m.get("name") or m.get("model") or "") for m in running]
        if tag(model) in names:
            return []
        budget = float(self.vram.get("budget_gb", 11))
        keep = {tag(k) for k in self.vram.get("keep", [])}
        used = {tag(m.get("name") or m.get("model") or ""): (m.get("size_vram") or 0) / 1e9 or self.size_of(m.get("name", ""))
                for m in running}
        need = self.size_of(model)
        gone: list[str] = []
        for name, gb in sorted(used.items(), key=lambda kv: -kv[1]):
            if sum(used.values()) + need <= budget:
                break
            if name in keep:
                continue
            log.info("VRAM: unloading %s (%.1f GB) to make room for %s (%.1f GB)", name, gb, model, need)
            try:
                await self.unload(name)
            except Exception as e:
                log.warning("Couldn't unload %s: %s", name, e)
                continue
            gone.append(name.removesuffix(":latest"))
            used.pop(name)
        return gone

    def keep_alive_for(self, agent: Agent) -> Any:
        """The agent's keep_alive, shortened by the idle watcher (0 in game mode)."""
        return self.idle.cap(agent.keep_alive) if self.idle else agent.keep_alive

    def cancel_return_home(self) -> None:
        if self._home_task and not self._home_task.done():
            self._home_task.cancel()

    def after_reply(self, agent: Agent, model: str) -> None:
        """A specialist on a different model just answered. When its keep_alive
        runs out Ollama unloads it; then load Gipsy's model again, so the next
        everyday question doesn't wait for it."""
        self.cancel_return_home()
        if not self.vram.get("return_home", True) or agent.ollama_url:
            return
        if self.idle and self.idle.enabled:
            # Reloading Gipsy's model when nobody is talking is exactly what
            # idle unloading is there to stop, so skip it.
            return
        wait = seconds_of(agent.keep_alive)
        if wait is None:
            return

        async def go_home() -> None:
            home_model = await self.pick_model(self.home)
            if tag(model) == tag(home_model):
                return  # Gipsy's own model is already the one in use
            await asyncio.sleep(wait + 5)
            if await self.loaded_chat_model():
                return  # something else is in use; leave it
            try:
                async with httpx.AsyncClient(timeout=httpx.Timeout(180, connect=3)) as c:
                    await c.post(f"{self.ollama_url}/api/generate", json={"model": home_model, "keep_alive": self.home.keep_alive})
                log.info("VRAM: %s is back in the graphics card", home_model)
            except Exception as e:
                log.info("Couldn't reload %s: %s", home_model, e)

        try:
            self._home_task = asyncio.get_running_loop().create_task(go_home())
        except RuntimeError:
            pass

    # ---------------------------------------------------------- prompts ---

    def tools_for(self, agent: Agent, all_tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if "*" in agent.tools:
            return all_tools
        want = set(agent.tools)
        return [t for t in all_tools if t["function"]["name"] in want]

    def system_prompt(self, agent: Agent, now: str) -> Optional[str]:
        """The agent's own prompt + the shared rules. None = use the hub's
        normal Gipsy prompt from config.json (what Gipsy used before agents)."""
        if not agent.prompt:
            return None
        text = agent.prompt
        if self.common_prompt:
            text += "\n\n" + self.common_prompt.replace("{now}", now)
        return text

    def describe(self) -> dict[str, Any]:
        return {
            "router": {k: self.router.get(k) for k in ("enabled", "home", "use_model", "handoff_line", "sticky_minutes")},
            "vram": {k: self.vram.get(k) for k in ("manage", "budget_gb", "return_home", "unload_when_idle", "idle_minutes")},
            "last_agent": self.last_agent,
            "agents": [a.public() for a in self.agents.values()],
        }
