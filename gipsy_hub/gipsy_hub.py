"""
Gipsy Hub: the small server that runs on John's PC next to Ollama.

The Gipsy apps (iPhone + Windows) talk only to this hub. It does three jobs:
  1. /api/chat  - streams replies from Ollama (qwen3:8b daily, qwen3:14b deep)
  2. /api/tts   - turns text into speech with Piper (deep British male voice)
  3. /api/stt   - turns recorded speech into text with faster-whisper

Chat can also use tools (tools.py: news, web search, prices, EMAs, economic
data) and a markets knowledge pack (knowledge.py + knowledge/*.md, RAG).

Nexus agents (agents.py + agents.json): every question first goes through a
router that hands it to the right specialist (Striker Eureka for markets,
Cherno Alpha for memory and school, Crimson Typhoon for the schedule), each
with its own prompt, tools and model. Gipsy stays the one voice you hear.

Ollama itself stays private on 127.0.0.1:11434. Only this hub listens on the
network (port 8765), so your phone reaches it over Wi-Fi or Tailscale.

Run:  python gipsy_hub.py          (see README.md for setup)
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import tempfile
import threading
import time
import wave
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, AsyncIterator, Optional

import httpx
from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel

from knowledge import KnowledgePack
import agents as agents_mod
import idle as idle_mod
import memory as memory_mod
import ollama_boot
import projects as projects_mod
import markets
import charts
import politicians
import fundamentals
import pricecheck
import briefing
import voice as voice_mod
import tools as _tools_module
from tools import TOOLS, describe_call, run_tool

# Market calendar + portfolio tools live in markets.py.
TOOLS += markets.TOOLS
_tools_module.FUNCTIONS.update(markets.FUNCTIONS)
for _name, _line in markets.DESCRIBE.items():
    _tools_module.EXTRA_DESCRIPTIONS[_name] = lambda args, _line=_line: _line
# Charts for Striker Eureka live in charts.py. A chart tool's result carries
# a "_chart" part that goes to the app (drawn there), not to the model.
TOOLS += charts.TOOLS
_tools_module.FUNCTIONS.update(charts.FUNCTIONS)
for _name in charts.FUNCTIONS:
    _tools_module.EXTRA_DESCRIPTIONS[_name] = lambda args, _name=_name: charts.describe(_name, args)
# What members of Congress traded (STOCK Act filings) lives in politicians.py.
TOOLS += politicians.TOOLS
_tools_module.FUNCTIONS.update(politicians.FUNCTIONS)
_tools_module.EXTRA_DESCRIPTIONS["politician_trades"] = politicians.describe
# Deeper stock analysis (valuation, earnings, analysts, risk, news): fundamentals.py.
TOOLS += fundamentals.TOOLS
_tools_module.FUNCTIONS.update(fundamentals.FUNCTIONS)
_tools_module.EXTRA_DESCRIPTIONS["stock_report"] = fundamentals.describe

HERE = Path(__file__).resolve().parent
# Where config.json, downloaded voices and hub.log live. Next to this file by
# default; the Docker image sets GIPSY_DATA_DIR=/data so they survive updates.
DATA_DIR = Path(os.environ.get("GIPSY_DATA_DIR") or HERE)
DATA_DIR.mkdir(parents=True, exist_ok=True)
IN_DOCKER = os.environ.get("GIPSY_IN_DOCKER") == "1"
IS_WINDOWS = os.name == "nt"
log = logging.getLogger("gipsy")
logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s", datefmt="%H:%M:%S")

# ---------------------------------------------------------------- config ----

DEFAULT_CONFIG: dict[str, Any] = {
    "host": "0.0.0.0",
    "port": 8765,
    # Shared secret the apps send in the X-Gipsy-Key header. Empty = no check.
    "api_key": "",
    # In Docker this comes from GIPSY_OLLAMA_URL (http://host.docker.internal:11434).
    "ollama_url": os.environ.get("GIPSY_OLLAMA_URL") or "http://127.0.0.1:11434",
    "daily_model": "qwen3:8b",
    "deep_model": "qwen3:14b",
    "context_length": 16384,
    # Projects: how many characters of a project's instructions, notes and
    # files go into each question (about 4 characters per token, so 8000 is
    # roughly 2000 of the 16384 tokens above).
    "project_context_chars": 8000,
    "keep_alive": "15m",
    # Gipsy's voice. See voice.py for the list (or GET /api/voices):
    # "commander" (default, Piper), "marshal" (best, needs Kokoro), "classic"...
    "voice_preset": "commander",
    # Optional fine-tuning of the chosen preset. null = use the preset's value.
    # pitch < 1 is deeper, pace > 1 talks faster, warmth/grit go from 0 to 1.
    "voice_pitch_override": None,
    "voice_pace_override": None,
    "voice_warmth_override": None,
    "voice_grit_override": None,
    # Run Piper on the graphics card (needs onnxruntime-gpu). The CPU is
    # idle while qwen3 runs on the GPU, so CPU is usually the better choice.
    "voice_use_gpu": False,
    # Used only by the "classic" preset (the voice from before).
    "voice": "en_GB-alan-medium",
    "voice_pitch": 0.90,
    "voice_speed": 1.0,
    # Whisper model for speech-to-text. base.en is fast on CPU; small.en is
    # more accurate. "cpu" keeps the GPU free for the LLM.
    "whisper_model": "base.en",
    "whisper_device": "cpu",
    # Load the daily model into the graphics card when the hub starts, so
    # your first question doesn't wait for it.
    "preload_model": True,
    # If Ollama isn't running when the hub starts (or stops later), start it.
    # Only for an Ollama on this PC; set false if you'd rather start it yourself.
    "start_ollama": True,
    # Politician trades (politicians.py): read Congress's STOCK Act filings in
    # the background so Striker can answer "who in Congress bought BMY?".
    # congress_days = how far back to keep, congress_sync_hours = how often.
    "congress_sync": True,
    "congress_days": 365,
    "congress_sync_hours": 12,
    # "Hey Gipsy, there's a kaiju" easter egg. Gipsy says this line in its own
    # voice, then plays your battle song. Point kaiju_song_path at an audio
    # file you own (mp3/m4a/wav), e.g. D:\\Music\\battle-song.mp3.
    # kaiju_song_rate < 1.0 slows it down (0.85 = slowed). Use 1.0 if your
    # file is already a slowed version. A kaiju_song_url plays at its own speed.
    "kaiju_line": "Kaiju on the scanner. Suit up, John. Either we stop it here, or it stops us.",
    "kaiju_song_path": "",
    # Or a link (YouTube, Spotify...) the app opens instead of a local file.
    # Used only when kaiju_song_path is empty.
    "kaiju_song_url": "",
    "kaiju_song_rate": 0.85,
    # Play only part of the song. Seconds (90) or minutes:seconds ("1:30").
    # start = where in the song to begin; duration = how long to play it for
    # (0 = to the end). The last 2 seconds fade out. Works for a local file;
    # for a YouTube link the hub turns these into a start/end link.
    "kaiju_song_start": 0,
    "kaiju_song_duration": 0,
    # Let the model call tools (news, web search, prices, EMAs, FRED data).
    "tools_enabled": True,
    "max_tool_rounds": 4,
    # After a markets reply, check every quoted stock price against live data
    # and add a short correction if one is wrong (pricecheck.py).
    "price_check": True,
    # Markets knowledge pack (knowledge/*.md) searched for every question.
    "knowledge_enabled": True,
    "embed_model": "nomic-embed-text",
    "knowledge_results": 3,
    # How close a section must be to count (embeddings, 0-1). Lower = more notes.
    "knowledge_min_score": 0.55,
    # This week's tasks (briefing.py). Add iCal (.ics) feeds here: Google
    # Calendar's "secret address in iCal format", your school's calendar feed
    # (Canvas/Schoology/Classroom), Outlook or iCloud published calendars.
    # kind: "school", "appointment" or "calendar".
    "timezone": "America/Chicago",
    "calendars": [],
    "market_events_enabled": True,
    # Cherno Alpha's memory: save every question + answer in memory/chats.jsonl
    # on this PC so "what did we talk about last time?" works. false = off.
    "memory_log_chats": True,
    "system_prompt": (
        "You are Gipsy, a friendly robot desk companion built by John. "
        "You run fully offline on John's own PC. You speak with calm, dry "
        "British wit. Keep answers short and conversational (one to four "
        "sentences) unless John asks for detail. Your replies may be read "
        "aloud, so avoid markdown tables, code blocks and emoji unless asked."
    ),
    # City for weather questions when John doesn't name one, e.g. "Oklahoma City".
    "home_location": "",
    # House rules added to every chat (kept separate so updates reach old configs).
    "behaviour_prompt": (
        "Rules: Never say you did something (set a reminder or alarm, sent a message, "
        "saved a file) unless a tool actually did it in this chat. You can add items to "
        "John's to-do list with add_task; you cannot set timed reminders or alarms, so say "
        "so and offer add_task instead. For weather, call get_weather; for other live facts, "
        "call web_search or search_news instead of saying you don't have the data. If John's "
        "message is unclear or looks like a speech-to-text mistake, ask what he meant; "
        "never just repeat your previous answer."
    ),
    # Sampling for the daily (non-thinking) model. These are Qwen3's suggested
    # settings; presence_penalty stops it repeating itself.
    "model_options": {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "presence_penalty": 1.0},
    # Added after system_prompt on every chat. {now} becomes the PC's date/time.
    "tools_prompt": (
        "It is now {now}. Your built-in knowledge stops well before today, so for "
        "anything current (news, prices, 'today', 'latest', recent events, who holds "
        "a job now) call a tool instead of guessing, and briefly say where the "
        "information came from. If a tool fails, say so plainly. "
        "You are also John's patient markets tutor: TradingView, chart reading, EMAs "
        "and how gold, silver, bonds and yields, the dollar, crypto and housing relate. "
        "Explain simply, use small examples, and check he understood. This is "
        "education only: never tell John to buy or sell anything, never predict a "
        "price, and mention that live quotes can be delayed."
    ),
}


def load_config() -> dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    path = DATA_DIR / "config.json"
    if path.exists():
        cfg.update(json.loads(path.read_text(encoding="utf-8")))
    else:
        path.write_text(json.dumps(DEFAULT_CONFIG, indent=2), encoding="utf-8")
        log.info("Wrote default config to %s", path)
    return cfg


CFG = load_config()

# This week's tasks: calendars + to-do list (+ market events when markets.py is present).
_tools_module.SETTINGS["home_location"] = CFG.get("home_location", "")
briefing.init(CFG)
briefing.install_tools(_tools_module)
try:
    import markets  # noqa: E402

    briefing.register_market_source(markets.market_events)
except ImportError:
    pass
VOICES_DIR = DATA_DIR / "voices"
KNOWLEDGE = KnowledgePack(HERE / "knowledge", CFG["ollama_url"], CFG.get("embed_model", "nomic-embed-text"))

# Nexus agents. Your own copy in the data folder wins over the one in the repo.
AGENTS_PATH = DATA_DIR / "agents.json" if (DATA_DIR / "agents.json").exists() else HERE / "agents.json"
AGENTS = agents_mod.Nexus(AGENTS_PATH, CFG)
# Unloads every model when Nexus isn't in use, and runs game mode (idle.py).
IDLE = idle_mod.IdleWatch(AGENTS)
AGENTS.idle = IDLE
# Starts Ollama if it isn't running, and loads models ahead of time (ollama_boot.py).
OLLAMA = ollama_boot.OllamaKeeper(CFG)
WARMER = ollama_boot.Warmer(AGENTS, IDLE, OLLAMA)
MEMORY = memory_mod.Memory(DATA_DIR / "memory", CFG)
PROJECTS = projects_mod.Projects(DATA_DIR / "projects", int(CFG.get("project_context_chars", 8000)))
memory_mod.install_tools(MEMORY, _tools_module)
# Congress trades: downloads new STOCK Act filings in the background.
CONGRESS = politicians.init(CFG, DATA_DIR / "congress_trades.json")

# ------------------------------------------------------------------ auth ----


def check_key(x_gipsy_key: Optional[str] = Header(default=None)) -> None:
    want = CFG.get("api_key") or ""
    if want and x_gipsy_key != want:
        raise HTTPException(status_code=401, detail="Wrong or missing X-Gipsy-Key")


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    # Runs once when the hub starts (before "yield") and once when it stops
    # (after). Replaces the old @app.on_event("startup"), which FastAPI
    # deprecated.
    await warm_up()
    IDLE.start()  # the watcher that unloads models when nobody's using Nexus
    CONGRESS.start()  # reads new Congress trade filings a minute from now, then every 12 h
    yield


app = FastAPI(title="Gipsy Hub", version="1.1", lifespan=lifespan)

# Lets the optional browser build of the app talk to the hub too.
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402

app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

# ------------------------------------------------------------------- TTS ----

VOICE = voice_mod.Voice(CFG, VOICES_DIR)
_voice_lock = asyncio.Lock()
# What went wrong while loading the voice / Whisper, shown in /api/health.
PROBLEMS: dict[str, str] = {}

_MD = re.compile(r"[*_`#>|~]+")
_THINK = re.compile(r"<think>.*?</think>", re.S)


def clean_for_speech(text: str) -> str:
    text = _THINK.sub("", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)  # [label](url) -> label
    text = _MD.sub("", text)
    return re.sub(r"\s+", " ", text).strip()


def synthesize_wav(text: str, preset: Optional[str] = None) -> bytes:
    """Text -> WAV in Gipsy's voice (see voice.py for presets and effects)."""
    return VOICE.synthesize(text, preset)


def save_config_value(key: str, value: Any) -> None:
    """Change one setting in config.json and keep everything else."""
    path = DATA_DIR / "config.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    data[key] = value
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    CFG[key] = value


class TtsIn(BaseModel):
    text: str
    preset: Optional[str] = None  # try another voice without switching to it
    agent: Optional[str] = None  # speak in this Nexus agent's voice (agents.json "voice")


def agent_voice(key: Optional[str]) -> Optional[str]:
    """The voice preset an agent speaks with, or None for Gipsy's own voice.
    A preset that isn't installed (Kokoro before install_better_voices.bat)
    falls back to Gipsy's voice instead of failing."""
    agent = AGENTS.get(key) if key and AGENTS.enabled else None
    name = agent.voice if agent else ""
    if not name or name not in voice_mod.PRESETS:
        return None
    ok, _ = VOICE.available(name)
    return name if ok else None


@app.post("/api/tts", dependencies=[Depends(check_key)])
async def tts(body: TtsIn) -> Response:
    text = clean_for_speech(body.text)
    if not text:
        raise HTTPException(400, "Nothing to say")
    if body.preset and body.preset not in voice_mod.PRESETS:
        raise HTTPException(400, f"No voice called {body.preset}")
    preset = body.preset or agent_voice(body.agent)
    try:
        async with IDLE.busy("speaking"), _voice_lock:
            wav = await asyncio.to_thread(synthesize_wav, text, preset)
    except voice_mod.VoiceUnavailable as e:
        raise HTTPException(409, str(e))
    except Exception as e:
        log.exception("Voice failed")
        raise HTTPException(500, f"Voice failed: {type(e).__name__}: {e}")
    return Response(content=wav, media_type="audio/wav")


@app.get("/api/voices", dependencies=[Depends(check_key)])
async def voices() -> dict[str, Any]:
    return {"current": VOICE.preset_name, "pace": VOICE.preset().get("pace", 1.0), "voices": VOICE.list()}


class VoicePick(BaseModel):
    preset: str


@app.post("/api/voice", dependencies=[Depends(check_key)])
async def pick_voice(body: VoicePick) -> dict[str, Any]:
    if body.preset not in voice_mod.PRESETS:
        raise HTTPException(400, f"No voice called {body.preset}")
    ok, why = VOICE.available(body.preset)
    if not ok:
        raise HTTPException(409, why)
    save_config_value("voice_preset", body.preset)
    log.info("Voice changed to %s", body.preset)
    return {"current": body.preset}


class PaceIn(BaseModel):
    pace: Optional[float] = None  # 1.0 = normal, 1.25 = 25% faster; null = preset's own


@app.post("/api/voice/pace", dependencies=[Depends(check_key)])
async def set_pace(body: PaceIn) -> dict[str, Any]:
    """Talking speed from the app's slider, saved in config.json."""
    pace = None if body.pace is None else round(max(0.7, min(1.6, body.pace)), 2)
    save_config_value("voice_pace_override", pace)
    log.info("Talking speed set to %s", pace if pace is not None else "the voice's default")
    return {"pace": VOICE.preset().get("pace", 1.0)}


# ------------------------------------------------------------------- STT ----

_whisper = None
_whisper_lock = threading.Lock()


def get_whisper():
    """Load Whisper once. If the fast settings don't work on this PC, fall
    back to safer ones instead of failing."""
    global _whisper
    with _whisper_lock:
        if _whisper is not None:
            return _whisper
        from faster_whisper import WhisperModel

        device = CFG.get("whisper_device", "cpu")
        tries = [(device, "int8" if device == "cpu" else "float16")]
        if tries[0] != ("cpu", "int8"):
            tries.append(("cpu", "int8"))
        tries.append(("cpu", "float32"))
        last: Optional[Exception] = None
        for dev, compute in tries:
            try:
                _whisper = WhisperModel(CFG["whisper_model"], device=dev, compute_type=compute)
                log.info("Whisper loaded: %s on %s (%s)", CFG["whisper_model"], dev, compute)
                PROBLEMS.pop("hearing", None)
                return _whisper
            except Exception as e:
                log.warning("Whisper on %s/%s didn't load: %s", dev, compute, e)
                last = e
        raise RuntimeError(f"Whisper couldn't load ({type(last).__name__}: {last})")


def read_wav_16k(path: str):
    """Read a 16-bit WAV into the float array Whisper wants (16 kHz mono).

    Doing this ourselves avoids the audio decoder library, which is the most
    common thing to break on Windows. Returns None for non-WAV files, so
    Whisper can try them itself.
    """
    import numpy as np

    try:
        with wave.open(path, "rb") as w:
            rate, ch, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
            raw = w.readframes(w.getnframes())
    except (wave.Error, EOFError):
        return None
    if width != 2 or not raw:
        return None
    x = np.frombuffer(raw[: len(raw) // (2 * ch) * 2 * ch], dtype="<i2").astype(np.float32) / 32768.0
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    if rate != 16000 and x.size:
        n = int(round(x.size * 16000 / rate))
        x = np.interp(np.linspace(0, x.size - 1, n), np.arange(x.size), x).astype(np.float32)
    return x


def transcribe_file(path: str) -> str:
    audio = read_wav_16k(path)
    source = audio if audio is not None else path
    model = get_whisper()
    opts = dict(language="en", beam_size=1, initial_prompt="Hey Gipsy.")  # nudges the spelling
    try:
        segments, _ = model.transcribe(source, vad_filter=True, **opts)
        return " ".join(s.text.strip() for s in segments).strip()
    except Exception as e:
        # The silence filter needs onnxruntime; try once without it.
        log.warning("Whisper with silence filter failed (%s); retrying without it", e)
        segments, _ = model.transcribe(source, vad_filter=False, **opts)
        return " ".join(s.text.strip() for s in segments).strip()


_stt_lock = asyncio.Lock()


@app.post("/api/stt", dependencies=[Depends(check_key)])
async def stt(audio: UploadFile = File(...)) -> dict[str, str]:
    data = await audio.read()
    if len(data) < 1000:
        return {"text": ""}
    suffix = Path(audio.filename or "clip.wav").suffix or ".wav"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
        f.write(data)
        tmp = f.name
    try:
        t = time.perf_counter()
        async with IDLE.busy("hearing"), _stt_lock:
            text = await asyncio.to_thread(transcribe_file, tmp)
    except Exception as e:
        # Print the full error in the hub window AND tell the app why.
        log.exception("Hearing failed")
        reason = f"{type(e).__name__}: {e}"
        PROBLEMS["hearing"] = reason
        raise HTTPException(500, reason[:400])
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    log.info("Heard (%.1f s): %r", time.perf_counter() - t, text)
    return {"text": text}


# ------------------------------------------------------------------ chat ----


class ChatMessage(BaseModel):
    role: str
    content: str


class ChatIn(BaseModel):
    messages: list[ChatMessage]
    model: Optional[str] = None  # "daily", "deep" or an exact Ollama tag
    think: Optional[bool] = None  # show qwen3's reasoning (slower)
    # Which Nexus agent answers: "auto" (the router decides) or a key from
    # agents.json, e.g. "striker", to skip the router.
    agent: Optional[str] = None
    # Id of the project this chat belongs to (see projects.py), or empty.
    project: Optional[str] = None


def resolve_model(name: Optional[str]) -> str:
    if not name or name == "daily":
        return CFG["daily_model"]
    if name == "deep":
        return CFG["deep_model"]
    return name


def system_messages(agent: Optional[agents_mod.Agent] = None) -> list[dict[str, Any]]:
    now = datetime.now().astimezone().strftime("%A %d %B %Y, %I:%M %p %Z")
    text = AGENTS.system_prompt(agent, now) if agent else None
    if text is None:  # Gipsy itself (or agents switched off): the prompt from config.json
        text = CFG["system_prompt"]
        if CFG.get("tools_enabled", True) or CFG.get("knowledge_enabled", True):
            text += "\n\n" + CFG.get("tools_prompt", "").replace("{now}", now)
    if CFG.get("behaviour_prompt"):
        text += "\n\n" + CFG["behaviour_prompt"]
    return [{"role": "system", "content": text}]


async def knowledge_for(messages: list[dict[str, Any]]) -> tuple[Optional[str], list[str]]:
    """RAG step: find lesson sections that match John's latest message."""
    if not CFG.get("knowledge_enabled", True):
        return None, []
    users = [m["content"] for m in messages if m["role"] == "user"]
    if not users:
        return None, []
    # Small talk ("Hello", "Sounds good", "what's the weather") skips the notes:
    # the latest message has to mention something the lessons are about.
    if not KNOWLEDGE.is_on_topic(users[-1]):
        return None, []
    # Include the previous question too, so "and what about silver?" still works.
    query = users[-1] if len(users) < 2 else users[-2][-200:] + "\n" + users[-1]
    k = int(CFG.get("knowledge_results", 3))
    cut = float(CFG["knowledge_min_score"]) if KNOWLEDGE.use_vectors else None
    hits = await KNOWLEDGE.search(query, k=k, min_score=cut)
    if not hits:
        hits = await KNOWLEDGE.search(users[-1], k=k, min_score=cut)
    if not hits:
        return None, []
    return KNOWLEDGE.as_context(hits), [c.title for _, c in hits]


async def choose_agent(body: ChatIn, history: list[dict[str, Any]]) -> Optional[agents_mod.Route]:
    """Step 1 of every chat: the router picks which agent answers."""
    if not AGENTS.enabled:
        return None
    users = [m["content"] for m in history if m["role"] == "user"]
    if not users:
        return agents_mod.Route(AGENTS.home, "home")
    loaded = await AGENTS.loaded_chat_model()
    return await AGENTS.route(users[-1], users[-2] if len(users) > 1 else "", body.agent, loaded)


async def stream_ollama(body: ChatIn) -> AsyncIterator[bytes]:
    """A chat, marked as "in use" from the first word to the last so the idle
    watcher never unloads a model mid-answer. "Game mode on/off" is handled
    here without loading any model at all."""
    async with IDLE.busy("chat"):
        users = [m.content for m in body.messages if m.role == "user"]
        game = idle_mod.game_command(users[-1]) if users else None
        if game is not None:
            async for chunk in game_mode_reply(game):
                yield chunk
            return
        async for chunk in answer(body):
            yield chunk


async def game_mode_reply(on: bool) -> AsyncIterator[bytes]:
    """Gipsy's answer to "game mode on/off". No model needed, so it's instant."""
    def ev(kind: str, **kw: Any) -> bytes:
        return (json.dumps({"type": kind, **kw}) + "\n").encode()

    info = {"agent": AGENTS.home.key, "agent_name": AGENTS.home.name} if AGENTS.enabled else {}
    yield ev("start", model="none", think=False, **info)
    gone = await IDLE.set_game_mode(on)
    if on:
        cleared = f" I've cleared {', '.join(gone)} out of the graphics card." if gone else " The graphics card is already clear."
        text = ("Game mode on." + cleared + " I'll still answer if you call, then get straight out of the way. "
                "Say game mode off when you're done.")
        yield ev("tool", name="vram", text="Game mode: models unloaded" if gone else "Game mode: nothing loaded")
    else:
        text = "Game mode off. Back to normal, John."
    yield ev("token", text=text)
    yield ev("done", model="none", **info)


async def answer(body: ChatIn) -> AsyncIterator[bytes]:
    """Re-emit Ollama's stream as simple NDJSON events for the apps:
    {"type":"start","model":...,"agent":...}
    {"type":"agent","agent":"striker","name":"Striker Eureka","text":"Drifting to Striker Eureka."}
    {"type":"thinking","text":...} {"type":"token","text":...}
    {"type":"tool","name":...,"text":...}  (a tool or the knowledge pack is in use)
    {"type":"chart","chart":{...}}  (candles/EMAs to draw; see charts.py)
    {"type":"done","model":...,"agent":...}    {"type":"error","text":...}

    Steps: (1) the router picks an agent, (2) make room in the graphics card
    for that agent's model, (3) the tool loop: send the chat with the agent's
    tools; if the model answers with tool calls instead of text, run them,
    append the results as "tool" messages and ask again, up to
    max_tool_rounds times.
    """
    history = [m.model_dump() for m in body.messages[-30:]]
    for m in history:  # "Drifting to ..." was for John's ears, not the model's
        if m["role"] == "assistant":
            m["content"] = AGENTS.strip_handoff(m["content"])

    def ev(kind: str, **kw: Any) -> bytes:
        return (json.dumps({"type": kind, **kw}) + "\n").encode()

    t0 = time.perf_counter()
    previous = AGENTS.last_agent
    route = await choose_agent(body, history)
    agent = route.agent if route else None

    # Which model: the app's "deep" switch still wins; otherwise the agent's own.
    deep = body.model == "deep"
    if deep:
        model = CFG["deep_model"]
    elif body.model and body.model != "daily":
        model = body.model
    elif agent:
        model = await AGENTS.pick_model(agent)
    else:
        model = CFG["daily_model"]
    if body.think is not None:
        think = body.think
    elif agent and not deep:
        think = agent.think
    else:
        think = model == CFG["deep_model"]
    ollama_url = AGENTS.url_for(agent) if agent else CFG["ollama_url"]
    # How long Ollama keeps the model after this reply: short (idle.py), so
    # the graphics card is free again soon after you stop talking.
    keep_alive = AGENTS.keep_alive_for(agent) if agent else IDLE.cap(CFG["keep_alive"])

    info = {"agent": agent.key, "agent_name": agent.name} if agent else {}
    yield ev("start", model=model, think=think, **info)
    if agent and route:
        log.info("Router: %s (%s%s) -> %s [app asked for: %s]", agent.name, route.how,
                 f": {route.detail}" if route.detail else "", model, body.agent or "nothing")
        AGENTS.remember_route(agent)
        handoff = AGENTS.handoff_line(agent, previous)
        yield ev("agent", agent=agent.key, name=agent.name, short=agent.short, how=route.how, text=handoff)
        if handoff and AGENTS.router.get("handoff_in_reply", True):
            # Sent as words of the reply, so the apps speak it straight away
            # (even older app versions) while the agent's model loads.
            yield ev("token", text=handoff + " ")

    # VRAM: unload what won't fit next to this model (8b + 14b won't).
    if not agent or not agent.ollama_url:
        gone = await AGENTS.make_room(model)
        if gone:
            yield ev("tool", name="vram", text=f"Swapping models: {', '.join(gone)} out, {model} in")

    messages: list[dict[str, Any]] = system_messages(agent)
    if body.project:
        # Chat inside a project: add its instructions, notes and the file
        # pieces that match the question, as a second system message.
        users = [m["content"] for m in history if m["role"] == "user"]
        question = "\n".join(users[-2:])
        try:
            ctx = PROJECTS.context(body.project, question)
        except Exception as e:
            log.warning("Project context failed: %s", e)
            ctx = None
        if ctx:
            project_name, project_text = ctx
            messages.append({"role": "system", "content": project_text})
            yield ev("tool", name="project", text=f"Using project: {project_name}")
    first_word: Optional[float] = None

    use_knowledge = agent.knowledge if agent else True
    notes, titles = None, []
    if use_knowledge:
        try:
            notes, titles = await knowledge_for(history)
        except Exception as e:
            log.warning("Knowledge search failed: %s", e)
    if notes:
        yield ev("tool", name="knowledge", text="Reading my notes: " + "; ".join(t.split(" > ")[-1] for t in titles))
        messages += history[:-1] + [{"role": "system", "content": notes}] + history[-1:]
    else:
        messages += history
    if agent and agent.reminder and messages and messages[-1]["role"] == "user":
        # Just before John's message (and before the notes, if any were found).
        messages.insert(len(messages) - (2 if notes else 1), {"role": "system", "content": agent.reminder})

    use_tools = bool(CFG.get("tools_enabled", True))
    tool_list = AGENTS.tools_for(agent, TOOLS) if agent else TOOLS
    if not tool_list:
        use_tools = False
    rounds = int(CFG.get("max_tool_rounds", 4))
    reply = ""
    # Real prices from this turn's tools, for the price check (pricecheck.py).
    known_prices: dict[str, tuple[float, str]] = {}
    check_prices = bool(CFG.get("price_check", True)) and any(
        (t.get("function") or {}).get("name") == "get_price" for t in tool_list or [])

    async def price_note() -> str:
        """Checks every price the reply quotes against live data; returns a
        short correction to add at the end, or ""."""
        if not (check_prices and reply):
            return ""
        try:
            note = await pricecheck.check(reply, known_prices, lambda t: run_tool("get_price", {"symbol": t}))
        except Exception as e:
            log.warning("Price check failed: %s", e)
            return ""
        if note:
            log.info("Price check: %s", note)
        return note

    def finished() -> bytes:
        log.info("Reply finished in %.1f s (%d chars)", time.perf_counter() - t0, len(reply))
        if agent:
            AGENTS.after_reply(agent, model)
            users = [m["content"] for m in history if m["role"] == "user"]
            if users and reply:
                asyncio.get_running_loop().create_task(MEMORY.log_exchange(agent.name, users[-1], reply))
        return ev("done", model=model, **info)

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(600, connect=5)) as client:
            for round_no in range(rounds + 1):
                payload: dict[str, Any] = {
                    "model": model,
                    "messages": messages,
                    "stream": True,
                    "think": think,
                    "keep_alive": keep_alive,
                    "options": {
                        **({} if think else (CFG.get("model_options") or {})),
                        "num_ctx": CFG["context_length"],
                    },
                }
                # Last round: no tools, so the model has to answer in words.
                if use_tools and round_no < rounds:
                    payload["tools"] = tool_list
                calls: list[dict[str, Any]] = []
                content = ""
                async with client.stream("POST", f"{ollama_url}/api/chat", json=payload) as r:
                    if r.status_code != 200:
                        msg = (await r.aread()).decode(errors="ignore")[:300]
                        if "tools" in payload and "does not support tools" in msg:
                            log.warning("%s can't use tools; answering without them", model)
                            use_tools = False
                            continue
                        yield ev("error", text=f"Ollama said {r.status_code}: {msg}")
                        return
                    async for line in r.aiter_lines():
                        if not line.strip():
                            continue
                        chunk = json.loads(line)
                        msg = chunk.get("message") or {}
                        if msg.get("thinking"):
                            yield ev("thinking", text=msg["thinking"])
                        if msg.get("content"):
                            if first_word is None:
                                first_word = time.perf_counter() - t0
                                log.info("First words from %s after %.1f s", model, first_word)
                            content += msg["content"]
                            yield ev("token", text=msg["content"])
                        if msg.get("tool_calls"):
                            calls += msg["tool_calls"]
                        if chunk.get("done"):
                            break
                reply += content
                if not calls:
                    note = await price_note()
                    if note:
                        reply += "\n\n" + note
                        yield ev("token", text="\n\n" + note)
                    yield finished()
                    return
                messages.append({"role": "assistant", "content": content, "tool_calls": calls})
                for call in calls:
                    fn = call.get("function") or {}
                    name = fn.get("name", "")
                    args = fn.get("arguments") or {}
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except ValueError:
                            args = {}
                    yield ev("tool", name=name, text=describe_call(name, args))
                    log.info("Tool %s %s", name, args)
                    result = await run_tool(name, args)
                    known_prices.update(pricecheck.prices_from_tools(name, result))
                    chart = result.pop("_chart", None) if isinstance(result, dict) else None
                    if chart:
                        # The app draws it; the model only gets the summary.
                        yield ev("chart", text="", chart=chart)
                    limit = 9000 if name == "stock_report" else 6000  # five reports need a bit more room
                    messages.append({"role": "tool", "tool_name": name, "content": json.dumps(result, ensure_ascii=False)[:limit]})
            note = await price_note()
            if note:
                reply += "\n\n" + note
                yield ev("token", text="\n\n" + note)
            yield finished()
    except httpx.ConnectError:
        yield ev("error", text="I can't reach Ollama on this PC. Is the Ollama app running?")
    except Exception as e:  # keep the app informed instead of hanging
        yield ev("error", text=f"Hub error: {e}")


@app.post("/api/chat", dependencies=[Depends(check_key)])
async def chat(body: ChatIn) -> StreamingResponse:
    return StreamingResponse(stream_ollama(body), media_type="application/x-ndjson")


# ------------------------------------------------------------- kaiju alert --


def seconds(value: Any) -> float:
    """90, "90", "1:30" or "0:01:30" -> seconds. Anything else -> 0."""
    if isinstance(value, (int, float)):
        return max(0.0, float(value))
    total = 0.0
    try:
        for part in str(value or "0").strip().split(":"):
            total = total * 60 + float(part or 0)
    except ValueError:
        return 0.0
    return max(0.0, total)


_YT_ID = re.compile(
    r"(?:youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|embed/|live/)|youtu\.be/)([A-Za-z0-9_-]{11})"
)


def clip_link(url: str, start: float, duration: float) -> str:
    """Turn a YouTube link into one that starts at `start` and stops after
    `duration` seconds. YouTube's normal links can only set a start (t=), but
    its embed player understands both start= and end=. Other links (Spotify,
    SoundCloud...) can't be trimmed from outside, so they're left alone."""
    m = _YT_ID.search(url or "")
    if not m or (start <= 0 and duration <= 0):
        return url
    params = [f"start={int(start)}"] if start > 0 else []
    if duration > 0:
        params.append(f"end={int(start + duration)}")
    params.append("autoplay=1")
    return f"https://www.youtube.com/embed/{m.group(1)}?" + "&".join(params)


@app.get("/api/kaiju", dependencies=[Depends(check_key)])
async def kaiju() -> dict[str, Any]:
    song = Path(CFG.get("kaiju_song_path") or "")
    start = seconds(CFG.get("kaiju_song_start", 0))
    duration = seconds(CFG.get("kaiju_song_duration", 0))
    return {
        "line": CFG.get("kaiju_line", ""),
        "has_song": bool(CFG.get("kaiju_song_path")) and song.is_file(),
        "song_ext": song.suffix.lower() or ".mp3",
        "rate": float(CFG.get("kaiju_song_rate", 1.0)),
        "song_url": clip_link(CFG.get("kaiju_song_url", ""), start, duration),
        "start": start,
        "duration": duration,
    }


@app.get("/api/kaiju/song", dependencies=[Depends(check_key)])
async def kaiju_song() -> FileResponse:
    song = Path(CFG.get("kaiju_song_path") or "")
    if not song.is_file():
        raise HTTPException(404, "Set kaiju_song_path in config.json to an audio file")
    return FileResponse(song)


# ------------------------------------------------- tools and knowledge ----


@app.get("/api/knowledge/search", dependencies=[Depends(check_key)])
async def knowledge_search(q: str, k: int = 3) -> dict[str, Any]:
    """Try the RAG search yourself: /api/knowledge/search?q=what is a golden cross"""
    hits = await KNOWLEDGE.search(q, k=k, min_score=0)
    return {
        "mode": "embeddings" if KNOWLEDGE.use_vectors else "keywords",
        "results": [{"score": round(s, 3), "section": c.title, "text": c.text[:300]} for s, c in hits],
    }


@app.get("/api/tools/{name}", dependencies=[Depends(check_key)])
async def tool_test(name: str, q: str = "") -> dict[str, Any]:
    """Run one tool by hand, e.g. /api/tools/get_price?q=gold"""
    first = {"search_news": "query", "web_search": "query", "get_price": "symbol",
             "get_emas": "symbol", "get_economic": "series", "market_calendar": "days"}.get(name, "query")
    return await run_tool(name, {first: q} if q else {})


# ----------------------------------------------------------- Nexus agents --


@app.get("/api/chart", dependencies=[Depends(check_key)])
async def chart_data(symbol: str, range: str = "6mo", emas: str = "20,50,200", style: str = "candles") -> dict[str, Any]:  # noqa: A002
    """Chart data without asking the model, e.g. /api/chart?symbol=gold&range=1y&emas=50,200"""
    periods = [int(p) for p in emas.split(",") if p.strip().isdigit()]
    result = await run_tool("get_chart", {"symbol": symbol, "range": range, "emas": periods, "style": style})
    if "error" in result:
        raise HTTPException(404, result["error"])
    return result["_chart"]


@app.get("/api/congress-trades", dependencies=[Depends(check_key)])
async def congress_trades(ticker: str = "", member: str = "", action: str = "any", days: int = 365, limit: int = 20) -> dict[str, Any]:
    """What the politician_trades tool sees, e.g. /api/congress-trades?ticker=BMY"""
    return await run_tool("politician_trades", {"ticker": ticker, "member": member, "action": action, "days": days, "limit": limit})


@app.post("/api/congress-trades/sync", dependencies=[Depends(check_key)])
async def congress_sync() -> dict[str, Any]:
    """Read new filings now instead of waiting for the 12-hour timer."""
    CONGRESS.kick()
    return {"running": True, "progress": CONGRESS.progress, **CONGRESS.store.counts()}


@app.get("/api/agents", dependencies=[Depends(check_key)])
async def agents_list() -> dict[str, Any]:
    """Every agent, its role, tools, and the model it would use right now."""
    out = AGENTS.describe()
    for a in out["agents"]:
        ag = AGENTS.agents[a["key"]]
        a["model_now"] = await AGENTS.pick_model(ag) if ag.enabled else None
    out["loaded"] = [
        {"model": m.get("name"), "vram_gb": round((m.get("size_vram") or 0) / 1e9, 1)} for m in await AGENTS.loaded()
    ]
    return out


@app.get("/api/agents/route", dependencies=[Depends(check_key)])
async def agents_route(q: str) -> dict[str, Any]:
    """Try the router without chatting: /api/agents/route?q=what's gold at"""
    if not AGENTS.enabled:
        return {"router": False, "agent": None}
    r = await AGENTS.route(q, loaded_model=await AGENTS.loaded_chat_model())
    return {
        "agent": r.agent.key, "name": r.agent.name, "how": r.how, "detail": r.detail,
        "model": await AGENTS.pick_model(r.agent), "keyword_scores": AGENTS.keyword_scores(q),
    }


@app.post("/api/agents/reload", dependencies=[Depends(check_key)])
async def agents_reload() -> dict[str, Any]:
    """Re-read agents.json after you edit it (no restart needed)."""
    AGENTS.load()
    return AGENTS.describe()


@app.get("/api/memory", dependencies=[Depends(check_key)])
async def memory_notes() -> dict[str, Any]:
    """Cherno Alpha's saved notes, and how many past chats it has."""
    notes = [{k: n.get(k) for k in ("id", "text", "when")} for n in MEMORY.notes()]
    return {"notes": notes, "chats_saved": len(MEMORY.chats()), "logging_chats": MEMORY.log_chats}


@app.delete("/api/memory/notes/{note_id}", dependencies=[Depends(check_key)])
async def memory_forget(note_id: str) -> dict[str, bool]:
    return {"deleted": await MEMORY.forget(note_id)}


# -------------------------------------------------------------- projects ----
# Folders for chats with shared instructions, notes and files (projects.py).


class ProjectIn(BaseModel):
    name: Optional[str] = None
    instructions: Optional[str] = None
    notes: Optional[str] = None


@app.get("/api/projects", dependencies=[Depends(check_key)])
async def projects_list() -> list[dict[str, Any]]:
    return PROJECTS.list()


@app.post("/api/projects", dependencies=[Depends(check_key)])
async def projects_create(body: ProjectIn) -> dict[str, Any]:
    try:
        return PROJECTS.create(body.name or "", body.instructions or "", body.notes or "")
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/projects/{pid}", dependencies=[Depends(check_key)])
async def projects_get(pid: str) -> dict[str, Any]:
    try:
        return PROJECTS.get(pid)
    except LookupError as e:
        raise HTTPException(404, str(e))


@app.put("/api/projects/{pid}", dependencies=[Depends(check_key)])
async def projects_update(pid: str, body: ProjectIn) -> dict[str, Any]:
    try:
        return PROJECTS.update(pid, name=body.name, instructions=body.instructions, notes=body.notes)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/projects/{pid}", dependencies=[Depends(check_key)])
async def projects_delete(pid: str) -> dict[str, bool]:
    try:
        return {"deleted": PROJECTS.delete(pid)}
    except LookupError:
        return {"deleted": False}


@app.post("/api/projects/{pid}/files", dependencies=[Depends(check_key)])
async def projects_add_file(pid: str, file: UploadFile = File(...)) -> dict[str, Any]:
    data = await file.read()
    try:
        return await asyncio.to_thread(PROJECTS.add_file, pid, file.filename or "file.txt", data)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/projects/{pid}/files/{name}", dependencies=[Depends(check_key)])
async def projects_delete_file(pid: str, name: str) -> dict[str, bool]:
    try:
        return {"deleted": PROJECTS.delete_file(pid, name)}
    except LookupError:
        return {"deleted": False}


# ------------------------------------------------------------- this week ----


@app.get("/api/week", dependencies=[Depends(check_key)])
async def week(days: int = 7, start: str = "") -> dict[str, Any]:
    return await briefing.week_agenda(days, start)


class TaskIn(BaseModel):
    title: str
    due: str = ""
    kind: str = "task"


@app.get("/api/tasks", dependencies=[Depends(check_key)])
async def tasks_list(include_done: bool = False) -> list[dict[str, Any]]:
    return await briefing.list_tasks(include_done)


@app.post("/api/tasks", dependencies=[Depends(check_key)])
async def tasks_add(body: TaskIn) -> dict[str, Any]:
    try:
        return await briefing.add_task(body.title, body.due, body.kind)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/tasks/{task_id}/done", dependencies=[Depends(check_key)])
async def tasks_done(task_id: str) -> dict[str, Any]:
    try:
        return await briefing.complete_task(task_id)
    except LookupError as e:
        raise HTTPException(404, str(e))


@app.delete("/api/tasks/{task_id}", dependencies=[Depends(check_key)])
async def tasks_delete(task_id: str) -> dict[str, bool]:
    return {"deleted": await briefing.delete_task(task_id)}


class CalendarIn(BaseModel):
    name: str = ""
    url: str
    kind: str = "calendar"  # "school", "appointment" or "calendar"


@app.get("/api/calendars", dependencies=[Depends(check_key)])
async def calendars_list() -> list[dict[str, Any]]:
    """Linked calendars. Links are masked: an iCal link is as good as a password."""
    return [briefing.public_calendar(c) for c in briefing.all_calendars()]


@app.post("/api/calendars", dependencies=[Depends(check_key)])
async def calendars_add(body: CalendarIn) -> dict[str, Any]:
    try:
        return await briefing.link_calendar(body.name, body.url, body.kind)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/calendars/{cal_id}", dependencies=[Depends(check_key)])
async def calendars_delete(cal_id: str) -> dict[str, bool]:
    return {"deleted": await briefing.unlink_calendar(cal_id)}


# ------------------------------------------------- idle unload / game mode --


@app.get("/api/idle", dependencies=[Depends(check_key)])
async def idle_status() -> dict[str, Any]:
    """Is Nexus busy, how long has it been idle, what's in the graphics card."""
    return {
        **IDLE.describe(),
        "loaded": [{"model": m.get("name"), "vram_gb": round((m.get("size_vram") or 0) / 1e9, 1)} for m in await AGENTS.loaded()],
    }


class GameModeIn(BaseModel):
    on: bool


@app.post("/api/game-mode", dependencies=[Depends(check_key)])
async def game_mode(body: GameModeIn) -> dict[str, Any]:
    """Same as saying "game mode on" / "game mode off"."""
    gone = await IDLE.set_game_mode(body.on)
    return {"game_mode": IDLE.game_mode, "unloaded": gone}


@app.post("/api/unload", dependencies=[Depends(check_key)])
async def unload_now() -> dict[str, Any]:
    """Unload every model right now (game mode stays as it is)."""
    if IDLE.is_busy:
        raise HTTPException(409, "Nexus is busy: " + ", ".join(sorted(IDLE.busy_now.values())))
    return {"unloaded": await IDLE.unload_all("asked to unload")}


class WarmIn(BaseModel):
    agent: Optional[str] = None  # an agent key ("striker"), or empty/"auto" for Gipsy
    reason: str = ""  # "app opened", "wake word", "typing"... (only for the log)


@app.post("/api/warm", dependencies=[Depends(check_key)])
async def warm(body: WarmIn) -> dict[str, Any]:
    """The app is about to be used: load the model now, in the background, so
    it's ready by the time the question arrives. Returns straight away.
    status: ready | loading | game_mode | ollama_down."""
    model, keep = home_model_and_keep()
    if AGENTS.enabled:
        agent = AGENTS.get(body.agent) if body.agent and body.agent != "auto" else None
        agent = agent if agent and not agent.ollama_url else AGENTS.home
        model, keep = await AGENTS.pick_model(agent), AGENTS.keep_alive_for(agent)
    status = await WARMER.warm(model, keep, body.reason or "app")
    return {"status": status, "model": model, "game_mode": IDLE.game_mode}


# ---------------------------------------------------------------- health ----


@app.get("/api/health", dependencies=[Depends(check_key)])
async def health() -> dict[str, Any]:
    models: list[str] = []
    ollama_ok = False
    try:
        async with httpx.AsyncClient(timeout=3) as client:
            r = await client.get(f"{CFG['ollama_url']}/api/tags")
            ollama_ok = r.status_code == 200
            models = [m["name"] for m in r.json().get("models", [])]
    except Exception:
        pass
    if not ollama_ok:
        OLLAMA.kick()  # Ollama closed or crashed? Start it again in the background.
    return {
        "name": "Gipsy Hub",
        "ollama": ollama_ok,
        "ollama_starting": OLLAMA.starting,
        "models": models,
        "daily_model": CFG["daily_model"],
        "deep_model": CFG["deep_model"],
        "voice": VOICE.preset_name,
        "voice_engine": voice_mod.PRESETS[VOICE.preset_name]["engine"],
        # Anything that failed to load, e.g. {"hearing": "..."}. Empty = all good.
        "problems": dict(PROBLEMS),
        "tools": [t["function"]["name"] for t in TOOLS] if CFG.get("tools_enabled", True) else [],
        "knowledge_sections": len(KNOWLEDGE.chunks),
        "knowledge_mode": "embeddings" if KNOWLEDGE.use_vectors else "keywords",
        "router": AGENTS.enabled,
        "game_mode": IDLE.game_mode,
        "agents": [{"key": a.key, "name": a.name, "short": a.short} for a in AGENTS.active()] if AGENTS.enabled else [],
    }


def home_model_and_keep() -> tuple[str, Any]:
    """Gipsy's own model and how long Ollama should keep it (idle cap applied)."""
    return CFG["daily_model"], IDLE.cap(CFG["keep_alive"])


async def preload_model() -> None:
    """Ask Ollama to load Gipsy's model now (an empty request just loads it)."""
    if IDLE.game_mode:
        return
    model, keep = home_model_and_keep()
    if AGENTS.enabled:
        model, keep = await AGENTS.pick_model(AGENTS.home), AGENTS.keep_alive_for(AGENTS.home)
    await WARMER.warm(model, keep, "hub start")


async def warm_up() -> None:
    # Load the voice + Whisper in the background so the first request is fast.
    async def _load() -> None:
        try:
            await asyncio.to_thread(VOICE.load)
            PROBLEMS.pop("voice", None)
        except Exception as e:
            PROBLEMS["voice"] = f"{type(e).__name__}: {e}"
            log.warning("Voice %s didn't load: %s", VOICE.preset_name, e)
            if voice_mod.PRESETS[VOICE.preset_name]["engine"] != "piper":
                log.warning("Falling back to the commander voice for now.")
                CFG["voice_preset"] = voice_mod.DEFAULT_PRESET
        try:
            await asyncio.to_thread(get_whisper)
        except Exception as e:
            PROBLEMS["hearing"] = f"{type(e).__name__}: {e}"
            log.exception("Whisper (hearing) didn't load")

    asyncio.create_task(_load())

    async def _ollama_then_models() -> None:
        # Wait for Ollama first (starting it if needed). Before, the preload
        # and the knowledge index ran straight away and failed for good if
        # Ollama was still starting up at login.
        if not await OLLAMA.ensure_running():
            log.warning("Ollama isn't answering at %s. Open Ollama, then ask again.", CFG["ollama_url"])
        if CFG.get("knowledge_enabled", True):
            async with IDLE.busy("task: knowledge index", background=True) as ok:
                if ok:
                    await KNOWLEDGE.build_index()
        if CFG.get("preload_model", True):
            await preload_model()

    asyncio.create_task(_ollama_then_models())


# --------------------------------------------------------- web version ----
# The hub also hands out the web version of the app (gipsy_app built for
# the browser). Open the hub's address in Safari on iPhone/iPad, tap Share >
# Add to Home Screen, and Gipsy opens full screen like an app. Because the
# page comes from the hub, the app already knows where the hub is.
#
# install_web_app.bat downloads the latest build into gipsy_hub/web.


def find_web_dir() -> Optional[Path]:
    """The folder with the built web app (index.html), or None."""
    candidates = [
        os.environ.get("GIPSY_WEB_DIR") or "",
        DATA_DIR / "web",  # Docker: docker-data/hub/web
        HERE / "web",  # install_web_app.bat puts it here
        HERE.parent / "gipsy_app" / "build" / "web",  # built on this PC with Flutter
    ]
    for c in candidates:
        if c and (Path(c) / "index.html").is_file():
            return Path(c)
    return None


WEB_DIR = find_web_dir()

if WEB_DIR is not None:
    from fastapi.staticfiles import StaticFiles  # noqa: E402

    class WebApp(StaticFiles):
        """Static files that the phone re-checks each time it opens Gipsy,
        so a new build shows up straight away instead of an old cached one."""

        async def get_response(self, path: str, scope):  # type: ignore[override]
            resp = await super().get_response(path, scope)
            resp.headers["Cache-Control"] = "no-cache"
            return resp

    # Mounted last, so every /api/... route above still wins.
    app.mount("/", WebApp(directory=WEB_DIR, html=True), name="web")
    log.info("Serving the web app from %s", WEB_DIR)
else:

    @app.get("/", include_in_schema=False)
    async def no_web_app() -> Response:
        html = (
            "<html><body style='background:#0A0F1C;color:#C9CFDD;font-family:system-ui;padding:24px'>"
            "<h2>Gipsy Hub is running</h2>"
            "<p>The web version of the app isn't installed yet. On the PC, double-click "
            "<b>install_web_app.bat</b> in the gipsy_hub folder, then restart the hub.</p>"
            "</body></html>"
        )
        return Response(html, media_type="text/html")


def hub_already_running(port: int) -> bool:
    """True if something already answers on this PC's hub port.

    Auto-start can fire more than once (Windows login AND the app opening),
    so a second copy checks first and quietly steps aside instead of
    crashing with "address already in use".
    """
    import socket

    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def remember_hub_folder() -> None:
    """Writes this folder's path to %LOCALAPPDATA%\\Nexus\\hub-folder.txt.

    The Windows app reads it to find start_hub_hidden.vbs, so it can wake the
    hub up by itself, wherever the hub folder lives.
    """
    base = os.environ.get("LOCALAPPDATA")
    if not IS_WINDOWS or IN_DOCKER or not base:
        return
    try:
        folder = Path(base) / "Nexus"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "hub-folder.txt").write_text(str(HERE), encoding="utf-8")
    except OSError as e:
        log.warning("Couldn't save the hub folder for the app: %s", e)


if __name__ == "__main__":
    import socket
    import sys

    if sys.stdout is None:  # started hidden with pythonw: log to a file
        log_path = DATA_DIR / "hub.log"
        try:  # start fresh once the log passes 5 MB, so it never fills the disk
            if log_path.stat().st_size > 5_000_000:
                log_path.replace(DATA_DIR / "hub.old.log")
        except OSError:
            pass
        sys.stdout = sys.stderr = open(log_path, "a", encoding="utf-8", buffering=1)
        logging.getLogger().handlers[0].setStream(sys.stderr)

    if hub_already_running(int(CFG["port"])):
        print(f"Nexus hub is already running on port {CFG['port']}. Not starting a second copy.")
        sys.exit(0)
    remember_hub_folder()

    import uvicorn

    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        lan_ip = s.getsockname()[0]
        s.close()
    except Exception:
        lan_ip = "127.0.0.1"
    print()
    print("  GIPSY HUB is starting")
    print(f"  On this PC:      http://127.0.0.1:{CFG['port']}")
    if IN_DOCKER:
        # Inside a container the address above is the container's own, so
        # point at the PC instead (Docker forwards the port).
        print("  On your Wi-Fi:   http://<this PC's Wi-Fi IP>:%d   (run ipconfig to see it)" % CFG["port"])
    else:
        print(f"  On your Wi-Fi:   http://{lan_ip}:{CFG['port']}")
    print("  On Tailscale:    http://<this PC's 100.x address>:%d" % CFG["port"])
    if WEB_DIR is not None:
        print("  iPhone / iPad:   https://<this PC's name>.<tailnet>.ts.net  (after: tailscale serve --bg %d)" % CFG["port"])
    else:
        print("  Web app:         not installed (run install_web_app.bat)")
    print(f"  Ollama:          {CFG['ollama_url']}")
    print()
    uvicorn.run(app, host=CFG["host"], port=int(CFG["port"]), log_level="warning")
