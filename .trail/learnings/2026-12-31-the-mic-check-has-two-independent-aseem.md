---
title: "The mic check has two independent sources of non-determinism, and stopping the hooks from running only fixes one"
author: Aseem
date: 2026-12-31
branch: main
id: l-a4b634a2
scope: repo
status: active
src: agent
touches:
  - tests/run.sh
---

## Decided
Leave the check failing on a developer Mac for now and treat it as two problems, not one. It compares the flint run against the CPython run byte for byte, and separately against a stored golden, so the output has to be stable along both axes before it can pass anywhere. Written up as an issue rather than half-fixed.

## Tried and ruled out
Adding --dry-run to the two mic invocations that lacked it, then regenerating the golden. The diagnosis behind it holds: those invocations executed their matched hooks, one of which makes a note in Notes, Notes issues a fresh id per note, so the two runs printed different ids and could never agree. --dry-run fixes that, and locally every check then passed.

It still had to come out. A golden regenerated from a dry run on one Mac does not match CI, which replays 20 more decision lines than that machine did (`44,63d43`): how far the fixture gets before the stream ends depends on timing too, so a golden recorded anywhere is only valid there. A red CI on a public repo is worse than a check that fails for one developer.

Also ruled out: normalising the note id out of the compared output, the way the harness already rewrites temp paths. It turns the check green while still writing a note to Notes on every run, which is the worse half of the problem.

## Watch out
A green CI here is not evidence this check is sound. It passes on runners only because none of them can drive Notes, so the hook fails identically in both runs; the check was broken for anyone on a Mac the whole time it looked fine.

Separately, and this cost real time: a macOS job that GitHub never picks up ("The job was not acquired by Runner of type hosted", a capacity note about macOS arm64 queue times) is reported as `failure` in the run list with its job marked `cancelled`, which reads exactly like a test failure. Read the run's annotations before believing a red, and rerun it — the rerun here came back green with no code change.

## In the code:
- tests/run.sh, the two mic invocations that run without --dry-run
- Attempt e1d8379, reverted in 444e468 (green); issue https://github.com/okarin1511/latch/issues/1
- Run it: `FLINT=~/Documents/Hackerman/flintlang/.venv/bin/flint tests/run.sh`
