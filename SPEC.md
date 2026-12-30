# latch — spec and requirements (v0)

A deterministic command layer between voice agents and macOS, **written in Flint** as a deliberate stress test of the language. The deliverable is equally the working tool and an honest report on how Flint held up.

## Why this exists

Voice/computer-use agents like [Skyfall](https://github.com/PycKamil/skyfall) (local-first macOS agent, Swift 6, on-device Gemma, 2.2k stars) interpret free speech with a model every time. Skyfall's own README says *"Rules answer what they can before the model is asked"* — but that rules tier lives inside the agent and isn't user-extensible. latch externalizes it: a registry of OS-side hooks (named, typed, deterministic actions) that streaming transcript text matches onto **fast**, so common commands never reach model interpretation — and it shows its matching decisions in real time while you speak. Agent-agnostic: anything that produces transcript text can use it (v0 takes typed/piped text; mic integration is explicitly out of scope).

Two product ideas this must demonstrate:
1. **OS-side hooks mapped to commands** — voice latches onto pre-registered deterministic actions → faster, far less misinterpretation.
2. **Realtime decision visibility** — a live view showing candidates reordering, slots filling, and the commit moment as text streams in.

## Written in Flint — this is non-negotiable

Flint is Aseem's language: Python syntax compiled to native C++. The typed subset compiles whole; everything else runs hybrid in CPython with per-function native JIT.

- Binary (verified working): `flint` from https://github.com/okarin1511/flintlang (in a checkout: `packages/flint/bin/flint`) — `flint run app.py`, `flint build`, `flint emit` (shows generated C++).
- **Read the language reference FIRST**: `packages/flint/src/flintlang/FLINT.md` in flintlang.
- Flint's own test convention: a program must print the same under `flint run` as under `python3`.
- Architecture rule: the **hot path (the matcher) must sit in Flint's typed subset** so it compiles natively — pure functions over lists/strings/ints, no exotic objects. OS integration (subprocess to `shortcuts`/`osascript`/`open`) and the HTTP server may use hybrid/CPython fallback; exercising hybrid mode is part of the test.
- Where Flint genuinely can't do something, don't fight it — note it for the report.

## v0 scope

### 1. Registry
- JSON at `~/.latch/commands.json` (fall back to `./commands.json` if HOME write is awkward; document the choice).
- Hook kinds: `shortcut` (runs `shortcuts run <name>`), `shell`, `osascript`, `open_app`, `url`.
- Each hook: `id`, `phrases` (trigger utterances with optional typed slots: `{n:int}`, `{app:appname}`, `{text:rest}`), `kind`, `action` template, `destructive: bool`.
- `latch sync` ingests `shortcuts list` (the macOS CLI) into suggested hooks — phrases derived from shortcut names.

### 2. Matcher — the Flint showcase
- Input: partial or full transcript text. Score **every** hook phrase incrementally:
  - token-level normalized matching,
  - prefix credit for partial (still-being-spoken) input,
  - light fuzzy: edit distance ≤ 1 per token **or** a simple self-implemented phonetic key — **no external deps**,
  - slot filling: ints, known app names, trailing free text.
- Deterministic scores in `[0,1]`. Commit threshold `0.8`, suggest threshold `0.5`.
- Must be pure typed-subset functions so Flint compiles the loop natively.

### 3. CLI
- `latch match "<text>"` — ranked table: score, hook id, filled slots, and *why* (which tokens matched how).
- `latch run "<text>"` — execute the top match if ≥ 0.8; `--dry-run` prints what it would run; destructive hooks always confirm on stdin (y/N).
- `latch serve [-addr 127.0.0.1:8060]` — the live decision view (below).
- `latch demo` — seeds a demo registry (~10 harmless hooks: open apps, volume via osascript, "new note about {text}", etc.).
- `latch bench` — benchmark (below).

### 4. Live decision view (`latch serve`)
- Localhost page, dark, minimal, **dependency-free** inline HTML/JS.
- A text box streams each keystroke to the server (a fetch per input event is fine); the server returns the current ranking.
- UI: candidates reordering live with score bars, slots filling in, and a visible **COMMIT** moment when a hook crosses 0.8.
- The serve UI never executes anything — display only. This is the "watch the AI decide while you speak" demo, driven by typing in v0; README points at piping real transcripts in.

### 5. Benchmark (`latch bench`)
- ~200 synthetic hooks × ~1000 utterances through the matcher; print utterances/sec and median per-utterance latency.
- Run it BOTH ways — `flint run` and `python3` — and put both numbers in the README. This is the headline "how good is Flint" datapoint.

### 6. Tests
- Programs under `tests/` whose output must be identical under `flint run` and `python3`: exact same ranking on a fixed registry + utterance set, including slot-fill and unicode/odd input. All must pass.

### 7. README.md
- Aseem's plain first-person voice. What it is; the Skyfall context (link the repo, note their rules-before-model cascade, propose future integration as their external rules tier); quickstart (`latch demo` → `latch serve`); honest v0 limits; a **"Written in Flint"** section with the real benchmark numbers.

## Safety requirements
- `latch run` executes only the top match above threshold.
- Destructive hooks always confirm on stdin.
- Demo-registry actions must be harmless (volume, open apps, Notes — nothing that deletes or sends).
- Server binds 127.0.0.1 only.

## Repo conventions
- git init, branch `main`, sensible `.gitignore`, ONE commit: `latch v0: deterministic command layer for voice agents, written in Flint`.
- **No Co-Authored-By or any AI attribution lines in commits** (standing rule for all of Aseem's repos).
- Local only — no GitHub repo, no push.

## Out of scope for v0 (say so in the README, don't build)
- Microphone / speech recognition (pipe transcripts in instead).
- Skyfall code integration (proposed as future work only).
- Non-macOS platforms.
- Hook editing UI (JSON file is the interface).

## Required final report (as important as the code)
- **The Flint verdict**: what compiled whole vs fell back to hybrid, and why (per function if `flint emit`/logs show it).
- Bench numbers, flint vs CPython, honestly presented.
- Concrete language pain points, and anything that silently behaved differently from Python.
- File tree, test results, and what was consciously left out.

## v0.1 (after v0)

- `latch listen`: streaming transcript on stdin (plain partial lines, `\r`-rewritten lines as
  terminal recognizers print them, JSON lines `{"text", "final"}`); live decision in the terminal;
  executes only on final + commit; destructive hooks confirm on /dev/tty and are refused without one.
- A result with an unfilled slot never commits.
- `latch sync` splits CamelCase names; `--names-from FILE` for offline use and tests.
- Tests for serve, listen and sync; a check that the python3 side really is plain CPython.
- The repo now lives on GitHub (private) and commits are small and pushed as they land.

## v0.2

- `latch check`: every phrase of every hook is said with sample slot values and must run that hook
  (no tie, no other hook winning, no action slot left unfilled); close calls (another hook >= 0.8)
  are warnings. Nothing executes. A test with seeded registry problems.
