# Import stream update types and audio device
from pytgcalls.types import StreamEnded, StreamFrames, Device

# Import numpy and math utilities for audio processing
import math
from numpy import float32, int32, int16, zeros, frombuffer, mean, sqrt, clip, tanh, arange as np_arange

# Store active streams (chat_id: audio_path)
active_streams = {}

# Register a stream for auto replay
def register_stream(chat_id, audio_path):
    active_streams[str(chat_id)] = audio_path

# Store relay configuration state
relay_state = {
    "active": False,
    "source": None,
    "target": None,
    "boost": False
}

# Global reference to PyTgCalls
ghost_client = None

# Extra stacked engines (secondary accounts). The far end of a group call
# sums all active streams, so each extra engine playing the same audio
# adds +6 dB of loudness with no additional distortion.
stack = []


# All engines that must join/play a call: primary + stacked
def engines():
    return [ghost_client] + stack


# Play a media file on every engine in the stack
async def play_on_stack(target, media):
    for engine in engines():
        try:
            await engine.play(target, media)
        except Exception as e:
            # A stacked engine failing must never kill the primary stream
            print("Stack play error:", e)

# DSP state for the adaptive gain (survives between frames)
agc_state = {
    "gain": 1.0    # current smoothed gain
}

# Filter state for the presence emphasis (persistent across frames)
filter_state = {
    "hp": {"x1": 0.0, "x2": 0.0, "y1": 0.0, "y2": 0.0},   # low shelf
    "mud": {"x1": 0.0, "x2": 0.0, "y1": 0.0, "y2": 0.0},  # boxiness dip
    "pk": {"x1": 0.0, "x2": 0.0, "y1": 0.0, "y2": 0.0},   # presence peak
    "pk2": {"x1": 0.0, "x2": 0.0, "y1": 0.0, "y2": 0.0}   # bite peak
}

# Boost tuning constants.
# DESIGN: the chain is
#   gate -> instant AGC (drive) -> optional echo -> tanh saturation
#        -> TONE EQ (shelf / mud / presence) -> safety clip
# Tone EQ sits AFTER the saturator on purpose. Anything filtered before a
# square-wave clipper is erased by its fixed odd-harmonic spectrum - that is
# why pre-saturation EQ could never fix the thin "child" timbre.
TARGET_RMS = 20000.0         # pre-saturation drive level (into the saturator)
MAX_GAIN = 10 ** (30 / 20)   # +30 dB ceiling: the relay source is already a
                             # mixed VC feed; more headroom only pumps onsets
MIN_GAIN = 1.0               # never cut below unity
SAT_POINT = 6000.0           # extreme saturation: near-square waveform
FS = 48000                   # frame sample rate (Telegram VC standard)
GATE_RMS = 40.0              # frames quieter than this are true silence (no hiss)
FINAL_DRIVE = 54000.0        # drive into the output limiter after tone EQ
FINAL_SAT = 11000.0          # output limiter softness: lands ~32k RMS
                             # (~98% of ceiling) - loud as physically possible
                             # while the pre-saturation stage stays clean

# Tone shaping (post-saturation, so these actually change what is heard):
# 1) Low shelf: body restore. Bass Cut moves this 0..-10 dB (never deeper),
#    and it can go up to +6 dB if a voice needs more chest.
# 2) Mud dip at 450 Hz: removes the boxy 300-600 Hz region = clarity.
# 3) Presence peaks at 3 kHz / 4.2 kHz: the ear's sensitivity region.
SHELF_FREQ = 160.0           # low-shelf corner (chest / boom region)
SHELF_GAIN_DB = -3.0         # bass knob: settable -10..+6 dB, default mild
MUD_FREQ = 450.0             # boxiness center for the clarity dip
MUD_GAIN_DB = -5.0           # clears boxiness without hollowing the voice
PK_FREQ = 3000.0             # primary presence band (ear sensitivity peak)
PK_GAIN_DB = 7.0             # presence boost in dB (settable 0-14)
PK_Q = 0.7                   # broad: covers ~1.5-5 kHz
PK2_FREQ = 4200.0            # secondary "bite" band (3.5-5 kHz)
PK2_GAIN_DB = 6.0            # follows the presence knob, fixed ratio 0.6x
PK2_Q = 0.9

# Live FX controls (changed from the bot's button panel at runtime)
LOUDNESS_PRESETS = {
    "NORMAL": {"target": 16000.0, "sat": 10000.0},
    "HEAVY":  {"target": 22000.0, "sat": 5000.0},
    "PEAK":   {"target": 30000.0, "sat": 2500.0},
    # GOD: less square at the pre-stage (30000/10000 was 40000/2000 before,
    # which crushed all formants); the final limiter delivers the extra
    # loudness, so GOD is BOTH clearer and louder than PEAK
    "GOD":    {"target": 30000.0, "sat": 10000.0},
}
loudness_mode = "HEAVY"

# Echo settings: 0 = off. Echo is a feedback delay that doubles the voice
# over itself, which raises perceived loudness and RMS.
echo_gain = 0.0              # feedback amount (0 = off, 0.6 = heavy)
ECHO_DELAY = 7200            # 150 ms at 48 kHz

# Echo delay buffer (1 second of mono audio at 48 kHz)
echo_buffer = zeros(48000, dtype=float32)
echo_pos = 0


# Biquad coefficient helpers (RBJ audio EQ cookbook)
def _shelf_coeffs():
    # RBJ low shelf: attenuates only the region below SHELF_FREQ by at most
    # SHELF_GAIN_DB, leaving the voice fundamental and chest untouched
    A = 10 ** (SHELF_GAIN_DB / 40)
    w0 = 2 * 3.141592653589793 * SHELF_FREQ / FS
    c = math.cos(w0); s = math.sin(w0)
    alpha = s / 2 * math.sqrt(A + 1 / A - 1)   # shelf slope S = 1
    sqA2 = 2 * math.sqrt(A) * alpha
    a0 = (A + 1) + (A - 1) * c + sqA2
    return (
        A * ((A + 1) - (A - 1) * c + sqA2) / a0,
        2 * A * ((A - 1) - (A + 1) * c) / a0,
        A * ((A + 1) - (A - 1) * c - sqA2) / a0,
        -2 * ((A - 1) + (A + 1) * c) / a0,
        ((A + 1) + (A - 1) * c - sqA2) / a0,
    )


def _mud_coeffs():
    # Gentle peaking dip in the boxiness band: clears muddiness without
    # touching the fundamental or the presence band
    A = 10 ** (MUD_GAIN_DB / 40)
    w0 = 2 * 3.141592653589793 * MUD_FREQ / FS
    c = math.cos(w0); s = math.sin(w0)
    alpha = s / 2.0   # Q = 1.0
    a0 = 1 + alpha / A
    return (
        (1 + alpha * A) / a0, (-2 * c) / a0, (1 - alpha * A) / a0,
        (-2 * c) / a0, (1 - alpha / A) / a0
    )


def _peak_coeffs():
    A = 10 ** (PK_GAIN_DB / 40)
    w0 = 2 * 3.141592653589793 * PK_FREQ / FS
    c = math.cos(w0); s = math.sin(w0)
    alpha = s / (2 * PK_Q)
    a0 = 1 + alpha / A
    return (
        (1 + alpha * A) / a0, (-2 * c) / a0, (1 - alpha * A) / a0,
        (-2 * c) / a0, (1 - alpha / A) / a0
    )


def _peak2_coeffs():
    # Secondary presence peak: A fixed at 0.6x the primary knob's gain so
    # the single presence slider scales both bands together
    A = 10 ** (PK_GAIN_DB * 0.6 / 40)
    w0 = 2 * 3.141592653589793 * PK2_FREQ / FS
    c = math.cos(w0); s = math.sin(w0)
    alpha = s / (2 * PK2_Q)
    a0 = 1 + alpha / A
    return (
        (1 + alpha * A) / a0, (-2 * c) / a0, (1 - alpha * A) / a0,
        (-2 * c) / a0, (1 - alpha / A) / a0
    )


# Apply one biquad section over a frame using persistent state
def _biquad(x, coeffs, state):
    b0, b1, b2, a1, a2 = coeffs
    x1 = state["x1"]; x2 = state["x2"]; y1 = state["y1"]; y2 = state["y2"]
    y = zeros(len(x), dtype=float32)
    for i in range(len(x)):
        yi = b0 * x[i] + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        y[i] = yi
        x2 = x1; x1 = x[i]; y2 = y1; y1 = yi
    state["x1"] = x1; state["x2"] = x2; state["y1"] = y1; state["y2"] = y2
    return y


# --- Live FX setters (called from the bot's button panel) ---

# Set the loudness preset: PEAK drives the waveform hardest
def set_loudness(mode):
    global loudness_mode, TARGET_RMS, SAT_POINT
    if mode in LOUDNESS_PRESETS:
        loudness_mode = mode
        TARGET_RMS = LOUDNESS_PRESETS[mode]["target"]
        SAT_POINT = LOUDNESS_PRESETS[mode]["sat"]


# Set the bass shelf gain in dB: +6 = more chest, -10 = maximum allowed cut.
# Never below -10: deeper than that loses the chest and sounds childlike.
def set_bass(db):
    global SHELF_GAIN_DB
    SHELF_GAIN_DB = float(min(6.0, max(-10.0, db)))
    # Reset filter history: continuing with old-coefficient state clicks
    filter_state["hp"] = {"x1": 0.0, "x2": 0.0, "y1": 0.0, "y2": 0.0}


# Set the echo amount: 0 disables it
def set_echo(gain):
    global echo_gain
    echo_gain = float(min(0.9, max(0.0, gain)))


# Set the presence boost in dB: more = more cutting midrange bite
def set_presence(db):
    global PK_GAIN_DB
    PK_GAIN_DB = float(min(14.0, max(0.0, db)))
    filter_state["pk"] = {"x1": 0.0, "x2": 0.0, "y1": 0.0, "y2": 0.0}
    filter_state["pk2"] = {"x1": 0.0, "x2": 0.0, "y1": 0.0, "y2": 0.0}


# Tone shaping stage - runs AFTER saturation so the filters shape the
# actual waveform that reaches the listener's ear (shelf, mud dip, presence).
def emphasize(x):
    x = _biquad(x, _shelf_coeffs(), filter_state["hp"])
    x = _biquad(x, _mud_coeffs(), filter_state["mud"])
    x = _biquad(x, _peak_coeffs(), filter_state["pk"])
    x = _biquad(x, _peak2_coeffs(), filter_state["pk2"])
    return x


# Audio boost processing (rewritten chain):
# 1) DC removal
# 2) Noise gate: quiet frames become true silence (no hiss between words)
# 3) Instant AGC: every active frame is driven to the pre-saturation target
# 4) Optional feedback echo (pre-saturation, doubles the voice over itself)
# 5) tanh saturation: pushes the waveform toward the int16 rails for maximum
#    RMS (the loudness ceiling)
# 6) POST-saturation tone EQ: low shelf (body), mud dip (clarity), presence
#    peaks (ear sensitivity). This is the stage that determines how the voice
#    sounds - before the clipper it was being erased by the square wave.
# 7) Hard safety clip to int16 range
def boost(samples):
    global echo_pos
    # Convert to float for processing
    x = samples.astype(float32)

    # Remove DC offset
    x -= mean(x)

    # Measure input loudness (before any shaping: drive depends on the
    # source level alone)
    rms = sqrt(mean(x * x)) + 1.0
    n = len(x)

    # Noise gate: below the gate threshold the frame is true silence.
    # Amplifying the noise floor (gain x 31 into the saturator) produced a
    # loud hiss bed between words that masked quiet speech.
    if rms < GATE_RMS:
        # Keep the echo buffer advancing with silence so re-enabling echo
        # never replays stale audio
        idx = (echo_pos + np_arange(n)) % 48000
        echo_buffer[idx] = 0.0
        echo_pos = int((echo_pos + n) % 48000)
        return zeros(n, dtype=int16)

    # Instantaneous gain: every active frame is driven exactly to the
    # pre-saturation target in the same frame, so quiet syllables reach
    # the ceiling too. The saturator masks any frame-to-frame gain step.
    desired = clip(TARGET_RMS / rms, MIN_GAIN, MAX_GAIN)
    agc_state["gain"] = desired
    x *= desired

    # Feedback echo (if enabled): the voice doubles over itself at 150 ms,
    # raising RMS and perceived size/loudness before saturation.
    # The buffer write always runs so re-enabling echo never replays
    # stale audio from before it was disabled.
    idx = (echo_pos + np_arange(n)) % 48000
    if echo_gain > 0.0:
        read_idx = (idx - ECHO_DELAY) % 48000
        x += echo_buffer[read_idx] * echo_gain
    echo_buffer[idx] = x
    echo_pos = int((echo_pos + n) % 48000)

    # Extreme soft saturation: drives every sample to the rails
    # (near-square wave = the maximum RMS a waveform can carry)
    x = tanh(x / SAT_POINT) * 32767.0

    # Post-saturation tone shaping: THIS is what makes the voice sound adult
    # and clear instead of thin/buzzy
    x = emphasize(x)

    # Final loudness restore + output limiter: the tone EQ (especially the
    # bass shelf) removes real energy, so re-drive the shaped frame into a
    # soft limiter that lands the output near the ceiling while keeping the
    # tone that was just shaped
    out_rms = sqrt(mean(x * x)) + 1.0
    x *= FINAL_DRIVE / out_rms
    x = tanh(x / FINAL_SAT) * 32767.0

    # Hard safety clip
    clip(x, -32767.0, 32767.0, out=x)

    # Back to int16 for the wire
    return x.astype(int16)


# Reset the AGC and filter state (called when a relay starts or stops)
def reset_boost_state():
    global echo_pos
    agc_state["gain"] = 1.0
    filter_state["hp"] = {"x1": 0.0, "x2": 0.0, "y1": 0.0, "y2": 0.0}
    filter_state["mud"] = {"x1": 0.0, "x2": 0.0, "y1": 0.0, "y2": 0.0}
    filter_state["pk"] = {"x1": 0.0, "x2": 0.0, "y1": 0.0, "y2": 0.0}
    filter_state["pk2"] = {"x1": 0.0, "x2": 0.0, "y1": 0.0, "y2": 0.0}
    echo_buffer[:] = 0.0
    echo_pos = 0


# Initialize stream update handler
def init_stream_handler(ghost):
    # Assign ghost client globally
    global ghost_client
    ghost_client = ghost

    # Listen for stream updates
    @ghost.on_update()
    async def handler(_, update):
        # Handle stream end for replay
        if isinstance(update, StreamEnded):
            chat_id = str(update.chat_id)

            # Replay audio if registered
            if chat_id in active_streams:
                await play_on_stack(chat_id, active_streams[chat_id])

        # Handle live audio frames for relay
        if isinstance(update, StreamFrames):
            # Sync Probe: while armed, INCOMING frames are the
            # returning group-call mix - collect them for analysis.
            if update.direction is not None and str(getattr(update.direction, "name", "")) == "INCOMING":
                from xotik.plugins.jutsu import screen_share
                if screen_share.PROBE["armed"]:
                    screen_share.probe_collect(update)
                    return

            # Skip if relay is inactive
            if not relay_state["active"]:
                return

            # Get source and target chat IDs
            source = relay_state["source"]
            target = relay_state["target"]

            # Ignore frames from other chats
            if str(update.chat_id) != source:
                return

            try:
                # Sync Probe: replace the relay audio with the two
                # bursts (mic + speaker), silence after they end.
                from xotik.plugins.jutsu import screen_share
                if screen_share.PROBE["armed"]:
                    mic_payload, copy_payload = screen_share._probe_frame()
                    for engine in engines():
                        try:
                            await engine.send_frame(
                                target,
                                Device.MICROPHONE,
                                mic_payload,
                            )
                        except Exception as e:
                            print("Probe mic send error:", e)
                    if copy_payload is not None:
                        try:
                            await screen_share.feed_audio(
                                target, copy_payload
                            )
                        except Exception as e:
                            print("Probe speaker send error:", e)
                    return

                # Skip empty frame batches
                if not update.frames:
                    return

                # Create buffer for mixed audio in int32 so overlapping
                # speakers cannot overflow/wrap int16 (click fix)
                mixed = zeros(len(update.frames[0].frame) // 2, dtype=int32)

                # Mix incoming audio frames
                for frame in update.frames:
                    samples = frombuffer(frame.frame, dtype=int16)

                    # Guard against frames longer than the buffer
                    n = min(len(samples), len(mixed))
                    mixed[:n] += samples[:n].astype(int32)

                # Apply boost if enabled
                if relay_state["boost"]:
                    # int32 straight into boost: converting to int16 here
                    # wrapped on speaker overlap and caused hard clicks
                    mixed = boost(mixed)

                # Safety clip on the unboosted path too
                else:
                    clip(mixed, -32767, 32767, out=mixed)

                # Send processed audio to the target VC on EVERY engine:
                # the far end sums the streams (+6 dB per engine)
                payload = mixed.astype(int16).tobytes()

                # The microphone channel and the presentation speaker
                # channel are summed at the far end, so they have to
                # arrive together or the sum is comb filtered (that is
                # what "sounds like echo" is). split_channels() delays
                # one of the two by the current sync offset and trims the
                # copy's level.
                mic_payload = payload
                copy_payload = None
                try:
                    from xotik.plugins.jutsu.screen_share import (
                        split_channels,
                    )
                    mic_payload, copy_payload = split_channels(
                        target, payload
                    )
                except ImportError:
                    pass
                except Exception as e:
                    print("Channel split error:", e)

                for engine in engines():
                    try:
                        await engine.send_frame(
                            target,
                            Device.MICROPHONE,
                            mic_payload
                        )
                    except Exception as e:
                        # A stacked engine failing must never kill the relay
                        print("Stack frame error:", e)

                # Mirror the boosted payload to the presentation's speaker
                # channel (voice doubling). screen_share drops it safely
                # when the share is off - no state is created.
                if copy_payload is not None:
                    try:
                        from xotik.plugins.jutsu.screen_share import feed_audio
                        await feed_audio(target, copy_payload)
                    except ImportError:
                        pass
                    except Exception as e:
                        print("Speaker feed error:", e)
            except Exception as e:
                # Log relay errors
                print("Relay Error:", e)


# Start audio relay between source and target
def start_relay(source, target):
    # Defensive guard: never relay a chat into itself
    if str(source) == str(target):
        print("start_relay rejected: source == target")
        return False
    relay_state["active"] = True
    # Boost ON from the start: previously the relay ran raw until the
    # Boost button was tapped, so new DSP tuning appeared to "do nothing"
    relay_state["boost"] = True
    # Normalize ids to str so the frame comparison below can never fail
    # on an int-vs-str mismatch and silently drop every frame
    relay_state["source"] = str(int(str(source).strip()))
    relay_state["target"] = str(int(str(target).strip()))
    reset_boost_state()
    return True


# Stop audio relay
def stop_relay():
    relay_state["active"] = False
    reset_boost_state()


# Toggle boost mode on/off
def toggle_boost():
    relay_state["boost"] = not relay_state["boost"]
    reset_boost_state()
    return relay_state["boost"]
