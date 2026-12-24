"""Starts `latch serve` (with the given launcher env), queries it, prints normalized answers, stops it.
Fields that vary run to run (timing, runtime, registry path) are dropped."""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.parse
import urllib.request

port = int(sys.argv[1])
reg = sys.argv[2]
env = dict(os.environ)
proc = subprocess.Popen(["bin/latch", "--registry", reg, "serve", "-addr", f"127.0.0.1:{port}"],
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
try:
    banner = proc.stdout.readline()
    print("starts:", "display only" in banner)
    for q, final in [("open saf", 0), ("set volume to thirty", 1), ("new note about crème brûlée", 1), ("", 0)]:
        url = f"http://127.0.0.1:{port}/api/rank?final={final}&q=" + urllib.parse.quote(q)
        body = json.load(urllib.request.urlopen(url, timeout=10))
        for k in ("elapsed_us", "runtime", "registry"):
            body.pop(k, None)
        print(json.dumps(body, ensure_ascii=False, sort_keys=True))
    page = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=10).read()
    print("page:", b"Display only" in page)
    s = socket.create_connection(("127.0.0.1", port), timeout=10)
    s.sendall(b"GET /api/rank?q=open HTTP/1.1\r\nHost: evil.example:%d\r\nConnection: close\r\n\r\n" % port)
    print("foreign host:", s.recv(64).split(b"\r\n")[0].decode())
    s.close()
finally:
    proc.terminate()
    proc.wait(timeout=10)
bad = subprocess.run(["bin/latch", "--registry", reg, "serve", "-addr", "0.0.0.0:%d" % port],
                     capture_output=True, text=True, env=env, timeout=60)
print("0.0.0.0:", bad.returncode, bad.stderr.strip())
