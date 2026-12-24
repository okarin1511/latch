"""Writes the whisper-stream fixtures: byte for byte what whisper.cpp's examples/stream/stream.cpp
(ggml-org/whisper.cpp at 0b3587acdd) prints to stdout, with the transcription text made up.

  whisper_sliding.txt   --step 500 --length 2000: every step clears the line (ESC[2K, \\r, 100
                        spaces, ESC[2K, \\r) and prints the window's text without a newline, flushed;
                        every n_new_line = length/step - 1 = 3 steps it prints "\\n" and starts a new
                        window. Text from whisper has a leading space.
  whisper_vad.txt       --step 0 (VAD): each transcription is a "### Transcription N START | ..." block
                        with timestamped segments, then "### Transcription N END". No partials.

Both start with "[Start speaking]\\n". Run: python3 tests/fixtures/make_whisper.py
"""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
CLEAR = "\x1b[2K\r" + " " * 100 + "\x1b[2K\r"

windows = [  # what each of the 3 steps of a window transcribed so far
    [" Open", " Open Safari.", " Open Safari."],
    [" [BLANK_AUDIO]", " [BLANK_AUDIO]", " [BLANK_AUDIO]"],
    [" Set the", " Set the volume to", " Set the volume to 30."],
    [" (keyboard clicking)", " (keyboard clicking)", " (keyboard clicking)"],
    [" New note", " New note about the", " New note about the launch plan."],
    [" What's the", " What time is it?", " What time is it?"],
]


def ts(ms):
    return "%02d:%02d:%02d.%03d" % (ms // 3600000, ms // 60000 % 60, ms // 1000 % 60, ms % 1000)


def sliding():
    out = ["[Start speaking]\n"]
    for steps in windows:
        for i, text in enumerate(steps):
            out.append(CLEAR + text)
            if i == len(steps) - 1:
                out.append("\n")
    return "".join(out)


def vad():
    out = ["[Start speaking]\n"]
    t = 0
    for n, steps in enumerate(windows):
        out.append("\n### Transcription %d START | t0 = %d ms | t1 = %d ms\n\n" % (n, t, t + 2000))
        segs = [steps[-1]] if n != 4 else [" New note about", " the launch plan."]
        for k, seg in enumerate(segs):
            out.append("[%s --> %s]  %s\n" % (ts(k * 1000), ts(k * 1000 + 1000), seg))
        out.append("\n### Transcription %d END\n" % n)
        t += 2000
    return "".join(out)


if __name__ == "__main__":
    for name, text in (("whisper_sliding.txt", sliding()), ("whisper_vad.txt", vad())):
        with open(os.path.join(HERE, name), "w", newline="") as f:
            f.write(text)
