---
title: "A test that executes matched hooks can never pass, because the thing it creates gets a new id each run"
author: Aseem
date: 2026-12-31
branch: main
cost: { minutes: 188, tokens: 11490442 }
id: l-ecef951d
scope: repo
status: active
src: agent
touches:
  - tests/expected/mic.out
  - tests/run.sh
  - latch.py
  - tests/expected/listen.out
  - tests/listen_cr_eof.txt
  - tests/listen_eof.txt
  - tests/expected/sync_dry.out
  - tests/expected/sync_write.out
---

## Decided
The mic check compares the flint run's output against the CPython run's byte for byte. Two of its invocations omitted --dry-run, so the replayed utterances committed and their hooks ran for real. One of them makes a note in Notes, and Notes hands out a fresh id per note, so the two runs printed different ids and cmp reported a difference on every machine, forever. Adding --dry-run to those two fixed it: they only ever checked the arguments whisper-stream receives and which model is found in its checkout, neither of which needs execution.

Regenerating the golden was expected to make it longer, not shorter: a dry run prints the full streaming decision trace plus a "dry run: not executed" line per commit, where a real run printed the side effect. The check now pins more than it did.

## Tried and ruled out
Normalising the note id out of the output with sed, the way the harness already rewrites $out to OUT. It would make the check pass while still creating a note in Notes on every run, which is the worse half of the problem.

## Watch out
Any check that runs bin/latch without --dry-run executes the demo registry's hooks against the real machine. Before adding one, ask what the hook leaves behind and whether its output is stable across two runs. Anything that gets an id, a timestamp or a path from the OS is not. Test runs before this fix left stray notes titled from the fixture utterances ("the launch plan") in Notes.

Also: tests/run.sh --update rewrites every golden, not just the failing one. Check git status afterwards — here only mic.out changed, which is what confirmed nothing else had drifted.

## In the code:
- tests/run.sh, the two mic invocations around the `mic "$out/mic" -v -- --step 500 --length 5000` and `mic "$out/mw" -v --whisper ...` lines
- The hook involved: new_note, `osascript -e 'tell application "Notes" to make new note ...'`
- Run the suite: `FLINT=~/Documents/Hackerman/flintlang/.venv/bin/flint tests/run.sh` (24/24 after the fix)
