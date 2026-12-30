# Contributing

Thanks for helping. latch is small and has one maintainer, so a short issue first saves us both time.

- **Bugs:** use the [bug report form](https://github.com/okarin1511/latch/issues/new?template=bug_report.yml).
  The most useful thing is the registry entry, the transcript text, and what `bin/latch match --json`
  printed against what you expected.
- **Security:** latch runs commands on your Mac. If you find a way for transcript text to run
  something it shouldn't (escaping out of a slot, a hook running without its confirm, the live view
  executing anything), report it privately through
  [a security advisory](https://github.com/okarin1511/latch/security/advisories/new), not in a public issue.
- **Larger changes** (a new hook kind, a new slot type, changes to scoring): open a feature request
  and agree on it before writing code.

## Setup

macOS, Python 3.9+, and [Flint](https://github.com/okarin1511/flintlang) for the native matcher and
the tests. Flint builds against a Python with development headers; `uv tool install` gives it one
(macOS's own `/usr/bin/python3` has none). `swiftc`, if you have it, also checks the Skyfall client.

```sh
uv tool install flintlang        # puts flint on PATH; or set FLINT to packages/flint/bin/flint in a checkout
tests/run.sh                     # every check runs under flint and python3; all must pass
```

## The rules for a change

- **Same answer under Flint and CPython.** Every check in `tests/run.sh` runs both ways and compares
  the outputs byte for byte, then against the golden files in `tests/expected/`. If a change is meant
  to alter output, regenerate them with `tests/run.sh --update` and say why in the pull request.
- **The matcher stays in Flint's typed subset.** `matcher.py` is top-level functions over flat lists of
  `str`/`int`/`float`: no classes, exceptions or `None`. `matcher_native` in the tests fails if it stops
  compiling natively.
- **Safety doesn't regress.** Only the top match above 0.8 runs, destructive hooks always confirm,
  slot values are escaped for their kind, `latch serve` binds 127.0.0.1 and never executes. A change
  near any of these needs a test that shows it still holds.
- **No new dependencies.** latch uses the standard library only.

## Pull requests

One change per pull request, linked to its issue, with the test that covers it and nothing unrelated.
Run `tests/run.sh` before opening it.
