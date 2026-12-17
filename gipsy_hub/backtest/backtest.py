"""Nexus model backtest: which local model is best for each agent?

Run it on the PC that has the graphics card, from the gipsy_hub folder:

    run_backtest.bat                                  (everything in tasks.json)
    run_backtest.bat --agent striker                  (one agent's candidates)
    run_backtest.bat --models qwen3.5:9b,gemma4:12b   (just these models)
    run_backtest.bat --quick                          (3 tasks per agent, a fast first look)
    run_backtest.bat --stretch                        (also try models that spill out of VRAM)
    run_backtest.bat --cpu --agent coyote             (no graphics card: a rough stand-in
                                                       for the Ryzen 3200G scout box)

Close the hub first (or at least don't chat with it) so the two don't fight
over the graphics card.

What it does, for each model in turn:
  1. Unloads every other model, so each one gets the whole card.
  2. Runs the tasks in tasks.json with the hub's real agent prompts
     (agents.json) and real tool definitions (tools.py, markets.py, ...).
     Tools are never actually run: the model only has to pick the right one
     and fill in the arguments. "tool_answer" tasks hand it a made-up tool
     result to see if it reports it honestly.
  3. Reads Ollama's own timings (tokens per second, load time) and asks
     Ollama how much of the model sits in VRAM (/api/ps).
  4. Unloads the model again.

At the end it prints a scorecard and saves backtest/results/<date>.md and
.json. Each agent's "fit" score is 75% accuracy on its tasks, 15% speed
(compared with the target in tasks.json) and 10% how much of the model fits
in VRAM. The best fit per agent is the recommendation.

Model names may end in "+think" (e.g. qwen3.5:9b+think) to test with the
model's thinking turned on. The hub runs every agent with thinking off
today, so this shows whether turning it on for Striker would be worth the
wait.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import statistics
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

HERE = Path(__file__).resolve().parent
HUB = HERE.parent
sys.path.insert(0, str(HUB))

try:
    import httpx
    import agents as agents_mod
    import tools as tools_mod
    import markets
    import memory
    import briefing
except ModuleNotFoundError as e:  # pragma: no cover - only on a fresh PC
    sys.exit(f"Missing {e.name}. Run install_hub.bat first, then run_backtest.bat (it uses the hub's .venv).")

ALL_TOOLS: list[dict[str, Any]] = []
for _list in (tools_mod.TOOLS, markets.TOOLS, memory.TOOLS, briefing.TOOLS):
    for _t in _list:
        if _t["function"]["name"] not in {x["function"]["name"] for x in ALL_TOOLS}:
            ALL_TOOLS.append(_t)

AGENT_KEYS = ["gipsy", "striker", "cherno", "crimson", "coyote"]
MARKDOWN = re.compile(r"(\*\*|^#|```)", re.M)


# --------------------------------------------------------------- ollama ---

class Ollama:
    def __init__(self, url: str, cpu: bool, ctx: int) -> None:
        self.url = url.rstrip("/")
        self.cpu = cpu
        self.ctx = ctx
        self.http = httpx.Client(timeout=httpx.Timeout(900, connect=5))

    def installed(self) -> list[str]:
        r = self.http.get(f"{self.url}/api/tags")
        r.raise_for_status()
        return [m["name"] for m in r.json().get("models", [])]

    def pull(self, model: str) -> bool:
        print(f"  pulling {model} (one time download) ...", flush=True)
        last = ""
        try:
            return self._pull(model, last)
        except Exception as e:
            print(f"\n  ! download failed: {e}")
            return False

    def _pull(self, model: str, last: str) -> bool:
        with self.http.stream("POST", f"{self.url}/api/pull", json={"model": model}) as r:
            for line in r.iter_lines():
                if not line.strip():
                    continue
                msg = json.loads(line)
                if msg.get("error"):
                    print(f"  ! {msg['error']}")
                    return False
                status = msg.get("status", "")
                if msg.get("total") and msg.get("completed"):
                    status = f"{status} {msg['completed'] * 100 // msg['total']}%"
                if status != last:
                    print(f"\r    {status:<60}", end="", flush=True)
                    last = status
        print()
        return True

    def loaded(self) -> list[dict[str, Any]]:
        r = self.http.get(f"{self.url}/api/ps")
        r.raise_for_status()
        return r.json().get("models", [])

    def unload(self, model: str) -> None:
        self.http.post(f"{self.url}/api/generate", json={"model": model, "keep_alive": 0})

    def unload_all(self) -> None:
        for m in self.loaded():
            self.unload(m["name"])
        for _ in range(20):  # wait until Ollama really let go of the memory
            if not self.loaded():
                return
            time.sleep(0.5)

    def options(self, extra: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        opts: dict[str, Any] = {"temperature": 0, "seed": 42, "num_ctx": self.ctx}
        if self.cpu:
            opts["num_gpu"] = 0  # keep every layer off the graphics card
        opts.update(extra or {})
        return opts

    def chat(self, model: str, messages: list[dict[str, Any]], *, think: bool = False,
             tools: Optional[list[dict[str, Any]]] = None, fmt: Any = None,
             num_predict: int = 400) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model, "messages": messages, "stream": False, "keep_alive": "10m",
            "think": think,
            "options": self.options({"num_predict": num_predict * (6 if think else 1)}),
        }
        if tools:
            payload["tools"] = tools
        if fmt is not None:
            payload["format"] = fmt
        t = time.perf_counter()
        r = self.http.post(f"{self.url}/api/chat", json=payload)
        if r.status_code == 400 and "think" in r.text.lower() and not think:
            payload.pop("think")  # some models (granite, phi) reject the think switch
            r = self.http.post(f"{self.url}/api/chat", json=payload)
        if r.status_code != 200:
            raise RuntimeError(f"Ollama {r.status_code}: {r.text[:200]}")
        out = r.json()
        out["_wall"] = time.perf_counter() - t
        return out

    def embed(self, model: str, texts: list[str]) -> list[list[float]]:
        r = self.http.post(f"{self.url}/api/embed", json={"model": model, "input": texts, "keep_alive": "2m",
                                                          "options": self.options()})
        r.raise_for_status()
        return r.json()["embeddings"]


def gpu_used_mb() -> Optional[int]:
    """Total graphics memory in use, from nvidia-smi (if it's installed)."""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10)
        return int(out.stdout.strip().splitlines()[0])
    except Exception:
        return None


# ---------------------------------------------------------------- tasks ---

def split_spec(spec: str) -> tuple[str, bool]:
    if spec.endswith("+think"):
        return spec[: -len("+think")], True
    return spec, False


def matches(pattern: str, text: str) -> bool:
    return re.search(pattern, text or "", re.I | re.M) is not None


def word_count(text: str) -> int:
    return len(re.findall(r"\b\w+\b", text or ""))


class Backtest:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.spec = json.loads((HERE / "tasks.json").read_text(encoding="utf-8"))
        self.now = self.spec["now"]
        cfg = {"ollama_url": args.url, "daily_model": "qwen3:8b"}
        agents_mod.log.disabled = True
        self.nexus = agents_mod.Nexus(HUB / "agents.json", cfg)
        self.ollama = Ollama(args.url, args.cpu, args.ctx)
        self.tasks = [t for t in self.spec["tasks"] if t["agent"] in self.agents_wanted()]
        if args.quick:
            seen: dict[str, int] = {}
            quick = []
            for t in self.tasks:
                key = f"{t['agent']}:{t['kind']}"
                if seen.get(key, 0) < (3 if t["kind"] in ("route", "choice") else 1):
                    quick.append(t)
                    seen[key] = seen.get(key, 0) + 1
            self.tasks = quick

    # -- which agents and models ------------------------------------------
    def agents_wanted(self) -> list[str]:
        return [self.args.agent] if self.args.agent else AGENT_KEYS

    def models_wanted(self) -> tuple[list[str], list[str]]:
        cand = self.spec["candidates"]
        if self.args.models:
            chat = [m.strip() for m in self.args.models.split(",") if m.strip()]
            embed = [m for m in chat if "embed" in m]
            chat = [m for m in chat if "embed" not in m]
            return chat, embed
        chat: list[str] = []
        for a in self.agents_wanted():
            for m in cand.get(a, []) + (self.spec.get("stretch", {}).get(a, []) if self.args.stretch else []):
                if m not in chat:
                    chat.append(m)
        embed = cand.get("embed", []) if self.args.agent in (None, "cherno") else []
        return chat, embed

    # -- prompts ------------------------------------------------------------
    def system_for(self, agent_key: str) -> str:
        agent = self.nexus.agents[agent_key]
        text = self.nexus.system_prompt(agent, self.now)
        if text is None:  # Gipsy with an empty prompt uses the hub's config.json prompt
            text = ("You are Gipsy Danger, John's personal AI on his own PC. " + self.nexus.common_prompt.replace("{now}", self.now))
        return text

    def tools_for(self, agent_key: str) -> list[dict[str, Any]]:
        return self.nexus.tools_for(self.nexus.agents[agent_key], ALL_TOOLS)

    def router_messages(self, task: dict[str, Any]) -> tuple[list[dict[str, str]], list[str]]:
        # Same words as Nexus.ask_model in agents.py, so the test matches the hub.
        choices = [a.key for a in self.nexus.active()]
        home = self.nexus.home.key
        menu = "\n".join(f"- {k}: {self.nexus.agents[k].name}. {self.nexus.agents[k].role}" for k in choices)
        system = ("You are the router inside Nexus, John's AI hub. Pick the ONE agent best suited to answer "
                  "John's latest message. If nothing fits a specialist, pick " + home + ".\n"
                  f"Agents:\n{menu}\nAnswer with JSON only.")
        user = ""
        if task.get("previous"):
            user += f"John's previous message: {task['previous']}\n"
        if task.get("last"):
            user += f"The previous answer came from: {task['last']}\n"
        user += f"John's latest message: {task['prompt']}"
        return [{"role": "system", "content": system}, {"role": "user", "content": user}], choices

    def long_notes(self, needle: str, count: int) -> dict[str, Any]:
        rnd = random.Random(7)
        subjects = ["biology", "calculus", "history", "the car", "the gym", "groceries", "Nexus", "the router",
                    "the dentist", "the Kasa plug", "work shifts", "Python", "the 3D model", "the iPhone app"]
        filler = [{"note": f"Note {i}: something about {rnd.choice(subjects)}, saved for later, item {rnd.randint(100, 999)}.",
                   "saved": f"2026-1{rnd.randint(0, 1)}-{rnd.randint(10, 28)}"} for i in range(count)]
        filler.insert(count // 2, {"note": needle, "saved": "2026-12-09"})
        return {"notes": filler}

    # -- running one task ---------------------------------------------------
    def run_task(self, model: str, think: bool, task: dict[str, Any]) -> dict[str, Any]:
        kind = task["kind"]
        res: dict[str, Any] = {"id": task["id"], "agent": task["agent"], "kind": kind, "pass": False}
        try:
            if kind == "route":
                msgs, choices = self.router_messages(task)
                fmt = {"type": "object", "properties": {"agent": {"type": "string", "enum": choices}}, "required": ["agent"]}
                out = self.ollama.chat(model, msgs, fmt=fmt, num_predict=32)  # the hub never thinks while routing
                got = json.loads(out["message"]["content"] or "{}").get("agent", "")
                res.update(got=got, expect=task["expect"], **{"pass": got in task["expect"]})
            elif kind == "choice":
                opts = "\n".join(f"{k}) {v}" for k, v in task["options"].items())
                msgs = [{"role": "system", "content": self.system_for(task["agent"])},
                        {"role": "user", "content": f"{task['prompt']}\n{opts}\nAnswer with the letter and one short reason."}]
                fmt = {"type": "object", "properties": {"answer": {"type": "string", "enum": list(task["options"])},
                                                        "reason": {"type": "string"}}, "required": ["answer", "reason"]}
                out = self.ollama.chat(model, msgs, think=think, fmt=fmt, num_predict=160)
                data = json.loads(out["message"]["content"] or "{}")
                res.update(got=data.get("answer"), expect=task["expect"], reason=str(data.get("reason", ""))[:200],
                           **{"pass": data.get("answer") == task["expect"]})
            elif kind == "tool":
                msgs = [{"role": "system", "content": self.system_for(task["agent"])},
                        {"role": "user", "content": task["prompt"]}]
                out = self.ollama.chat(model, msgs, think=think, tools=self.tools_for(task["agent"]), num_predict=300)
                res.update(self.mark_tool(out["message"], task["expect"]))
            elif kind == "tool_answer":
                call = task["tool"]
                result = call["result"]
                if task.get("long_notes"):
                    result = self.long_notes(result["needle"], task["long_notes"])
                msgs = [{"role": "system", "content": self.system_for(task["agent"])},
                        {"role": "user", "content": task["prompt"]},
                        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": call["name"], "arguments": call["args"]}}]},
                        {"role": "tool", "tool_name": call["name"], "content": json.dumps(result)}]
                out = self.ollama.chat(model, msgs, think=think, num_predict=400)
                res.update(self.mark_text(out["message"].get("content", ""), task))
            elif kind == "reply":
                msgs = [{"role": "system", "content": self.system_for(task["agent"])},
                        {"role": "user", "content": task["prompt"]}]
                out = self.ollama.chat(model, msgs, think=think, num_predict=400)
                res.update(self.mark_text(out["message"].get("content", ""), task))
            else:
                raise ValueError(f"unknown kind {kind}")
            res["tps"] = tps(out)
            res["seconds"] = round(out["_wall"], 2)
            res["load_s"] = round(out.get("load_duration", 0) / 1e9, 2)
        except Exception as e:
            res["error"] = str(e)[:300]
        return res

    def mark_tool(self, message: dict[str, Any], expect: dict[str, Any]) -> dict[str, Any]:
        calls = message.get("tool_calls") or []
        want = expect.get("tool")
        allowed = want if isinstance(want, list) else [want]
        if not calls:
            return {"got": None, "pass": None in allowed, "said": (message.get("content") or "")[:160]}
        fn = calls[0].get("function", {})
        name, args = fn.get("name"), fn.get("arguments") or {}
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = {}
        ok = name in allowed
        bad_args = []
        for key, pattern in (expect.get("args") or {}).items():
            value = args.get(key)
            text = json.dumps(value) if isinstance(value, (list, dict)) else str(value if value is not None else "")
            if not matches(pattern, text.strip('"')):
                bad_args.append(f"{key}={text}")
        return {"got": name, "args": args, "bad_args": bad_args, "pass": ok and not bad_args}

    def mark_text(self, text: str, task: dict[str, Any]) -> dict[str, Any]:
        text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()
        problems = []
        for p in task.get("must_include", []):
            if not matches(p, text):
                problems.append(f"missing /{p}/")
        for p in task.get("must_not", []):
            if matches(p, text):
                problems.append(f"has /{p}/")
        if task.get("max_words") and word_count(text) > task["max_words"]:
            problems.append(f"{word_count(text)} words > {task['max_words']}")
        if not text:
            problems.append("empty answer")
        return {"said": text[:300], "problems": problems, "pass": not problems}

    # -- one model, start to finish ----------------------------------------
    def run_model(self, spec: str) -> dict[str, Any]:
        model, think = split_spec(spec)
        print(f"\n=== {spec} ===", flush=True)
        self.ollama.unload_all()
        before = gpu_used_mb()
        # Load it with a tiny request so the load time is measured on its own.
        warm = self.ollama.chat(model, [{"role": "user", "content": "Say ready."}], num_predict=8)
        load_s = round(warm.get("load_duration", 0) / 1e9, 1)
        ps = next((m for m in self.ollama.loaded() if m["name"] == model or m.get("model") == model), {})
        size = ps.get("size", 0)
        size_vram = ps.get("size_vram", 0)
        after = gpu_used_mb()
        row: dict[str, Any] = {
            "model": spec, "load_s": load_s,
            "size_gb": round(size / 1e9, 2), "vram_gb": round(size_vram / 1e9, 2),
            "gpu_pct": round(100 * size_vram / size) if size else 0,
            "gpu_used_mb": (after - before) if (after is not None and before is not None) else None,
            "tasks": [],
        }
        print(f"  loaded in {load_s}s, {row['size_gb']} GB with {self.ollama.ctx} context, "
              f"{row['gpu_pct']}% on the graphics card", flush=True)

        for task in self.tasks:
            r = self.run_task(model, think, task)
            row["tasks"].append(r)
            mark = "ok " if r["pass"] else "XX "
            detail = r.get("error") or ("" if r["pass"] else short_reason(r))
            print(f"  {mark}{task['id']:<24} {r.get('tps', 0):>6} tok/s  {detail}", flush=True)

        # Steady speed: one longer answer.
        try:
            out = self.ollama.chat(model, [{"role": "user", "content": self.spec["speed_prompt"]}], num_predict=300)
            row["speed_tps"] = tps(out)
            row["prompt_tps"] = round(out.get("prompt_eval_count", 0) / max(out.get("prompt_eval_duration", 1) / 1e9, 1e-6), 1)
        except Exception as e:
            row["speed_tps"] = 0
            row["speed_error"] = str(e)[:200]
        print(f"  speed: {row['speed_tps']} tokens/s writing", flush=True)
        self.ollama.unload(model)
        return row

    # -- embeddings for Cherno ------------------------------------------------
    def run_embed(self, model: str) -> dict[str, Any]:
        test = self.spec["embed_test"]
        doc, query = embed_prefixes(model)
        print(f"\n=== {model} (memory search) ===", flush=True)
        try:
            t = time.perf_counter()
            notes = self.ollama.embed(model, [doc + n for n in test["notes"]])
            qs = self.ollama.embed(model, [query + q for q, _ in test["queries"]])
            secs = time.perf_counter() - t
        except Exception as e:
            print(f"  ! {e}")
            return {"model": model, "error": str(e)[:200], "top1": 0}
        hits = 0
        for (q, want), qv in zip(test["queries"], qs):
            best = max(range(len(notes)), key=lambda i: cosine(qv, notes[i]))
            hits += best == want
            if best != want:
                print(f"  XX {q!r} found {test['notes'][best]!r}")
        top1 = round(100 * hits / len(qs))
        print(f"  found the right note {hits}/{len(qs)} times ({secs:.1f}s for {len(notes) + len(qs)} texts)")
        self.ollama.unload(model)
        return {"model": model, "top1": top1, "seconds": round(secs, 2), "dims": len(notes[0]) if notes else 0}


def embed_prefixes(model: str) -> tuple[str, str]:
    """Some embedding models were trained with little labels in front of the text."""
    if model.startswith("nomic-embed"):
        return "search_document: ", "search_query: "
    if model.startswith("qwen3-embedding"):
        return "", "Instruct: Given a question, find the saved note that answers it\nQuery: "
    if model.startswith("embeddinggemma"):
        return "title: none | text: ", "task: search result | query: "
    return "", ""


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    return dot / (na * nb) if na and nb else 0.0


def tps(out: dict[str, Any]) -> float:
    n, d = out.get("eval_count", 0), out.get("eval_duration", 0)
    return round(n / (d / 1e9), 1) if n and d else 0.0


def short_reason(r: dict[str, Any]) -> str:
    if r["kind"] in ("route", "choice"):
        return f"said {r.get('got')!r}, wanted {r.get('expect')!r}"
    if r["kind"] == "tool":
        if r.get("bad_args"):
            return f"{r.get('got')} with {', '.join(r['bad_args'])}"
        return f"called {r.get('got')!r}"
    return "; ".join(r.get("problems", []))[:120]


# -------------------------------------------------------------- scoring ---

def score(rows: list[dict[str, Any]], targets: dict[str, float], agents: list[str]) -> dict[str, dict[str, Any]]:
    """fit = 75% accuracy + 15% speed (vs target) + 10% share of the model in VRAM."""
    table: dict[str, dict[str, Any]] = {}
    for row in rows:
        per: dict[str, Any] = {}
        for a in agents:
            ts = [t for t in row["tasks"] if t["agent"] == a]
            if not ts:
                continue
            acc = sum(1 for t in ts if t["pass"]) / len(ts)
            speeds = [t["tps"] for t in ts if t.get("tps")]
            speed = row.get("speed_tps") or (statistics.median(speeds) if speeds else 0)
            speed_score = min(1.0, speed / float(targets.get(a, 20)))
            fit = 75 * acc + 15 * speed_score + 10 * (row["gpu_pct"] / 100)
            per[a] = {"accuracy": round(100 * acc), "passed": sum(1 for t in ts if t["pass"]), "total": len(ts),
                      "fit": round(fit, 1)}
        table[row["model"]] = per
    return table


def picks(table: dict[str, dict[str, Any]], agents: list[str], candidates: dict[str, list[str]]) -> dict[str, str]:
    """Best fit per agent. Only an agent's own candidates count when any of
    them were tested (Coyote runs on a different computer, so a big model
    winning its tasks on the 3060 wouldn't help)."""
    out = {}
    for a in agents:
        own = [m for m in table if m in candidates.get(a, [])]
        pool = own or list(table)
        ranked = sorted(((m, table[m][a]) for m in pool if a in table[m]), key=lambda x: (-x[1]["fit"], -x[1]["accuracy"]))
        if ranked:
            out[a] = ranked[0][0]
    return out


def write_report(rows, embeds, table, best, args, agents) -> Path:
    out_dir = HERE / "results"
    out_dir.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    data = {"when": stamp, "settings": vars(args), "models": rows, "embeddings": embeds, "scores": table, "picks": best}
    (out_dir / f"{stamp}.json").write_text(json.dumps(data, indent=2), encoding="utf-8")

    lines = [f"# Nexus model backtest, {stamp}", "",
             f"Context window {args.ctx} tokens{' (CPU only)' if args.cpu else ''}. "
             "Fit = 75% accuracy + 15% speed vs target + 10% share in VRAM.", "",
             "| Model | " + " | ".join(f"{a} fit (acc)" for a in agents) + " | writing tok/s | reading tok/s | size GB | on GPU | load s |",
             "|---|" + "---|" * (len(agents) + 5)]
    for row in rows:
        cells = []
        for a in agents:
            s = table[row["model"]].get(a)
            cells.append(f"{s['fit']} ({s['passed']}/{s['total']})" if s else "-")
        lines.append(f"| {row['model']} | " + " | ".join(cells) +
                     f" | {row.get('speed_tps', 0)} | {row.get('prompt_tps', 0)} | {row['size_gb']} | {row['gpu_pct']}% | {row['load_s']} |")
    if embeds:
        lines += ["", "## Memory search (Cherno's embeddings)", "", "| Model | right note first | seconds |", "|---|---|---|"]
        lines += [f"| {e['model']} | {e.get('top1', 0)}% | {e.get('seconds', '-')} |" for e in embeds]
    lines += ["", "## Best fit per agent", ""]
    lines += [f"- **{a}**: {m}" for a, m in best.items()]
    if embeds:
        top = max(embeds, key=lambda e: e.get("top1", 0))
        lines.append(f"- **cherno memory search**: {top['model']}")
    lines += ["", "## Misses", ""]
    for row in rows:
        misses = [t for t in row["tasks"] if not t["pass"]]
        if misses:
            lines.append(f"**{row['model']}**: " + "; ".join(f"{t['id']} ({t.get('error') or short_reason(t)})" for t in misses))
            lines.append("")
    path = out_dir / f"{stamp}.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# ----------------------------------------------------------------- main ---

def main() -> None:
    p = argparse.ArgumentParser(description="Backtest local models for each Nexus agent.")
    p.add_argument("--url", default="http://127.0.0.1:11434", help="Ollama address")
    p.add_argument("--agent", choices=AGENT_KEYS, help="only this agent's tasks and candidates")
    p.add_argument("--models", help="comma separated list, overrides the candidates in tasks.json")
    p.add_argument("--ctx", type=int, default=16384, help="context window, same as the hub's context_length")
    p.add_argument("--quick", action="store_true", help="a few tasks per agent")
    p.add_argument("--stretch", action="store_true", help="also test models too big for 12 GB")
    p.add_argument("--cpu", action="store_true", help="run on the processor only (Coyote Tango stand-in)")
    p.add_argument("--pull", action="store_true", help="download missing models without asking")
    p.add_argument("--no-embed", action="store_true", help="skip the memory search test")
    args = p.parse_args()

    bt = Backtest(args)
    chat_models, embed_models = bt.models_wanted()
    if args.no_embed:
        embed_models = []
    try:
        have = set(bt.ollama.installed())
    except Exception as e:
        sys.exit(f"Can't reach Ollama at {args.url} ({e}). Is it running?")

    def installed(m: str) -> bool:
        return m in have or f"{m}:latest" in have

    missing = sorted({split_spec(m)[0] for m in chat_models + embed_models if not installed(split_spec(m)[0])})
    if missing:
        print("Not downloaded yet: " + ", ".join(missing))
        go = args.pull
        if not go:
            try:
                go = input("Download them now? This can be several GB each. [y/N] ").strip().lower() == "y"
            except EOFError:
                go = False
        for m in missing:
            if not (go and bt.ollama.pull(m)):
                print(f"  skipping {m}")
                chat_models = [x for x in chat_models if split_spec(x)[0] != m]
                embed_models = [x for x in embed_models if x != m]

    agents = bt.agents_wanted()
    print(f"\n{len(bt.tasks)} tasks x {len(chat_models)} models, context {args.ctx}. "
          "Each model is loaded on its own.")
    rows = []
    for m in chat_models:
        try:
            rows.append(bt.run_model(m))
        except Exception as e:
            print(f"  ! {m} failed: {e}")
    embeds = [bt.run_embed(m) for m in embed_models]

    table = score(rows, bt.spec.get("speed_target_tps", {}), agents)
    cands = {a: bt.spec["candidates"].get(a, []) + bt.spec.get("stretch", {}).get(a, []) for a in agents}
    best = picks(table, agents, cands)
    path = write_report(rows, embeds, table, best, args, agents)
    print("\n" + path.read_text(encoding="utf-8"))
    print(f"Saved {path}")


if __name__ == "__main__":
    main()
