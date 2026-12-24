"""latch as Skyfall's external rules tier: answers a finished request with a decision shaped like
Skyfall's own instant-layer Decision, or says it has nothing, so Skyfall carries on with its cascade.

  latch_skyfall.py decide "<task>" [--registry PATH]      one decision as JSON on stdout ("-": one per stdin line)
  latch_skyfall.py serve [-addr 127.0.0.1:8061]           GET /decide?task=...&front=<bundle id>&front_name=<name>

It never executes anything: Skyfall performs the steps (or, for hooks it has no action for, runs
the argv latch rendered) through its own confirmation rules. See README.md next to this file.
"""
import argparse
import json
import os
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
import latch  # noqa: E402

PROTOCOL = "latch-skyfall/1"


def app_ref(name):
    """Skyfall's AppRef ({"bundle_id", "name", "url"}) for an installed app, from its Info.plist.
    bundle_id is "" when the app isn't installed (a registry alias for an app that isn't there)."""
    path, bundle = latch.app_info(name)
    if path is None:
        return {"bundle_id": "", "name": name, "url": None}
    return {"bundle_id": bundle or "", "name": name, "url": "file://" + urllib.parse.quote(path) + "/"}


def skyfall_actions(hook, slots, argv):
    """The hook as Skyfall PlannedAction JSON. open_app and url map onto Skyfall's own "open" and
    "open_url"; anything else becomes "run_hook", which Skyfall would need one new case for."""
    if hook["kind"] == "open_app":
        return [{"type": "open", "app": app_ref(argv[-1])}]
    if hook["kind"] == "url":
        return [{"type": "open_url", "url": argv[-1], "browser": None}]
    return [{"type": "run_hook", "hook": hook["id"], "kind": hook["kind"], "argv": argv}]


def front_spec(name, bundle_id):
    """Skyfall's FrontAppInfo (name, optional bundle id) as latch's front spec, or None."""
    parts = [x.strip() for x in (name, bundle_id) if x and x.strip()]
    return ",".join(parts) or None


def decide(eng, task, front=None):
    """{"protocol", "latched", "decision", "latch"}: decision is null unless exactly one hook commits
    on the finished request. "latch" always says what latch saw, for logs. front is the frontmost
    app as Skyfall sees it ("Name,bundle.id"); without it latch asks macOS, if any hook is scoped."""
    if front is None and eng.scoped:
        front = latch.detect_front()
    ids = latch.front_identity(front)
    t0 = time.perf_counter()
    r = eng.rank(task, True, 2, ids)
    hook, top = latch.choose(eng, task, ids)
    ms = round((time.perf_counter() - t0) * 1000, 3)
    best = r["results"][0] if r["results"] else None
    seen = {"hook": best["hook"], "score": best["score"], "decision": best["decision"],
            "slots": best["slots"], "why": best["why"]} if best else None
    if seen is not None and eng.scoped:
        seen["front"] = front
    if hook is None:
        return {"protocol": PROTOCOL, "latched": False, "decision": None, "latch": seen,
                "reason": top.replace("; nothing run", "")}
    argv, _ = latch.render(hook, top["slots"])
    decision = {
        "task": task, "stage": "rule", "element": None, "click": None, "p": top["score"],
        # Skyfall never auto-acts on needs_confirmation, which is what latch's destructive means.
        "needs_confirmation": hook["destructive"],
        "timings": {"rule_ms": ms, "total_ms": ms}, "vision": None,
        "note": f"latch: {hook['id']} ({top['phrase']})",
        "actions": skyfall_actions(hook, top["slots"], argv), "route": None, "continues": False,
    }
    return {"protocol": PROTOCOL, "latched": True, "decision": decision, "latch": dict(seen, argv=argv)}


def handler(get_engine, allowed_hosts):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def reply(self, code, body):
            data = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.headers.get("Host", "") not in allowed_hosts:  # DNS-rebinding guard
                return self.reply(403, {"error": "forbidden host"})
            url = urllib.parse.urlsplit(self.path)
            if url.path != "/decide":
                return self.reply(404, {"error": "not found; use /decide?task=..."})
            q = urllib.parse.parse_qs(url.query)
            task = q.get("task", [""])[0][:2000]
            front = front_spec(q.get("front_name", [""])[0], q.get("front", [""])[0])
            eng, err = get_engine()
            if eng is None:
                return self.reply(503, {"protocol": PROTOCOL, "error": err})
            try:
                return self.reply(200, decide(eng, task, front))
            except latch.LatchError as e:
                return self.reply(200, {"protocol": PROTOCOL, "latched": False, "decision": None,
                                        "latch": None, "reason": str(e)})

    return Handler


def main(argv):
    ap = argparse.ArgumentParser(prog="latch_skyfall", description="latch as Skyfall's external rules tier")
    ap.add_argument("--registry", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("decide")
    p.add_argument("task", help='the finished request, or "-" for one per line on stdin')
    p.add_argument("--front", metavar="APP", help="frontmost app: name and/or bundle id, comma-separated")
    p = sub.add_parser("serve")
    p.add_argument("-addr", "--addr", default="127.0.0.1:8061")
    a = ap.parse_args(argv)
    path = a.registry or latch.default_registry_path()
    try:
        if a.cmd == "decide":
            eng = latch.engine_for(path)
            eng.rank("", True)  # load (or compile) the native matcher outside the timing
            if a.task != "-":
                print(json.dumps(decide(eng, a.task, a.front), ensure_ascii=False, indent=1))
                return 0
            for line in sys.stdin:  # one task per line in, one JSON object per line out; "@App,bundle" sets the front app
                if line.startswith("@"):
                    a.front = line[1:].strip() or None
                    continue
                print(json.dumps(decide(eng, line.rstrip("\n"), a.front), ensure_ascii=False), flush=True)
            return 0
        host, _, port = a.addr.rpartition(":")
        if host not in ("127.0.0.1", "localhost") or not port.isdigit():
            raise latch.LatchError(f"latch_skyfall serve binds 127.0.0.1 only (got {a.addr!r})")
        srv = latch.Server(path)  # reloads the registry when the file changes
        if srv.current() is None:
            raise latch.LatchError(srv.error)
        srv.engine.rank("open", True)  # compile the matcher before the first request
        httpd = HTTPServer(("127.0.0.1", int(port)), handler(lambda: (srv.current(), srv.error),
                                                             {f"127.0.0.1:{port}", f"localhost:{port}"}))
        print(f"latch_skyfall: http://127.0.0.1:{port}/decide?task=...  ({len(srv.engine.hooks)} hooks, "
              f"matcher {latch.matcher_runtime()}; never executes)", flush=True)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            httpd.server_close()
        return 0
    except latch.LatchError as e:
        sys.stderr.write(f"latch_skyfall: error: {e}\n")
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
