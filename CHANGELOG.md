# Changelog

## v0.1.0 (2026-12-30)

The first release. latch is a deterministic command layer between a voice agent and macOS: hooks
you write in JSON, matched while the transcript is still being spoken, run only when one is sure.

### Commands

- `latch match`: ranks every hook for a (partial) transcript, with the reason for each score.
  `--json` for agents.
- `latch run`: runs the top hook only if it scores 0.8 or more, every slot is filled and nothing ties.
  Destructive hooks always ask y/N.
- `latch listen`: follows a streaming transcript on stdin (plain partial lines, `\r`-rewritten lines,
  JSON lines, and both whisper-stream output formats) and runs hooks only on a final utterance.
  `--serve` streams every update to the live view.
- `latch mic`: one command for live voice. Finds and runs whisper.cpp's `whisper-stream` (VAD mode,
  `--step 0 --length 3000`), follows it through the listen pipeline, and serves the live view from the
  same process. One-line errors for a missing binary or model and for a microphone it can't open.
- `latch serve`: the live decision view on 127.0.0.1, display only. Type into it, or stream into it.
- `latch check`: says every phrase of every hook and checks it runs that hook: ties, unfillable
  action slots and close calls.
- `latch sync`: imports your macOS Shortcuts as hooks, with phrases from their names.
- `latch demo`, `latch bench`.

### Matching

- Token matching with prefix credit for the word still being spoken, one-edit typos, a phonetic key,
  filler words, and typed slots (`{n:int}`, `{app:appname}`, `{text:rest}`).
- A hook with an unfilled slot never commits, and free text never commits before the utterance is final.
- Hooks can be scoped to the frontmost app.

### Integrations

- A Skyfall rules-tier prototype in `integrations/skyfall/`: the latch side, a Swift client, and a
  JSON contract shaped like Skyfall's decisions.

### Flint

- `matcher.py` is entirely Flint's typed subset and compiles natively; `latch.py` runs in Flint's
  hybrid mode. About 20 µs to rank an utterance against 200 hooks, 20x faster than CPython 3.13.
  Without Flint, latch runs on plain python3 with the same output.

### Known limits

- Barely tried on a live microphone; `latch mic`'s defaults are reasoned from whisper-stream's
  source, not tuned on real speech yet.
- macOS and English only. No hook-editing UI.
