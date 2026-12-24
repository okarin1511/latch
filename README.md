# latch

latch is a deterministic command layer between a voice agent and macOS. You register hooks, which
are named actions like "open an app", "set the volume to n" or "new note about ...", and latch
matches transcript text onto them while it's still being spoken. When a hook scores 0.8 or more it
latches, and nothing has to ask a model what "open saf" meant. The matching takes tens of
microseconds and gives the same answer every time, and you can watch it decide.

It's written in [Flint](https://github.com/okarin1511/flintlang), my Python-syntax language that
compiles to C++. latch is partly a stress test of Flint, so this README reports how Flint held up.

![latch serve: the live decision view, committing open_app with app=Safari on "please open saf"](docs/serve.png)

## What it looks like

`latch listen` reads a streaming transcript on stdin and shows the decision after every partial
hypothesis. It only executes when an utterance is final and its top hook commits. This is the demo
registry with `--dry-run`, given two utterances as they grow:

```
$ printf '%s\n' se set 'set vol' 'set volume' 'set volume to' 'set volume to thir' 'set volume to thirty' '' \
    new 'new no' 'new note ab' 'new note about the' 'new note about the demo on friday' '' \
  | bin/latch listen --dry-run
  ... 'se'                         open_app 0.263 app=System Settings  |  quit_app 0.263  |  web_search 0.246
  ... 'set'                        volume_set 0.303  |  open_app 0.294  |  quit_app 0.294
  ... 'set vol'                    volume_set 0.500 maybe  |  volume_up 0.260  |  volume_down 0.260
  ... 'set volume'                 volume_set 0.606 maybe  |  volume_up 0.400  |  volume_down 0.400
  ... 'set volume to'              volume_set 0.697 maybe  |  volume_up 0.400  |  volume_down 0.400
  ... 'set volume to thir'         volume_set 0.605 maybe  |  volume_up 0.333  |  volume_down 0.333
  ... 'set volume to thirty'       volume_set 1.000 COMMIT n=30  |  volume_up 0.333  |  volume_down 0.333
final 'set volume to thirty'       volume_set 1.000 COMMIT n=30  |  volume_up 0.333  |  volume_down 0.333
  -> volume_set (1.000; n=30): osascript -e 'set volume output volume 30'
     dry run: not executed
  ... 'new'                        open_app 0.388 app=News  |  quit_app 0.388  |  new_note 0.250
  ... 'new no'                     new_note 0.412  |  open_app 0.240  |  quit_app 0.240
  ... 'new note ab'                new_note 0.650 maybe  |  open_app 0.283  |  quit_app 0.283
  ... 'new note about the'         new_note 0.850 maybe text=the  |  open_app 0.283  |  quit_app 0.283
  ... 'new note about the demo on friday' new_note 1.000 maybe text=the demo on friday  |  unmute 0.222  |  open_app 0.189
final 'new note about the demo on friday' new_note 1.000 COMMIT text=the demo on friday  |  web_search 0.255  |  unmute 0.222
  -> new_note (1.000; text=the demo on friday): osascript -e 'tell application "Notes" to make new note with properties {body:"the demo on friday"}'
     dry run: not executed
```

"se" could still be System Settings. By "set vol" it's the volume hook. It dips at "thir", because
half a number word isn't a number yet, and on "thirty" the slot fills and it commits. The note
never commits while it's being spoken: "ab" counts as the start of "about", not as the note's
text, and free text can keep growing until the utterance is final. `latch match` gives the same
ranking as a table, with the reason for each score:

```
$ bin/latch match "please open saf"
'please open saf' (partial)  [85 us, matcher native]
   score          hook             slots                    why
   0.825  COMMIT  open_app         app=Safari               please:filler open:exact saf>{app}:prefix
   0.400          downloads        -                        please:filler open:exact saf:extra [downloads]:missing
   0.260          quit_app         app=Safari               please:filler open:extra [quit]:missing saf>{app}:prefix
```

## Why

I've been looking at [Skyfall](https://github.com/PycKamil/skyfall), a local-first macOS
computer-use agent in Swift 6 that plans with an on-device Gemma 4 E2B model (2,284 stars when I
checked on 24 Dec 2026). Its README says it plainly: "Rules answer what they can before the model
is asked." Every request goes through a decision cascade. First comes an instant layer with no
model (a phrase grammar, per-app keystrokes from `keymap.json`, an app index for `open ...`). Then
comes one short router call to the model, then the route's own turn.

That instant layer is the part I care about. It's built into Skyfall: the grammar is Swift code,
and the keymap ships inside the app bundle. You can't easily add your own deterministic actions
to it. latch moves that tier outside the agent:

- **OS-side hooks mapped to commands.** Hooks are plain JSON entries: Shortcuts, shell, AppleScript,
  open-app and URL actions. Voice text latches onto them by a deterministic score, so a common
  command never needs a model to interpret it, and it can't be misread the way a model can misread it.
- **Decisions you can see.** `latch serve` and `latch listen` show the candidates reordering as the
  words arrive, the slots filling in, and the moment one hook crosses 0.8 and commits.

It doesn't care which agent you use. Anything that produces transcript text can pipe it into
`latch listen` or call `latch match --json`. The integration I care most about is latch as
Skyfall's external rules tier: Skyfall asks latch first and only goes to its own cascade when
nothing commits. [`integrations/skyfall/`](integrations/skyfall/) is a working prototype of that.
It has the latch side, the Swift client Skyfall would call before `cascadeRules`, and the JSON
contract, shaped like Skyfall's own decisions. I haven't patched Skyfall itself.

## Quickstart

```sh
git clone https://github.com/okarin1511/latch && cd latch
export FLINT=/path/to/flintlang/packages/flint/bin/flint   # or have `flint` on PATH; without it latch runs on plain python3
bin/latch demo                          # writes ~/.latch/commands.json with 11 harmless hooks
bin/latch match "open saf"              # ranked candidates, slots, and why
bin/latch run --dry-run "set volume to thirty"
bin/latch serve                         # http://127.0.0.1:8060/ - type and watch it decide
bin/latch listen --dry-run --final-lines   # type or dictate lines; Return ends an utterance
```

There are no dependencies beyond Python 3.9+ and, for the native matcher, Flint.

## Commands

| command | what it does |
| --- | --- |
| `latch match "<text>" [--final] [--json] [-k N]` | Ranks every hook. Without `--final` the last word may still be in progress and gets prefix credit. `-` reads one transcript per line from stdin. |
| `latch run "<text>" [--dry-run]` | Runs the top hook only if it commits (as a finished utterance). If two hooks tie at the top, it refuses. A destructive hook always asks y/N on stdin. |
| `latch listen [--dry-run] [--final-lines] [--serve ADDR] [--front APP]` | Follows a streaming transcript on stdin and shows the live decision. It only runs a hook when an utterance is final and its top hook commits. Destructive hooks confirm on the terminal, not stdin, and are refused when there's no terminal. `--serve 127.0.0.1:8060` also streams every update to that `latch serve`. |
| `latch serve [-addr 127.0.0.1:8060]` | The live view in the screenshot. You can type into it, or stream a transcript in with `latch listen --serve`. It binds 127.0.0.1 only (any other address is an error), checks the Host header, and never executes anything. |
| `latch demo [--force]` | Writes the demo registry. It won't overwrite an existing one unless you pass `--force`. |
| `latch sync [--dry-run] [--names-from FILE]` | Reads `shortcuts list` and adds each Shortcut as a hook, with phrases taken from its name ("ExpenseUpdate" becomes "expense update"). |
| `latch bench` | The matcher benchmark (see below). |

## Feeding it real speech

`latch listen` takes three input forms on stdin, and you can mix them:

- **Plain lines.** Each line is the current partial hypothesis of the utterance. A blank line, or the
  end of the stream, makes the last one final. With `--final-lines`, every line is a finished
  utterance instead.
- **Rewritten lines.** A `\r` means the recognizer is about to rewrite the line, so the text before
  it is a partial. Terminal escape codes are stripped. A line that has been flushed but not
  finished shows up straight away. This is how terminal recognizers print.
- **JSON lines.** `{"text": "open saf", "final": false}`. `is_final` works too.

There's no microphone code in latch. Some ways to get speech into it:

**macOS dictation.** Run `bin/latch listen --dry-run --final-lines` in Terminal, start dictation
(press the dictation key, or Fn twice), speak, and press Return. Each line you dictate is one
utterance. The terminal only hands over whole lines, so you won't see partials this way.

**whisper.cpp.** Its `whisper-stream` example transcribes the microphone continuously. I read its
source (`examples/stream/stream.cpp`) for the exact output. It writes the transcript to stdout and
its logs to stderr, and it calls `fflush(stdout)` after every piece of text, so it streams fine
through a pipe. It has two modes, and latch handles both without flags:

- `--step N` (sliding window, the default). Every step clears the line (`ESC[2K`, `\r`, 100 spaces,
  `ESC[2K`, `\r`) and prints the whole window's text again, with no newline. Every
  `length/step - 1` steps it prints a newline and starts a new window. Each rewrite is a partial, and
  the newline makes the line final: once latch sees a `\r` rewrite, a newline ends the utterance.
- `--step 0` (VAD). Nothing comes out until you stop speaking. Then it prints a
  `### Transcription N START | t0 = ... ms | t1 = ... ms` block with one timestamped line per
  segment, and `### Transcription N END`. Each block is one final utterance.

latch drops whisper's `[Start speaking]` line, `[BLANK_AUDIO]` and other bracketed annotations,
the timestamps, and lines that are only a parenthetical like `(keyboard clicking)`.

```sh
# in a whisper.cpp checkout: cmake -B build -DWHISPER_SDL2=ON && cmake --build build -j
./build/bin/whisper-stream -m models/ggml-base.en.bin --step 500 --length 5000 2>/dev/null \
  | /path/to/latch/bin/latch listen --dry-run
```

`tests/fixtures/whisper_sliding.txt` and `whisper_vad.txt` are both formats, byte for byte as
stream.cpp prints them (generated from its printf calls by `tests/fixtures/make_whisper.py`, with
made-up speech). I haven't run it against a live microphone yet. Leave `--dry-run` on until you
trust your registry. Anything else that prints partial transcripts can be wrapped the same way. A
recognizer with a JSON API can print one `{"text": ..., "final": ...}` object per update.

**Watching it in the live view.** Start `bin/latch serve`, open http://127.0.0.1:8060/, and add
`--serve 127.0.0.1:8060` to `listen`:

```sh
./build/bin/whisper-stream -m models/ggml-base.en.bin --step 500 --length 5000 2>/dev/null \
  | /path/to/latch/bin/latch listen --dry-run --serve 127.0.0.1:8060
```

listen posts every partial and final to serve's `POST /api/transcript` as
`{"text", "final", "front"}`. serve ranks each one and pushes it to the page over server-sent
events (`GET /api/events`), so the view follows the speech word by word. Here it is mid-sentence,
replaying `tests/fixtures/whisper_sliding.txt`:

![latch serve following a whisper-stream transcript: holding new_note at 0.850 while the text is still growing](docs/stream.png)

serve still only displays. The transcript endpoint only accepts `application/json`, so a web page
can't post to it without a CORS preflight, which serve never answers, and it refuses a cross-site
`Origin`. Running the hooks stays with `listen`, on final utterances only.

## Hooks

The registry lives at `~/.latch/commands.json`. If HOME isn't writable it falls back to
`./commands.json`. `$LATCH_REGISTRY` or `--registry PATH` overrides both. I went with HOME because
the registry belongs to you, not to the checkout. `latch serve` reloads it when the file changes.

```json
{
  "apps": {"chrome": "Google Chrome", "vs code": "Visual Studio Code"},
  "hooks": [
    {"id": "volume_set", "kind": "osascript", "action": "set volume output volume {n}",
     "destructive": false, "phrases": ["set volume to {n:int}", "volume {n:int}"]},
    {"id": "new_note", "kind": "osascript", "destructive": false,
     "action": "tell application \"Notes\" to make new note with properties {body:\"{text}\"}",
     "phrases": ["new note about {text:rest}", "take a note {text:rest}"]},
    {"id": "quit_app", "kind": "osascript", "action": "tell application \"{app}\" to quit",
     "destructive": true, "phrases": ["quit {app:appname}", "close {app:appname}"]}
  ]
}
```

- `kind` is one of `shortcut` (`shortcuts run <action>`), `shell` (`/bin/sh -c`), `osascript`,
  `open_app` (`open -a`) or `url` (`open <url>`).
- Slots in phrases: `{n:int}` takes digits or number words ("thirty five"). `{app:appname}` takes
  an installed app from /Applications, /System/Applications or ~/Applications, plus the `apps`
  aliases. `{text:rest}` takes the rest of the utterance and must come last.
- `{name}` in `action` is replaced with the slot value, escaped for the kind: shell-quoted for
  `shell`, AppleScript-string-escaped for `osascript`, percent-encoded for `url`. Spoken text can't
  break out into the shell.
- `destructive: true` means latch asks y/N before running it, every time.
- `"front": ["Safari", "com.google.Chrome"]` scopes a hook to those frontmost apps (names or
  bundle ids; a name also matches its bundle id), like a per-app entry in Skyfall's `keymap.json`.
  Without `front` a hook applies everywhere, and when both kinds tie, the scoped one wins. latch
  asks macOS which app is in front (`lsappinfo`, no permissions needed, only when some hook is
  scoped); `--front APP` on `match`, `run` and `listen` overrides it.
- `"scan_apps": false` turns off the app scan, which keeps tests deterministic.
- `latch sync` marks every hook it imports `destructive: true`, because a Shortcut can do
  anything. Flip that per hook once you know what it does.

## How matching works

`matcher.py`. For every phrase of every hook:

1. Tokenize to lowercase ASCII words. The CLI first folds accents ("crème" becomes "creme"), and
   free-text slots keep your original spelling.
2. Compare every vocabulary word against every utterance token once per utterance: exact,
   prefix (only for the word still being spoken), edit distance 1 for words of 4+ letters
   (substitution, insert, delete or neighbour swap), or a small home-made phonetic key
   ("foto" ~ "photo", "nite" ~ "night").
3. A DP aligns phrase tokens to utterance tokens in order. Matches earn credit. Filler words
   ("please", "can you", "the") can be skipped for free. Any other skipped word costs 0.5 in the
   denominator. A phrase word with no match earns nothing.
   score = credit / (phrase weight + 0.5 × extra words), always in [0, 1].
4. Commit at 0.8, suggest at 0.5. A result that leaves a slot unfilled never commits, since its
   action would have a hole. Neither does a free-text slot before the utterance is final (shown
   as `{text}:rest(2)...`), and while it's growing, free text can't start right after a phrase
   word that hasn't been said, and a lone half-spoken word only gets the least prefix credit. So
   "search for fl" is search text "fl", not "for fl". The "why" column is the DP path.

Phrases with no possible hit are skipped before the DP, which is most of them.

## Written in Flint

- `matcher.py` is entirely in Flint's typed subset: top-level functions over flat lists of
  str/int/float, with no classes, exceptions or None. `flint run matcher.py` compiles the whole
  file into one native binary. The test-case and benchmark drivers live in the same file because
  Flint's whole-program mode still can't import a local module.
- `latch.py` (JSON, subprocess, http.server) runs in Flint's hybrid mode, which is CPython. It
  compiles `matcher.rank` natively through `flintlang.jit`. The registry goes in as 15 flat typed
  lists, and a batch of utterances is scored in one native call.
- `bin/latch` runs `flint run latch.py`. If `$FLINT` isn't set or `flint` isn't on PATH, or
  `LATCH_CPYTHON=1` is set, it runs `python3 latch.py` with no Flint at all. Results are the same
  either way; the tests check that.

What ran natively, from `FLINT_REPORT=1`: `matcher.rank` and everything it calls compile, for the
one argument signature latch uses. In `latch.py`, Flint also tries every top-level function with a
loop, and each falls back to Python for a real reason: `try/except` (`load_registry`,
`shortcut_names`, and `app_table` through `installed_apps`), a global that native code can't share
(`fold` reads a dict, `parse_phrase` a compiled regex), a function passed as a value (`render`,
`matcher_runtime`), a `None` default (`fmt_table`), mixed types (`listen_line`) and a generator
around `os.read` (`hypotheses`). That's the split I wanted: the hot loop is native and the glue is
Python. The report used to call those globals "not defined"; Flint now names the real reason
([flintlang#7](https://github.com/okarin1511/flintlang/issues/7), fixed the same day).

### Benchmark

200 synthetic hooks (404 phrases) × 1000 noisy utterances (typos, fillers, cut-off words), on an
Apple M4 Pro on 24 Dec 2026, flintlang at 1e6ef1a. Every runtime prints the same checksum line
(`commits=943 hook_checksum=42233742 score_sum=957.466339`).

| runtime | utterances/s | per utterance |
| --- | ---: | ---: |
| Flint whole program (`flint build matcher.py`, 10k utterances in 0.20 s, startup included) | ~50,000 | ~20 µs mean |
| Flint hybrid `latch bench`, batch (one native call for all 1000) | 49,117 | 20.4 µs mean |
| Flint hybrid `latch bench`, one native call per utterance | 22,068 | 43.1 µs median |
| CPython 3.13.18 (the interpreter Flint ran on), batch | 2,459 | 406.7 µs mean |
| CPython 3.13.18, per call | 2,394 | 370.1 µs median |
| CPython 3.15.3, batch | 3,291 | 303.9 µs mean |
| CPython 3.15.3, per call | 3,243 | 273.1 µs median |
| CPython 3.9.6 (macOS system python), batch | 1,537 | 650.5 µs mean |
| CPython 3.9.6, per call | 1,492 | 596.9 µs median |

So the native matcher is about 20× faster than the same CPython 3.13 it runs inside, 15× faster
than CPython 3.15 and 32× faster than the system Python 3.9.

The per-call row shows the catch. Each hybrid call converts the whole registry from Python to
native lists, about 28 µs here even with nothing to score, which is more than half of a
single-utterance call. Batching avoids it. `latch serve` and `latch listen` can't batch, because
they score one keystroke or partial at a time, and Flint has no way yet to keep the registry
native between calls ([flintlang#8](https://github.com/okarin1511/flintlang/issues/8)). I measured
what it costs with the demo registry (11 hooks plus 101 installed apps, 1,129 list elements): a
call takes 12 µs with empty text and 20 µs for "open saf", against 24 µs and 202 µs on CPython.
It's microseconds per keystroke, so I've left it.

Startup is the other cost. `latch match` takes about 0.08 s under Flint against 0.05 s on plain
CPython 3.13. It was 0.11 s until Flint stopped re-checking, on every start, the latch.py
functions it already knew couldn't compile
([flintlang#9](https://github.com/okarin1511/flintlang/issues/9), also fixed the same day). The
first run after Flint itself changes still recompiles the matcher, which takes a few seconds.

Run them yourself: `bin/latch bench`, `LATCH_CPYTHON=1 bin/latch bench` (set `PYTHON` to pick the
interpreter), and `flint run matcher.py bench 200 10000` vs `python3 matcher.py bench 200 10000`.

## Tests

`tests/run.sh` (needs `$FLINT`). Each check runs under both `flint run` and `python3`. The two
outputs must be identical, and they must match the golden files in `tests/expected/`.

- `tests/cases/*.case` go through the whole-program native build: ranking, prefix credit, fuzzy
  and phonetic matches, slot filling (including several slots in one phrase), free text on partial
  input ("new note ab" reads "ab" as the start of "about"), plus unicode, emoji, fullwidth letters,
  20-digit numbers, tabs and empty input.
- `latch match --json` runs on 45 utterances against `tests/registry.json`, both partial and final.
- `latch run --dry-run` checks action rendering and escaping, including a shell-injection attempt,
  and that a hook with an unfilled slot doesn't commit.
- The destructive-confirm check uses a harmless `echo` probe hook. "n" or empty input must not
  run it; "y" must.
- `latch listen` gets plain partials, `\r`-rewritten lines, JSON lines, both whisper-stream formats
  (from a file, and replayed live step by step), and a destructive hook with no terminal to
  confirm on (it must not run).
- `latch sync` turns a fixed list of Shortcut names into phrases.
- `latch serve` answers the same JSON under both, serves the page, rejects a foreign Host header and
  refuses to bind anything but 127.0.0.1. Both whisper fixtures stream through `listen --serve`, and
  an `/api/events` listener must get every update listen showed, in order. The transcript endpoint
  must refuse text/plain, a cross-site Origin and a bad body.
- Hooks scoped to the frontmost app go through the native build (`tests/cases/front.case`) and the
  CLI (`tests/front.json`), including the scoped-beats-unscoped tie rule and name/bundle id lookup.
- The Skyfall adapter gives the same decisions under both, and the Swift client
  (`integrations/skyfall/swift/LatchTier.swift`, compiled with `swiftc` when it's there) decodes
  them into the same steps.
- The benchmark checksum must match between native and CPython.
- `matcher_native` checks that the CLI really ran the matcher natively, and `matcher_cpython` that
  the python3 side really didn't. Without them the results would come out identical even if
  one side had quietly run the other's way.

## Limits

- No microphone or speech recognition of its own. Pipe transcripts in.
- The Skyfall integration is a prototype next to Skyfall, not a patch to it
  ([integrations/skyfall](integrations/skyfall/README.md#not-done)).
- macOS only.
- No hook-editing UI. The JSON file is the interface.
- English only: the filler and number words are English. Text that isn't Latin script reaches the
  matcher as separators, so a hook can't trigger on Japanese, for example.
- Matching recomputes the whole ranking on each update. It's microseconds, so I didn't build
  caching across keystrokes.
- `{n:int}` takes up to 9 digits and has no negative numbers ("-5" reads as 5).
- `shortcut` hooks don't pass slot values to the Shortcut as input.
