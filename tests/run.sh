#!/bin/sh
# latch tests. Every program here must print the same under `flint run` and python3, and the same as
# the golden output in tests/expected/. `tests/run.sh --update` rewrites the golden files from python3.
#   1. matcher.py case drivers   (flint compiles the whole program natively)
#   2. latch match --json        (flint runs latch.py hybrid; matcher.rank is jit-compiled)
#   3. latch run --dry-run       (rendering + escaping of actions)
#   4. destructive confirm       (a harmless probe hook: declined must not run, accepted must)
#      latch check             (every hook phrase runs its own hook; seeded registry problems)
#   5. latch listen            (streaming transcript in, decisions out; dry run + refused destructive)
#      latch mic               (a stand-in whisper-stream feeding the same pipeline; its errors)
#   6. latch serve             (API answers, page, Host guard, 127.0.0.1 only; streamed transcripts)
#      Skyfall adapter         (same decisions under both; the Swift side decodes them)
#   7. bench checksum            (same ranking on 300 synthetic utterances, whole-native vs python3)
cd "$(dirname "$0")/.." || exit 2
FLINT="${FLINT:-$(command -v flint)}"
[ -n "$FLINT" ] || { echo "set FLINT to the flint binary"; exit 2; }
export FLINT
# The direct `flint run` calls below need a Python with Python.h to build natively; pick one the way
# bin/latch does (macOS's own python3 has no headers).
if [ -z "$FLINT_PYTHON" ]; then
  for py in python3 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
    if command -v "$py" >/dev/null 2>&1 && "$py" -c 'import os, sys, sysconfig; sys.exit(not os.path.exists(os.path.join(sysconfig.get_paths()["include"], "Python.h")))' 2>/dev/null; then
      FLINT_PYTHON="$(command -v "$py")"; export FLINT_PYTHON; break
    fi
  done
fi
PY="${PYTHON:-python3}"
out="$(mktemp -d)"
trap 'rm -rf "$out"' EXIT
update=0; [ "$1" = "--update" ] && update=1
mkdir -p tests/expected
fail=0; n=0

check() {  # name, flint output file, python output file
  n=$((n + 1))
  if ! cmp -s "$2" "$3"; then
    echo "FAIL $1: flint and python3 differ"; diff "$2" "$3" | head -20; fail=$((fail + 1)); return
  fi
  if [ $update = 1 ]; then cp "$3" "tests/expected/$1.out"; echo "updated $1"; return; fi
  if ! cmp -s "$3" "tests/expected/$1.out"; then
    echo "FAIL $1: differs from tests/expected/$1.out"; diff "tests/expected/$1.out" "$3" | head -20; fail=$((fail + 1)); return
  fi
  echo "ok   $1 ($(wc -l < "$3" | tr -d ' ') lines identical)"
}

for c in tests/cases/*.case; do
  name="case_$(basename "$c" .case)"
  "$FLINT" run matcher.py case < "$c" > "$out/$name.flint" 2>&1
  "$PY" matcher.py case < "$c" > "$out/$name.py" 2>&1
  check "$name" "$out/$name.flint" "$out/$name.py"
done

R=tests/registry.json
for mode in partial final; do
  flag=""; [ $mode = final ] && flag="--final"
  bin/latch --registry $R match - --json $flag < tests/utterances.txt > "$out/m.flint" 2>&1
  LATCH_CPYTHON=1 PYTHON="$PY" bin/latch --registry $R match - --json $flag < tests/utterances.txt > "$out/m.py" 2>&1
  check "match_$mode" "$out/m.flint" "$out/m.py"
done

: > "$out/r.flint"; : > "$out/r.py"
while IFS= read -r line; do
  bin/latch --registry $R run --dry-run "$line" >> "$out/r.flint" 2>&1; echo "exit $?" >> "$out/r.flint"
  LATCH_CPYTHON=1 bin/latch --registry $R run --dry-run "$line" >> "$out/r.py" 2>&1; echo "exit $?" >> "$out/r.py"
done < tests/run_cases.txt
check run_dry "$out/r.flint" "$out/r.py"

# a hook that scores >= 0.8 with a slot left unfilled must not commit (its action would have a hole)
: > "$out/h.flint"; : > "$out/h.py"
for line in "park notes on desktop 2 left side" "park notes on desktop two" "park notes on desktop left side"; do
  bin/latch --registry tests/holes.json run --dry-run "$line" >> "$out/h.flint" 2>&1; echo "exit $?" >> "$out/h.flint"
  LATCH_CPYTHON=1 bin/latch --registry tests/holes.json run --dry-run "$line" >> "$out/h.py" 2>&1; echo "exit $?" >> "$out/h.py"
done
check run_holes "$out/h.flint" "$out/h.py"

# hooks scoped to the frontmost app: per-app hooks, a fallback for every app, bundle id <-> name
: > "$out/f.flint"; : > "$out/f.py"
for front in Safari com.google.Chrome Terminal TextEdit Xcode; do
  for line in "new tab" "build it"; do
    bin/latch --registry tests/front.json run --dry-run --front "$front" "$line" >> "$out/f.flint" 2>&1; echo "exit $?" >> "$out/f.flint"
    LATCH_CPYTHON=1 bin/latch --registry tests/front.json run --dry-run --front "$front" "$line" >> "$out/f.py" 2>&1; echo "exit $?" >> "$out/f.py"
  done
done
bin/latch --registry tests/front.json match --no-timing --front Terminal "new tab" >> "$out/f.flint" 2>&1
LATCH_CPYTHON=1 bin/latch --registry tests/front.json match --no-timing --front Terminal "new tab" >> "$out/f.py" 2>&1
check run_front "$out/f.flint" "$out/f.py"

for ans in n y ""; do
  echo "$ans" | bin/latch --registry $R run "run the probe answer=$ans" >> "$out/c.flint" 2>&1; echo "exit $?" >> "$out/c.flint"
  echo "$ans" | LATCH_CPYTHON=1 bin/latch --registry $R run "run the probe answer=$ans" >> "$out/c.py" 2>&1; echo "exit $?" >> "$out/c.py"
done
check confirm "$out/c.flint" "$out/c.py"

# listen: a growing transcript (plain partials, blank line = final, JSON lines), \r-rewritten
# partials, a destructive hook with no terminal to confirm on (must not run), and streams that end
# without a newline, plain and \r-rewritten (the pending utterance is final either way).
for t in "listen.txt --dry-run" "listen_cr.txt --dry-run --final-lines" "listen_exec.txt --no-tty" "listen_eof.txt --dry-run" "listen_cr_eof.txt --dry-run"; do
  set -- $t; f=$1; shift
  bin/latch --registry $R listen "$@" < "tests/$f" >> "$out/l.flint" 2>&1; echo "exit $?" >> "$out/l.flint"
  LATCH_CPYTHON=1 bin/latch --registry $R listen "$@" < "tests/$f" >> "$out/l.py" 2>&1; echo "exit $?" >> "$out/l.py"
done
check listen "$out/l.flint" "$out/l.py"

# whisper.cpp's whisper-stream, recorded from its source (tests/fixtures/make_whisper.py): the
# sliding-window and VAD formats from a file, and the sliding one replayed live, step by step.
for f in whisper_sliding whisper_vad; do
  bin/latch --registry $R listen --dry-run < tests/fixtures/$f.txt >> "$out/w.flint" 2>&1
  LATCH_CPYTHON=1 bin/latch --registry $R listen --dry-run < tests/fixtures/$f.txt >> "$out/w.py" 2>&1
done
"$PY" tests/feed.py tests/fixtures/whisper_sliding.txt | bin/latch --registry $R listen --dry-run >> "$out/w.flint" 2>&1
"$PY" tests/feed.py tests/fixtures/whisper_sliding.txt | LATCH_CPYTHON=1 bin/latch --registry $R listen --dry-run >> "$out/w.py" 2>&1
check listen_whisper "$out/w.flint" "$out/w.py"

# mic: whisper-stream started as a subprocess, its output through the listen pipeline. A stand-in
# (tests/fake_whisper.sh) replays the recorded sessions, so no microphone is needed. Also: the
# arguments it gets, the model found in the checkout it lives in, and one-line errors for a microphone
# it can't open, a model it can't load and a model that isn't there.
mic() {  # output file, then latch mic arguments
  o=$1; shift
  bin/latch --registry $R mic --no-serve "$@" >> "$o.flint" 2>&1; echo "exit $?" >> "$o.flint"
  LATCH_CPYTHON=1 bin/latch --registry $R mic --no-serve "$@" >> "$o.py" 2>&1; echo "exit $?" >> "$o.py"
}
: > "$out/mic.flint"; : > "$out/mic.py"
for f in whisper_vad whisper_sliding; do
  LATCH_WHISPER=tests/fake_whisper.sh LATCH_WHISPER_MODEL=tests/fixtures/ggml-fake.bin \
    FAKE_WHISPER_FIXTURE=tests/fixtures/$f.txt mic "$out/mic" --dry-run
done
# --dry-run: these two check the arguments and the model, not execution. Without it the replayed
# utterances run their hooks for real, and "new note about ..." makes a note whose id differs between
# the flint and CPython runs, so the check can never pass.
LATCH_WHISPER=tests/fake_whisper.sh LATCH_WHISPER_MODEL=tests/fixtures/ggml-fake.bin mic "$out/mic" --dry-run -v -- --step 500 --length 5000
mkdir -p "$out/wc/build/bin" "$out/wc/models"; cp tests/fake_whisper.sh "$out/wc/build/bin/whisper-stream"
: > "$out/wc/models/ggml-base.en.bin"
: > "$out/mw.flint"; : > "$out/mw.py"
mic "$out/mw" --dry-run -v --whisper "$out/wc/build/bin/whisper-stream"
sed "s|$out|OUT|g" "$out/mw.flint" >> "$out/mic.flint"; sed "s|$out|OUT|g" "$out/mw.py" >> "$out/mic.py"
for broken in mic model; do
  LATCH_WHISPER=tests/fake_whisper.sh LATCH_WHISPER_MODEL=tests/fixtures/ggml-fake.bin TERM_PROGRAM=Apple_Terminal \
    FAKE_WHISPER_FAIL=$broken mic "$out/mic" --dry-run
done
LATCH_WHISPER=tests/fake_whisper.sh mic "$out/mic" --model tests/fixtures/no-such-model.bin
check mic "$out/mic.flint" "$out/mic.py"

# sync: Shortcut names (CamelCase, accents, emoji) become spoken phrases
bin/latch --registry $R sync --dry-run --names-from tests/shortcuts.txt > "$out/s.flint" 2>&1
LATCH_CPYTHON=1 bin/latch --registry $R sync --dry-run --names-from tests/shortcuts.txt > "$out/s.py" 2>&1
check sync_dry "$out/s.flint" "$out/s.py"

# sync's write path, into a registry that doesn't exist yet: the file it writes, check on that file (no
# ties: a Shortcut that sounds like one already added is skipped), a second sync adding nothing, a
# names file that isn't there, and a registry whose hand-written hook already says "expense update".
latch_py() { LATCH_CPYTHON=1 bin/latch "$@"; }
sync_write() {  # output file, registry, latch command
  "$3" --registry "$2" sync --names-from tests/shortcuts.txt >> "$1" 2>&1; echo "exit $?" >> "$1"
  cat "$2" >> "$1"
  "$PY" -c 'import collections, json, sys
owners = collections.Counter(p for h in json.load(open(sys.argv[1]))["hooks"] for p in h["phrases"])
print("phrases shared by two hooks:", sum(1 for n in owners.values() if n > 1))' "$2" >> "$1"
  "$3" --registry "$2" check >> "$1" 2>&1; echo "exit $?" >> "$1"
  "$3" --registry "$2" sync --names-from tests/shortcuts.txt >> "$1" 2>&1; echo "exit $?" >> "$1"
  "$3" --registry "$2" sync --names-from "$out/no-such-names.txt" >> "$1" 2>&1; echo "exit $?" >> "$1"
  echo '{"hooks": [{"id": "expenses", "kind": "open_app", "action": "Numbers", "phrases": ["expense update"]}]}' > "$2.seeded"
  "$3" --registry "$2.seeded" sync --dry-run --names-from tests/shortcuts.txt >> "$1" 2>&1; echo "exit $?" >> "$1"
}
: > "$out/sw.flint"; : > "$out/sw.py"
sync_write "$out/sw.flint" "$out/synced-flint.json" bin/latch
sync_write "$out/sw.py" "$out/synced-py.json" latch_py
sed -i.bak "s|$out/synced-[a-z]*.json|OUT/synced.json|g; s|$out|OUT|g" "$out/sw.flint" "$out/sw.py"
check sync_write "$out/sw.flint" "$out/sw.py"

# check: every hook phrase, said with sample slot values, must run that hook and no other. Seeded
# problems (a tie, an action slot one phrase can't fill, an app slot with no apps, a near miss), and
# the other test registries, which must come out clean (a scoped hook beating "*" is not a near miss).
: > "$out/ck.flint"; : > "$out/ck.py"
for reg in tests/check.json tests/check_noapps.json $R tests/front.json; do
  bin/latch --registry $reg check >> "$out/ck.flint" 2>&1; echo "exit $?" >> "$out/ck.flint"
  LATCH_CPYTHON=1 bin/latch --registry $reg check >> "$out/ck.py" 2>&1; echo "exit $?" >> "$out/ck.py"
done
check check "$out/ck.flint" "$out/ck.py"

# serve: the JSON API, the page, the Host-header guard, and the refusal to bind anything but 127.0.0.1
"$PY" tests/serve_check.py 18460 $R > "$out/v.flint" 2>&1
LATCH_CPYTHON=1 "$PY" tests/serve_check.py 18460 $R > "$out/v.py" 2>&1
check serve "$out/v.flint" "$out/v.py"

# Skyfall adapter: the same decisions under both (timings dropped), and, when swiftc is around, the
# Swift side decodes them into the same steps.
norm='import json,sys
for l in sys.stdin:
    d=json.loads(l)
    if d.get("decision"): d["decision"].pop("timings")
    print(json.dumps(d, ensure_ascii=False, sort_keys=True))'
"$FLINT" run integrations/skyfall/latch_skyfall.py --registry $R decide - < tests/skyfall_tasks.txt 2>&1 | "$PY" -c "$norm" > "$out/k.flint"
LATCH_CPYTHON=1 "$PY" integrations/skyfall/latch_skyfall.py --registry $R decide - < tests/skyfall_tasks.txt 2>&1 | "$PY" -c "$norm" > "$out/k.py"
"$FLINT" run integrations/skyfall/latch_skyfall.py --registry tests/front.json decide - < tests/skyfall_front.txt 2>&1 | "$PY" -c "$norm" >> "$out/k.flint"
LATCH_CPYTHON=1 "$PY" integrations/skyfall/latch_skyfall.py --registry tests/front.json decide - < tests/skyfall_front.txt 2>&1 | "$PY" -c "$norm" >> "$out/k.py"
check skyfall_adapter "$out/k.flint" "$out/k.py"
if command -v swiftc >/dev/null 2>&1; then
  mkdir -p "$out/sw" && cp tests/skyfall_decode.swift "$out/sw/main.swift"
  if swiftc integrations/skyfall/swift/LatchTier.swift "$out/sw/main.swift" -o "$out/sw/decode" 2> "$out/sw/err"; then
    "$out/sw/decode" < "$out/k.flint" > "$out/s1"; "$out/sw/decode" < "$out/k.py" > "$out/s2"
    check skyfall_swift "$out/s1" "$out/s2"
  else
    echo "FAIL skyfall_swift: LatchTier.swift does not compile"; head -5 "$out/sw/err"; fail=$((fail + 1)); n=$((n + 1))
  fi
fi

# streaming into serve: both whisper-stream fixtures go through listen --serve, and an /api/events
# listener must see every update listen showed, in order; plus the transcript endpoint's guards
: > "$out/e.flint"; : > "$out/e.py"
for f in whisper_sliding whisper_vad; do
  "$PY" tests/stream_check.py 18465 $R tests/fixtures/$f.txt >> "$out/e.flint" 2>&1
  LATCH_CPYTHON=1 "$PY" tests/stream_check.py 18465 $R tests/fixtures/$f.txt >> "$out/e.py" 2>&1
done
check serve_stream "$out/e.flint" "$out/e.py"

"$FLINT" run matcher.py bench 50 300 > "$out/b.flint" 2>&1
"$PY" matcher.py bench 50 300 > "$out/b.py" 2>&1
check bench_checksum "$out/b.flint" "$out/b.py"

# The CLI results above would be identical even if the matcher silently ran in Python, so also check
# that under flint it really ran native for every call.
n=$((n + 1))
how="$(FLINT_REPORT=1 bin/latch --registry $R match - --final < tests/utterances.txt 2>&1 >/dev/null | grep 'matcher.rank')"
case "$how" in
  *"-> native") echo "ok   matcher_native (${how##*-> })" ;;
  *) echo "FAIL matcher_native: $how"; fail=$((fail + 1)) ;;
esac

# ...and that the python3 side really was plain CPython, even when $PYTHON can import flintlang.
n=$((n + 1))
how="$(LATCH_CPYTHON=1 PYTHON="${FLINT_PYTHON:-$PY}" bin/latch --registry $R match --final "open safari" | head -1)"
case "$how" in
  *"matcher cpython"*) echo "ok   matcher_cpython" ;;
  *) echo "FAIL matcher_cpython: $how"; fail=$((fail + 1)) ;;
esac

[ -e /tmp/latch-pwned ] && { echo "FAIL: a slot value was executed by the shell"; fail=$((fail + 1)); }
echo "$((n - fail))/$n passed"
[ $fail = 0 ]
