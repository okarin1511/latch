"""Streams a recorded whisper-stream session into `latch serve` through `latch listen --serve`, and
prints what a live-view listener on /api/events received (timing and paths dropped). Also checks
that the transcript endpoint refuses what a web page could send it."""
import json
import os
import subprocess
import sys
import threading
import urllib.request

port, reg, fixture = int(sys.argv[1]), sys.argv[2], sys.argv[3]
here = os.path.dirname(os.path.abspath(__file__))
srv = subprocess.Popen(["bin/latch", "--registry", reg, "serve", "-addr", f"127.0.0.1:{port}"],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
got = []
try:
    print("starts:", "display only" in srv.stdout.readline())
    events = urllib.request.urlopen(f"http://127.0.0.1:{port}/api/events", timeout=30)
    assert events.readline().startswith(b": connected")
    finals = []

    def read():
        for raw in events:
            line = raw.decode().rstrip("\n")
            if line.startswith("data: "):
                got.append(json.loads(line[6:]))

    threading.Thread(target=read, daemon=True).start()
    feed = subprocess.Popen([sys.executable, os.path.join(here, "feed.py"), fixture], stdout=subprocess.PIPE)
    listen = subprocess.run(["bin/latch", "--registry", reg, "listen", "--dry-run", "--serve", f"127.0.0.1:{port}"],
                            stdin=feed.stdout, capture_output=True, text=True, timeout=120)
    feed.wait()
    finals = [l for l in listen.stdout.splitlines() if l.startswith("final ")]
    # every update listen showed must reach the live view, in order
    shown = [l for l in listen.stdout.splitlines() if l.startswith(("final ", "  ... "))]
    import time
    deadline = time.time() + 10
    while len(got) < len(shown) and time.time() < deadline:
        time.sleep(0.05)
    print(f"listen showed {len(shown)} updates ({len(finals)} final); the live view got {len(got)}")
    for e in got:
        top = e["results"][0] if e["results"] else None
        print(e["seq"], "final" if e["final"] else "  ...", repr(e["text"]), e["source"],
              f"{top['hook']} {top['score']:.3f} {top['decision']} {top['held']}" if top else "no candidates")

    def post(body, ctype="application/json", origin=None):
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/transcript", data=body, method="POST",
                                     headers={"Content-Type": ctype, **({"Origin": origin} if origin else {})})
        try:
            return urllib.request.urlopen(req, timeout=10).status
        except urllib.error.HTTPError as err:
            return err.code

    print("text/plain post:", post(b'{"text": "open safari"}', "text/plain"))
    print("cross-site origin:", post(b'{"text": "open safari"}', origin="http://evil.example"))
    print("bad body:", post(b'[1, 2]'))
    print("same-origin json:", post(b'{"text": "open safari", "final": true}', origin=f"http://127.0.0.1:{port}"))
finally:
    srv.terminate()
    srv.wait(timeout=10)
