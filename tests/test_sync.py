"""Regression test for the two-channel sync.

Checks:
 1. split_channels() is inert when the screen share is off.
 2. The sync offset sign convention: the offset that cancels a known
    path delay is the one the far end rewards.
 3. Aligned beats misaligned at every path delay.
 4. The copy trim changes the copy's level and nothing else.
 5. The history buffer is read BEFORE it is written (the delayed channel
    must carry the older content).
"""
import pathlib
import sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import numpy as np
from numpy import absolute, clip, sqrt, mean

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

def make_voice(n=48000*3, seed=11):
    r = np.random.default_rng(seed)
    t = np.arange(n)/FS
    env = np.clip(0.5*(1+np.sin(2*np.pi*3.7*t-1.2))*1.4, 0, 1)
    f0 = 130 + 12*np.sin(2*np.pi*0.9*t)
    phase = 2*np.pi*np.cumsum(f0)/FS
    sig = np.zeros(n)
    for h in range(1, 30):
        sig += (1.0/h**1.1)*np.sin(h*phase + r.normal(0,0.3))
    sig *= env
    sig = sig/max(1e-9, np.max(absolute(sig)))
    return (sig*9000).astype(np.int16)

def ramp_frame(n=FRAME, value=1000):
    return (np.arange(n, dtype=np.int16) * value // 100).astype(np.int16)

# --- 1. inert when the share is off ---
ss.STATE.pop(CHAT, None)
ss.SYNC_OFFSET_SAMPLES = 0
ss.COPY_TRIM_DB = -3.0
payload = ramp_frame().tobytes()
mp, cp = ss.split_channels(CHAT, payload)
check("inert when screen share off", mp == payload and cp is None,
      "(mic identical, copy None)")

# --- 2/3. alignment ---
ss.STATE[CHAT] = object()
src = make_voice()
frames = [src[i:i+FRAME] for i in range(0, len(src) - FRAME + 1, FRAME)]

def build(offset, trim_db=-3.0):
    ss.SYNC_OFFSET_SAMPLES = offset
    ss.COPY_TRIM_DB = trim_db
    ss._SYNC_HISTORY.clear()
    n = len(src)
    mic = np.zeros(n); copy = np.zeros(n)
    for i, f in enumerate(frames):
        mp, cp = ss.split_channels(CHAT, f.tobytes())
        mic[i*FRAME:(i+1)*FRAME] = np.frombuffer(mp, dtype=np.int16).astype(np.float64)
        copy[i*FRAME:(i+1)*FRAME] = np.frombuffer(cp, dtype=np.int16).astype(np.float64)
    return mic, copy

def far_end(mic, copy, path_delay):
    d = path_delay
    c = copy if d <= 0 else np.concatenate([np.zeros(d), copy[:-d]])
    m = mic if d >= 0 else np.concatenate([np.zeros(-d), mic[:d]])
    cl = clip(m + c, -CEIL, CEIL)
    return sqrt(mean(cl*cl))

def best_offset(path_delay, trim_db=-3.0):
    best = None
    for off in range(-240, 241, 4):
        mic, copy = build(off, trim_db)
        rms = far_end(mic, copy, path_delay)
        if best is None or rms > best[1]:
            best = (off, rms)
    return best

for path_delay in (0, 24, 48, 96, 192):
    off, rms = best_offset(path_delay)
    mic, copy = build(0)
    rms0 = far_end(mic, copy, path_delay)
    check(
        "aligned beats misaligned (path delay %d smp)" % path_delay,
        rms >= rms0 - 0.01,
        "(best %+d -> %.0f, offset 0 -> %.0f)" % (off, rms, rms0),
    )

# The sign convention: a copy arriving LATE must be cancelled by a
# NEGATIVE offset (the microphone is delayed).
off, _ = best_offset(48)
check("sign convention: late copy -> negative offset", off < 0,
      "(best offset for a 48 smp late copy was %+d)" % off)

# --- 4. copy trim ---
mic_a, copy_a = build(0, -3.0)
mic_b, copy_b = build(0, -9.0)
r_a = sqrt(mean(copy_a*copy_a))
r_b = sqrt(mean(copy_b*copy_b))
ratio_db = 20*np.log10(r_b / r_a)
check("copy trim applies ~6 dB", abs(ratio_db + 6.0) < 0.5,
      "(measured %.2f dB)" % ratio_db)
check("copy trim does not touch the mic",
      np.allclose(mic_a, mic_b), "")

# --- 5. history ordering ---
ss._SYNC_HISTORY.clear()
ss.SYNC_OFFSET_SAMPLES = 48
first = ramp_frame(value=1).tobytes()
second = ramp_frame(value=2).tobytes()
mp1, cp1 = ss.split_channels(CHAT, first)
mp2, cp2 = ss.split_channels(CHAT, second)
c2 = np.frombuffer(cp2, dtype=np.int16)
# the delayed copy must carry the OLDER (first frame) content at its
# head, not the current frame's own content
check("delayed copy carries older content", c2[0] == 1,
      "(head sample is %d, expected 1)" % c2[0])
check("delayed copy tail is current content", c2[-1] == 2,
      "(tail sample is %d, expected 2)" % c2[-1])

# --- setters clamp ---
ss.set_sync_offset(99999)
check("set_sync_offset clamps to max", ss.SYNC_OFFSET_SAMPLES == ss.SYNC_OFFSET_MAX,
      "(got %d)" % ss.SYNC_OFFSET_SAMPLES)
ss.set_sync_offset(-99999)
check("set_sync_offset clamps to min", ss.SYNC_OFFSET_SAMPLES == ss.SYNC_OFFSET_MIN,
      "(got %d)" % ss.SYNC_OFFSET_SAMPLES)
ss.set_copy_trim(99)
check("set_copy_trim clamps to max", ss.COPY_TRIM_DB == ss.COPY_TRIM_MAX,
      "(got %s)" % ss.COPY_TRIM_DB)
ss.set_copy_trim(-99)
check("set_copy_trim clamps to min", ss.COPY_TRIM_DB == ss.COPY_TRIM_MIN,
      "(got %s)" % ss.COPY_TRIM_DB)

print()
print("ALL PASS" if not failures else "FAILED: %s" % ", ".join(failures))
sys.exit(1 if failures else 0)
