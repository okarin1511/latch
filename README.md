<p align="center">
  <a href="https://okarin1511.github.io/latch/">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/logo-dark.svg">
    <img src="docs/logo-light.svg" alt="latch" width="240" height="72">
  </picture>
  </a>
</p>

<h3 align="center">Say a command, and a hook you wrote runs. No model in the loop.</h3>

<p align="center">
  <a href="https://github.com/okarin1511/latch/actions/workflows/ci.yml"><img src="https://github.com/okarin1511/latch/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue" alt="Apache-2.0"></a>
  <img src="https://img.shields.io/badge/platform-macOS-lightgrey" alt="macOS">
  <img src="https://img.shields.io/badge/python-3.9%2B-blue" alt="Python 3.9+">
  <a href="https://github.com/okarin1511/flintlang"><img src="https://img.shields.io/badge/written%20in-Flint-orange" alt="Written in Flint"></a>
  <img src="https://img.shields.io/badge/dependencies-none-brightgreen" alt="No dependencies">
  <img src="https://img.shields.io/badge/status-v0.1%2C%20early-orange" alt="v0.1, early">
</p>

<p align="center">
  <a href="https://okarin1511.github.io/latch/"><b>Website</b></a> &nbsp;|&nbsp;
  <a href="#quickstart"><b>Quickstart</b></a> &nbsp;|&nbsp;
  <a href="#hooks"><b>Hooks</b></a> &nbsp;|&nbsp;
  <a href="#feeding-it-real-speech"><b>Real speech</b></a> &nbsp;|&nbsp;
  <a href="#written-in-flint"><b>Flint</b></a> &nbsp;|&nbsp;
  <a href="integrations/skyfall/"><b>Skyfall</b></a> &nbsp;|&nbsp;
  <a href="#limits"><b>Limits</b></a> &nbsp;|&nbsp;
  <a href="CHANGELOG.md"><b>Changelog</b></a>
</p>

latch is a deterministic command layer between a voice agent and macOS. You register **hooks**:
named actions like "open an app", "set the volume to n" or "new note about ...". latch matches
transcript text onto them **while it's still being spoken**, and when one scores 0.8 or more it
latches. Nothing has to ask a model what "open saf" meant. A decision takes tens of microseconds,
gives the same answer every time, and you can watch it being made.

It's plain Python, run by [Flint](https://github.com/okarin1511/flintlang), my compiler that runs
Python at native speed with the same answers. latch is partly a stress test of Flint, so this README also reports how Flint held up.

<p align="center">
  <img src="docs/demo.svg" alt="latch listen ranking hooks while 'open safari' is spoken, then committing open_app with app=Safari" width="885">
</p>

![latch serve: the live decision view, committing open_app with app=Safari on "please open saf"](docs/serve.png)

## What it does

- **Hooks are plain JSON.** Shortcuts, shell, AppleScript, open-app and URL actions, with typed slots
  (`{n:int}`, `{app:appname}`, `{text:rest}`) that fill from what you say.
- **Matching is deterministic.** Token matching with prefix credit for the word still being spoken,
  one-edit typos, a small phonetic key and slot filling. Same text in, same ranking out.
- **It runs only what it's sure of.** Only the top hook, only at 0.8 or above, only when every slot is
  filled and nothing ties. Destructive hooks always ask y/N. Slot values are escaped for the action's
  kind, so spoken text can't break out into the shell.
- **You can see it decide.** `latch listen` in the terminal and `latch serve` in the browser show the
  candidates reordering, slots filling and the moment a hook commits.
- **It works with any agent.** Anything that prints transcript text can pipe it into `latch listen` or
  call `latch match --json`. [`integrations/skyfall/`](integrations/skyfall/) has it running as
  Skyfall's external rules tier.

## Demo

Two utterances, given to `latch listen` as they grow (the demo registry, with `--dry-run`):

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
half a number word isn't a number yet, and on "thirty" the slot fills and it commits. The note never
commits while it's being spoken: "ab" counts as the start of "about", not as the note's text, and
free text can keep growing until the utterance is final.

`latch match` gives the same ranking as a table, with the reason for each score:

```
$ bin/latch match "please open saf"
'please open saf' (partial)  [70 us, matcher native]
   score          hook             slots                    why
   0.825  COMMIT  open_app         app=Safari               please:filler open:exact saf>{app}:prefix
   0.400          downloads        -                        please:filler open:exact saf:extra [downloads]:missing
   0.260          quit_app         app=Safari               please:filler open:extra [quit]:missing saf>{app}:prefix
```

## Quickstart

```sh
uv tool install flintlang               # Flint, for the native matcher (optional: without it latch runs on python3)
git clone https://github.com/okarin1511/latch && cd latch
bin/latch demo                          # writes ~/.latch/commands.json with 11 harmless hooks
bin/latch match "open saf"              # ranked candidates, slots, and why
bin/latch run --dry-run "set volume to thirty"
bin/latch serve                         # http://127.0.0.1:8060/ - type and watch it decide
bin/latch listen --dry-run --final-lines   # type or dictate lines; Return ends an utterance
bin/latch mic --dry-run                 # speak: whisper.cpp on the mic, live view on :8060 (see Real speech)
```

There are no dependencies beyond Python 3.9+ and, for the native matcher, Flint (`flint` on PATH, or
`$FLINT` pointing at it). The demo hooks open and quit apps (quitting asks y/N first), change the volume, search the web,
make a note, open Downloads and say the time. Nothing deletes or sends.

| command | what it does |
| --- | --- |
| `latch match "<text>" [--final] [--json] [-k N]` | Ranks every hook. Without `--final` the last word may still be in progress and gets prefix credit. `-` reads one transcript per line from stdin. |
| `latch run "<text>" [--dry-run]` | Runs the top hook only if it commits (as a finished utterance). If two hooks tie at the top, it refuses. A destructive hook always asks y/N on stdin. |
| `latch check [-v]` | Says every phrase of every hook, with sample slot values, and checks it runs that hook: no tie, no other hook winning, no action slot a phrase leaves out. Also flags close calls, where another hook scores 0.8 or more on the same words. Exits 1 on an error. Run it after editing the registry or `latch sync`. |
| `latch listen [--dry-run] [--final-lines] [--serve ADDR] [--front APP]` | Follows a streaming transcript on stdin and shows the live decision. Runs a hook only when an utterance is final and its top hook commits. Destructive hooks confirm on the terminal, not stdin, and are refused when there's no terminal. |
| `latch mic [--dry-run] [--serve ADDR \| --no-serve] [--model PATH] [--whisper PATH] [-v] [-- WHISPER-ARGS]` | Starts whisper.cpp's `whisper-stream` on the microphone and follows its output exactly as `listen` does, with the live view running in the same process (default 127.0.0.1:8060). See [Feeding it real speech](#feeding-it-real-speech). |
| `latch serve [-addr 127.0.0.1:8060]` | The live view above. Type into it, or stream a transcript in with `latch listen --serve`. Binds 127.0.0.1 only, checks the Host header, never executes anything. |
| `latch demo [--force]` | Writes the demo registry. Won't overwrite an existing one without `--force`. |
| `latch sync [--dry-run] [--names-from FILE]` | Adds each of your macOS Shortcuts as a hook, with phrases from its name ("ExpenseUpdate" becomes "expense update"). |
| `latch bench` | The matcher benchmark (see [Written in Flint](#written-in-flint)). |

## Hooks

The registry lives at `~/.latch/commands.json` (or `./commands.json` when HOME isn't writable;
`$LATCH_REGISTRY` or `--registry PATH` overrides both). `latch serve` reloads it when it changes.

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

| field | meaning |
| --- | --- |
| `kind` | `shortcut` (`shortcuts run <action>`), `shell` (`/bin/sh -c`), `osascript`, `open_app` (`open -a`) or `url` (`open <url>`). |
| `phrases` | What you say. `{n:int}` takes digits or number words ("thirty five"). `{app:appname}` takes an installed app from /Applications, /System/Applications or ~/Applications, plus the `apps` aliases. `{text:rest}` takes the rest of the utterance and must come last. |
| `action` | `{name}` is replaced with the slot value, escaped for the kind: shell-quoted for `shell`, AppleScript-escaped for `osascript`, percent-encoded for `url`. |
| `destructive` | `true` means latch asks y/N before running it, every time. |
| `front` | Optional. `["Safari", "com.google.Chrome"]` scopes the hook to those frontmost apps (names or bundle ids), like a per-app entry in Skyfall's `keymap.json`. When a scoped and an unscoped hook tie, the scoped one wins. latch asks macOS which app is in front (`lsappinfo`, no permissions needed) only when some hook is scoped; `--front APP` overrides it. |

Before trusting a registry, run `bin/latch check`. For example, a synced Shortcut called "Open
Safari" ties with `open {app:appname}` on "open safari", so latch would refuse it every time:

```
$ bin/latch --registry tests/check.json check
ERROR shortcut.open_safari 'open safari': open_app and shortcut.open_safari tie at 1.000; refusing to guess
WARN  shortcut.open_safari 'run open safari': close call: open_app scores 0.800 on it too
ERROR volume_set           'max volume': commits, but the action can't be built: volume_set: slot(s) n not filled
WARN  night_mode           'night mode': close call: nite_light scores 0.900 on it too
WARN  nite_light           'nite mode': close call: night_mode scores 0.900 on it too
7 hooks, 10 phrases: 5 ok, 3 close calls, 2 errors
```

`"scan_apps": false` at the top level turns off the app scan, which keeps tests deterministic.
`latch sync` marks every hook it imports `destructive: true`, because a Shortcut can do anything;
flip that per hook once you know what it does.

<details>
<summary><b>How matching works</b></summary>

`matcher.py`. For every phrase of every hook:

1. Tokenize to lowercase ASCII words. The CLI first folds accents ("crème" becomes "creme"), and
   free-text slots keep your original spelling.
2. Compare every vocabulary word against every utterance token once per utterance: exact, prefix
   (only for the word still being spoken), edit distance 1 for words of 4+ letters (substitution,
   insert, delete or neighbour swap), or a small home-made phonetic key ("foto" ~ "photo", "nite" ~ "night").
3. A DP aligns phrase tokens to utterance tokens in order. Matches earn credit. Filler words ("please",
   "can you", "the") can be skipped for free. Any other skipped word costs 0.5 in the denominator. A
   phrase word with no match earns nothing. score = credit / (phrase weight + 0.5 × extra words),
   always in [0, 1].
4. Commit at 0.8, suggest at 0.5. A result that leaves a slot unfilled never commits, since its action
   would have a hole. Neither does a free-text slot before the utterance is final (shown as
   `{text}:rest(2)...`). While it's growing, free text can't start right after a phrase word that
   hasn't been said, and a lone half-spoken word only gets the least prefix credit, so "search for fl"
   is search text "fl", not "for fl". The "why" column is the DP path.

Phrases with no possible hit are skipped before the DP, which is most of them.

</details>

## Feeding it real speech

latch has no speech recognition of its own. `latch mic` runs whisper.cpp for you; anything else that
prints a transcript can be piped into `latch listen`.

**`latch mic`: one command.**

```sh
brew install whisper-cpp                # ships whisper-stream
mkdir -p ~/.latch/models && curl -L -o ~/.latch/models/ggml-base.en.bin \
  https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.en.bin
bin/latch mic --dry-run                 # speak, pause; open http://127.0.0.1:8060/ to watch
```

It starts `whisper-stream` on the default microphone, feeds its output through the same pipeline as
`latch listen`, and serves the live view from the same process, so it's one terminal. Drop
`--dry-run` to let committed hooks run. Ctrl-C stops both.

- **Finding whisper-stream:** `--whisper`, then `$LATCH_WHISPER`, then `whisper-stream` on PATH, then
  `~/whisper.cpp/build/bin`, a `whisper.cpp` checkout next to the latch checkout, and
  `~/src/whisper.cpp`. Without Homebrew, build it in a whisper.cpp checkout with
  `cmake -B build -DWHISPER_SDL2=ON && cmake --build build -j --config Release` (needs `brew install sdl2`).
- **Finding the model:** `--model`, then `$LATCH_WHISPER_MODEL`, then `models/ggml-base.en.bin` in the
  checkout whisper-stream was built in, then `~/.latch/models/ggml-base.en.bin`. If either is missing,
  latch says how to get it.
- **The live view** is on 127.0.0.1:8060 by default. `--serve 127.0.0.1:PORT` moves it, `--no-serve`
  turns it off. If the port is already taken by a `latch serve`, mic streams to that one instead.
- **whisper-stream's log** is hidden; `-v` shows it. Anything after `--` goes to whisper-stream, and
  wins over latch's defaults: `bin/latch mic -- --step 500 --length 5000`.
- **Microphone permission.** macOS asks the first time your terminal app uses the microphone. If
  whisper-stream can't open it, latch says so and where to allow it: System Settings > Privacy &
  Security > Microphone, turn on your terminal, then reopen the terminal. If it starts but never
  hears anything, check the same setting; a denied microphone can also just deliver silence.

**Why `--step 0 --length 3000`.** whisper-stream has two modes (details below), and latch only runs a
hook on a final utterance, so what matters for a command is how soon a final arrives and whether
the command arrives whole.

- The sliding window (`--step 500 --length 5000`) prints a partial every half second, which looks
  great in the live view, but it ends an utterance on a fixed clock, every 4.5 s, whatever you're
  saying. A command waits up to 4.5 s for its final, and one spoken across a window boundary is cut in
  two, and neither half commits.
- VAD mode (`--step 0`) checks the last 2 s of audio every 100 ms, and transcribes as soon as the last
  second has gone quiet compared to the rest. A short command is final roughly half a second to a
  second after you stop, plus under 0.2 s of inference for base.en on an M4 Pro, and it isn't split
  mid-command. The cost: no partials, so the live view updates once per command.
- `--length 3000` is how much audio each transcription takes. After it fires, VAD mode waits 2 s
  before it checks again, so a longer window would reach back into the previous command and transcribe
  it a second time ("open safari. mute"). 3 s holds a spoken command; a long dictated note can lose its
  start. For long free text, try `-- --length 5000`.

**macOS dictation: nothing to install.** Run `bin/latch listen --dry-run --final-lines`, start
dictation (the dictation key, or Fn twice), speak, press Return. Each line is one utterance; the
terminal only hands over whole lines, so you won't see partials this way.

**whisper-stream by hand.** `latch mic` is this pipe, with the defaults above:

```sh
whisper-stream -m models/ggml-base.en.bin --step 0 --length 3000 2>/dev/null \
  | bin/latch listen --dry-run --serve 127.0.0.1:8060    # with `bin/latch serve` in another terminal
```

With `listen --serve`, every partial and final also goes to a running `latch serve`, which pushes it
to the page; with the sliding window, the live view follows the speech word by word:

![latch serve following a whisper-stream transcript: holding new_note at 0.850 while the text is still growing](docs/stream.png)

<details>
<summary><b>The whisper-stream formats, and what serve accepts</b></summary>

I read whisper.cpp's `examples/stream/stream.cpp` for the exact output. It writes the transcript to
stdout and its logs to stderr, and calls `fflush(stdout)` after every piece of text, so it streams fine
through a pipe.

- `--step N` (sliding window, the default). Every step clears the line (`ESC[2K`, `\r`, 100 spaces,
  `ESC[2K`, `\r`) and prints the whole window's text again, with no newline. Every `length/step - 1`
  steps it prints a newline and starts a new window. Each rewrite is a partial, and the newline makes
  the line final.
- `--step 0` (VAD). Nothing comes out until you stop speaking. Then it prints a
  `### Transcription N START | t0 = ... ms | t1 = ... ms` block with one timestamped line per segment,
  and `### Transcription N END`. Each block is one final utterance.

latch drops whisper's `[Start speaking]` line, `[BLANK_AUDIO]` and other bracketed annotations, the
timestamps, and lines that are only a parenthetical like `(keyboard clicking)`.
`tests/fixtures/whisper_sliding.txt` and `whisper_vad.txt` are both formats, byte for byte as
stream.cpp prints them, generated from its printf calls by `tests/fixtures/make_whisper.py` with
made-up speech.

`listen --serve` posts each update to serve's `POST /api/transcript` as `{"text", "final", "front"}`;
serve ranks it and pushes it to the page over server-sent events (`GET /api/events`). The endpoint only
accepts `application/json`, so a web page can't post to it without a CORS preflight, which serve never
answers, and it refuses a cross-site `Origin`. serve still only displays. Running hooks stays with
`listen`, on final utterances only.

</details>

## Skyfall

I built latch with [Skyfall](https://github.com/PycKamil/skyfall) in mind: a local-first macOS
computer-use agent in Swift 6 that plans with an on-device Gemma model. Its README puts it plainly:
"Rules answer what they can before the model is asked." Every request goes through a cascade, and the
first tier is an instant layer with no model: a phrase grammar, per-app keystrokes from `keymap.json`,
an app index for `open ...`.

That tier is built into Skyfall (the grammar is Swift code, the keymap ships in the app bundle), so you
can't add your own deterministic actions to it. latch is that tier, outside the agent.
[`integrations/skyfall/`](integrations/skyfall/) is a working prototype: the latch side, the Swift
client Skyfall would call before its own rules, and a JSON contract shaped like Skyfall's decisions. I
haven't patched Skyfall itself.

## Written in Flint

- **`matcher.py` is entirely Flint's typed subset**: top-level functions over flat lists of
  str/int/float, with no classes, exceptions or None. `flint run matcher.py` compiles the whole file
  into one native binary.
- **`latch.py`** (JSON, subprocess, http.server) runs in Flint's hybrid mode, which is CPython, and
  compiles `matcher.rank` natively through `flintlang.jit`. The registry goes in as 15 flat typed
  lists, and a batch of utterances is scored in one native call.
- **`bin/latch`** runs `flint run latch.py`, or `python3 latch.py` when there's no Flint or
  `LATCH_CPYTHON=1` is set. The results are the same either way, and the tests check that.

From `FLINT_REPORT=1`: `matcher.rank` and everything it calls compile, for the one signature latch
uses. Every other function in `latch.py` with a loop falls back to Python for a real reason (`try`,
a global native code can't share, a function passed as a value, a `None` default, mixed types, a
generator around `os.read`). That's the split I wanted: the hot loop is native, the glue is Python.

### Benchmark

200 synthetic hooks (404 phrases) × 1000 noisy utterances (typos, fillers, cut-off words), on an Apple
M4 Pro on 24 Dec 2026, flintlang at 1e6ef1a. Every runtime prints the same checksum line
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

The native matcher is about 20× faster than the CPython 3.13 it runs inside, 15× faster than
CPython 3.15 and 32× faster than the system Python 3.9.

**The catches.** Each hybrid call converts the whole registry from Python to native lists, about
28 µs here even with nothing to score, which is more than half of a single-utterance call. `latch
serve` and `latch listen` score one partial at a time, so they can't batch it away. With the demo
registry a call takes 12 µs with empty text and 20 µs for "open saf", against 24 µs and 202 µs on
CPython, so I've left it. Flint has since added `flintlang.freeze()` for exactly this
([flintlang#8](https://github.com/okarin1511/flintlang/issues/8)); latch doesn't use it yet. Startup is
the other cost: `latch match` takes about 0.08 s under Flint against 0.05 s on CPython 3.13, and the
first run after Flint itself changes recompiles the matcher, which takes a few seconds.

Run them yourself: `bin/latch bench`, `LATCH_CPYTHON=1 bin/latch bench` (`PYTHON` picks the
interpreter), and `flint run matcher.py bench 200 10000` vs `python3 matcher.py bench 200 10000`.

## Tests

```sh
tests/run.sh        # needs flint on PATH or $FLINT
```

Every check runs under both `flint run` and `python3`. The two outputs must be identical, and must
match the golden files in `tests/expected/`.

<details>
<summary><b>What the 23 checks cover</b></summary>

- `tests/cases/*.case` through the whole-program build: ranking, prefix credit, fuzzy and phonetic
  matches, slot filling (including several slots in one phrase), free text on partial input, unicode,
  emoji, fullwidth letters, 20-digit numbers, tabs and empty input.
- `latch match --json` on 45 utterances against `tests/registry.json`, partial and final.
- `latch run --dry-run`: action rendering and escaping, including a shell-injection attempt, and a hook
  with an unfilled slot that must not commit.
- Destructive confirm, with a harmless `echo` probe hook: "n" or empty input must not run it; "y" must.
- `latch listen`: plain partials, `\r`-rewritten lines, JSON lines, both whisper-stream formats (from a
  file, and replayed live step by step), and a destructive hook with no terminal to confirm on.
- `latch mic`: a stand-in whisper-stream (`tests/fake_whisper.sh`, via `$LATCH_WHISPER`) replays both
  recorded sessions through the listen pipeline, so it runs without a microphone. Also the arguments
  it's given, the model found in its checkout, and the one-line errors for a microphone it can't open,
  a model it can't load and a missing model.
- `latch sync`: a fixed list of Shortcut names into phrases.
- `latch check`: seeded registry problems (a tie, an action slot a phrase can't fill, an app slot with
  no apps, near misses) are found, and the other test registries come out clean.
- `latch serve`: the same JSON under both, the page, a foreign Host header rejected, nothing but
  127.0.0.1 bound. Both whisper fixtures stream through `listen --serve`, and an `/api/events` listener
  must get every update, in order. The transcript endpoint must refuse text/plain, a cross-site Origin
  and a bad body.
- Hooks scoped to the frontmost app, through the native build and the CLI, including the
  scoped-beats-unscoped tie rule and name/bundle id lookup.
- The Skyfall adapter gives the same decisions under both, and the Swift client (compiled with `swiftc`
  when it's there) decodes them into the same steps.
- The benchmark checksum must match between native and CPython.
- `matcher_native` checks the CLI really ran the matcher natively, and `matcher_cpython` that the
  python3 side really didn't. Without them the results could come out identical even if one side had
  quietly run the other's way.

</details>

## Limits

- **Barely tried on a live microphone.** macOS dictation has been used live. `latch mic` has started
  and stopped cleanly against the real whisper-stream, but its defaults are reasoned from
  whisper-stream's source, not tuned on real speech yet. The tests replay recorded formats.
- **No speech recognition of its own.** `latch mic` runs whisper.cpp; otherwise pipe transcripts in.
- **macOS only.**
- **English only.** The filler and number words are English, and text that isn't Latin script reaches
  the matcher as separators, so a hook can't trigger on Japanese, for example.
- **The Skyfall integration is a prototype next to Skyfall**, not a patch to it
  ([what's not done](integrations/skyfall/README.md#not-done)).
- **No hook-editing UI.** The JSON file is the interface.
- **Slots are simple.** `{n:int}` takes up to 9 digits and no negative numbers ("-5" reads as 5), and
  `shortcut` hooks don't pass slot values to the Shortcut as input.
- **Matching recomputes the whole ranking on each update.** It's microseconds, so there's no caching
  across keystrokes.

## License

[Apache 2.0](LICENSE). Contributions welcome: see [CONTRIBUTING.md](CONTRIBUTING.md).
