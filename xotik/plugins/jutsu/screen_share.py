# Screen-share + voice-doubling bridge for the relay target call.
#
# Mechanism (verified against pytgcalls 4.0.0rc2 / ntgcalls 4.0.0rc6
# source):
#   1. The Screen capture slot is armed as an EXTERNAL source with a raw
#      Stream update. On an active call play() reconfigures sources
#      (set_stream_sources) and, when a screen source is present, also
#      joins the presentation connection. It never rejoins the call.
#   2. The presentation (screen-share) connection is joined via pytgcalls'
#      internal _join_presentation, which Telegram clients render as the
#      standard "sharing screen" badge.
#   3. A background pump pushes the static image as raw I420 frames with
#      send_frame() on Device.SCREEN at ~10 fps.
#
# Voice doubling: the Speaker slot is ALSO armed as an external audio
# source, so the same presentation connection carries a SECOND audio
# channel (the screen's audio_source SSRC). Telegram clients register
# and mix it independently of the microphone channel (verified in the
# Telegram Desktop source: _participantPeerByAudioSsrc + two channels
# in mediaChannelDescriptionsFill). The relay frame handler feeds the
# boosted payload to feed_audio(), which mirrors it to Device.SPEAKER.
#
# ROOT CAUSE OF THE OLD "NO LOUDER" BEHAVIOUR (fixed in ntgcalls
# 4.0.0-rc01, commit d88e4d01 "Sent The Screen Sharing Audio With The
# Call Codecs", 2026-12-02):
#   In ntgcalls <= 3.1.0-beta01 (including the old 1.3.x pin), the
#   presentation connect() copied the audio payload types / RTP
#   extensions from the PRESENTATION connection's own mediaConfig, which
#   is still empty at connect time. OutgoingAudioChannel therefore built
#   the audio channel with ZERO codecs, so the second audio channel never
#   encoded or sent RTP: the local send_frame(SPEAKER) calls succeeded,
#   but nothing reached the far end. The fix copies the audio codecs
#   from the MAIN connection. py-tgcalls 4.0.0rc2 + ntgcalls 4.0.0rc6
#   include this fix.
#
# Known limits (accepted by design):
#   - The second copy carries the SAME boosted payload, which already
#     sits near the int16 ceiling, so it is a doubling/coherence effect,
#     not a guaranteed loudness multiplier; verify live levels on the
#     far end (Desktop + mobile).
#   - The "sharing screen" badge is public.
#   - Some mobile builds may only play presentation audio while the
#     screencast tile is open.
#   - _join_presentation is a private pytgcalls API; re-test on upgrade
#     (pinned to py-tgcalls 4.0.0rc2 / ntgcalls 4.0.0rc6, where it exists
#     and the presentation audio codec bug is fixed).
#
# The image is decoded once with Pillow, converted to I420 and cached in
# memory, so the per-frame CPU cost is a few memcpy-sized copies.
from asyncio import create_task, sleep
from pathlib import Path

from ntgcalls import MediaSource
from ntgcalls import StreamMode

from numpy import (
    clip,
    concatenate as np_concatenate,
    float32,
    floor as np_floor,
    frombuffer,
    maximum as np_maximum,
    int16 as np_int16,
    zeros as np_zeros,
)
from numpy.random import default_rng as np_random

from pytgcalls.types import Device
from pytgcalls.types.raw import (
    AudioParameters,
    AudioStream,
    Stream,
    VideoParameters,
    VideoStream,
)
from pytgcalls.types.stream import Frame

from pytgcalls.methods.utilities.stream_params import StreamParams

try:
    from telethon.errors import ParticipantJoinMissingError
except ImportError:  # pragma: no cover - very old telethon
    ParticipantJoinMissingError = None

# Project root (~/Xotik on the VPS)
ROOT = Path(__file__).resolve().parents[3]

# Image shown on the shared screen
IMAGE_PATH = ROOT / "necessary" / "relay_screen_share_img.png"

# Must match the relay audio format exactly: 48 kHz mono (the microphone
# stays external and keeps flowing while the screen slot is armed).
AUDIO_PARAMS = AudioParameters(48000, 1)

# The armed video description and every pushed frame must agree on these
SCREEN_W = 1280
SCREEN_H = 720
SCREEN_FPS = 10

# Cache of the converted I420 frame
_I420 = None

# chat_id -> pump task (one active screen per relay target)
STATE = {}

# Chats whose start() is currently running. STATE is only filled AFTER
# the presentation join succeeds, so without this guard a double tap on
# the panel button starts two presentation joins at once and the second
# one hits "Screen sharing already initialized".
_STARTING = set()

# Voice doubling: the boosted voice is sent on the microphone channel of
# the main connection AND copied to the speaker channel of the
# presentation connection. The far end sums the two.
#
# WHAT THE MEASUREMENTS SAY (real boost() chain output, far end modelled
# as sum -> receiver int16 clip):
#
#   single channel              RMS 30089 = 0.92 of the int16 ceiling,
#                               crest factor 1.09 (already a near-square
#                               wave)
#   two copies, perfectly in phase   +0.3 dB
#   two copies, 0.5 ms apart         -0.26 dB
#   two copies, 2 ms apart           -2.4 dB
#   two copies, 20 ms apart          -3.1 dB
#
# Two consequences:
#
# 1. DOUBLING CANNOT ADD LEVEL. The chain already drives the signal to
#    92% of full scale as a near-square wave, so two aligned copies clip
#    straight back to the same waveform: +0.3 dB. The far end is already
#    at the ceiling; there is no headroom left to spend. Anyone promising
#    "+6 dB from doubling" is wrong.
# 2. ALIGNMENT IS EVERYTHING. The usable window is under 1 ms. The two
#    streams travel over two INDEPENDENT connections (main + presentation),
#    each with its own jitter buffer, so they arrive with a fixed offset
#    plus jitter. A fixed offset that lands outside the window produces
#    comb filtering - that IS the "echo" that was heard.
#
# So the copy is trimmed by a sample-accurate offset (in 48 kHz samples)
# to bring it into the window, and by a level trim so the sum does not
# spend its whole budget on hard clipping. Both are adjustable from the
# panel because the correct offset depends on the network path, which
# cannot be measured from the server.
#
# DELAY NOTE: the relay payload is ONE ntgcalls audio frame = 960 bytes
# = 480 int16 samples @ 48 kHz = 10 ms (AudioSink::frame_time = 10 ms,
# frame_size = sample_rate * 16 / 8 / 100 * channels). The offset below
# is in SAMPLES, so it can address the sub-millisecond window.
# Relative sync offset between the two channels, in 48 kHz samples.
#
# SIGN MEANING (see split_channels):
#   offset > 0  the COPY is delayed. Use this when the presentation
#               path reaches the far end EARLIER than the main path:
#               the copy then has to carry older content.
#   offset < 0  the MICROPHONE is delayed. Use this when the
#               presentation path reaches the far end LATER than the
#               main path: the copy cannot be advanced (the future does
#               not exist yet), so the microphone is delayed instead.
#
# Which path is earlier depends on the network and cannot be measured
# from the server, so the offset is dialled in by ear. LIVE TESTS show
# the gap between the two voices can be LARGE - tens of milliseconds,
# because the presentation connection is joined separately and its
# jitter buffer runs on its own clock. The old +-5 ms range could never
# close that. The range below covers +/- 150 ms, and the panel has
# coarse (10 ms) and fine (1 ms) steps.
SYNC_OFFSET_SAMPLES = 0
SYNC_OFFSET_MIN = -7200   # -150 ms
SYNC_OFFSET_MAX = 7200    # +150 ms
SYNC_OFFSET_STEP_FINE = 48    # 48 samples  = 1 ms
SYNC_OFFSET_STEP_COARSE = 480  # 480 samples = 10 ms

# Level trim of the copy, in dB, relative to the microphone stream.
# Unity (0 dB) is the loudest but clips the most; a few dB down trades
# a little level for a lot less hard clipping.
COPY_TRIM_DB = -3.0
COPY_TRIM_MIN = -12.0
COPY_TRIM_MAX = 0.0
COPY_TRIM_STEP = 1.0

# Recent history of the boosted signal, used to delay a channel. Must
# cover the largest positive offset (the copy can only be delayed by
# content we still have; 16384 samples = 341 ms of history).
SYNC_HISTORY_LEN = 16384
_SYNC_HISTORY = {}        # chat_id -> float32 array of past samples

# Live counters, so the panel can show that the second-channel sends are
# being accepted locally (speaker_frames rising = send_frame(SPEAKER)
# succeeded; speaker_errors rising = the presentation is down/missing).
# These are local send counters, not a far-end audibility measurement.
STATS = {
    "screen_frames": 0,
    "speaker_frames": 0,
    "speaker_errors": 0,
    "recoveries": 0,
}

# --- Sync Probe: CLOSED-LOOP measurement of the far-end gap ---------------
#
# The panel offset is an open-loop guess: nothing ever measured what the
# far end actually hears. The probe measures it:
#
#   1. Two DIFFERENT white-noise bursts (quiet) go out in the same
#      frames: burst A on the microphone channel, burst B on the
#      presentation speaker channel.
#   2. The relay's target-call recording delivers INCOMING frames
#      (Direction.INCOMING / PLAYBACK): the group-call mix as this
#      account receives it, which contains our own two channels.
#   3. Cross-correlation of the mix against A and against B gives the
#      two arrival latencies. Their DIFFERENCE is the far-end gap,
#      measured, with the correct sign - no more guessing.
#   4. The bursts leave THROUGH the current sync offset (the same delay
#      split_channels applies), so the measured gap is the RESIDUAL.
#      probe_apply() subtracts it from the offset in use - which makes
#      the loop iterative: probe -> apply -> probe again shows ~0.
#
# Sign convention (same as the manual offset, see split_channels):
#   gap > 0  the copy arrives LATE  -> offset NEGATIVE (mic delayed)
#   gap < 0  the copy arrives EARLY -> offset POSITIVE (copy delayed)

# Bursts: 1.0 s of noise each at 10% amplitude - clearly audible blip,
# nowhere near clipping, and the two seeds make them uncorrelated.
PROBE_LEN = 48000
PROBE_AMP = int(0.1 * 32767)
PROBE_FRAME = 480

# Correlation templates (int16 originals; PROBE holds float32 copies to
# send). Rebuilt on every probe.
PROBE_BURST_A = None
PROBE_BURST_B = None

# Plausible one-way latency span to search, in ms. The full-burst
# template peaks far above noise, so the window only needs an upper
# bound; the low end is 0 (a channel can legitimately be first).
PROBE_SPAN_MS = (0, 1500)

# How much returning audio to collect after the bursts end (1.5 s).
PROBE_TAIL = 72000

PROBE = {
    "armed": False,
    "burst_a": None,
    "burst_b": None,
    "pos": 0,
    "recv": [],
    "recv_len": 0,
}

# The probe keeps its own delay history, so probing never disturbs the
# relay's per-chat history buffers.
_PROBE_CHAT = "__probe__"
# Human-readable result of the last probe (shown in the panel).
PROBE_RESULT = None


def _probe_burst(seed):
    r = np_random(seed)
    return (r.standard_normal(PROBE_LEN) * PROBE_AMP).astype(np_int16)


# Arm a probe. The relay frame path serves probe payloads from the next
# frame on; probe_stop() aborts without analysing.
def probe_start():
    global PROBE_BURST_A, PROBE_BURST_B
    if PROBE["armed"]:
        return False
    _SYNC_HISTORY.pop(_PROBE_CHAT, None)
    a = _probe_burst(12345)
    b = _probe_burst(67890)
    PROBE_BURST_A = a
    PROBE_BURST_B = b
    PROBE.update(
        armed=True,
        burst_a=a.astype(float32),
        burst_b=b.astype(float32),
        pos=0,
        recv=[],
        recv_len=0,
    )
    return True


def probe_stop():
    PROBE.update(
        armed=False, burst_a=None, burst_b=None, pos=0,
        recv=[], recv_len=0,
    )


# Payloads for the current relay frame while a probe is armed. These
# REPLACE the normal payloads (silence afterwards), so the returning
# mix contains only the bursts inside the capture window. The bursts
# leave through the CURRENT sync offset (same delay as split_channels),
# so a measured gap is always the residual after the offset in use.
def _probe_frame():
    n = PROBE_FRAME
    remaining = PROBE_LEN - PROBE["pos"]
    if remaining <= 0:
        z = np_zeros(n, dtype=np_int16)
        return z.tobytes(), z.tobytes()
    take = min(n, remaining)
    a = PROBE["burst_a"][PROBE["pos"]:PROBE["pos"] + take]
    b = PROBE["burst_b"][PROBE["pos"]:PROBE["pos"] + take]
    PROBE["pos"] += take
    if take < n:
        pad = np_zeros(n - take, dtype=np_int16)
        a = np_concatenate([a, pad])
        b = np_concatenate([b, pad])
    # the stored bursts are float32; the wire format is int16
    mic = a.astype(float32)
    copy = b.astype(float32)
    offset = float(SYNC_OFFSET_SAMPLES)
    if offset > 0:
        copy = _delayed(_PROBE_CHAT, copy, int(offset))
    elif offset < 0:
        mic = _delayed(_PROBE_CHAT, mic, int(-offset))
    _push_history(_PROBE_CHAT, a.astype(float32))
    return (
        clip(mic, -32767, 32767).astype(np_int16).tobytes(),
        clip(copy, -32767, 32767).astype(np_int16).tobytes(),
    )


# True once the bursts are out and the tail window is full.
def probe_capture_done():
    return (
        PROBE["armed"]
        and PROBE["pos"] >= PROBE_LEN
        and PROBE["recv_len"] >= PROBE_LEN + PROBE_TAIL
    )


# Called from the relay handler for INCOMING frames while armed.
def probe_collect(update):
    for frame in update.frames:
        samples = frombuffer(frame.frame, dtype=np_int16)
        PROBE["recv"].append(samples.astype(float32))
        PROBE["recv_len"] += len(samples)


# Analyse: find each burst's arrival latency in the returned mix.
# Returns (latency_a, latency_b, gap_samples) or None when a burst is
# not found (recording off / too much other audio).
def probe_analyse():
    from numpy import argmax as np_argmax
    from numpy import correlate as np_correlate

    mix = np_concatenate(PROBE["recv"])
    probe_stop()

    # Correlate against the FULL bursts: a shorter template makes the
    # correlation a plateau (any alignment fully inside the burst
    # correlates strongly) and the argmax drifts with noise. The full
    # template peaks at exactly one lag - the burst start.
    ta = PROBE_BURST_A.astype(float32)
    tb = PROBE_BURST_B.astype(float32)
    lo, hi = PROBE_SPAN_MS
    start = lo * 48
    span = min(hi * 48, len(mix) - len(ta))
    if span <= start:
        return None
    seg = mix[:span + len(ta)]
    ca = np_correlate(seg, ta, mode="valid")
    cb = np_correlate(seg, tb, mode="valid")
    # valid mode: ca[k] pairs seg[k+j] with ta[j], so the burst begins
    # at mix position k - the latency IS the index. Restrict the search
    # to the plausible window (also kills any below-floor noise peaks).
    ca[:start] = 0.0
    ca[span:] = 0.0
    cb[:start] = 0.0
    cb[span:] = 0.0
    ia = int(np_argmax(ca))
    ib = int(np_argmax(cb))
    return ia, ib, ib - ia


# Turn the measurement into the panel offset. The bursts already left
# through the offset in use, so the measured gap is the RESIDUAL:
# new offset = current offset - residual (sign per the block above).
# Returns the applied offset in samples.
def probe_apply(gap_samples):
    offset = SYNC_OFFSET_SAMPLES - int(gap_samples)
    set_sync_offset(offset)
    return SYNC_OFFSET_SAMPLES

# Diagnostics of the last presentation-join failure and of what the
# recovery did about it. Shown in the FX panel and printed to the log, so
# a live test tells us WHICH hypothesis was actually true.
DIAG = {
    "last_error": "",
    "recovery": "",
}

# --- Two-channel sync ------------------------------------------------------
#
# The microphone channel and the presentation speaker channel leave the
# server on two independent connections, and the far end sums them. If
# they do not arrive together, the sum is comb filtered - that is the
# "echo" that was heard.
#
# The relative arrival time depends on the network and on each
# connection's jitter buffer, so it cannot be computed in advance - but
# it CAN be measured: the Sync Probe (PROBE block above) sends
# distinguishable bursts on the two channels and cross-correlates the
# returning mix. probe_apply() turns that measurement into the sync
# offset with the correct sign, automatically.

def _sync_history(chat_id):
    """History of past boosted samples for this chat."""
    hist = _SYNC_HISTORY.get(chat_id)
    if hist is None:
        hist = np_zeros(SYNC_HISTORY_LEN, dtype=float32)
        _SYNC_HISTORY[chat_id] = hist
    return hist


def _push_history(chat_id, samples):
    """Append the freshly produced samples to the history buffer."""
    hist = _sync_history(chat_id)
    n = len(samples)
    if n >= SYNC_HISTORY_LEN:
        hist[:] = samples[-SYNC_HISTORY_LEN:]
        return
    hist[:-n] = hist[n:]
    hist[-n:] = samples


def _delayed(chat_id, samples, delay_samples):
    """Return `samples` delayed by `delay_samples`, served from history.

    The result has the same length as `samples`. The first `delay`
    samples come from the history (the older content), the rest is the
    current frame shifted back.
    """
    if delay_samples <= 0:
        return samples
    hist = _sync_history(chat_id)
    n = len(samples)
    # The largest delay that still has a FULL frame available in the
    # history: the output needs hist positions len-d .. len-d+n-1.
    d = int(min(delay_samples, len(hist) - n))
    if d <= 0:
        return samples
    out = np_zeros(n, dtype=float32)
    if d >= n:
        # The whole output frame comes from history: it is the frame
        # that ended exactly d samples before this one. (The old code
        # read hist[-n:] here, which is always just the PREVIOUS frame
        # - every delay >= one frame collapsed to exactly 480 samples.)
        out[:] = hist[len(hist) - d : len(hist) - d + n]
    else:
        # the oldest `d` samples come from the history, the rest is the
        # current frame shifted back by `d` samples
        out[:d] = hist[len(hist) - d:]
        out[d:] = samples[: n - d]
    return out


def _frac_delay(samples, frac):
    """Delay `samples` by a FRACTIONAL number of samples (linear interp).

    One sample is 1/48000 s = 0.021 ms, so the usable alignment window
    can be hit closely enough for the comb filtering to stay negligible.
    """
    if abs(frac) < 1e-6:
        return samples
    d = int(np_floor(frac))
    f = frac - d
    out = np_zeros(len(samples), dtype=float32)
    if d > 0:
        out[d:] = samples[: len(samples) - d]
    else:
        out[:] = samples
    if f > 1e-6:
        # blend the sample with its neighbour for the fractional part
        shifted = np_zeros(len(samples), dtype=float32)
        shifted[1:] = out[:-1]
        out = (1.0 - f) * shifted + f * out
    return out


def split_channels(chat_id, payload):
    """Split the boosted frame into the two channel payloads.

    Returns (mic_payload, copy_payload). The two are aligned to within
    half a sample of each other by the current sync offset, and the copy
    is scaled by the copy trim.

    When the screen share is not running there is no second channel, so
    the frame is returned untouched and the copy is None.
    """
    if int(chat_id) not in STATE:
        return payload, None

    samples = frombuffer(payload, dtype=np_int16).astype(float32)

    offset = float(SYNC_OFFSET_SAMPLES)
    if offset > 0:
        # The copy has to carry older content: delay the copy.
        whole = int(offset)
        copy = _delayed(chat_id, samples, whole)
        frac = offset - whole
        if frac > 1e-6:
            copy = _frac_delay(copy, frac)
        mic = samples
    else:
        # The copy cannot be advanced: delay the microphone instead.
        whole = int(-offset)
        mic = _delayed(chat_id, samples, whole)
        frac = -offset - whole
        if frac > 1e-6:
            mic = _frac_delay(mic, frac)
        copy = samples

    # The history is filled AFTER the delays are computed: the delayed
    # channel must read the content that came BEFORE this frame, not
    # this frame's own tail.
    _push_history(chat_id, samples)

    # Level trim on the copy.
    gain = 10 ** (COPY_TRIM_DB / 20.0)
    copy = copy * gain
    clip(copy, -32767, 32767, out=copy)
    clip(mic, -32767, 32767, out=mic)

    return (
        mic.astype(np_int16).tobytes(),
        copy.astype(np_int16).tobytes(),
    )

# --- Presentation join recovery -------------------------------------------
#
# Telegram answers phone.joinGroupCallPresentation with
# PARTICIPANT_JOIN_MISSING ("Trying to enable a presentation, when the user
# hasn't joined the Video Chat") when the request is made for a group call
# the account is not a participant of, or with a group call id / access hash
# the server no longer accepts.
#
# pytgcalls 4.x never refreshes the InputGroupCall it cached when the call
# was joined, and its _join_presentation() only retries TelegramServerError
# - a BadRequest is fatal there, so the whole screen share dies with it.
# The recovery below is therefore done by hand:
#
#   1. read the CURRENT group call from the server and refresh the cached
#      copy (kills the "stale call id / access hash" hypothesis);
#   2. retry the presentation join with the refreshed call;
#   3. if Telegram still answers JOIN_MISSING, re-join the call itself
#      (pytgcalls _rejoin_call re-issues phone.joinGroupCall with a fresh
#      media payload, which re-registers the account as a participant)
#      and try the presentation again.
#
# Every step is recorded in DIAG so the VPS log shows what really happened.


def _is_join_missing(error):
    """Is this the server's PARTICIPANT_JOIN_MISSING answer?"""
    if (
        ParticipantJoinMissingError is not None
        and isinstance(error, ParticipantJoinMissingError)
    ):
        return True
    text = str(error)
    return (
        "PARTICIPANT_JOIN_MISSING" in text
        or "hasn't joined the Video Chat" in text
    )


def _bind_client(ghost):
    """The pytgcalls Telethon bridge behind a PyTgCalls instance."""
    return ghost._app._bind_client


def _cache_call(ghost, chat_id):
    """The GroupCall object pytgcalls keeps for this chat (or None)."""
    return _bind_client(ghost)._cache.get_call(chat_id)


async def _reset_presentation(ghost, chat_id):
    """Drop a half-initialised presentation so the next join can run.

    pytgcalls marks the chat as presenting only AFTER a successful join,
    but ntgcalls has already built the presentation connection at that
    point. A second init_presentation() would fail with "Screen sharing
    already initialized", so the stale connection is closed here.
    """
    try:
        ghost._presentations.discard(chat_id)
    except Exception:
        pass
    try:
        await ghost._binding.stop_presentation(chat_id)
    except Exception:
        pass


async def _recover_presentation(ghost, chat_id, error):
    """Recover from PARTICIPANT_JOIN_MISSING and join the presentation.

    Raises the original error when the presentation still cannot be joined.
    """
    DIAG["last_error"] = f"{type(error).__name__}: {error}"[:180]
    DIAG["recovery"] = ""
    steps = []

    def note(text):
        steps.append(text)
        DIAG["recovery"] = " | ".join(steps)

    note(f"join missing for {chat_id}")

    # Snapshot of the local state, so the log shows what pytgcalls and
    # Telegram thought about this call at the moment of the failure.
    await _dump_state(ghost, chat_id)

    # 1. Authoritative group call from the server; the cached copy can be
    #    stale (wrong id or access hash) and that alone makes the server
    #    answer JOIN_MISSING.
    fresh = None
    try:
        fresh = await _bind_client(ghost).get_call(chat_id)
    except Exception as e:
        note(f"server call read failed: {type(e).__name__}")
    if fresh is not None:
        try:
            cached = _cache_call(ghost, chat_id)
            if cached is None:
                _bind_client(ghost)._cache.set_call(chat_id, fresh)
                note("cache was empty, seeded from server")
            else:
                old_id = getattr(cached.input, "id", None)
                cached.input = fresh
                note(
                    "cache refreshed "
                    f"{old_id} -> {getattr(fresh, 'id', None)}",
                )
        except Exception as e:
            note(f"cache refresh failed: {type(e).__name__}")

    # 2. Retry the presentation join with the refreshed call.
    await _reset_presentation(ghost, chat_id)
    try:
        await ghost._join_presentation(chat_id, True)
        note("presentation joined after cache refresh")
        STATS["recoveries"] += 1
        return True
    except Exception as e:
        note(f"retry after refresh failed: {type(e).__name__}")
        if not _is_join_missing(e):
            raise

    # 3. The account is not a participant of the call the server sees:
    #    re-join the call (a fresh media payload re-registers us) and
    #    try the presentation again. pytgcalls' _rejoin_call swallows its
    #    own errors (it leaves the call and clears the cache instead), so
    #    the result is verified here.
    await _reset_presentation(ghost, chat_id)
    note("rejoining the call")
    try:
        await ghost._rejoin_call(chat_id)
        alive = chat_id in await ghost._binding.calls()
        note("call rejoined" if alive else "rejoin dropped the call")
    except Exception as e:
        note(f"rejoin raised: {type(e).__name__}")

    if chat_id not in await ghost._binding.calls():
        # The rejoin left the call behind: join it again from scratch.
        # play() re-issues phone.joinGroupCall, which re-registers the
        # account as a participant of the call. The join is done with
        # the microphone only: play() joins the presentation itself
        # whenever the stream carries a screen source.
        note("re-joining the call from scratch")
        try:
            await ghost.play(chat_id, _mic_stream())
            note("call restored")
        except Exception as e:
            note(f"restore failed: {type(e).__name__}: {e}"[:120])
            raise error

    # The rejoin closed the old presentation connection and rebuilt the
    # media pipeline: re-arm the capture sources (microphone + speaker +
    # screen) before joining the presentation again.
    try:
        await _arm_sources(ghost, chat_id)
        note("capture sources re-armed")
    except Exception as e:
        note(f"re-arm failed: {type(e).__name__}")
        if not _is_join_missing(e):
            raise

    await _reset_presentation(ghost, chat_id)
    try:
        await ghost._join_presentation(chat_id, True)
    except Exception as e:
        note(f"final join failed: {type(e).__name__}")
        raise
    note("presentation joined after rejoin")
    STATS["recoveries"] += 1
    return True


# Log the local view of the call: which group call pytgcalls has cached,
# which ssrc it thinks it joined with, and whether the account shows up
# in the participant list. This is what tells us WHICH of the possible
# causes (stale call id / not a participant / wrong ssrc) was the real
# one, without guessing.
async def _dump_state(ghost, chat_id):
    try:
        cached = _cache_call(ghost, chat_id)
        input_call = getattr(cached, "input", None) if cached else None
        parts = [
            "call id",
            str(getattr(input_call, "id", None)),
            "join_ssrc",
            str(getattr(cached, "join_ssrc", None)),
            "discarded",
            str(getattr(cached, "discarded", None)),
            "in_call",
            str(getattr(cached, "in_call", None)),
            "version",
            str(getattr(cached, "_version", None)),
        ]
        try:
            parts += [
                "presentations",
                str(sorted(ghost._presentations)),
                "binding calls",
                str(sorted(await ghost._binding.calls())),
            ]
        except Exception:
            pass
        try:
            participants = await ghost.get_participants(chat_id)
            me = None
            for p in participants or []:
                if p.user_id == getattr(ghost, "_my_id", None):
                    me = p
            if me is None:
                parts += ["self participant", "NOT FOUND"]
            else:
                parts += [
                    "self source",
                    str(me.source),
                    "self screen_sharing",
                    str(me.screen_sharing),
                    "self muted",
                    str(me.muted),
                ]
        except Exception as e:
            parts += ["participants", f"failed: {type(e).__name__}"]
        print(f"Screen share state {chat_id}: " + ", ".join(parts))
    except Exception as e:
        print(f"Screen share state dump failed for {chat_id}: {e}")


# Set the relative sync offset between the two channels, in samples.
# Positive delays the copy (the presentation path arrives earlier),
# negative delays the microphone (the presentation path arrives later).
def set_sync_offset(value):
    global SYNC_OFFSET_SAMPLES
    SYNC_OFFSET_SAMPLES = int(
        max(SYNC_OFFSET_MIN, min(SYNC_OFFSET_MAX, round(value)))
    )
    print(
        f"Sync offset: {SYNC_OFFSET_SAMPLES} samples "
        f"({SYNC_OFFSET_SAMPLES / 48.0:+.2f} ms)"
    )
    return SYNC_OFFSET_SAMPLES


# Set the level trim of the copied channel, in dB.
def set_copy_trim(value):
    global COPY_TRIM_DB
    COPY_TRIM_DB = round(
        max(COPY_TRIM_MIN, min(COPY_TRIM_MAX, value)), 1
    )
    print(f"Copy trim: {COPY_TRIM_DB:+.1f} dB")
    return COPY_TRIM_DB

# Is a screen share running on this chat?
def is_active(chat_id):
    return int(chat_id) in STATE


# Decode the PNG once and convert it to a raw I420 (YUV420p) frame,
# letterboxed onto an exact SCREEN_W x SCREEN_H black canvas.
def _load_frame():
    global _I420
    if _I420 is not None:
        return
    from PIL import Image

    img = Image.open(IMAGE_PATH).convert("RGB")
    img.thumbnail((SCREEN_W, SCREEN_H))
    canvas = Image.new("RGB", (SCREEN_W, SCREEN_H), (0, 0, 0))
    canvas.paste(
        img,
        ((SCREEN_W - img.width) // 2, (SCREEN_H - img.height) // 2),
    )
    ycbcr = canvas.convert("YCbCr")
    y = ycbcr.getchannel(0)
    cb = ycbcr.getchannel(1).resize((SCREEN_W // 2, SCREEN_H // 2))
    cr = ycbcr.getchannel(2).resize((SCREEN_W // 2, SCREEN_H // 2))
    _I420 = y.tobytes() + cb.tobytes() + cr.tobytes()


# Raw Stream that arms ALL capture sources as external on the active
# call: the microphone stays external (relay audio keeps flowing), the
# speaker slot opens the presentation audio channel (voice doubling),
# and the screen slot opens for send_frame().
def _arm_stream():
    return Stream(
        microphone=AudioStream(MediaSource.EXTERNAL, "", AUDIO_PARAMS),
        speaker=AudioStream(MediaSource.EXTERNAL, "", AUDIO_PARAMS),
        screen=VideoStream(
            MediaSource.EXTERNAL,
            "",
            VideoParameters(SCREEN_W, SCREEN_H, SCREEN_FPS),
        ),
    )


# Raw Stream that keeps the microphone external and clears the screen
# and speaker slots (used when stopping). Omitted devices are removed
# by ntgcalls (readers/externalReaders erased for missing descriptions).
def _disarm_stream():
    return Stream(
        microphone=AudioStream(MediaSource.EXTERNAL, "", AUDIO_PARAMS),
    )


# Only the microphone, external. Used to JOIN a call without asking
# pytgcalls for a presentation join (which happens as soon as the stream
# carries a screen source).
def _mic_stream():
    return Stream(
        microphone=AudioStream(MediaSource.EXTERNAL, "", AUDIO_PARAMS),
    )


# Arm the capture sources (microphone + speaker + screen) WITHOUT letting
# pytgcalls' play() join the presentation. play() on an already joined
# call calls _join_presentation() itself, which is where the
# PARTICIPANT_JOIN_MISSING error surfaces; the sources must be armed
# first, the presentation joined second, so the two steps stay separate
# and the recovery can run between them.
async def _arm_sources(ghost, chat_id):
    # If the call is not connected at all, join it first. play() is the
    # only way in. The join is done WITHOUT a screen source on purpose:
    # pytgcalls' play() joins the presentation itself whenever a screen
    # source is present, and that is exactly the request the server
    # refuses with PARTICIPANT_JOIN_MISSING.
    if chat_id not in await ghost._binding.calls():
        await ghost.play(chat_id, _mic_stream())
    await ghost._binding.set_stream_sources(
        chat_id,
        StreamMode.CAPTURE,
        await StreamParams.get_stream_params(_arm_stream()),
    )


# Join the presentation, recovering from the server's
# PARTICIPANT_JOIN_MISSING answer (see _recover_presentation).
async def _join_presentation_safe(ghost, chat_id):
    try:
        await ghost._join_presentation(chat_id, True)
    except Exception as e:
        if not _is_join_missing(e):
            raise
        print(
            f"Presentation join refused for {chat_id}: "
            f"{type(e).__name__}: {e}"
        )
        await _recover_presentation(ghost, chat_id, e)
        print(
            f"Presentation recovered for {chat_id}: "
            f"{DIAG['recovery']}"
        )


# Background loop: push the static frame SCREEN_FPS times per second.
# Self-heal: if an admin mute tears the presentation down, sends start
# failing; after a few failures re-arm and re-join the presentation
# (rate-limited by a cooldown) instead of dying silently.
async def _pump(chat_id):
    chat_id = int(chat_id)
    fails = 0
    last_heal = 0.0
    try:
        while chat_id in STATE:
            ghost = getattr(__import__("__main__"), "ghost", None)
            if ghost is None:
                break
            try:
                await ghost.send_frame(
                    chat_id,
                    Device.SCREEN,
                    _I420,
                    Frame.Info(width=SCREEN_W, height=SCREEN_H),
                )
                STATS["screen_frames"] += 1
                fails = 0
            except Exception as e:
                fails += 1
                now = __import__("time").time()
                if fails >= 5 and now - last_heal > 15.0:
                    last_heal = now
                    fails = 0
                    print(f"Screen share heal attempt for {chat_id}: {e}")
                    try:
                        await _join_presentation_safe(ghost, chat_id)
                    except Exception as e2:
                        print(f"Screen share heal failed: {e2}")
                await sleep(0.5)
                continue
            await sleep(1.0 / SCREEN_FPS)
    except Exception as e:
        # Call ended / relay stopped underneath us
        STATE.pop(chat_id, None)
        print(
            f"Screen share ended for {chat_id}: "
            f"{e.__class__.__name__}: {e}"
        )


# Send the COPY to the speaker (second) channel of the presentation.
# The payload arrives already prepared (aligned and trimmed) by
# split_channels(); this function only does the send and the counters.
#
# The counters let the panel prove the second channel is live.
async def feed_audio(chat_id, payload):
    chat_id = int(chat_id)
    if chat_id not in STATE:
        return
    ghost = getattr(__import__("__main__"), "ghost", None)
    if ghost is None:
        return

    try:
        await ghost.send_frame(chat_id, Device.SPEAKER, payload)
        STATS["speaker_frames"] += 1
    except Exception as e:
        # Presentation down (e.g. admin mute) - the pump self-heal will
        # bring it back; dropping a frame is inaudible
        STATS["speaker_errors"] += 1
        print(f"Speaker feed error for {chat_id}: {e.__class__.__name__}")


# Start sharing (image + doubled voice) on a chat. Returns False if
# already running.
# Raises on failure (the caller reports the error to the user).
async def start(chat_id):
    chat_id = int(chat_id)
    if chat_id in STATE or chat_id in _STARTING:
        return False
    _STARTING.add(chat_id)
    ghost = getattr(__import__("__main__"), "ghost", None)
    try:
        if ghost is None:
            raise RuntimeError("User session is not active")

        _load_frame()

        # 1. Arm the external screen/speaker sources on the active call.
        #    This is done through the binding directly instead of play():
        #    pytgcalls' play() joins the presentation itself when a screen
        #    source is present, and that join is exactly what the server
        #    refuses with PARTICIPANT_JOIN_MISSING. Keeping the two steps
        #    apart lets the recovery run between them.
        await _arm_sources(ghost, chat_id)

        # 2. Join the presentation connection (the screen/speaker tracks
        #    attach to it). Recovers from PARTICIPANT_JOIN_MISSING and
        #    from a presentation connection left over by an earlier
        #    attempt ("Screen sharing already initialized").
        try:
            await _join_presentation_safe(ghost, chat_id)
        except Exception as e:
            if "already initialized" not in str(e):
                raise
            # ntgcalls still holds the connection from an earlier
            # attempt while pytgcalls' _presentations says otherwise
            # (the flag was discarded by a recovery or a restart).
            # Tear the stale connection down and join once more.
            await _reset_presentation(ghost, chat_id)
            await _join_presentation_safe(ghost, chat_id)

        # 3. Start the frame pump
        STATE[chat_id] = create_task(_pump(chat_id))
        return True
    finally:
        _STARTING.discard(chat_id)


# Stop sharing on a chat. Returns True if something was stopped.
async def stop(chat_id):
    chat_id = int(chat_id)
    task = STATE.pop(chat_id, None)
    if task is None:
        return False
    task.cancel()
    # Drop the sync history: it belongs to the running share.
    _SYNC_HISTORY.pop(chat_id, None)

    ghost = getattr(__import__("__main__"), "ghost", None)
    if ghost is None:
        return True

    # Leave the presentation connection (removes the badge)
    try:
        await ghost._join_presentation(chat_id, False)
    except Exception as e:
        print("Presentation leave error:", e)

    # pytgcalls only sends phone.leaveGroupCallPresentation when it
    # believes the chat is presenting (_presentations). After a failed
    # join (or a recovery) that flag can be out of sync with the server,
    # so the leave is also sent directly.
    try:
        await ghost._app.leave_presentation(chat_id)
    except Exception:
        pass

    # Clear the screen capture slot (microphone stays untouched)
    try:
        await ghost.play(chat_id, _disarm_stream())
    except Exception as e:
        print("Screen disarm error:", e)

    return True


# Stop every active screen share (used by /relaystop and the panel)
async def stop_all():
    for chat_id in list(STATE.keys()):
        await stop(chat_id)
