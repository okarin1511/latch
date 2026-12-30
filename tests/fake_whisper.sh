#!/bin/sh
# Stands in for whisper.cpp's whisper-stream, so `latch mic` is tested without a microphone. Logs its
# arguments to stderr (the model as its last two path parts), as the real one logs there, then prints
# the recorded session $FAKE_WHISPER_FIXTURE on stdout. FAKE_WHISPER_FAIL=mic fails the way SDL does
# when it can't open a capture device; FAKE_WHISPER_FAIL=model the way a bad model file does.
args=""
while [ $# -gt 0 ]; do
  if [ "$1" = "-m" ]; then args="$args -m $(basename "$(dirname "$2")")/$(basename "$2")"; shift 2; continue; fi
  args="$args $1"; shift
done
echo "fake whisper-stream:$args" >&2
case "$FAKE_WHISPER_FAIL" in
  mic) echo "init: couldn't open an audio device for capture: Audio device not available!" >&2
       echo "main: audio.init() failed!" >&2; exit 1 ;;
  model) echo "whisper_init_from_file_with_params_no_state: failed to load model" >&2
         echo "error: failed to initialize whisper context" >&2; exit 2 ;;
esac
[ -n "$FAKE_WHISPER_FIXTURE" ] && cat "$FAKE_WHISPER_FIXTURE"
exit 0
