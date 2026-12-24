"""Writes a transcript stream the way whisper.cpp's whisper-stream prints it: each step rewrites the
current line (ESC[2K + \\r) without a newline, flushed, and a newline ends the segment. Pauses between
writes so the reader sees each step as its own chunk."""
import sys
import time

steps = [["open", "open saf", "open safari"], ["what time", "what time is it"], ["banana split"]]
out = sys.stdout.buffer
time.sleep(1.0)  # let the reader start up first
for seg in steps:
    for text in seg:
        out.write(b"\x1b[2K\r" + b" " * 20 + b"\x1b[2K\r" + text.encode())
        out.flush()
        time.sleep(0.3)
    out.write(b"\n")
    out.flush()
    time.sleep(0.3)
