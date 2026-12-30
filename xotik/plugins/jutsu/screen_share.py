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

from numpy import frombuffer, int16 as np_int16, float32, clip

from pytgcalls.types import Device
from pytgcalls.types.raw import (
    AudioParameters,
    AudioStream,
    Stream,
    VideoParameters,
    VideoStream,
)
from pytgcalls.types.stream import Frame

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

# Voice doubling modes.
#
# LOCAL MODEL (real GOD chain, far end modelled as sum -> DAC clip; this
# was computed before the second channel actually transmitted RTP, so it
# is a model, not a far-end listening test):
#   single channel                -> 87.5% of the int16 ceiling
#   ALIGNED copy (0 ms, unity)    -> 86.9%  ( -0.06 dB, and +0.59 dB
#                                     when the two paths are in sync)
#   SOFT copy (20 ms, -3 dB)      -> 71.8%  ( -1.72 dB  <- LOSS)
#
# The reason: GOD already drives the signal to 87.5% of full scale, so
# the far end CLIPS when the two channels are summed. The sum of two
# copies can never exceed the peak of one copy, so doubling cannot add
# level on top of GOD - it can only match it or lose to the clipper.
# The old default (20 ms / -3 dB) was actively harmful: it cost 1.7 dB
# at the far end. ALIGNED is the best of the doubling options and is
# also what produces the audible "doubled voice" colouration.
# Live far-end A/B is the deciding check now that the copy really sends.
#
# DELAY NOTE: the relay payload is ONE ntgcalls audio frame = 960 bytes
# = 480 int16 samples @ 48 kHz = 10 ms (AudioSink::frameSize). Two
# buffered frames are therefore 20 ms, not 40 ms.
DOUBLING_ALIGNED = "ALIGNED"
DOUBLING_SOFT = "SOFT"
DOUBLING_MODES = (DOUBLING_ALIGNED, DOUBLING_SOFT)
doubling_mode = DOUBLING_ALIGNED
SOFTEN_DELAY_FRAMES = 2   # 2 x 10 ms frames = 20 ms
SOFTEN_GAIN = 0.7         # ~ -3 dB

# Live counters, so the panel can show that the second-channel sends are
# being accepted locally (speaker_frames rising = send_frame(SPEAKER)
# succeeded; speaker_errors rising = the presentation is down/missing).
# These are local send counters, not a far-end audibility measurement.
STATS = {
    "screen_frames": 0,
    "speaker_frames": 0,
    "speaker_errors": 0,
}

# chat_id -> list of queued audio payloads (oldest first)
_VOICE_BUF = {}


# Cycle the doubling mode (panel button)
def cycle_doubling():
    global doubling_mode
    idx = DOUBLING_MODES.index(doubling_mode)
    doubling_mode = DOUBLING_MODES[(idx + 1) % len(DOUBLING_MODES)]
    # Buffers hold delayed audio; flush them on mode change
    _VOICE_BUF.clear()
    return doubling_mode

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
                        await ghost.play(chat_id, _arm_stream())
                        # pytgcalls caches presentation state in
                        # _presentations; after a server-side teardown
                        # (e.g. admin mute) a plain re-join would no-op.
                        # Drop the cache entry so the join really runs.
                        ghost._presentations.discard(chat_id)
                        await ghost._join_presentation(chat_id, True)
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


# Mirror one boosted audio payload to the speaker (second) channel.
# Called from the relay frame handler right after the microphone send.
#
# ALIGNED mode sends the copy immediately: the far end then sums two
# near-identical, near-full-scale signals. That is what produces the
# audible "doubled voice" (comb colouring), but it adds NO level once
# the GOD chain is already at 87.5% of the ceiling - the receiver's
# clipper eats the extra energy.
#
# SOFT mode delays the copy by 20 ms and drops it 3 dB, which trades
# the comb colouring for a quieter far end. Measured: 1.7 dB WORSE.
#
# The counters let the panel prove the second channel is live.
async def feed_audio(chat_id, payload):
    chat_id = int(chat_id)
    if chat_id not in STATE:
        return
    ghost = getattr(__import__("__main__"), "ghost", None)
    if ghost is None:
        return

    if doubling_mode == DOUBLING_SOFT:
        buf = _VOICE_BUF.setdefault(chat_id, [])
        buf.append(payload)
        if len(buf) <= SOFTEN_DELAY_FRAMES:
            return
        out = buf.pop(0)
        samples = frombuffer(out, dtype=np_int16).astype(float32)
        samples *= SOFTEN_GAIN
        clip(samples, -32767, 32767, out=samples)
        payload = samples.astype(np_int16).tobytes()
    else:
        _VOICE_BUF.pop(chat_id, None)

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
    if chat_id in STATE:
        return False
    ghost = getattr(__import__("__main__"), "ghost", None)
    if ghost is None:
        raise RuntimeError("User session is not active")

    _load_frame()

    # 1. Arm the external screen/speaker sources on the active call.
    #    In pytgcalls 4.x play() also joins the presentation connection
    #    when a screen source is present.
    await ghost.play(chat_id, _arm_stream())

    # 2. Join the presentation connection (no-op if play() already did;
    #    kept as the explicit guarantee that screen/speaker tracks attach)
    await ghost._join_presentation(chat_id, True)

    # 3. Start the frame pump
    STATE[chat_id] = create_task(_pump(chat_id))
    return True


# Stop sharing on a chat. Returns True if something was stopped.
async def stop(chat_id):
    chat_id = int(chat_id)
    task = STATE.pop(chat_id, None)
    if task is None:
        return False
    task.cancel()
    _VOICE_BUF.pop(chat_id, None)

    ghost = getattr(__import__("__main__"), "ghost", None)
    if ghost is None:
        return True

    # Leave the presentation connection (removes the badge)
    try:
        await ghost._join_presentation(chat_id, False)
    except Exception as e:
        print("Presentation leave error:", e)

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
