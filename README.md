# latch

latch is a deterministic command layer that sits between a voice agent and macOS. You register
hooks: named actions like "open an app", "set the volume to n", "new note about ...". Transcript text
gets matched onto them as it streams in. If a hook scores 0.8 or more, it latches. Nothing has to
ask a model what "open saf" meant.

It's v0. Input is text you type or pipe in, and there's no microphone.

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
- **Decisions you can see.** `latch serve` shows the candidates reordering on every keystroke, the
  slots filling in, and the moment one hook crosses 0.8 and commits.

It doesn't care which agent you use. Anything that produces transcript text can call
`latch match --json`. The integration I'd like to try next is latch as Skyfall's external rules
tier: Skyfall asks latch first and only goes to its router when nothing commits. I haven't
written any Skyfall integration yet.

## Quickstart

```sh
export FLINT=/path/to/flint/bin/flint   # or have `flint` on PATH; without it latch runs on plain python3
bin/latch demo                          # writes ~/.latch/commands.json with 11 harmless hooks
bin/latch match "open saf"              # ranked candidates, slots, and why
bin/latch run --dry-run "set volume to thirty"
bin/latch serve                         # http://127.0.0.1:8060/ - type and watch it decide
```

```
$ bin/latch match "please open saf"
'please open saf' (partial)  [60 us, matcher native]
   score          hook             slots                    why
   0.825  COMMIT  open_app         app=Safari               please:filler open:exact saf>{app}:prefix
   0.400          downloads        -                        please:filler open:exact saf:extra [downloads]:missing
   0.260          quit_app         app=Safari               please:filler open:extra [quit]:missing saf>{app}:prefix
```

Commands:

| command | what it does |
| --- | --- |
| `latch match "<text>" [--final] [--json] [-k N]` | Ranks every hook. Without `--final` the last word may still be in progress and gets prefix credit. `-` reads one transcript per line from stdin. |
| `latch run "<text>" [--dry-run]` | Runs the top hook only if it scores at least 0.8 (as a finished utterance). If two hooks tie at the top, it refuses. A destructive hook always asks y/N on stdin. |
| `latch listen [--dry-run] [--final-lines]` | Follows a streaming transcript on stdin and shows the live decision. It only runs a hook when an utterance is final and its top hook commits. Destructive hooks confirm on the terminal, not stdin. |
| `latch serve [-addr 127.0.0.1:8060]` | The live view. It binds 127.0.0.1 only (any other address is an error), checks the Host header, and never executes anything. |
| `latch demo [--force]` | Writes the demo registry. It won't overwrite an existing one unless you pass `--force`. |
| `latch sync [--dry-run] [--names-from FILE]` | Reads `shortcuts list` and adds each Shortcut as a hook, with phrases taken from its name ("ExpenseUpdate" becomes "expense update"). |
| `latch bench` | The matcher benchmark (see below). |

To feed it real transcripts, pipe them in with one partial transcript per line, the way streaming
STT emits them. For example: `your-stt --partials | bin/latch match - --json`.

## Registry

The registry lives at `~/.latch/commands.json`. If HOME isn't writable it falls back to
`./commands.json`. `$LATCH_REGISTRY` or `--registry PATH` overrides both. I went with HOME because
the registry belongs to you, not to the checkout.

```json
{
  "apps": {"chrome": "Google Chrome", "vs code": "Visual Studio Code"},
  "hooks": [
    {"id": "volume_set", "kind": "osascript", "action": "set volume output volume {n}",
     "destructive": false, "phrases": ["set volume to {n:int}", "volume {n:int}"]}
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
   action would have a hole. The "why" column is the DP path.

Phrases with no possible hit are skipped before the DP, which is most of them.

## Written in Flint

latch is written in [Flint](https://github.com/okarin1511/flintlang), my Python-syntax language
that compiles to C++. Part of the point was to stress-test it.

- `matcher.py` is entirely in Flint's typed subset: top-level functions over flat lists of
  str/int/float, with no classes, exceptions or None. `flint run matcher.py` compiles the whole
  file into one native binary. The test-case and benchmark drivers live in the same file because
  Flint's whole-program mode can't import a local module.
- `latch.py` (JSON, subprocess, http.server) runs in Flint's hybrid mode, which is CPython. It
  compiles `matcher.rank` natively through `flintlang.jit`. The registry goes in as 19 flat typed
  lists, and a batch of utterances is scored in one native call.
- `bin/latch` runs `flint run latch.py`. If `$FLINT` isn't set or `flint` isn't on PATH, it runs
  `python3 latch.py`. Results are the same either way; tests check that.

Benchmark: 200 synthetic hooks (404 phrases) × 1000 noisy utterances (typos, fillers, cut-off
words), on an Apple-silicon Mac on 24 Dec 2026. Every runtime prints the same checksum line
(`commits=943 hook_checksum=42049345 score_sum=958.528839`).

| runtime | utterances/s | per utterance |
| --- | ---: | ---: |
| Flint whole program (`flint build matcher.py`, 10k utterances) | ~47,000 | ~21 µs mean |
| Flint hybrid `latch bench`, batch (one native call for all 1000) | 46,560 | 21.5 µs mean |
| Flint hybrid `latch bench`, one native call per utterance | 22,355 | 42.4 µs median |
| CPython 3.15.3 `latch bench`, batch | 3,180 | 314.5 µs mean |
| CPython 3.15.3 `latch bench`, per call | 2,668 | 298.5 µs median |
| CPython 3.9.6 (macOS system python), batch | 1,519 | 658.2 µs mean |
| CPython 3.9.6, per call | 1,500 | 598.2 µs median |

So the native matcher runs about 15× faster than CPython 3.15 and 30× faster than the system
Python 3.9. The per-call row shows the catch: each hybrid call converts the whole registry
from Python to native lists, about 26 µs here even with nothing to score. That's more than half of
a single-utterance call. Batching avoids it. A long-running process like `latch serve` could avoid
it too if the registry could stay native between calls, which Flint can't do yet.

Startup used to be the other catch: a `latch match` process took about 0.23 s under Flint against
0.05 s on python3. Flint now runs hybrid mode in the same interpreter instead of starting a second
one, and it's about 0.08 s against 0.06 s. The first run after Flint itself changes still
recompiles the matcher, which takes a few seconds. The decision itself takes 60–140 µs.

Run them yourself: `bin/latch bench`, `LATCH_CPYTHON=1 bin/latch bench`, and
`flint run matcher.py bench 200 10000` vs `python3 matcher.py bench 200 10000`.

## Tests

`tests/run.sh` (needs `$FLINT`). Each check runs under both `flint run` and `python3`. The two
outputs must be identical, and they must match the golden files in `tests/expected/`.

- `tests/cases/basic.case` and `odd.case` go through the whole-program native build: ranking,
  prefix credit, fuzzy and phonetic matches, slot filling, plus unicode, emoji, fullwidth letters,
  20-digit numbers, tabs and empty input.
- `latch match --json` runs on 45 utterances against `tests/registry.json`, both partial and final.
- `latch serve` answers the same JSON under both, serves the page, rejects a foreign Host header and
  refuses to bind anything but 127.0.0.1.
- `latch run --dry-run` checks action rendering and escaping, including a shell-injection attempt.
- The destructive-confirm check uses a harmless `echo` probe hook. "n" or empty input must not
  run it; "y" must.
- The benchmark checksum must match between native and CPython.
- `matcher_native` checks that the CLI really ran the matcher natively. Without this check the
  results would come out identical even if the matcher had quietly fallen back to Python.

## v0 limits

- No microphone or speech recognition. Pipe transcripts in.
- No Skyfall integration. The external rules tier is a proposal only.
- macOS only.
- No hook-editing UI. The JSON file is the interface.
- English only: the filler and number words are English. Text that isn't Latin script reaches the
  matcher as separators, so a hook can't trigger on Japanese, for example.
- Matching recomputes the whole ranking on each update. It's microseconds, so I didn't build
  caching across keystrokes.
- A `{text:rest}` slot commits as soon as one word of text is there. `serve` only displays, and
  `run` treats its input as finished, so that's fine for now. An agent streaming partials should
  wait for end of utterance before it calls `run`.
- `{n:int}` takes up to 9 digits and has no negative numbers ("-5" reads as 5).
- `shortcut` hooks don't pass slot values to the Shortcut as input.
