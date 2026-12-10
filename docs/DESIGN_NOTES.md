AICHA V4 - research notes and what changed (2026-11-13)
========================================================

What I studied
- Mem0 (mem0ai/mem0, paper arXiv 2504.19413): two-phase memory. Extract atomic facts, then compare each one
  with the closest existing memories and let the LLM choose ADD / UPDATE / DELETE / NOOP. Keeps a change
  history. Known weak spots: ~15% of facts dropped at extraction, ~20% silent losses at update.
- Letta / MemGPT: the context window is RAM, memory is the disk. Core memory always in the prompt (with a size
  limit), archival memory searched by tool, conversation history searchable by tool. The agent edits its
  own memory with tools.
- Aurelio semantic-router: route requests by embedding similarity to example sentences instead of an LLM call.
- isair/jarvis (closest project to Aicha: local Ollama voice assistant): embedding memory search
  (nomic-embed-text), "memory digest" + "tool-result digest" for small models, secrets redacted before
  writing to disk, a fast small model for routing, a per-query tool router, a planner for multi-step requests.
- Embedding models for Ollama: nomic-embed-text (274 MB, English-first), embeddinggemma (~620 MB, best
  multilingual under 500M params), qwen3-embedding 0.6B (bigger). Picked embeddinggemma because he speaks
  English and French.

Adopted in V4
1. Meaning-based memory search (aicha_embed.py, embeddinggemma via Ollama, vectors cached in
   aicha_vectors.json). Falls back to word search if the model isn't there yet. Change with
   "embed_model" in config.json ("" turns it off).
2. Mem0-style learning (aicha_mind.py): after a conversation, the model sees the 8 closest notes with
   numbers and returns add / update n / delete n. One call per message instead of Mem0's two (CPU).
3. Change log + undo (aicha_mind_log.jsonl): "what did you just learn", "undo that memory".
4. Letta-style recall tool: the brain searches notes + past conversations by meaning before saying
   "I don't know". Also "what do you know about <X>".
5. Secrets redacted before saving (passwords, codes, card numbers, keys, link tokens).
6. Automatic backup at every start: memory_backup/<date>/ (memory, log, life, timetable, notes, history,
   journal). Last 7 kept. config.json and Google tokens are NOT copied.
7. Evening check-in at 21:30 (what got done, what's still open, how tomorrow starts; "yes" moves
   open items to tomorrow 9am). Quiet under do-not-disturb.
Earlier the same day (part of V4): command-shape gate, live "Now:" context, size-based history trim,
tool-result shortening, brain-dump organizer, duplicate-proof reminders, dynamic memory with a core profile.

Considered and NOT adopted (on purpose)
- Per-message tool router (isair/jarvis): changing the tool list every turn breaks Ollama's prompt cache;
  on this i5 CPU that means re-reading ~2,000 tokens per reply (20-40 s). The tool list stays fixed.
- A second "fast model" for routing: a second LLM in 8 GB RAM next to qwen3.5:4b would swap.
- Knowledge graph (Mem0g / isair): more moving parts than a few hundred notes need.

Not verified on the laptop yet
- embeddinggemma download and speed; how well qwen3.5:4b makes the add/update/delete decisions.
- Watch aicha.log for "(memory: ...)" and "(meaning search ...)" lines.
