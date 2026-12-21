"""
Makes one sample clip per Gipsy voice so you can listen and pick a favourite.

Run:  make_voice_samples.bat   (or: python voice_samples.py)
The clips land in the voice_samples folder next to this file, and the
folder opens when it's done. Voices you haven't installed are skipped.

Agent voices:  make_agent_voices.bat   (or: python voice_samples.py agents)
Each Nexus agent says a line in character, in every voice made for it, so
you can pick one per agent. Those clips land in voice_samples\agents.

It also prints how fast each voice is on your PC. "Speed" is seconds of
speech made per second of work: 10x means a 5-second sentence takes 0.5 s.
Anything above about 3x is fast enough for live replies.
"""

import json
import logging
import os
import sys
import time
from pathlib import Path

import voice

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("GIPSY_DATA_DIR") or HERE)
OUT = DATA / "voice_samples"
LINE = (
    "Gipsy online. All systems are green, John. "
    "Your week has three deadlines and one appointment. "
    "Shall I walk you through them, or are we fighting something first?"
)


# One line per agent, in character. Gipsy's says the handoff, like the app.
AGENT_LINES = {
    "gipsy": "Drifting to Striker Eureka.",
    "striker": (
        "Striker Eureka, mate. Gold's up half a percent and sitting well above its two hundred day EMA. "
        "Want me to walk you through why that matters?"
    ),
    "cherno": (
        "Cherno Alpha. I remember everything you tell me, John. "
        "Your history essay is due Thursday. Tonight, we study."
    ),
    "crimson": (
        "Crimson Typhoon. Three items today. Dentist at four. Physics lab due at midnight. "
        "Shall I add the rest to your list?"
    ),
    "coyote": (
        "Coyote Tango, on watch. All quiet. Market opens in forty minutes. "
        "Waking the main system now."
    ),
}


def load_voice() -> "voice.Voice":
    cfg_path = DATA / "config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.exists() else {}
    return voice.Voice(cfg, DATA / "voices")


def make_clip(v: "voice.Voice", name: str, line: str, dest: Path) -> None:
    ok, why = v.available(name)
    if not ok:
        print(f"  -- {name:12} skipped: {why}")
        return
    try:
        v.load(name)  # first load can download the voice
        t = time.perf_counter()
        wav = v.synthesize(line, name, use_cache=False)
        took = time.perf_counter() - t
    except Exception as e:
        print(f"  !! {name:12} failed: {type(e).__name__}: {e}")
        return
    seconds = (len(wav) - 44) / 2 / voice_rate(wav)
    dest.write_bytes(wav)
    print(f"  OK {name:12} {seconds:4.1f} s of speech in {took:4.2f} s  (speed {seconds / took:4.1f}x)  -> {dest.name}")


def agents_main() -> None:
    """One clip per agent voice option, named so they sort by agent."""
    logging.basicConfig(level=logging.WARNING)
    v = load_voice()
    out = OUT / "agents"
    out.mkdir(parents=True, exist_ok=True)
    try:
        current = json.loads((HERE / "agents.json").read_text(encoding="utf-8"))["agents"]
    except Exception:
        current = {}
    print(f"\n  Making agent voice samples in {out}\n")
    order = ["gipsy", "striker", "cherno", "crimson", "coyote"]
    for i, agent in enumerate(order, start=1):
        options = [n for n, p in voice.PRESETS.items() if p.get("agent") == agent]
        if agent == "gipsy":
            options = [v.preset_name]
        now = (current.get(agent) or {}).get("voice", "")
        print(f"  {agent.upper()}  (agents.json now: {now or 'Gipsy own voice'})")
        for j, name in enumerate(options):
            letter = "ABCDEFG"[j]
            make_clip(v, name, AGENT_LINES[agent], out / f"{i}-{agent}-{letter}-{name}.wav")
        print()
    print("  Listen, then pick one per agent: in agents.json set that agent's")
    print('  "voice" to the name at the end of the file (e.g. "alpha_alt") and restart the hub.')
    print("  Kokoro voices (typhoon, tango) need install_better_voices.bat first.\n")
    if sys.platform == "win32":
        os.startfile(out)


def main() -> None:
    logging.basicConfig(level=logging.WARNING)
    v = load_voice()
    OUT.mkdir(exist_ok=True)
    print(f"\n  Making voice samples in {OUT}\n")
    for i, (name, p) in enumerate(voice.PRESETS.items(), start=1):
        if p.get("agent"):
            continue  # agent voices: python voice_samples.py agents
        make_clip(v, name, LINE, OUT / f"{i:02d}-{name}.wav")
    print("\n  Listen, then pick one in the app: Settings > Voice.")
    print('  Or set "voice_preset" in config.json and restart the hub.\n')
    if sys.platform == "win32":
        os.startfile(OUT)  # opens the folder in Explorer


def voice_rate(wav: bytes) -> int:
    import io
    import wave

    with wave.open(io.BytesIO(wav)) as w:
        return w.getframerate()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "agents":
        agents_main()
    else:
        main()
