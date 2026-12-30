"""latch: a deterministic command layer between voice agents and macOS.

  latch match "<text>" [--final] [--json] [-k N]   rank hooks for a (partial) transcript; "-" reads lines from stdin
  latch run "<text>" [--dry-run]                    execute the top hook if it scores >= 0.8
  latch check [-v]                                  check every hook phrase runs its own hook
  latch listen [--dry-run] [--serve ADDR]           follow a streaming transcript on stdin, run hooks on final
  latch mic [--dry-run] [--no-serve]                listen on the microphone through whisper.cpp's whisper-stream
  latch serve [-addr 127.0.0.1:8060]                live decision view (display only, never executes)
  latch demo [--force]                              write a demo registry of harmless hooks
  latch sync [--dry-run]                            add your macOS Shortcuts as suggested hooks
  latch bench [--hooks 200] [--utts 1000]           matcher benchmark

The registry is ~/.latch/commands.json (or $LATCH_REGISTRY, or --registry PATH). This file is the
CPython side (JSON, subprocess, HTTP); the matcher in matcher.py is Flint's typed subset and is
compiled natively through flintlang.jit when latch runs under `flint run`.
"""
import argparse
import atexit
import collections
import errno
import json
import os
import plistlib
import re
import shlex
import shutil
import statistics
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import matcher

flint_jit = jit_report = None  # plain python3: the matcher runs as ordinary Python
if not os.environ.get("LATCH_CPYTHON"):  # LATCH_CPYTHON=1 means plain CPython even where flintlang is importable
    try:
        from flintlang import jit as flint_jit, jit_report
    except ImportError:
        pass

RANK = flint_jit(matcher.rank) if flint_jit else matcher.rank

KINDS = ("shortcut", "shell", "osascript", "open_app", "url")
SLOT_TYPES = ("int", "appname", "rest")
SLOT_RE = re.compile(r"\{([^{}]*)\}")
APP_DIRS = ("/Applications", "/Applications/Utilities", "/System/Applications",
            "/System/Applications/Utilities", os.path.expanduser("~/Applications"))
VENDORS = ("Google ", "Microsoft ", "Adobe ", "JetBrains ")
FOLD = {"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-",
        " ": " ", "ß": "ss", "æ": "ae", "Æ": "AE", "œ": "oe", "Œ": "OE",
        "ø": "o", "Ø": "O", "ł": "l", "Ł": "L", "đ": "d", "Đ": "D"}
HTML_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui.html")


class LatchError(Exception):
    pass


if os.environ.get("FLINT_REPORT") == "1" and jit_report:
    @atexit.register
    def _report():
        for (mod, name, sig), how in sorted(jit_report().items()):
            sys.stderr.write(f"flint jit: {mod}.{name}({', '.join(sig)}) -> {how}\n")


def matcher_runtime():
    """'native', 'python: <why>' or 'cpython' for the matcher's rank(), from what actually ran."""
    if not jit_report:
        return "cpython (not running under flint)"
    hows = [how for (mod, name, sig), how in jit_report().items() if name == "rank"]
    return hows[-1] if hows else "python (rank() never got a native signature)"


# ---------------------------------------------------------------- registry

def default_registry_path():
    """$LATCH_REGISTRY, else ~/.latch/commands.json, else ./commands.json when HOME isn't writable."""
    env = os.environ.get("LATCH_REGISTRY")
    if env:
        return env
    home = os.path.expanduser("~/.latch")
    if os.path.isdir(home) or os.access(os.path.expanduser("~"), os.W_OK):
        return os.path.join(home, "commands.json")
    return os.path.abspath("commands.json")


def parse_phrase(phrase):
    """Slots of one phrase as [(name, type)], validated."""
    slots = []
    for m in SLOT_RE.finditer(phrase):
        name, _, typ = m.group(1).partition(":")
        name, typ = name.strip(), (typ.strip() or "rest")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise LatchError(f"bad slot name {{{m.group(1)}}} in {phrase!r}")
        if typ not in SLOT_TYPES:
            raise LatchError(f"slot {{{m.group(1)}}} in {phrase!r}: type must be one of {', '.join(SLOT_TYPES)}")
        slots.append((name, typ))
    if any(t == "rest" for _, t in slots[:-1]):
        raise LatchError(f"{phrase!r}: a rest slot must be the last thing in the phrase")
    if not matcher.tokenize(fold(SLOT_RE.sub(" ", phrase))[0])[0]:
        raise LatchError(f"{phrase!r} needs at least one literal word")
    return slots


def load_registry(path):
    try:
        with open(path) as f:
            reg = json.load(f)
    except FileNotFoundError:
        raise LatchError(f"no registry at {path} - run `latch demo` to create one") from None
    except (OSError, json.JSONDecodeError) as e:
        raise LatchError(f"cannot read {path}: {e}") from None
    hooks = reg.get("hooks") if isinstance(reg, dict) else None
    if not isinstance(hooks, list) or not hooks:
        raise LatchError(f"{path}: expected {{\"hooks\": [...]}} with at least one hook")
    seen = set()
    for i, h in enumerate(hooks):
        where = f"{path}: hook #{i + 1}"
        if not isinstance(h, dict):
            raise LatchError(f"{where} is not an object")
        hid = h.get("id")
        if not isinstance(hid, str) or not hid:
            raise LatchError(f"{where}: missing id")
        if hid in seen:
            raise LatchError(f"{where}: duplicate id {hid!r}")
        seen.add(hid)
        if h.get("kind") not in KINDS:
            raise LatchError(f"{where} ({hid}): kind must be one of {', '.join(KINDS)}")
        if not isinstance(h.get("action"), str) or not h["action"]:
            raise LatchError(f"{where} ({hid}): missing action")
        if not isinstance(h.get("destructive"), bool):
            raise LatchError(f"{where} ({hid}): destructive must be true or false")
        phrases = h.get("phrases")
        if not isinstance(phrases, list) or not phrases or not all(isinstance(p, str) for p in phrases):
            raise LatchError(f"{where} ({hid}): phrases must be a non-empty list of strings")
        front = h.get("front")
        if front is not None and (not isinstance(front, list) or not front
                                  or not all(isinstance(x, str) and x.strip() for x in front)):
            raise LatchError(f"{where} ({hid}): front must be a non-empty list of app names or bundle ids")
        h["_front"] = {x.strip().lower() for x in front} if front else None
        h["_slots"] = {}
        for p in phrases:
            for name, typ in parse_phrase(p):
                if h["_slots"].get(name, typ) != typ:
                    raise LatchError(f"{where} ({hid}): slot {name} has two types")
                h["_slots"][name] = typ
    aliases = reg.get("apps", {})
    if not isinstance(aliases, dict):
        raise LatchError(f"{path}: apps must be an object of alias -> app name")
    return hooks, aliases, reg.get("scan_apps", True) is not False


def app_info(name):
    """(path, bundle id) of an installed app by name, or (None, None)."""
    for d in APP_DIRS:
        path = os.path.join(d, name + ".app")
        try:
            with open(os.path.join(path, "Contents", "Info.plist"), "rb") as f:
                return path, str(plistlib.load(f).get("CFBundleIdentifier", "")) or None
        except (OSError, plistlib.InvalidFileException, ValueError):
            continue
    return None, None


def front_identity(spec):
    """The names a frontmost app goes by, lowercased, from "Safari", "com.apple.Safari" or both
    comma-separated. An app name also brings its bundle id. None: the frontmost app is unknown."""
    if spec is None:
        return None
    ids = set()
    for part in spec.split(","):
        part = part.strip()
        if part:
            ids.add(part.lower())
            bundle = app_info(part)[1]
            if bundle:
                ids.add(bundle.lower())
    return ids


_front_cache = [0.0, None]


def detect_front():
    """"Name,bundle.id" of the frontmost app via lsappinfo (no permissions needed), cached for a
    second. None if it can't be read."""
    now = time.monotonic()
    if now - _front_cache[0] < 1.0:
        return _front_cache[1]
    spec = None
    try:
        asn = subprocess.run(["lsappinfo", "front"], capture_output=True, text=True, timeout=2).stdout.strip()
        info = subprocess.run(["lsappinfo", "info", "-only", "bundleid", "-only", "name", asn],
                              capture_output=True, text=True, timeout=2).stdout if asn else ""
        name = re.search(r'^"([^"]*)"', info, re.M)
        bundle = re.search(r'bundleID="([^"]*)"', info)
        parts = [m.group(1) for m in (name, bundle) if m]
        spec = ",".join(parts) or None
    except (OSError, subprocess.TimeoutExpired):
        spec = None
    _front_cache[0], _front_cache[1] = now, spec
    return spec


def installed_apps():
    names = set()
    for d in APP_DIRS:
        try:
            names.update(e[:-4] for e in os.listdir(d) if e.endswith(".app"))
        except OSError:
            continue
    return sorted(names)


def app_table(aliases, scan=True):
    """(alias, canonical) pairs: every installed app (unless scan is off), vendor-less names, and the
    registry's aliases (whose targets count as apps too)."""
    apps = installed_apps() if scan else []
    apps = sorted(set(apps) | {str(c) for c in aliases.values()})
    pairs = [(a, a) for a in apps]
    have = {a.lower() for a in apps}
    for a in apps:
        for v in VENDORS:
            if a.startswith(v) and a[len(v):].lower() not in have:
                pairs.append((a[len(v):], a))
    for alias, canon in sorted(aliases.items()):
        pairs.append((str(alias), str(canon)))
    return pairs


def fold(text):
    """ASCII version of text plus, for every folded char, the index of the original char it came from
    (one extra entry at the end). Accents fold (cafe), unknown symbols become spaces."""
    out, src = [], []
    for i, ch in enumerate(text):
        if ord(ch) < 128:
            rep = ch
        else:
            rep = FOLD.get(ch)
            if rep is None:
                rep = "".join(c for c in unicodedata.normalize("NFKD", ch)
                              if ord(c) < 128 and not unicodedata.combining(c)) or " "
        out.append(rep)
        src.extend([i] * len(rep))
    src.append(len(text))
    return "".join(out), src


class Engine:
    """The prepared registry (flat typed lists) plus the hooks they came from."""

    def __init__(self, hooks, app_pairs):
        self.hooks = hooks
        phrases, owner, self.phrases = [], [], []
        for i, h in enumerate(hooks):
            for p in h["phrases"]:
                phrases.append(fold(p)[0])
                owner.append(i)
                self.phrases.append(p)
        # Everything handed to the native matcher must be ASCII: one non-ASCII string anywhere in a list
        # sends the whole call back to Python. So utterances and phrases go in folded, and app names go
        # in as indexes ("3") that unpack() maps back to the real name.
        self.apps = [c for _, c in app_pairs]
        self.reg = matcher.prepare(phrases, owner, [fold(a)[0] for a, _ in app_pairs],
                                   [str(i) for i in range(len(app_pairs))])

    @property
    def scoped(self):
        """True when some hook only applies in certain frontmost apps."""
        return any(h["_front"] for h in self.hooks)

    def hook_on(self, front):
        """1 per hook that applies with the frontmost app known by the names in front (a set, or
        None when unknown: then only unscoped hooks apply)."""
        return [1 if not h["_front"] or (front and h["_front"] & front) else 0 for h in self.hooks]

    def rank_many(self, texts, final, top_k=matcher.TOPK, front=None):
        folded = [fold(t) for t in texts]
        res = RANK([f for f, _ in folded], [1 if final else 0] * len(texts), *self.reg, len(self.hooks),
                   self.hook_on(front), top_k)
        return self.unpack(texts, folded, res)

    def rank(self, text, final, top_k=matcher.TOPK, front=None):
        return self.rank_many([text], final, top_k, front)[0]

    def unpack(self, texts, folded, res):
        count, hook, phrase, score, why, nslots, holes, sname, sval, sstart, send = res
        out, r, s = [], 0, 0
        for u, text in enumerate(texts):
            ftext, src = folded[u]
            rows = []
            for _ in range(count[u]):
                h = self.hooks[hook[r]]
                slots = {}
                for _ in range(nslots[r]):
                    val = sval[s]
                    typ = h["_slots"].get(sname[s])
                    if typ == "rest":  # keep the speaker's own spelling
                        val = text[src[sstart[s]]:src[send[s] - 1] + 1]
                    elif typ == "appname":
                        val = self.apps[int(val)]
                    slots[sname[s]] = val
                    s += 1
                sc = score[r]
                held = ""  # why a result that scores high enough still doesn't commit
                if sc >= matcher.COMMIT and holes[r] > 0:
                    held = "a slot is unfilled" if "}]:missing" in why[r] else "the text is still growing"
                rows.append({"hook": h["id"], "score": round(sc, 4),
                             "decision": ("low", "suggest", "commit")[matcher.decision(sc, holes[r])], "held": held,
                             "phrase": self.phrases[phrase[r]],
                             "slots": slots, "why": why[r].split(" ") if why[r] else [],
                             "kind": h["kind"], "destructive": h["destructive"]})
                r += 1
            out.append({"text": text, "matched_as": ftext, "results": rows})
        return out


def engine_for(path):
    hooks, aliases, scan = load_registry(path)
    return Engine(hooks, app_table(aliases, scan))


# ---------------------------------------------------------------- actions

def applescript_quote(v):
    return v.replace("\\", "\\\\").replace('"', '\\"')


def render(hook, slots):
    """(argv, display) for a hook with its filled slots. Slot values are escaped for the action's kind."""
    kind, tmpl = hook["kind"], hook["action"]
    escape = {"shell": shlex.quote, "osascript": applescript_quote,
              "url": lambda v: urllib.parse.quote(v, safe="")}.get(kind, lambda v: v)
    missing = []

    def sub(m):
        name = m.group(1)
        if name not in hook["_slots"]:
            return m.group(0)  # not a slot (an AppleScript record, a literal brace...)
        if name not in slots:
            missing.append(name)
            return m.group(0)
        return escape(slots[name])

    action = re.sub(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", sub, tmpl)
    if missing:
        raise LatchError(f"{hook['id']}: slot(s) {', '.join(missing)} not filled")
    argv = {"shortcut": ["shortcuts", "run", action], "shell": ["/bin/sh", "-c", action],
            "osascript": ["osascript", "-e", action], "open_app": ["open", "-a", action],
            "url": ["open", action]}[kind]
    return argv, " ".join(shlex.quote(a) for a in argv)


# ---------------------------------------------------------------- commands

def fmt_table(r, elapsed_us=None):
    lines = []
    state = "final" if r.get("final") else "partial"
    t = f"{elapsed_us:.0f} us, matcher {matcher_runtime()}" if elapsed_us is not None else ""
    front = f"; front {'/'.join(r['front']) if r['front'] else 'unknown'}" if "front" in r else ""
    lines.append(f"{r['text']!r} ({state}{front}{'; matched as ' + repr(r['matched_as']) if r['matched_as'] != r['text'] else ''})"
                 + (f"  [{t}]" if t else ""))
    if not r["results"]:
        lines.append("  no candidates")
        return "\n".join(lines)
    lines.append(f"  {'score':>6}  {'':6}  {'hook':<16} {'slots':<24} why")
    for x in r["results"]:
        mark = {"commit": "COMMIT", "suggest": "maybe", "low": ""}[x["decision"]]
        slots = ", ".join(f"{k}={v}" for k, v in x["slots"].items()) or "-"
        lines.append(f"  {x['score']:6.3f}  {mark:6}  {x['hook']:<16} {slots:<24} {' '.join(x['why'])}")
    return "\n".join(lines)


def front_for(a, eng):
    """The frontmost app's names for scoped hooks: --front if given, else what lsappinfo says (only
    looked up when some hook is scoped)."""
    if a.front is not None:
        return front_identity(a.front)
    return front_identity(detect_front()) if eng.scoped else None


def cmd_match(a):
    eng = engine_for(a.registry)
    texts = [line.rstrip("\n") for line in sys.stdin] if a.text == "-" else [a.text]
    front = front_for(a, eng)
    eng.rank("", a.final)  # the first call loads (or compiles) the native matcher; keep it out of the timing
    t0 = time.perf_counter()
    rs = eng.rank_many(texts, a.final, a.k, front)
    us = (time.perf_counter() - t0) * 1e6 / max(1, len(texts))
    for r in rs:
        r["final"] = a.final
        if eng.scoped:
            r["front"] = sorted(front) if front else None
        print(json.dumps(r, ensure_ascii=False) if a.json else fmt_table(r, None if a.no_timing else us))
    return 0


def confirm(prompt):
    sys.stdout.write(prompt)
    sys.stdout.flush()
    answer = sys.stdin.readline()
    return answer.strip().lower() in ("y", "yes")


def choose(eng, text, front=None):
    """(hook, top result) for a finished utterance if exactly one hook commits, else (None, reason).
    A hook scoped to the frontmost app beats an unscoped one at the same score, as an app's own
    keymap entry beats "*" in Skyfall's keymap.json."""
    r = eng.rank(text, True, 2, front)
    res = r["results"]
    if not res or res[0]["decision"] != "commit":
        best = f" (best: {res[0]['hook']} at {res[0]['score']:.3f})" if res else ""
        if res and res[0]["score"] >= matcher.COMMIT:
            best = f" ({res[0]['hook']} scores {res[0]['score']:.3f} but has an unfilled slot)"
            return None, f"no hook commits for {text!r}{best}; nothing run"
        return None, f"no hook reaches {matcher.COMMIT} for {text!r}{best}; nothing run"
    top = res[0]
    if len(res) > 1 and res[1]["decision"] == "commit" and res[1]["score"] == top["score"]:
        h0, h1 = (next(h for h in eng.hooks if h["id"] == x["hook"]) for x in res[:2])
        if bool(h0["_front"]) == bool(h1["_front"]):
            return None, f"{top['hook']} and {res[1]['hook']} tie at {top['score']:.3f}; refusing to guess"
        return (h0, top) if h0["_front"] else (h1, res[1])
    return next(h for h in eng.hooks if h["id"] == top["hook"]), top


def execute(hook, top, dry_run, ask, stdin=None, indent=""):
    """Runs a chosen hook (or describes it, for a dry run). ask(prompt) confirms destructive hooks."""
    argv, shown = render(hook, top["slots"])
    slots = ", ".join(f"{k}={v}" for k, v in top["slots"].items())
    lead = indent + "-> " if indent else ""
    print(f"{lead}{top['hook']} ({top['score']:.3f}{'; ' + slots if slots else ''}): {shown}")
    pad = indent + "   " if indent else ""
    if dry_run:
        print(pad + "dry run: not executed" + (" (destructive: would ask y/N first)" if hook["destructive"] else ""))
        return 0
    if hook["destructive"] and not ask(f"{pad}{top['hook']} is marked destructive. Run it? [y/N] "):
        print(pad + "not run")
        return 1
    sys.stdout.flush()
    try:
        p = subprocess.run(argv, timeout=60, stdin=stdin)
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"{pad}latch: {top['hook']} failed: {e}")
        return 1
    if p.returncode != 0:
        print(f"{pad}latch: {top['hook']} exited with {p.returncode}")
    return p.returncode


def cmd_run(a):
    eng = engine_for(a.registry)
    hook, top = choose(eng, a.text, front_for(a, eng))
    if hook is None:
        print(f"latch: {top}")
        return 1
    return execute(hook, top, a.dry_run, confirm)


# ---------------------------------------------------------------- check

SAMPLE = {"int": "7", "rest": "xyzzy plugh"}  # slot values check speaks; the words match nothing


def sample_utterance(phrase, app):
    """A phrase as someone would say it, with each slot filled by a sample value."""
    def fill(m):
        typ = (m.group(1).partition(":")[2].strip() or "rest")
        return f" {app if typ == 'appname' else SAMPLE[typ]} "
    return " ".join(SLOT_RE.sub(fill, phrase).split())


def check_phrase(eng, h, phrase, app):
    """(status, utterance, note) for saying one phrase of hook h: ok, warn or error."""
    if app is None and any(t == "appname" for _, t in parse_phrase(phrase)):
        return "error", phrase, "no apps are known (none installed or in apps), so {app:appname} can never fill"
    utt = sample_utterance(phrase, app)
    front = front_identity(h["front"][0]) if h["_front"] else None
    hook, top = choose(eng, utt, front)
    if hook is None:
        return "error", utt, top.replace("; nothing run", "")
    if hook is not h:
        return "error", utt, f"runs {hook['id']} instead ({top['score']:.3f})"
    try:
        render(h, top["slots"])
    except LatchError as e:
        return "error", utt, f"commits, but the action can't be built: {e}"
    # A scoped hook beating an unscoped one in its own app is the point of scoping, not a close call.
    by_id = {x["id"]: x for x in eng.hooks}
    rivals = [x for x in eng.rank(utt, True, 3, front)["results"]
              if x["hook"] != h["id"] and not (h["_front"] and not by_id[x["hook"]]["_front"])]
    if rivals and rivals[0]["score"] >= matcher.COMMIT:
        return "warn", utt, f"close call: {rivals[0]['hook']} scores {rivals[0]['score']:.3f} on it too"
    return "ok", utt, ""


def cmd_check(a):
    """Says every phrase of every hook (slots filled with samples) and checks it runs that hook:
    no other hook wins or ties, no slot the action needs is left out, and nothing else comes close."""
    eng = engine_for(a.registry)
    app = sorted(eng.apps)[0] if eng.apps else None
    counts = {"ok": 0, "warn": 0, "error": 0}
    for h in eng.hooks:
        for p in h["phrases"]:
            status, utt, note = check_phrase(eng, h, p, app)
            counts[status] += 1
            if status != "ok" or a.verbose:
                print(f"{status.upper():<5} {h['id']:<20} {utt!r}" + (f": {note}" if note else ""))
    n = sum(counts.values())
    print(f"{len(eng.hooks)} hooks, {n} phrases: {counts['ok']} ok, {counts['warn']} close call"
          f"{'' if counts['warn'] == 1 else 's'}, {counts['error']} error{'' if counts['error'] == 1 else 's'}")
    return 1 if counts["error"] else 0


# ---------------------------------------------------------------- listen

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def hypotheses(fd):
    """(text, end) for each piece of a transcript stream, as it arrives. end is "\r" (the recognizer
    will rewrite this line, so it's a partial), "\n" (a full line), "~" (the line so far, still
    open) or "" (the stream ended).
    Reads raw chunks rather than lines so \r-rewritten partials show up live."""
    import codecs
    dec = codecs.getincrementaldecoder("utf-8")("replace")
    buf = ""
    while True:
        chunk = os.read(fd, 4096)
        buf += dec.decode(chunk, final=not chunk)
        while True:
            cut = min((i for i in (buf.find("\r"), buf.find("\n")) if i >= 0), default=-1)
            if cut < 0:
                break
            end = buf[cut]
            if end == "\r" and cut + 1 == len(buf) and chunk:
                break  # might be the \r of a \r\n split across chunks
            piece, buf = buf[:cut], buf[cut + 1:]
            if end == "\r" and buf.startswith("\n"):
                end, buf = "\n", buf[1:]
            yield ANSI_RE.sub("", piece), end
        if chunk and buf and not buf.lstrip().startswith("{"):
            # The writer flushed text with no line end yet (a recognizer mid-line): show it now. It is
            # yielded again, complete, when its \r or \n arrives.
            yield ANSI_RE.sub("", buf).rstrip("\r"), "~"
        if not chunk:
            yield ANSI_RE.sub("", buf), ""  # whatever is left, or "" to finish the last utterance
            return


ANNOTATION_RE = re.compile(r"\[[^\]]*\]")  # whisper's [BLANK_AUDIO], [Start speaking], [00:00:00.000 --> ...]
VAD_RE = re.compile(r"### Transcription \d+ (START|END)\b")


def clean(text):
    """Recognizer text without its non-speech annotations: anything in [brackets], and a piece that is
    only a (parenthetical) such as whisper's "(keyboard clicking)"."""
    text = ANNOTATION_RE.sub(" ", text).strip()
    return "" if text.startswith("(") and text.endswith(")") else text


def utterances(pieces, final_lines):
    """(text, final) updates from stream pieces (see hypotheses()). Plain lines are partials of one
    utterance unless final_lines is set; a blank line or the end of the stream makes the last one
    final. JSON lines say {"text": ..., "final": ...} themselves. Two whisper.cpp formats need no
    flags: once a line is rewritten with \r (whisper-stream's sliding window), a newline ends the
    utterance, and with --step 0 each "### Transcription N START ... END" block is one utterance."""
    heard = ""
    block = None  # segments of a whisper-stream VAD block, while inside one
    for piece, end in pieces:
        if end == "\r":
            final_lines = True
        if piece.lstrip().startswith("{"):
            try:
                obj = json.loads(piece)
            except json.JSONDecodeError:
                obj = None
            if isinstance(obj, dict) and isinstance(obj.get("text"), str):
                text, final = obj["text"].strip(), bool(obj.get("final", obj.get("is_final", False)))
                heard = "" if final else text
                if text:
                    yield text, final
                continue
            sys.stderr.write(f"latch: skipping a line that isn't {{\"text\": ..., \"final\": ...}}: {piece[:80]!r}\n")
            continue
        vad = VAD_RE.match(piece.strip())
        if vad:
            if vad.group(1) == "START":
                block = []
            elif block is not None:
                if block:
                    yield " ".join(block), True
                block = None
            heard = ""
            continue
        text = clean(piece)
        if block is not None:
            if text and end != "~":
                block.append(text)
                yield " ".join(block), False
            continue
        if not text:
            if end in ("\n", "") and heard:
                yield heard, True
                heard = ""
            continue
        final = final_lines and end == "\n"
        heard = "" if final else text
        yield text, final
    if heard:
        yield heard, True  # the stream ended mid-utterance, with no newline to say so


def tty_asker(enabled):
    """Confirms on the terminal, since stdin is the transcript. No terminal means no."""
    def ask(prompt):
        try:
            if not enabled:
                raise OSError("disabled")
            with open("/dev/tty", "r+") as tty:
                tty.write(prompt)
                tty.flush()
                return tty.readline().strip().lower() in ("y", "yes")
        except OSError:
            print("     destructive, and there's no terminal to confirm on")
            return False
    return ask


def listen_line(r, final):
    head = f"{'final' if final else '  ...'} {r['text']!r}"
    parts = []
    for i, x in enumerate(r["results"]):
        mark = {"commit": " COMMIT", "suggest": " maybe", "low": ""}[x["decision"]] if i == 0 else ""
        slots = " " + ", ".join(f"{k}={v}" for k, v in x["slots"].items()) if i == 0 and x["slots"] else ""
        parts.append(f"{x['hook']} {x['score']:.3f}{mark}{slots}")
    return f"{head:<34} " + ("  |  ".join(parts) if parts else "no candidates")


class Forwarder:
    """Posts every transcript update to a running `latch serve`, so its live view follows the speech.
    Display only on that side. A server that isn't there costs one warning, not the session."""

    def __init__(self, addr):
        host, _, port = addr.rpartition(":")
        if host not in ("127.0.0.1", "localhost") or not port.isdigit():
            raise LatchError(f"--serve takes 127.0.0.1:PORT (got {addr!r})")
        self.url = f"http://127.0.0.1:{port}/api/transcript"
        self.warned = False

    def send(self, text, final, front):
        body = json.dumps({"text": text, "final": final, "front": front}).encode()
        req = urllib.request.Request(self.url, data=body, headers={"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=1).read()
        except OSError as e:
            if not self.warned:
                sys.stderr.write(f"latch: can't reach latch serve at {self.url} ({e}); carrying on without it\n")
                self.warned = True


def cmd_listen(a):
    return follow(a, sys.stdin.fileno(), Forwarder(a.serve) if a.serve else None)


def follow(a, fd, forward, name="listen"):
    """The listen loop: transcript stream on fd in, live decisions out, committed hooks run on final.
    `latch listen` reads stdin; `latch mic` reads whisper-stream's stdout."""
    eng = engine_for(a.registry)
    eng.rank("", False)  # load (or compile) the native matcher before the first word
    live = sys.stdout.isatty()
    ask = tty_asker(not a.no_tty)
    shown = None
    if live:
        print(f"latch {name}: {len(eng.hooks)} hooks, matcher {matcher_runtime()}"
              f"{', dry run' if a.dry_run else ''}. Ctrl-C to stop.", flush=True)
    try:
        for text, final in utterances(hypotheses(fd), a.final_lines):
            if not final and text == shown:
                continue
            shown = None if final else text
            front = front_for(a, eng)
            if forward:
                forward.send(text, final, a.front if a.front is not None else (detect_front() if eng.scoped else None))
            r = eng.rank(text, final, a.k, front)
            line = listen_line(r, final)
            if live:
                sys.stdout.write("\r\x1b[K" + line[:os.get_terminal_size().columns - 1] + ("\n" if final else ""))
                sys.stdout.flush()
            else:
                print(line, flush=True)
            if final:
                hook, top = choose(eng, text, front)
                if hook is None:
                    print(f"  -> {top}")
                else:
                    execute(hook, top, a.dry_run, ask, stdin=subprocess.DEVNULL, indent="  ")
                sys.stdout.flush()
    except KeyboardInterrupt:
        pass
    if live and shown:
        print()
    return 0


# ---------------------------------------------------------------- mic

MODEL_NAME = "ggml-base.en.bin"
MODEL_URL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/" + MODEL_NAME
# whisper-stream's VAD mode: it transcribes once you pause, so a command ends (and runs) about a second
# after you stop speaking, instead of at the next fixed window boundary. 3 s holds a spoken command and
# keeps one transcription from reaching back into the previous one. README "Feeding it real speech".
WHISPER_ARGS = ["--step", "0", "--length", "3000"]
HERE = os.path.dirname(os.path.abspath(__file__))


def tilde(path):
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path == home or path.startswith(home + os.sep) else path


def find_whisper(flag):
    """--whisper, $LATCH_WHISPER, whisper-stream on PATH, then the usual whisper.cpp checkouts."""
    for path in (flag, os.environ.get("LATCH_WHISPER")):
        if path:
            path = os.path.expanduser(path)
            if not (os.path.isfile(path) and os.access(path, os.X_OK)):
                raise LatchError(f"{path} isn't an executable whisper-stream")
            return path
    found = shutil.which("whisper-stream")
    if found:
        return found
    for d in ("~/whisper.cpp", os.path.join(HERE, "..", "whisper.cpp"), "~/src/whisper.cpp"):
        path = os.path.normpath(os.path.join(os.path.expanduser(d), "build", "bin", "whisper-stream"))
        if os.access(path, os.X_OK):
            return path
    raise LatchError("whisper-stream not found (looked at $LATCH_WHISPER, PATH, ~/whisper.cpp and ../whisper.cpp). Install it:\n"
                     "  brew install whisper-cpp\n"
                     "or build it from a whisper.cpp checkout (needs SDL2: brew install sdl2):\n"
                     "  cmake -B build -DWHISPER_SDL2=ON && cmake --build build -j --config Release\n"
                     "then run latch mic again, or point $LATCH_WHISPER or --whisper at build/bin/whisper-stream")


def find_model(flag, whisper):
    """--model, $LATCH_WHISPER_MODEL, models/ggml-base.en.bin in the checkout whisper-stream was built
    in, then ~/.latch/models."""
    how = (f"Download it:\n  mkdir -p ~/.latch/models && curl -L -o ~/.latch/models/{MODEL_NAME} {MODEL_URL}\n"
           f"or, in a whisper.cpp checkout: sh ./models/download-ggml-model.sh base.en")
    for path in (flag, os.environ.get("LATCH_WHISPER_MODEL")):
        if path:
            path = os.path.expanduser(path)
            if not os.path.isfile(path):
                raise LatchError(f"no whisper model at {path}. {how}")
            return path
    d = os.path.dirname(os.path.realpath(whisper))
    for _ in range(4):  # build/bin/whisper-stream -> the checkout's models/
        path = os.path.join(d, "models", MODEL_NAME)
        if os.path.isfile(path):
            return path
        d = os.path.dirname(d)
    path = os.path.expanduser(os.path.join("~", ".latch", "models", MODEL_NAME))
    if os.path.isfile(path):
        return path
    raise LatchError(f"no whisper model ({MODEL_NAME} next to {tilde(whisper)} or in ~/.latch/models). {how}")


def whisper_failure(rc, log, model):
    """One line saying why whisper-stream stopped, from its exit code and the end of its log."""
    text = "\n".join(log)
    if "audio.init() failed" in text or "couldn't open an audio device" in text:
        term = {"Apple_Terminal": "Terminal", "iTerm.app": "iTerm", "vscode": "Visual Studio Code",
                "ghostty": "Ghostty", "WezTerm": "WezTerm"}.get(os.environ.get("TERM_PROGRAM", ""), "your terminal app")
        return ("whisper-stream couldn't open the microphone. Allow it in System Settings > Privacy & Security > "
                f"Microphone (turn on {term}), then quit and reopen {term}. latch mic -v shows whisper-stream's log")
    if "failed to initialize whisper context" in text:
        return f"whisper-stream couldn't load the model {tilde(model)}; is it a ggml whisper model? (latch mic -v for its log)"
    last = next((l.strip() for l in reversed(log) if l.strip()), "no output")
    return f"whisper-stream exited with status {rc}: {last}"


def cmd_mic(a):
    whisper = find_whisper(a.whisper)
    model = find_model(a.model, whisper)
    forward = None
    if not a.no_serve:
        forward = Forwarder(a.serve)  # checks the address
        try:
            httpd, _ = start_serve(a.registry, a.serve)
        except OSError as e:
            if e.errno != errno.EADDRINUSE:
                raise LatchError(f"can't start the live view on {a.serve}: {e.strerror}") from None
            print(f"latch mic: {a.serve} is in use; sending the transcript to the latch serve there", flush=True)
        else:
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            print(f"latch mic: live view at http://127.0.0.1:{httpd.server_address[1]}/", flush=True)
    extra = a.whisper_args[1:] if a.whisper_args[:1] == ["--"] else a.whisper_args
    cmd = [whisper, "-m", model, *WHISPER_ARGS, *extra]
    print(f"latch mic: {tilde(whisper)} with {os.path.basename(model)}; speak, then pause for a moment", flush=True)
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as e:
        raise LatchError(f"can't run {tilde(whisper)}: {e.strerror}") from None
    log = collections.deque(maxlen=40)  # the end of whisper-stream's stderr, to say why it stopped

    def drain():
        for raw in proc.stderr:
            line = raw.decode("utf-8", "replace")
            log.append(line)
            if a.verbose:
                sys.stderr.write(line)
                sys.stderr.flush()

    errs = threading.Thread(target=drain, daemon=True)
    errs.start()
    stopped = False  # we stopped it (Ctrl-C), rather than it exiting on its own
    try:
        follow(a, proc.stdout.fileno(), forward, name="mic")
    except KeyboardInterrupt:
        pass
    finally:
        try:
            try:
                proc.wait(timeout=1)  # its stdout ended, or it got the terminal's Ctrl-C too: it exits by itself
            except subprocess.TimeoutExpired:
                stopped = True
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
            errs.join(timeout=2)
        except KeyboardInterrupt:  # a second Ctrl-C while stopping
            proc.kill()
    rc = proc.wait()
    if stopped or rc in (0, -2, -15):  # its own clean exit, or the Ctrl-C the terminal sent it too
        return 0
    raise LatchError(whisper_failure(rc, list(log), model))


DEMO = {
    "apps": {"chrome": "Google Chrome", "vs code": "Visual Studio Code", "settings": "System Settings"},
    "hooks": [
        {"id": "open_app", "kind": "open_app", "action": "{app}", "destructive": False,
         "phrases": ["open {app:appname}", "launch {app:appname}", "start {app:appname}", "switch to {app:appname}"]},
        {"id": "quit_app", "kind": "osascript", "action": "tell application \"{app}\" to quit", "destructive": True,
         "phrases": ["quit {app:appname}", "close {app:appname}"]},
        {"id": "volume_set", "kind": "osascript", "action": "set volume output volume {n}", "destructive": False,
         "phrases": ["set volume to {n:int}", "volume {n:int}"]},
        {"id": "volume_up", "kind": "osascript", "destructive": False,
         "action": "set volume output volume ((output volume of (get volume settings)) + 10)",
         "phrases": ["volume up", "turn it up", "louder"]},
        {"id": "volume_down", "kind": "osascript", "destructive": False,
         "action": "set volume output volume ((output volume of (get volume settings)) - 10)",
         "phrases": ["volume down", "turn it down", "quieter"]},
        {"id": "mute", "kind": "osascript", "action": "set volume with output muted", "destructive": False,
         "phrases": ["mute", "mute the sound", "be quiet"]},
        {"id": "unmute", "kind": "osascript", "action": "set volume without output muted", "destructive": False,
         "phrases": ["unmute", "unmute the sound", "sound on"]},
        {"id": "new_note", "kind": "osascript", "destructive": False,
         "action": "tell application \"Notes\" to make new note with properties {body:\"{text}\"}",
         "phrases": ["new note about {text:rest}", "take a note {text:rest}", "note that {text:rest}"]},
        {"id": "web_search", "kind": "url", "action": "https://duckduckgo.com/?q={text}", "destructive": False,
         "phrases": ["search for {text:rest}", "search the web for {text:rest}", "look up {text:rest}"]},
        {"id": "downloads", "kind": "shell", "action": "open \"$HOME/Downloads\"", "destructive": False,
         "phrases": ["open downloads", "show downloads", "show my downloads"]},
        {"id": "what_time", "kind": "shell", "action": "date '+%A %d %B, %H:%M'", "destructive": False,
         "phrases": ["what time is it", "what day is it", "show the date"]},
    ],
}


def write_registry(path, reg):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(reg, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def cmd_demo(a):
    if os.path.exists(a.registry) and not a.force:
        print(f"latch: {a.registry} already exists; pass --force to replace it with the demo registry")
        return 1
    write_registry(a.registry, DEMO)
    print(f"wrote {len(DEMO['hooks'])} demo hooks to {a.registry}")
    print("try:  latch match \"open saf\"   latch run --dry-run \"set volume to 30\"   latch serve")
    return 0


def slug(name):
    return re.sub(r"[^a-z0-9]+", "_", fold(name)[0].lower()).strip("_") or "shortcut"


def shortcut_words(name):
    """Spoken form of a Shortcut name: "ExpenseUpdate" -> "expense update", "Café Mode 2" -> "cafe mode 2"."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", fold(name)[0])
    return " ".join(matcher.tokenize(spaced)[0])


def shortcut_names(from_file):
    if from_file:
        try:
            with open(from_file) as f:
                listing = f.read()
        except OSError as e:
            raise LatchError(f"cannot read {from_file}: {e}") from None
    else:
        try:
            p = subprocess.run(["shortcuts", "list"], capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise LatchError(f"`shortcuts list` failed: {e}") from None
        if p.returncode != 0:
            raise LatchError(f"`shortcuts list` exited {p.returncode}: {p.stderr.strip()}")
        listing = p.stdout
    return [n.strip() for n in listing.splitlines() if n.strip()]


def cmd_sync(a):
    names = shortcut_names(a.names_from)
    try:
        with open(a.registry) as f:
            reg = json.load(f)
    except FileNotFoundError:
        reg = {"hooks": []}
    except (OSError, json.JSONDecodeError) as e:
        raise LatchError(f"cannot read {a.registry}: {e}") from None
    have = {h.get("id") for h in reg.get("hooks", [])}
    # Phrase -> hook that already answers to it. Two Shortcuts that sound the same ("ExpenseUpdate" and
    # "Expense Update") would otherwise become two hooks with identical phrases, which tie forever.
    said = {p: h.get("id") for h in reg.get("hooks", []) for p in h.get("phrases", [])}
    added, skipped = [], []
    for name in names:
        words = shortcut_words(name)
        hid = "shortcut." + slug(name)
        if not words or hid in have:
            continue
        if words in said or "run " + words in said:
            skipped.append((name, words, said.get(words, said.get("run " + words))))
            continue
        have.add(hid)
        said[words] = said["run " + words] = hid
        # A shortcut can do anything, so synced hooks start destructive (always confirm); flip it per hook.
        added.append({"id": hid, "kind": "shortcut", "action": name, "destructive": True,
                      "phrases": [words, "run " + words]})
    for h in added:
        print(f"  {h['id']:<32} {' | '.join(h['phrases'])}")
    for name, words, other in skipped:
        print(f"  skipped {name!r}: says {words!r}, which {other} already answers to")
    if a.dry_run:
        print(f"dry run: {len(added)} of {len(names)} shortcuts would be added to {a.registry}")
        return 0
    reg.setdefault("hooks", []).extend(added)
    write_registry(a.registry, reg)
    print(f"added {len(added)} of {len(names)} shortcuts to {a.registry} (marked destructive; edit the JSON to relax)")
    return 0


def cmd_bench(a):
    phrases, owner, utts, finals = matcher.synth(a.hooks, a.utts, 7)
    apps = matcher.SYN_APPS.split(",")
    reg = matcher.prepare(phrases, owner, apps, apps)
    on = [1] * a.hooks
    RANK(utts[:2], finals[:2], *reg, a.hooks, on, 1)  # first call compiles (cached on disk afterwards)
    batch = []
    for _ in range(a.repeat):
        t0 = time.perf_counter()
        res = RANK(utts, finals, *reg, a.hooks, on, 1)
        batch.append(time.perf_counter() - t0)
    per = []
    for u in range(len(utts)):
        t0 = time.perf_counter()
        RANK([utts[u]], [finals[u]], *reg, a.hooks, on, 1)
        per.append(time.perf_counter() - t0)
    empty = []
    for _ in range(len(utts)):
        t0 = time.perf_counter()
        RANK([""], [1], *reg, a.hooks, on, 1)
        empty.append(time.perf_counter() - t0)
    tb = statistics.median(batch)
    print(f"latch bench: {a.hooks} hooks ({len(phrases)} phrases) x {len(utts)} utterances, matcher {matcher_runtime()}")
    print(f"  python {sys.version.split()[0]} ({sys.executable})")
    print(f"  batch    (1 call, {len(utts)} utterances, median of {a.repeat}): {len(utts) / tb:10.0f} utt/s   "
          f"{tb * 1e6 / len(utts):8.1f} us/utt mean")
    print(f"  per-call (1 call per utterance):               {len(utts) / sum(per):10.0f} utt/s   "
          f"{statistics.median(per) * 1e6:8.1f} us/utt median   p90 {sorted(per)[int(len(per) * 0.9)] * 1e6:.1f} us")
    print(f"  call overhead (empty utterance, nothing to score):                       "
          f"{statistics.median(empty) * 1e6:8.1f} us/call median")
    print("  " + matcher.bench_summary(len(phrases), utts, res[0], res[1], res[3]))
    return 0


# ---------------------------------------------------------------- serve

class Server:
    def __init__(self, path):
        self.path = path
        self.mtime = None
        self.engine = None
        self.error = None
        self.html = open(HTML_PATH, "rb").read()
        self.lock = threading.Lock()
        self.changed = threading.Condition(self.lock)
        self.events = []  # (seq, json) of streamed transcript updates, newest last
        self.seq = 0

    def current(self):
        """The engine for the registry as it is now; reloads when the file changes."""
        try:
            m = os.stat(self.path).st_mtime_ns
        except OSError:
            m = -1
        with self.lock:
            if m != self.mtime:
                self.mtime = m
                try:
                    self.engine, self.error = engine_for(self.path), None
                except LatchError as e:
                    self.engine, self.error = None, str(e)
            return self.engine

    def ranking(self, text, final, front):
        eng = self.current()
        if eng is None:
            return {"error": self.error}
        t0 = time.perf_counter()
        body = eng.rank(text, final, 6, front_identity(front))
        body["elapsed_us"] = round((time.perf_counter() - t0) * 1e6, 1)
        body["final"] = final
        body["runtime"] = matcher_runtime()
        body["registry"] = self.path
        body["hooks"] = len(eng.hooks)
        if front is not None:
            body["front"] = front
        return body

    def publish(self, body):
        """Hands a streamed update to every /api/events listener."""
        with self.changed:
            self.seq += 1
            body["seq"] = self.seq
            self.events.append((self.seq, json.dumps(body, ensure_ascii=False)))
            del self.events[:-200]  # a slow listener skips ahead rather than holding memory
            self.changed.notify_all()

    def wait(self, after, timeout):
        """Events newer than seq after, waiting up to timeout seconds for one."""
        with self.changed:
            if not self.events or self.events[-1][0] <= after:
                self.changed.wait(timeout)
            return [e for e in self.events if e[0] > after]


def make_handler(srv, allowed_hosts):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def send(self, code, body, ctype):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.headers.get("Host", "") not in allowed_hosts:  # DNS-rebinding guard
                return self.send(403, b"forbidden host\n", "text/plain")
            url = urllib.parse.urlsplit(self.path)
            if url.path == "/":
                return self.send(200, srv.html, "text/html; charset=utf-8")
            if url.path == "/api/rank":
                q = urllib.parse.parse_qs(url.query)
                text = q.get("q", [""])[0][:2000]
                final = q.get("final", ["0"])[0] == "1"
                front = q.get("front", [None])[0]
                body = srv.ranking(text, final, front)
                return self.send(200, json.dumps(body, ensure_ascii=False).encode(), "application/json")
            if url.path == "/api/events":
                return self.events()
            return self.send(404, b"not found\n", "text/plain")

        def events(self):
            """Server-sent events: one "data:" line per streamed transcript update."""
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            last = srv.seq
            try:
                self.wfile.write(b": connected\n\n")
                self.wfile.flush()
                while True:
                    batch = srv.wait(last, 15)
                    for seq, data in batch:
                        self.wfile.write(f"id: {seq}\ndata: {data}\n\n".encode())
                        last = seq
                    if not batch:
                        self.wfile.write(b": keep-alive\n\n")
                    self.wfile.flush()
            except OSError:
                return  # the listener went away

        def do_POST(self):
            # Display-only input from a transcript stream (latch listen --serve). A web page could POST
            # here too; requiring JSON forces a CORS preflight, which this server never answers, and a
            # browser's cross-site Origin is refused outright.
            if self.headers.get("Host", "") not in allowed_hosts:
                return self.send(403, b"forbidden host\n", "text/plain")
            origin = self.headers.get("Origin")
            if origin is not None and urllib.parse.urlsplit(origin).netloc not in allowed_hosts:
                return self.send(403, b"forbidden origin\n", "text/plain")
            if urllib.parse.urlsplit(self.path).path != "/api/transcript":
                return self.send(404, b"not found\n", "text/plain")
            if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                return self.send(415, b"send application/json\n", "text/plain")
            try:
                n = int(self.headers.get("Content-Length", "0"))
                obj = json.loads(self.rfile.read(min(n, 65536)) or b"null")
            except (ValueError, json.JSONDecodeError):
                obj = None
            if not isinstance(obj, dict) or not isinstance(obj.get("text"), str):
                return self.send(400, b'expected {"text": ..., "final": ...}\n', "text/plain")
            front = obj.get("front") if isinstance(obj.get("front"), str) else None
            body = srv.ranking(obj["text"][:2000], bool(obj.get("final")), front)
            body["source"] = "stream"
            srv.publish(body)
            return self.send(200, json.dumps(body, ensure_ascii=False).encode(), "application/json")

    return Handler


def start_serve(registry, addr):
    """Binds the live view on addr (127.0.0.1 only) and returns (httpd, srv); the caller serves it."""
    host, _, port = addr.rpartition(":")
    if host == "localhost":
        host = "127.0.0.1"
    if host != "127.0.0.1":
        raise LatchError(f"latch serve binds 127.0.0.1 only (got {addr!r})")
    try:
        port = int(port)
    except ValueError:
        raise LatchError(f"bad port in {addr!r}") from None
    srv = Server(registry)
    if srv.current() is None:
        raise LatchError(srv.error)
    srv.engine.rank("open", False)  # compile the matcher before the first keystroke
    httpd = ThreadingHTTPServer((host, port), make_handler(srv, {f"127.0.0.1:{port}", f"localhost:{port}"}))
    httpd.daemon_threads = True  # open /api/events streams don't keep the process alive
    return httpd, srv


def cmd_serve(a):
    httpd, srv = start_serve(a.registry, a.addr)
    port = httpd.server_address[1]
    print(f"latch serve: http://127.0.0.1:{port}/  ({len(srv.engine.hooks)} hooks from {a.registry}; "
          f"matcher {matcher_runtime()}; display only, nothing is executed)", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


def main(argv):
    ap = argparse.ArgumentParser(prog="latch", description="deterministic command layer for voice agents")
    ap.add_argument("--registry", default=None, help="registry JSON (default ~/.latch/commands.json)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("match", help="rank hooks for a transcript")
    p.add_argument("text", help='transcript text, or "-" to read one per line from stdin')
    p.add_argument("--final", action="store_true", help="the utterance is complete (no prefix credit)")
    p.add_argument("--json", action="store_true")
    p.add_argument("--no-timing", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("-k", type=int, default=matcher.TOPK, help="candidates to show")
    p.add_argument("--front", metavar="APP", help="frontmost app for scoped hooks (name and/or bundle id, comma-separated; default: ask macOS)")
    p = sub.add_parser("run", help="execute the top hook if it scores >= 0.8")
    p.add_argument("text")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--front", metavar="APP", help="frontmost app for scoped hooks (name and/or bundle id, comma-separated; default: ask macOS)")
    p = sub.add_parser("check", help="say every hook phrase and check it runs that hook, and only that hook")
    p.add_argument("-v", "--verbose", action="store_true", help="list the phrases that pass too")
    p = sub.add_parser("listen", help="follow a streaming transcript on stdin; run committed hooks on final")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--final-lines", action="store_true", help="every plain line is a finished utterance")
    p.add_argument("-k", type=int, default=matcher.TOPK, help="candidates to show")
    p.add_argument("--serve", metavar="127.0.0.1:PORT", help="also stream every update to that latch serve's live view")
    p.add_argument("--no-tty", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--front", metavar="APP", help="frontmost app for scoped hooks (name and/or bundle id, comma-separated; default: ask macOS)")
    p = sub.add_parser("mic", help="listen on the microphone (whisper.cpp's whisper-stream), with the live view")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--serve", metavar="127.0.0.1:PORT", default="127.0.0.1:8060", help="where the live view runs (default 127.0.0.1:8060)")
    p.add_argument("--no-serve", action="store_true", help="no live view, just the terminal")
    p.add_argument("--model", metavar="PATH", help="whisper ggml model (default $LATCH_WHISPER_MODEL, or ggml-base.en.bin next to whisper-stream)")
    p.add_argument("--whisper", metavar="PATH", help="whisper-stream binary (default $LATCH_WHISPER, PATH, or a whisper.cpp checkout)")
    p.add_argument("-v", "--verbose", action="store_true", help="show whisper-stream's log")
    p.add_argument("-k", type=int, default=matcher.TOPK, help="candidates to show")
    p.add_argument("--front", metavar="APP", help="frontmost app for scoped hooks (name and/or bundle id, comma-separated; default: ask macOS)")
    p.add_argument("--no-tty", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("whisper_args", nargs="*", metavar="-- WHISPER-ARGS", help="extra whisper-stream options after --, e.g. -- --step 500 --length 5000")
    p.set_defaults(final_lines=False)
    p = sub.add_parser("serve", help="live decision view on 127.0.0.1")
    p.add_argument("-addr", "--addr", default="127.0.0.1:8060")
    p = sub.add_parser("demo", help="write the demo registry")
    p.add_argument("--force", action="store_true")
    p = sub.add_parser("sync", help="add macOS Shortcuts as suggested hooks")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--names-from", metavar="FILE", help="read Shortcut names from FILE instead of `shortcuts list`")
    p = sub.add_parser("bench", help="matcher benchmark")
    p.add_argument("--hooks", type=int, default=200)
    p.add_argument("--utts", type=int, default=1000)
    p.add_argument("--repeat", type=int, default=5)
    a = ap.parse_args(argv)
    a.registry = a.registry or default_registry_path()
    cmds = {"match": cmd_match, "run": cmd_run, "check": cmd_check, "listen": cmd_listen, "mic": cmd_mic, "serve": cmd_serve, "demo": cmd_demo,
            "sync": cmd_sync, "bench": cmd_bench}
    try:
        return cmds[a.cmd](a)
    except LatchError as e:
        sys.stderr.write(f"latch: error: {e}\n")
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
