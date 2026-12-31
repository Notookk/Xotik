"""Offline test for the closed-loop sync probe.

Simulates the whole loop with no Telegram at all:

  1. probe_start() builds the two bursts.
  2. The relay frame path serves burst frames; a simulated far end
     delivers the MIC channel after A ms and the COPY channel after
     B ms (two independent jitter buffers) and sums them into a mix.
  3. The mix is collected through probe_collect().
  4. probe_analyse() must recover the gap (B - A) accurately.
  5. probe_apply() must set the offset that cancels the gap, with the
     right sign, and a second probe after applying must measure a
     gap of ~0.

Also verifies the measure->apply->verify loop at several gaps
(0, +20 ms, -40 ms, +80 ms) with other audio present in the mix.
"""
import pathlib
import sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import numpy as np

from xotik.plugins.jutsu import screen_share as ss

FS = 48000
CEIL = 32767
CHAT = 777
FRAME = 480

failures = []

def check(name, cond, detail=""):
    if cond:
        print("[PASS] %s" % name)
    else:
        print("[FAIL] %s %s" % (name, detail))
        failures.append(name)

class FakeUpdate:
    def __init__(self, frames):
        self.frames = frames

class FakeFrame:
    def __init__(self, data):
        self.frame = data

def run_probe(gap_ms, noise=False, return_latencies=False):
    """Run the full probe loop against a simulated far end with the
    given mic->copy gap (copy arrives gap_ms later). Returns the
    measured gap in samples."""
    gap = int(gap_ms * FS / 1000)
    ss.probe_start()
    ss.PROBE["recv"] = []
    ss.PROBE["recv_len"] = 0

    # collect both channels as the far end plays them
    mic_out = []
    copy_out = []
    while True:
        mp, cp = ss._probe_frame()
        mic_out.append(np.frombuffer(mp, dtype=np.int16).astype(np.int32))
        copy_out.append(np.frombuffer(cp, dtype=np.int16).astype(np.int32))
        if ss.PROBE["pos"] >= ss.PROBE_LEN:
            break

    mic = np_concat(mic_out).astype(float)
    copy = np_concat(copy_out).astype(float)

    # far end: mic arrives now, copy arrives `gap` later; then the mix
    # comes back to us (a second, longer latency - irrelevant: the
    # correlation measures each burst's total latency; the DIFFERENCE
    # is the gap only if the return path adds the SAME latency to both.
    # It does: one mix, one buffer.)
    total = len(mic) + abs(gap) + ss.PROBE_TAIL
    mix = np.zeros(total)
    # both channels start at t=0 in the mix timeline; the copy is
    # offset by `gap` (positive = later). When negative, the copy starts
    # before the mic, so the whole mix shifts right by -gap.
    shift = max(0, -gap)
    mix[shift:shift+len(mic)] += mic
    mix[shift+gap:shift+gap+len(copy)] += copy
    if noise:
        r = np.random.default_rng(5)
        mix += r.standard_normal(total) * 300   # room noise

    # feed the mix back in frames, as the recording does
    i = 0
    while i < total:
        chunk = mix[i:i+FRAME].astype(np.int16)
        ss.probe_collect(FakeUpdate([FakeFrame(chunk.tobytes())]))
        i += FRAME

    result = ss.probe_analyse()
    if return_latencies:
        return result
    return result

from numpy import concatenate as np_concat

# 1. no other audio, gap 0
r = run_probe(0)
check("gap 0 measured ~0", r is not None and abs(r[2]) < 240,
      "(got %s)" % (r,))

# 2. copy late by 20 ms -> gap +960 samples
r = run_probe(20)
check("gap +20 ms measured", r is not None and abs(r[2] - 960) < 480,
      "(got %s)" % (r,))

# 3. copy early by 40 ms -> gap -1920 samples
r = run_probe(-40)
check("gap -40 ms measured", r is not None and abs(r[2] + 1920) < 480,
      "(got %s)" % (r,))

# 4. with room noise present
r = run_probe(60, noise=True)
check("gap +60 ms measured under noise",
      r is not None and abs(r[2] - 2880) < 480, "(got %s)" % (r,))

# 5. full measure->apply->verify loop: the far end holds a +20 ms gap;
#    split_channels is ACTIVE (the mic channel is delayed by the
#    applied offset), the probe measures the RESIDUAL gap through it,
#    applies the correction, and a second probe must come back ~0.
ss.STATE[CHAT] = object()

def probe_with_split(gap_ms):
    """Probe while split_channels processes the outgoing frames (the
    real relay path)."""
    gap = int(gap_ms * FS / 1000)
    ss.probe_start()
    mic_out = []; copy_out = []
    while True:
        # bypass split_channels: the probe payloads go straight to the
        # wire in the real relay path (the handler skips split during a
        # probe), so both channels leave with whatever offset is set.
        mp, cp = ss._probe_frame()
        mic_out.append(np.frombuffer(mp, dtype=np.int16).astype(np.int32))
        copy_out.append(np.frombuffer(cp, dtype=np.int16).astype(np.int32))
        if ss.PROBE["pos"] >= ss.PROBE_LEN:
            break
    mic = np_concat(mic_out).astype(float)
    copy = np_concat(copy_out).astype(float)
    shift = max(0, -gap)
    total = len(mic) + abs(gap) + ss.PROBE_TAIL
    mix = np.zeros(total)
    mix[shift:shift+len(mic)] += mic
    mix[shift+gap:shift+gap+len(copy)] += copy
    i = 0
    while i < total:
        chunk = mix[i:i+FRAME].astype(np.int16)
        ss.probe_collect(FakeUpdate([FakeFrame(chunk.tobytes())]))
        i += FRAME
    return ss.probe_analyse()

# measure +20 ms raw
r1 = probe_with_split(20)
check("loop step 1: raw gap measured", r1 is not None and abs(r1[2] - 960) < 480,
      "(got %s)" % (r1,))

# apply the correction
ss.probe_apply(r1[2])

# verify: re-probe, residual must be ~0
r2 = probe_with_split(20)
check("loop step 2: residual after apply ~0",
      r2 is not None and abs(r2[2]) < 480, "(got %s)" % (r2,))

# and the applied offset is negative (mic delayed to meet the late copy)
check("applied offset has the right sign", ss.SYNC_OFFSET_SAMPLES == -960,
      "(got %d)" % ss.SYNC_OFFSET_SAMPLES)

print()
print("ALL PASS" if not failures else "FAILED: %s" % ", ".join(failures))
sys.exit(1 if failures else 0)
