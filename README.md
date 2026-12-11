# Aicha

> *Built on a student's laptop, for a mind that carries too much.*

**A private, fully local voice assistant for Windows.** Her brain, her memory, her ears and her voice live on
the machine in front of you: no cloud brain, no data leaving the room. She keeps the reminders, the meds, the
classes, the mail and the files, so your head doesn't have to.

I didn't want another chatbot. I wanted a third hand: something that remembers when I forget, nudges when I drift,
and never sends a word of my life to someone else's server. She reads my mail, my documents, my screen, so privacy
was the first rule and the last one. Everything runs on an ordinary laptop: an Intel i5, 8 GB of RAM, no graphics card.
No shortcuts, no excuses.

<p align="center">
  <img src="docs/hud.png" width="330" alt="Aicha's window: a light drifting over a twilight sky and still water, with the conversation below">
  &nbsp;&nbsp;
  <img src="docs/hud-breathe.png" width="330" alt="Guided breathing mode">
</p>

## What she does

| Area | Examples |
|---|---|
| **Life & reminders** | "remind me to take my meds every day at 9 and 21", "plan my day", "did I take my meds today?", "move today's reminders to tomorrow". She nags gently until important things are done, never adds the same reminder twice, and asks for a time instead of guessing one. |
| **Brain dump** | Paste a messy paragraph of tasks, deadlines and worries. She splits it, dates it, removes duplicates and tells you what she did. |
| **Timetable** | Paste your weekly timetable once (French or English, alternating A/B weeks supported). "What do I have Monday?" |
| **Email** | Gmail: "read my last email", "send an email to Sam saying I'll be late", "send the project zip to Sam". She reads the draft back and only sends after you say yes. |
| **Files** | Finds files anywhere by name, reads and summarizes PDF / Word / PowerPoint / text, answers questions about your course files, quizzes you, unzips and zips, moves things to the Recycle Bin (after asking). |
| **PC** | Apps, volume, brightness, screenshots, typing and dictation, shutdown / sleep (after asking). Several commands in one sentence work. |
| **Screen & images** | Reads text on screen (Windows OCR), describes pictures with a local vision model. |
| **Memory** | Learns lasting facts about you from conversation, updates them when things change, searches them by meaning. "What did you just learn?", "undo that memory", "forget X". |
| **Phone** | Optional: a private web app over Tailscale with push notifications, so reminders reach your phone. |
| **Calm** | A relaxing window: her light breathes slowly, wanders, plays, and changes colour with the mood of what she says. A one-minute guided breathing exercise is one click away. |

## How it works

```
 you ──► ears (faster-whisper, offline) ─┐
 typing / HUD / phone ───────────────────┤
                                         ▼
                         ┌── fast path: rules for clear, short commands (instant)
                         │     · several commands in one sentence
                         │     · confirm before anything risky (send, delete, shut down)
        message ────────►┤
                         └── brain: local LLM via Ollama (qwen3.5:4b) with tool calling
                               · gets a short "Now:" note about your day + relevant memories
                               · may only change your PC when you actually asked for something
                                         │
                         skills (skills/*.py): life, schedule, files, archive, pc, screen,
                         media, web, journal, nudges: each adds rules, tools and watchers
                                         │
                         voice (Piper/Kokoro via sherpa-onnx, offline) ──► you
```

Some engineering choices that made a 4B model usable on a CPU-only laptop:

- **Rules first, model second.** Short, command-shaped messages are handled instantly. Anything long, emotional
  or story-like goes to the model, so a single keyword in a sentence never fires the wrong action.
- **Prompt cache discipline.** The system prompt and tool list stay byte-identical, the history is append-only,
  and side jobs (memory, file summaries) run only when you are idle, followed by re-warming the cache. On a CPU
  this is the difference between replies in seconds and replies in a minute.
- **Living memory** inspired by [Mem0](https://github.com/mem0ai/mem0) (add / update / delete decisions against
  the closest existing notes) and [Letta/MemGPT](https://github.com/letta-ai/letta) (a small core profile in the
  prompt, everything else searched on demand with a local embedding model). Every change is logged and can be undone.
  Passwords, codes and card numbers are removed before anything is stored.
- **Safety rails.** Sending, deleting, shutting down and WhatsApp messages always ask first. Files are moved to the
  Recycle Bin, never hard-deleted. A guard stops the model from claiming it did something it didn't.
- **Background work.** Files are indexed and summarized while you're away, so "read the file X" answers instantly.

More detail in [docs/DESIGN_NOTES.md](docs/DESIGN_NOTES.md).

## Setup (Windows 10/11)

1. Install [Python 3.11+](https://www.python.org/downloads/) (tick "Add to PATH") and [Ollama](https://ollama.com).
2. Double-click **`install.bat`** (or `pip install -r requirements.txt`).
3. Double-click **`Aicha.bat`**. The first start downloads her model (`qwen3.5:4b`, about 3.3 GB), a small
   search model and her voice. Then she's ready; the hotkey is **Ctrl+Alt+A**.
4. Tell her your name: "call me Sam". Set your city in `config.json` for the weather.

Optional:
- **Gmail / Classroom / Calendar:** create a Google Cloud OAuth "Desktop app" client, save it as
  `credentials.json` in her folder and say "connect google". Your tokens stay on your laptop.
- **Phone:** see [docs/PHONE_SETUP.txt](docs/PHONE_SETUP.txt).
- **Add your own ability:** see [skills/README.md](skills/README.md).

Run modes: `python aicha.py` (window), `--console`, `--text` (keyboard only), `--handsfree`.

## Privacy

- The language model, speech recognition, voice and memory all run locally.
- Your data lives in plain files in her folder (`life.json`, `aicha_mind.json`, `journal/`, …). These files
  are in `.gitignore`, so they never end up in a repository.
- Internet is used only for what needs it: weather, news, web search, Gmail/Google, and (if you turn on phone
  notifications) the encrypted push relay of your phone's maker.

## Status and limits

This is a personal project, used daily by one person on one laptop. It's Windows-only. A 4B model running on a
CPU is the quality and speed ceiling: it's good at everyday tasks and slower on long answers. Wi-Fi and Bluetooth
can only open Settings (Windows restricts them).

## How she was made

Aicha is **vibe coded**, and I'm saying it plainly.

The vision, the concepts, the features, the rules she lives by and the way she should feel are mine. I decided what she
had to become, tested her every day on my own life, read her logs, found where she failed and sent her back to be
fixed, again and again. The code itself was written with **Claude** (Anthropic) as my AI pair programmer, under my
direction.

That's how I see building now: the idea, the judgement and the persistence are the human part. The typing can be shared.

## License

Copyright (c) 2026 Rayan Cherif. All rights reserved. The code is public to read and learn from, not to copy, host or resell. See [LICENSE](LICENSE).

Concept, design and direction by **Rayan Cherif**. Code written with Claude.
