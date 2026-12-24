"""Replays a recorded whisper-stream fixture the way whisper-stream writes it: one flushed write per
step (each step starts by clearing the line), with a pause between steps, so the reader sees the
partials arrive live. Usage: python3 tests/feed.py tests/fixtures/whisper_sliding.txt"""
import re
import sys
import time

data = open(sys.argv[1], "rb").read()
out = sys.stdout.buffer
for chunk in re.split(rb"(?=\x1b\[2K\r {100})", data):
    if chunk:
        out.write(chunk)
        out.flush()
        time.sleep(0.05)
