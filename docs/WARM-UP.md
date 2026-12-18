# Why Nexus is slow to "connect", and how it warms up now

## The short version

When you open Nexus after a while, two things have to happen before the first
answer can start:

1. **Ollama has to be running.** Ollama is a separate program (the llama icon
   in the tray). The hub only talks to it. If Ollama isn't open, the app says
   "Hub is up, but Ollama is not running".
2. **The model has to be in the graphics card.** qwen3:8b is a file of about
   5 GB on your D: drive. Before it can answer, Ollama reads that whole file
   and copies it into the RTX 3060's video memory (VRAM), then sets aside
   working memory for the conversation (the "KV cache", sized for the 16k
   token context). That is the pause you notice. From an SSD it's a few
   seconds; from a hard drive it can be much longer.

Since game mode (PR 19), the hub empties the graphics card after 2 idle
minutes, so games get the memory back. The downside: almost every new
conversation started cold and paid that loading cost again.

There was also a start-up race. At login the hub and Ollama start at about the
same time. If the hub asked Ollama for something a moment too early, the
request failed: the model preload gave up for good, and the knowledge pack
fell back to keyword search until the next restart.

## What changed

| Change | Where | Why |
|---|---|---|
| The hub starts Ollama if it isn't running | `gipsy_hub/ollama_boot.py` (`OllamaKeeper`) | You never have to open Ollama by hand. It runs `ollama app.exe` (the same thing the Start menu does), hidden, and waits until it answers. It only does this for an Ollama on this PC, never in Docker, and at most once a minute. If Ollama closes later, the app's next health check starts it again. Turn it off with `"start_ollama": false` in `config.json`. |
| Preload and knowledge index wait for Ollama | `gipsy_hub.py` (`warm_up`) | No more failing just because Ollama was still starting at login. |
| `POST /api/warm` | `gipsy_hub.py`, `ollama_boot.py` (`Warmer`) | The app says "John is about to use me" and the hub starts loading the model in the background, then answers straight away. It doesn't wait for the load, and two warm-ups at once only load the model once. |
| The app warms the model early | `gipsy_app/lib/brain.dart`, `home_page.dart`, `hub_client.dart` | When the app opens or comes back to the front, when it hears "Hey Gipsy", when you tap the visor or the mic, when you start typing, and when you pick an agent (Striker may use a different model). The model loads **while you're still talking or typing**, so the wait mostly disappears. At most once every 45 seconds. |
| Idle unload after 10 minutes instead of 2 | `gipsy_hub/agents.json` (`vram.idle_minutes`) | Back-and-forth conversations with pauses no longer reload the model each time. |

## Game mode still wins

Game mode works exactly as before: "Hey Gipsy, game mode on" unloads
everything straight away, every answer leaves the graphics card when it's
done, and **warm-up requests are ignored** (the hub answers `game_mode` and
loads nothing). So opening the app or typing while you game doesn't steal
VRAM.

The trade-off of 10 minutes: if you start a game less than 10 minutes after
your last question without saying "game mode on", the model is still holding
about 7 GB of VRAM until the 10 minutes run out. Either say "game mode on",
or lower `idle_minutes` in `agents.json` (for example back to 3).

## How to check it on your PC

1. `git pull` in `D:\Nexus\nexus`, then restart the hub (`stop_hub.bat`, then
   open the app or run `start_hub.bat`).
2. Quit Ollama from the tray (right-click the llama, Quit), then restart the
   hub. `hub.log` should say `Ollama isn't running. Starting it: ...` then
   `Ollama is up (x.x s)`, and the llama icon comes back.
3. Wait 10 minutes (or run `ollama stop qwen3:8b`), then open the app or say
   "Hey Gipsy". `hub.log` shows `Warmed qwen3:8b in x.x s (wake word)`.
   That number is how long the cold load takes on your PC.
4. Say "game mode on", then type something. `ollama ps` stays empty until
   you actually send it.

## Settings

| Setting | File | Default | Meaning |
|---|---|---|---|
| `start_ollama` | `config.json` | `true` | Start Ollama if it isn't running |
| `preload_model` | `config.json` | `true` | Load Gipsy's model when the hub starts |
| `vram.idle_minutes` | `agents.json` | `10` | Minutes of no use before every model is unloaded |
| `vram.unload_when_idle` | `agents.json` | `true` | Turn idle unloading off entirely |
