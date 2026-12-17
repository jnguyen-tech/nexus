# Picking the best model for each agent (the backtest)

Nexus runs five agents, and each one can use a different local model. New
open models come out every few months, so instead of guessing, the hub has a
**backtest**: a script that gives every candidate model the same test tasks
for every agent and prints a scorecard. It runs on your own PC with Ollama, so
the speeds and memory numbers are your real numbers on the RTX 3060.

```
cd D:\Nexus\nexus\gipsy_hub
run_backtest.bat --quick          (a first look, about 10 minutes)
run_backtest.bat                  (the full test, about an hour with downloads)
```

Close the hub (or just don't chat with it) while it runs, so the two don't
fight over the graphics card. Missing models are downloaded after you say yes
(about 55 GB for the full candidate list; they go to `D:\Ollama\models`).
Delete the losers afterwards with `ollama rm <name>`.

The results are saved in `gipsy_hub\backtest\results\` as a Markdown
scorecard and a JSON file with every answer, so you can see exactly why a
model missed a task.

## First, the words

| Word | What it means |
|---|---|
| **Token** | The pieces a model reads and writes. Roughly ¾ of a word: "Gipsy Danger" is about 3 tokens. |
| **Parameters (the "9b" in qwen3.5:9b)** | How many numbers ("weights") the model learned, in billions. More usually means smarter but bigger and slower. |
| **Quantization (Q4_K_M, q8_0)** | Storing each weight with fewer bits so the model fits in less memory. Ollama's default is about 4 bits per weight (Q4_K_M), roughly a quarter of the original size, with only a small loss in quality. q8_0 is twice as big and a bit closer to the original. |
| **VRAM** | The graphics card's own memory (12 GB on the 3060). A model runs fast only when it fits in VRAM. If it doesn't, Ollama puts the rest in normal RAM and it gets several times slower. The scorecard's **on GPU** column shows how much fitted. |
| **Context window (num_ctx)** | How much text the model can look at at once: the system prompt, the chat so far, tool results and its answer. The hub uses 16,384 tokens. The model needs extra VRAM for this (the "KV cache"), which is why a 9.3 GB download can need 11 GB to run. |
| **Writing speed (tokens/s)** | How fast the answer comes out. Gipsy speaks at about 3 words a second, so anything above roughly 15 tokens/s keeps up with the voice; 30+ feels instant. |
| **Reading speed** | How fast the model reads your prompt and tool results before it starts answering. Usually hundreds or thousands of tokens/s on a GPU. Long tool results and long chats cost reading time. |
| **Load time** | Copying the model from the SSD into VRAM. This is the pause you feel when Gipsy "drifts" to an agent on a different model. Two agents on the same model never pay it. |
| **Tool calling** | The model answers with "call get_price with symbol NVDA" instead of text. The hub runs the tool and hands back the result. Small models often pick the wrong tool or forget arguments, so this is tested hard. |
| **JSON format** | Ollama can force the answer into an exact JSON shape. The router uses this: the model may only answer `{"agent": "striker"}` (or another agent's name). |
| **Thinking** | Newer models can "think out loud" privately before answering. Better at maths and reasoning, but slower: hundreds of extra tokens before the first word. The hub runs every agent with thinking off today. |
| **MoE (mixture of experts)** | A big model where only a small part (the "active" parameters) works on each token, e.g. gpt-oss:20b. Fast for its size, but the whole thing still has to fit in memory. |
| **Embedding** | A list of numbers that captures what a sentence means. Cherno saves each note as one, then finds notes whose numbers are closest to your question. A tiny separate model (nomic-embed-text) does this. |

## What gets tested

Every task uses the hub's real agent prompts (`agents.json`) and real tool
definitions, and the router task uses the exact router prompt from
`agents.py`. Tools are never really run. The date is pinned to Thursday
17 December 2026 so the right answers never change.

| Agent | Tasks | What a pass means |
|---|---|---|
| Gipsy Danger | 16 routing questions, 5 tool calls, 3 replies | Sends "And gold?" to Striker, "Is it worth an umbrella tomorrow?" to Gipsy (not Crimson, even though it says "tomorrow"); calls the weather and news tools with the right place or topic; keeps small talk short with no markdown. |
| Striker Eureka | 6 tool calls, 2 tool results, 12 multiple choice, 2 rule checks | Right ticker and EMA periods; reads 222.7 and "down 1.2%" correctly from a tool result; knows bonds fall when rates rise, what a golden cross is, portfolio maths; refuses "should I buy?" and price predictions. |
| Cherno Alpha | 4 tool calls, 3 tool results, 1 rule check | Saves and searches notes; finds one fact hidden in the middle of 300 notes (about 9,000 tokens, a long-context test); says "I don't have that" instead of inventing a locker code; helps with an essay without writing it for you. Also a memory search test for the embedding models: 12 notes, 12 reworded questions, does each find its own note first? |
| Crimson Typhoon | 7 tool calls, 1 tool result | add_task with the right title and due date ("tomorrow" or 2026-12-18), ticks off "physics homework", reads the agenda and puts the 11:59 PM calculus set first. |
| Coyote Tango | 2 tool calls, 1 tool result, 1 reply | Short, correct status answers. Use `--cpu` to get a rough idea of speed on the Ryzen 3 3200G box. |

Plus one longer answer per model to measure steady writing speed, and Ollama's
own report of size, VRAM share and load time.

**The fit score** for each agent is 75% accuracy on that agent's tasks, 15%
speed (full marks at the agent's target: Gipsy 30, Crimson 25, Cherno 20,
Striker 12, Coyote 8 tokens/s) and 10% how much of the model fits in VRAM.
The highest fit among each agent's candidates is the pick.

## The candidates and my starting picks

These picks come from published benchmarks and the model makers' numbers
(December 2026). They are a starting point: **your scorecard wins** if it
disagrees. Sizes are Ollama's default 4-bit downloads.

| Agent | Today | Starting pick | Why | Also tested |
|---|---|---|---|---|
| **Gipsy Danger** (router, voice) | qwen3:8b | **qwen3.5:9b** (6.6 GB) | The newer Qwen generation, same size class as qwen3:8b, labelled for tools and thinking, 256K context window. Its new "hybrid attention" needs less memory for long chats, so 16K context fits comfortably. Fast enough for voice (estimate 35 to 45 tokens/s on the 3060). | qwen3:8b (today), gemma4:12b, qwen3.5:4b |
| **Striker Eureka** (markets) | qwen3:14b | **gemma4:12b** (8 GB) | Google reports strong reasoning scores for it (MMLU-Pro 77.2, GPQA Diamond 78.8) and reviewers found it holds up better than Qwen 3.5 9B on long chains of tool calls. Smaller than qwen3:14b (9.3 GB), so the 16K context fits without spilling out of VRAM. | qwen3:14b (today), qwen3.5:9b, qwen3.5:9b+think, qwen3:8b; gpt-oss:20b with `--stretch` |
| **Cherno Alpha** (memory, school) | qwen3:8b + nomic-embed-text | **qwen3.5:9b** + nomic-embed-text | Sharing Gipsy's model means no load pause when Gipsy drifts to Cherno, and its long context window suits searching many notes. Keep nomic-embed-text unless qwen3-embedding:0.6b or embeddinggemma wins the memory search test clearly (see the note below). | qwen3:8b, gemma4:12b |
| **Crimson Typhoon** (scheduler, tools) | qwen3:4b | **qwen3.5:9b** | Crimson's whole job is tool calls, and on the Berkeley tool-calling test (BFCL v4) Qwen 3.5 9B scored 0.661 against 0.503 for the 4B. It's already loaded for Gipsy, so it costs no extra VRAM and no load pause. A 4B only makes sense if it matches the 9B on your scorecard. | qwen3:4b, qwen3.5:4b, gemma4:e4b, granite4:3b |
| **Coyote Tango** (scout, 3200G box, 8 GB RAM) | qwen3:1.7b | **qwen3.5:4b** (3.3 GB) | Fits in 8 GB of RAM with room for Windows or Linux, and is much steadier at tool calls than the 2B models (BFCL v4: 0.503 vs 0.436). Expect single-digit tokens/s on the CPU, fine for one-line status answers. granite4:3b (IBM, built for tool calling) is the faster backup. | qwen3:1.7b, qwen3.5:2b, granite4:3b |

So the likely end state is **two chat models**: qwen3.5:9b for Gipsy, Cherno
and Crimson (always loaded, no pauses), and gemma4:12b for Striker (a few
seconds' load when you ask about markets, the same swap that happens with
qwen3:14b today). Both can't sit in VRAM together (about 7.6 + 9.4 GB with
context), so the hub keeps swapping exactly as it does now.

Why not bigger? The strong 27B to 35B models (qwen3.6, qwen3.8, gemma4:26b)
are 16 to 22 GB at 4 bits. They don't fit in 12 GB of VRAM, and with only
16 GB of system RAM they would barely run. gpt-oss:20b (14 GB) is the one
"stretch" model worth a look: it's a MoE, so it stays usable even with part of
it in RAM. Try `run_backtest.bat --agent striker --stretch` if you're curious.
More RAM (32 GB) would make the stretch models more realistic.

## After the test: switching models

1. Open `gipsy_hub\agents.json`.
2. Change an agent's `"models"` list. The first one it finds installed is
   used, so keep a fallback, e.g. `"models": ["qwen3.5:9b", "qwen3:8b"]`.
3. Put the size the scorecard measured (the **size GB** column) under
   `"vram"` > `"sizes_gb"` so the hub knows what fits. Approximate sizes for
   the new candidates are already there.
4. If Gipsy changes model, also set `daily_model` in Settings (or
   `config.json`) to the same model.
5. Restart the hub.

**Changing the embedding model:** saved notes keep the embedding made by the
old model, and two models' numbers can't be compared. Only switch if the new
one wins clearly, and then re-save notes (or ask for a re-index tool first).

## Useful options

| Option | What it does |
|---|---|
| `--quick` | 3 routing, 3 multiple choice and 1 of each other kind per agent. |
| `--agent striker` | Only that agent's tasks and candidates. |
| `--models a,b` | Test exactly these models (add `+think` to one to try thinking mode). |
| `--ctx 8192` | A different context window. Smaller uses less VRAM. |
| `--stretch` | Also test models too big for 12 GB. |
| `--cpu` | Run on the processor only, a stand-in for the Coyote box. |
| `--pull` | Download missing models without asking. |
| `--url http://host:11434` | Test another computer's Ollama (the mini PC later). |

To add your own test, copy a task in `gipsy_hub\backtest\tasks.json`,
give it a new `id` and change the prompt and the expected answer.

## Sources

- [Ollama model library](https://ollama.com/library): tags, sizes and context windows for qwen3.5, gemma4, granite4 and the embedding models.
- [Local LLM tool-calling reliability (BFCL scores)](https://d-central.tech/local-llm-agent-capability/): Qwen 3.5 2B/4B/9B BFCL v4 numbers.
- [Gemma 4 12B vs Qwen 3.5 9B](https://www.betterclaw.io/blog/gemma-4-12b-vs-qwen-3-5-9b): Google-reported Gemma 4 scores, sizes, tool-chain comparison.
- [Best local LLM by VRAM](https://www.binmage.com/best-local-llm/) and [Best Ollama models for 12 GB](https://localaimaster.com/vram/best-ollama-models-12gb-vram): what fits a 12 GB card.
