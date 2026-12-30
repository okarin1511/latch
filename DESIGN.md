# latch design

A deterministic command layer between voice agents and macOS, written in
[Flint](https://github.com/okarin1511/flintlang).

## Why

Voice and computer-use agents such as [Skyfall](https://github.com/PycKamil/skyfall) interpret free
speech with a model every time. Skyfall's README says *"Rules answer what they can before the model is
asked"*, but that rules tier lives inside the agent and the user can't extend it. latch moves it outside:
a registry of OS-side hooks (named, typed, deterministic actions) that streaming transcript text matches
onto, so common commands never reach a model. It also shows its matching decisions live while you speak.

Anything that produces transcript text can use it. latch does not do speech recognition; `latch mic`
runs whisper.cpp for that.

## Registry

JSON at `~/.latch/commands.json` (falls back to `./commands.json`).

- Hook kinds: `shortcut` (`shortcuts run <name>`), `shell`, `osascript`, `open_app`, `url`.
- Each hook has an `id`, `phrases` with optional typed slots (`{n:int}`, `{app:appname}`,
  `{text:rest}`), a `kind`, an `action` template, and `destructive`.
- Hooks can be scoped to the frontmost app.
- `latch sync` turns `shortcuts list` into suggested hooks, with phrases derived from the names.
- `latch check` says every phrase of every hook with sample slot values and requires it to run that
  hook: no tie, no other hook winning, no action slot left unfilled. Close calls (another hook also at
  0.8 or more) are warnings. Nothing executes.

## Matcher

The hot path, and the part that must compile natively in Flint's typed subset: pure functions over
lists, strings and ints, no dependencies.

- Token-level normalized matching against every hook phrase.
- Prefix credit for input that is still being spoken.
- Light fuzziness: edit distance of at most 1 per token, or a phonetic key.
- Slot filling: ints, known app names, trailing free text.
- Deterministic scores in `[0, 1]`. Commit at `0.8`, suggest at `0.5`. A result with an unfilled
  slot never commits.

OS integration (subprocesses for `shortcuts`, `osascript`, `open`) and the HTTP server run in Flint's
hybrid mode, in CPython.

## Interfaces

- `latch match`: ranked table with score, hook, slots and why each token matched.
- `latch run`: executes the top match at 0.8 or more; `--dry-run` prints it instead.
- `latch listen`: streaming transcript on stdin (partial lines, `\r`-rewritten lines, or JSON lines
  `{"text", "final"}`); executes only on a final line that commits.
- `latch mic`: runs whisper.cpp's `whisper-stream` on the microphone (VAD mode, `--step 0 --length 3000`)
  and follows its stdout through the same pipeline as `listen`, with `serve` in the same process.
  Finds the binary and model on its own (`$LATCH_WHISPER`, `$LATCH_WHISPER_MODEL`, PATH, common
  checkouts), and says in one line what's missing or why whisper-stream stopped.
- `latch serve`: localhost live view of the decision; display only, it never executes.
  `POST /api/transcript` accepts a stream from another process, pushed to the page on `/api/events`.
- `latch bench`: about 200 hooks by 1000 utterances, under `flint run` and `python3`.

## Safety

- Only the top match above the threshold executes.
- Destructive hooks always confirm on a terminal, and are refused without one.
- The demo registry is harmless: volume, opening apps, Notes.
- The server binds to 127.0.0.1 only.

## Correctness

Every test program must print exactly the same output under `flint run` and `python3`, including
slot filling and odd or non-ASCII input. A check makes sure the `python3` side really is plain CPython.

## Not in scope

- Speech recognition of its own: `latch mic` drives whisper.cpp as a subprocess, anything else pipes
  transcripts in.
- Platforms other than macOS.
- A hook editing UI: the JSON file is the interface.
