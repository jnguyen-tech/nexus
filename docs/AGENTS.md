# Nexus agents: how Gipsy hands questions to specialists

Until now Gipsy was one model with one prompt and every tool. Nexus turns the
hub into a small team. You still only talk to Gipsy, and you still hear one
voice. Behind the scenes each question goes to the agent that's best at it.

| Agent | Job | Model | Tools |
|---|---|---|---|
| **Gipsy Danger** | Router and general chat: small talk, weather, general news | qwen3:8b | weather, news, web search, quick prices, add to to-do, this week |
| **Striker Eureka** | Markets tutor: stocks, EMAs, gold/silver, bonds and yields, crypto, housing, your portfolio | qwen3:14b (uses 8b if 14b isn't pulled) | prices, charts in the chat (see [CHARTS.md](CHARTS.md)), EMAs, FRED data, market calendar, portfolio.json, Congress trades (see [CONGRESS-TRADES.md](CONGRESS-TRADES.md)), news |
| **Cherno Alpha** | Memory and school: notes you ask it to keep, past chats, homework and study help | qwen3:8b + nomic-embed-text | remember, recall, this week (school calendar), add to to-do |
| **Crimson Typhoon** | Scheduler: to-do list, appointments, this week's briefing, what's due | qwen3:4b (uses 8b if 4b isn't pulled) | this week, add / complete tasks, market calendar |
| **Coyote Tango** | Always-on scout for the future mini PC | qwen3:1.7b | switched off until the mini PC exists |

When Gipsy passes a question on, it says so first: **"Drifting to Striker
Eureka."** The apps also show a small badge on the reply with the name of the
agent that answered.

## The parts, and why each one is needed

### 1. `gipsy_hub/agents.json`: one file that describes the team

Every agent is a block in this file: its name, what it's for (`role`), the
models it may use (first one that's installed wins), its `tools`, its
`keywords` and its `prompt`. Nothing about the agents is hard-coded in
Python, so you can change a model, edit a prompt or add keywords and just
restart the hub (or open `http://127.0.0.1:8765/api/agents/reload` with a
POST, see below).

*Why:* models change fast. When a better small model comes out you swap one
line instead of rewriting code.

### 2. The router (`agents.py`, `Nexus.route`)

A router is the receptionist. It reads your message and decides who should
answer. It tries the cheapest method first:

1. **You named an agent.** "Ask Striker...", "Cherno, what did I tell you..."
   goes straight there. "Back to Gipsy" returns home.
2. **Keywords.** Each agent has a list. "gold", "EMA", "yields" score for
   Striker; "remind me", "tomorrow", "schedule" for Crimson; "remember",
   "homework", "Moodle" for Cherno. Phrases score a bit more than single
   words. The highest score wins. Matching is whole-word, so "fed" doesn't
   fire on "feed".
3. **The model decides.** If two agents tie, or a longer question matches
   nothing, the hub asks the model that's *already loaded* to pick, and
   forces a JSON answer like `{"agent": "striker"}` (Ollama's `format`
   option with a JSON schema). That takes about half a second and never
   causes a model swap.
4. **Follow-ups stay put.** A short "why?", "and what about silver?" or
   "look into that for me" in the next 5 minutes stays with the agent you
   were just talking to.
5. **Otherwise Gipsy answers itself.**

The agent menu in the app sits above all of this. **Auto** runs the steps
above. Picking a specialist (Striker, Cherno, Crimson) always asks that
agent. Picking **Gipsy Danger** works the same as Auto, because Gipsy is the
front door that hands questions on; pinning Gipsy used to switch drifting
off without saying so. The hub log shows what the app asked for on every
`Router:` line (`[app asked for: auto]`).

*Why:* keywords are instant and predictable, a model is smarter but costs a
little time. Using both gets you speed most of the time and good choices for
the odd ones.

### 3. Per-agent prompt and tools

Each specialist gets its own system prompt (who it is, its rules) plus a
shared `common_prompt` (today's date, keep it short, no markdown because it's
spoken). Gipsy itself keeps the prompt from your `config.json`, so it behaves
exactly as before.

Each agent only sees its own tools. A small model given 14 tools makes more
mistakes than one given 4, so Crimson on qwen3:4b only gets the schedule
tools.

*Why:* this is the main point of having agents. Focused prompt + fewer tools
= better answers, especially from small models.

### 4. VRAM juggling (`make_room` and `after_reply`)

Your RTX 3060 has 12 GB. Roughly: qwen3:8b with its context needs about 7 GB,
qwen3:14b about 10 GB, qwen3:4b about 4 GB, nomic-embed-text under 1 GB. So
8b and 14b can't both be loaded, but 8b and 4b can.

Before using a model the hub asks Ollama what's loaded (`/api/ps`). If the
new model won't fit in the budget (`vram.budget_gb`, 11 GB by default), it
unloads the biggest model first (`keep_alive: 0`). The embedding model is on
the `keep` list and stays. The app shows "Swapping models: qwen3:8b out,
qwen3:14b in" while that happens.

Striker's 14b has a short `keep_alive` (4 minutes). After it's been idle that
long Ollama drops it. (Before idle unloading, the hub then loaded Gipsy's 8b
again. With idle unloading on, it doesn't, because nothing should sit in the
graphics card while you're not using Nexus. See section 4b.)

*Why:* without this, Ollama would sometimes run part of a model on the CPU
when the graphics card is full, which is many times slower.

### 4b. Idle unloading and game mode (`idle.py`)

You game on the same PC. A loaded qwen3:8b keeps about 7 of your 12 GB of
video memory even when nobody is talking to it, and games like The Finals or
GTA 5 stutter when they can't get that memory. So now **nothing stays in the
graphics card unless Nexus is actually being used.**

"Being used" means one of these is happening right now: a chat answer is
being written, the hub is hearing you (speech-to-text), Gipsy is speaking
(text-to-speech), or a scheduled task is running. Three things make it work:

1. **Short keep_alive.** Every request to Ollama now says "keep this model
   for at most 10 minutes after I'm done" (`vram.idle_minutes`). Agents with a
   longer keep_alive (Gipsy's 30m) are cut down to that. *Why:* even if the
   hub crashed, Ollama would still free the graphics card by itself.
2. **Activity tracker.** Chat, hearing, speaking and tasks wrap their work in
   `async with IDLE.busy("chat"):`. *Why:* the hub must never unload a model
   in the middle of an answer, and it needs to know when you last used it.
3. **Watcher.** Every 10 seconds a small loop checks: is anything busy? Has
   it been 10 minutes since the last thing finished? If so it asks Ollama
   what's loaded (`/api/ps`) and unloads all of it, embedding model too.
   *Why:* the embedding model and anything else loaded by the knowledge pack
   or memory has Ollama's default 5 minute keep_alive; this catches those.

The cost: after 10 quiet minutes, the model has to load again. To hide
that wait, the app asks the hub to load the model *before* you ask
(`POST /api/warm`): when the app opens or comes back to the front, when it
hears "Hey Gipsy", when you tap the visor, and when you start typing. The
model then loads while you're still talking or typing. See
[WARM-UP.md](WARM-UP.md). Lower `idle_minutes` if games need the memory
sooner, or just say "game mode on".

**Game mode.** Say "Hey Gipsy, game mode on" (or "I'm gaming") before you
start a match. Gipsy answers instantly without loading any model, unloads
everything, and from then on:

* every answer uses `keep_alive: 0`, so the model leaves the graphics card
  the moment the answer is finished (you can still ask quick questions),
* the hub doesn't preload or reload models on its own, and the app's
  warm-up requests are ignored,
* scheduled tasks are told to skip the model until game mode is off.

Say "game mode off" (or "I'm done gaming") afterwards. Game mode resets to
off when the hub restarts.

**Scheduled tasks** (Crimson's reminders when they arrive, a morning
briefing) use the same tracker, marked as background work:

```python
async with IDLE.busy("task: morning briefing", background=True) as ok:
    if ok:  # False in game mode
        ...ask the model...
```

The model loads for the task, and the watcher unloads it 10 minutes later.

Settings, under `vram` in `agents.json`: `unload_when_idle` (true/false),
`idle_minutes` (10), `idle_check_seconds` (10).

### 5. Cherno Alpha's memory (`memory.py`)

* `memory/notes.json`: things you asked it to remember ("Remember that my
  chemistry lab is in room 204").
* `memory/chats.jsonl`: every question and answer, one line each, newest
  last (kept to the last 2,000).

Each note and chat gets an embedding from nomic-embed-text when it's saved,
just like the knowledge pack. `recall` embeds your question and returns the
closest notes and chats. Both files stay on your PC and are git-ignored. Turn
the chat log off with `"memory_log_chats": false` in `config.json`.

*Why:* models forget everything between chats. Memory is just "save text,
search it later, paste the best matches into the prompt". The same RAG idea
as the markets notes.

### 6. Showing who answered

The chat stream from `/api/chat` now has an `agent` event, and `start` and
`done` carry `agent` and `agent_name`. The apps put a small coloured badge on
the reply. The "Drifting to..." line is also sent as the first words of the
reply, so even an older app speaks it. The hub removes that line from the
history again, so the models don't start copying it.

### 7. The drift: each agent wears its own helmet

![The five helmets](images/helmets.png)

When the hub hands a question to another agent, the head on screen now
changes into that agent's helmet. All five are original designs in the same
family (dark steel plates, sharp facets, no side fins). Only the silhouette,
the visor and one accent colour change, and the colours match the badges:

| Agent | Helmet | Accent |
| --- | --- | --- |
| Gipsy Danger | Vanguard: heavy brow over a narrow visor slit | orange |
| Striker Eureka | Arrowhead: pointed crown, rising chevron visor, "chart bars" on the brow | green |
| Cherno Alpha | Vault: broad and squared, visor split into six memory cells, data lights on top | violet |
| Crimson Typhoon | Dial: octagon face, round lens ringed by twelve clock ticks | coral |
| Coyote Tango | Scout: low wedge, thin slit visor, antenna with a blinking tip | sky blue |

![The drift](images/drift.gif)

How the drift plays (`Visor` in `gipsy_app/lib/visor.dart`, 1.5 seconds):

1. **The node lights.** The small five-node Nexus logo in the top-left corner
   of the head sends a pulse from its core (the router) to the new agent's
   node, which flares in that agent's colour.
2. **The visor flickers** with static, like the old helmet is losing signal.
3. **The helmet swaps.** A scan line sweeps down the head: above the line is
   the new helmet, below it the old one.
4. **The colour takes over.** The visor glow, the halo, the rings, the
   embers and the collar stripes blend into the new colour, then a bloom flash
   locks it in.

![Drift step by step](images/drift-steps.png)

Why the timing works: the hub sends the agent in the very first stream event
(`start`), straight after the router decides and before the agent's model is
loaded into the graphics card. The app starts the drift there. Gipsy says
"Drifting to Striker Eureka." once the helmet starts swapping, and the
agent's own words wait until the swap has finished (`_afterDrift` in
`brain.dart`). The voice is still made in the background meanwhile, so
nothing gets slower.

The helmet stays on until the router sends the conversation back to Gipsy
(or you press New chat). The status line under the head and the reply's
border use the agent's colour too.

**Each agent's voice.** `agents.json` has a `"voice"` for every agent: a
preset from Settings > Voice, or empty for Gipsy's own voice. Each agent has
its own voice inspired by its Jaeger's crew: Striker `eureka` (Australian),
Cherno `alpha` (deep, slow, Russian accent), Crimson `typhoon` (brisk, light
Chinese accent) and Coyote `tango` (calm, clipped). Why each one, the other
options and how to hear them (`make_agent_voices.bat`): [VOICE.md](VOICE.md#each-agents-own-voice).
The "Drifting to..." line is always said by Gipsy. If a voice isn't installed
(a Kokoro one before `install_better_voices.bat`) or fails to load, that
agent falls back to Gipsy's voice.

To see every helmet and the drift on your PC without the hub:
`flutter run -t tool/visor_gallery.dart` in `gipsy_app`.

## Try it by voice on your PC

1. Pull the latest code, then double-click `start_hub.bat` (or restart the
   hub). The hub window should say
   `Nexus agents: Gipsy Danger, Striker Eureka, Cherno Alpha, Crimson Typhoon (router on)`.
2. Optional but recommended, in a terminal:
   `ollama pull qwen3:14b` (Striker) and `ollama pull qwen3:4b` (Crimson).
   Without them both use qwen3:8b, and everything still works.
3. Open the Gipsy app and say each of these. Watch the hub window: every
   question prints a line like `Router: Striker Eureka (keywords: striker 2) -> qwen3:14b`.

| Say | You should hear / see |
|---|---|
| "Hey Gipsy, how's it going?" | Gipsy answers itself, no "drifting" |
| "Hey Gipsy, where's gold right now and is it above its 200 EMA?" | "Drifting to Striker Eureka." then the answer. If 14b is installed the hub window shows the swap |
| "Why does that matter?" (straight after) | Still Striker, no second "drifting" |
| "Hey Gipsy, remind me to email my professor tomorrow" | "Drifting to Crimson Typhoon." and the task appears on the This Week page |
| "Hey Gipsy, what's on my schedule this week?" | Crimson reads your week |
| "Hey Gipsy, remember that my chemistry lab is in room 204" | "Drifting to Cherno Alpha." and it confirms the note |
| "Hey Gipsy, where's my chemistry lab?" | Cherno recalls room 204 |
| "Hey Gipsy, ask Striker what a golden cross is" | Naming an agent always wins |
| "Hey Gipsy, back to Gipsy. Tell me a joke" | Gipsy again |

4. Wait about 10 minutes after any question, then run `ollama ps` in a
   terminal: it should list nothing. The hub window prints
   `VRAM: unloaded qwen3:8b, nomic-embed-text (idle for 10.0 min)`.
5. Say "Hey Gipsy, game mode on". Gipsy should answer straight away and
   `ollama ps` should be empty. Ask "what's the weather?", wait for the
   answer, and `ollama ps` should be empty again within about 10 seconds.
   Then say "game mode off".

## Look inside (handy for learning)

Open these in a browser on the PC:

* `http://127.0.0.1:8765/api/agents` : every agent, the model it would use
  right now, and what's loaded in the graphics card.
* `http://127.0.0.1:8765/api/agents/route?q=what's gold at` : ask the router
  who it would pick and why, without chatting.
* `http://127.0.0.1:8765/api/memory` : Cherno's notes and how many chats it
  has saved.
* `http://127.0.0.1:8765/api/idle` : is Nexus busy, how long it's been idle,
  whether game mode is on, and what's in the graphics card.

Two buttons-without-buttons, for scripts or a Stream Deck: `POST /api/game-mode`
with `{"on": true}` or `{"on": false}`, and `POST /api/unload` to empty the
graphics card right now.

## Changing things

* **Swap a model:** edit `models` for that agent, e.g.
  `"models": ["qwen3:14b", "qwen3:8b"]`. The first installed one is used.
* **Agent picked wrong?** Add a word to its `keywords`, or remove one that's
  misleading, then restart.
* **No "drifting" line:** set `"handoff_line": ""` under `router`.
* **Turn the agents off:** `"enabled": false` under `router`. Gipsy goes back
  to the old single-model behaviour.
* **Docker:** copy `agents.json` into `docker-data/hub/` and edit that copy;
  the one in the data folder wins.

## What's next

* **Crimson Typhoon** can add tasks with due dates but can't ring an alarm
  yet. Timed reminders need the hub to push a notification to the apps;
  that's the next step for it.
* **Coyote Tango** is defined but switched off. When the mini PC arrives, set
  `"enabled": true`, point `ollama_url` at the mini PC's Ollama and add the
  main PC's network card address (`wake_on_lan_mac`) so it can wake it.
* **Canvas:** when you move to OU, link the Canvas calendar feed in the This
  Week page and Cherno and Crimson see it automatically.
