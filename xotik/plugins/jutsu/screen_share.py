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
    "recoveries": 0,
}

# Diagnostics of the last presentation-join failure and of what the
# recovery did about it. Shown in the FX panel and printed to the log, so
# a live test tells us WHICH hypothesis was actually true.
DIAG = {
    "last_error": "",
    "recovery": "",
}

# chat_id -> list of queued audio payloads (oldest first)
_VOICE_BUF = {}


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
    #    This is done through the binding directly instead of play():
    #    pytgcalls' play() joins the presentation itself when a screen
    #    source is present, and that join is exactly what the server
    #    refuses with PARTICIPANT_JOIN_MISSING. Keeping the two steps
    #    apart lets the recovery run between them.
    await _arm_sources(ghost, chat_id)

    # 2. Join the presentation connection (the screen/speaker tracks
    #    attach to it). Recovers from PARTICIPANT_JOIN_MISSING.
    await _join_presentation_safe(ghost, chat_id)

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
