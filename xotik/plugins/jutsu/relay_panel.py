# Live relay FX panel: inline buttons to control loudness, bass cut,
# presence and echo while the relay is running. Every button shows the
# current numeric value and the message text is re-rendered on each change.
from core import owner

# Import relay control functions and FX setters
from managers import (
    relay_state,
    toggle_boost,
    stop_relay,
    set_loudness,
    set_bass,
    set_echo,
    set_presence,
    stack,
    LOUDNESS_PRESETS,
)

# Import the live DSP module for accurate values. The values must be read
# through the module (sm.X) at call time: importing them directly copies a
# frozen snapshot, which made the +/- buttons appear dead.
from managers import stream_manager as sm

# Import the screen-share bridge
from xotik.plugins.jutsu import screen_share

# Import __main__ for the ghost client (used by stop-and-leave)
import __main__

# Import the bot client and Telethon events
from clients import xotik_bot
from telethon import events
from telethon.tl.custom import Button

# Step sizes and limits
BASS_STEP = 1       # dB per tap (bass cut is a shelf, 0..-10 dB)
ECHO_STEP = 0.05    # per tap
PRES_STEP = 1       # dB per tap


# Build the panel keyboard. + / - rows under each control.
def panel_keyboard():
    boost_label = "ON" if relay_state["boost"] else "OFF"
    rows = [
        [Button.inline(f"Loudness: {sm.loudness_mode}", b'fx:loud:cycle')],
        [Button.inline("Bass Cut (dB)", b'fx:none'),
         Button.inline("−", b'fx:bass:-'),
         Button.inline(f"{int(sm.SHELF_GAIN_DB)}", b'fx:none'),
         Button.inline("+", b'fx:bass:+')],
        [Button.inline("Presence (dB)", b'fx:none'),
         Button.inline("−", b'fx:pres:-'),
         Button.inline(f"{int(sm.PK_GAIN_DB)}", b'fx:none'),
         Button.inline("+", b'fx:pres:+')],
        [Button.inline("Echo (0-0.9)", b'fx:none'),
         Button.inline("−", b'fx:echo:-'),
         Button.inline(f"{sm.echo_gain:.2f}", b'fx:none'),
         Button.inline("+", b'fx:echo:+')],
        [Button.inline(f"Boost: {boost_label}", b'fx:boost')],
    ]
    rows.append([
        Button.inline("🖥 2x Voice + Screen", b'fx:screen:on'),
        Button.inline("⏹ Stop Screen", b'fx:screen:off'),
    ])
    # Sync between the two voices. The far-end gap can be tens of ms,
    # so there are coarse (10 ms) and fine (1 ms) steps. The offset is
    # in 48 kHz samples.
    rows.append([
        Button.inline("Sync", b'fx:none'),
        Button.inline("◀◀", b'fx:sync:--'),
        Button.inline("◀", b'fx:sync:-'),
        Button.inline(
            f"{screen_share.SYNC_OFFSET_SAMPLES / 48.0:+.1f} ms",
            b'fx:none',
        ),
        Button.inline("▶", b'fx:sync:+'),
        Button.inline("▶▶", b'fx:sync:++'),
    ])
    rows.append([
        Button.inline("Copy Trim", b'fx:none'),
        Button.inline("◄", b'fx:trim:-'),
        Button.inline(f"{screen_share.COPY_TRIM_DB:+.1f} dB", b'fx:none'),
        Button.inline("►", b'fx:trim:+'),
    ])
    rows.append(
        [Button.inline("⏹ Stop Relay & Leave", b'fx:stop')],
    )
    return rows


# Build the panel text with the live numeric values
def panel_text():
    target = getattr(__main__, "relay_target", None)
    screen = (
        "ON" if target is not None and screen_share.is_active(target)
        else "OFF"
    )
    st = screen_share.STATS
    return (
        "🎚 Relay FX Panel\n\n"
        f"Loudness preset: {sm.loudness_mode}\n"
        f"Bass Cut: {int(sm.SHELF_GAIN_DB)} dB  (0 = full bass, -10 = max cut)\n"
        f"Presence: {int(sm.PK_GAIN_DB)} dB  (more = more midrange bite)\n"
        f"Echo: {sm.echo_gain:.2f}  (0 = off, max 0.9)\n"
        f"Boost: {'ON' if relay_state['boost'] else 'OFF'}\n\n"
        f"Screen Share: {screen}\n"
        f"  screen frames sent: {st['screen_frames']}\n"
        f"  2nd-channel frames: {st['speaker_frames']}\n"
        f"  2nd-channel errors: {st['speaker_errors']}\n"
        f"  join recoveries: {st['recoveries']}\n"
        f"Sync offset: {screen_share.SYNC_OFFSET_SAMPLES} smp "
        f"({screen_share.SYNC_OFFSET_SAMPLES / 48.0:+.2f} ms)\n"
        f"Copy trim: {screen_share.COPY_TRIM_DB:+.1f} dB\n"
        "Use − / + to fine-tune. Changes apply to the next audio frames."
    )


# Show the panel (called by /relay after activation)
async def show_fx_panel(event):
    await event.reply(panel_text(), buttons=panel_keyboard())


# Callback handler: only the owner can use the panel
@xotik_bot.on(events.CallbackQuery)
async def fx_panel(event):
    # Owner gate
    if event.original_update.user_id != owner:
        return

    data = event.data.decode() if isinstance(event.data, bytes) else str(event.data)

    # Inert buttons
    if data == 'fx:none':
        await event.answer()
        return

    if data == 'fx:loud:cycle':
        modes = list(LOUDNESS_PRESETS.keys())
        loud = modes[(modes.index(sm.loudness_mode) + 1) % len(modes)]
        set_loudness(loud)

    elif data == 'fx:bass:+':
        set_bass(sm.SHELF_GAIN_DB + BASS_STEP)
    elif data == 'fx:bass:-':
        set_bass(sm.SHELF_GAIN_DB - BASS_STEP)

    elif data == 'fx:pres:+':
        set_presence(sm.PK_GAIN_DB + PRES_STEP)
    elif data == 'fx:pres:-':
        set_presence(sm.PK_GAIN_DB - PRES_STEP)

    elif data == 'fx:echo:+':
        set_echo(sm.echo_gain + ECHO_STEP)
    elif data == 'fx:echo:-':
        set_echo(sm.echo_gain - ECHO_STEP)

    # Toggle boost
    elif data == 'fx:boost':
        toggle_boost()

    # Start the static-image screen share on the relay target
    elif data == 'fx:screen:on':
        target = getattr(__main__, "relay_target", None)
        if target is None:
            await event.answer("No active relay target.", alert=True)
            return
        if (
            screen_share.is_active(target)
            or target in screen_share._STARTING
        ):
            await event.answer("Screen share already running", alert=True)
            return
        # Answer FIRST: Telegram invalidates the callback query id
        # within a few seconds, and the join below is slow (network
        # round trips, possible recovery). Answering after it made the
        # answer itself fail with QueryIdInvalidError and the real
        # error never reached the user. The result shows up when the
        # panel re-renders at the bottom of the handler.
        await event.answer("Starting screen share...")
        try:
            await screen_share.start(target)
            print(f"Screen share started for {target}")
        except Exception as e:
            # The answer is already sent, so the error goes to the VPS
            # log (and DIAG in the panel text) instead of an alert that
            # would itself crash with QueryIdInvalidError.
            print(
                f"Screen share failed for {target}: "
                f"{type(e).__name__}: {e}"
            )

    # Stop the screen share on the relay target
    elif data == 'fx:screen:off':
        target = getattr(__main__, "relay_target", None)
        if target is None:
            await event.answer("No active relay target.", alert=True)
            return
        stopped = await screen_share.stop(target)
        await event.answer(
            "Screen share stopped" if stopped
            else "Screen share was not running",
        )


    # Sync offset between the two voices, in 48 kHz samples:
    # coarse = 10 ms per tap, fine = 1 ms per tap
    elif data == 'fx:sync:++':
        screen_share.set_sync_offset(
            screen_share.SYNC_OFFSET_SAMPLES
            + screen_share.SYNC_OFFSET_STEP_COARSE
        )

    elif data == 'fx:sync:-':
        screen_share.set_sync_offset(
            screen_share.SYNC_OFFSET_SAMPLES
            - screen_share.SYNC_OFFSET_STEP_FINE
        )

    elif data == 'fx:sync:--':
        screen_share.set_sync_offset(
            screen_share.SYNC_OFFSET_SAMPLES
            - screen_share.SYNC_OFFSET_STEP_COARSE
        )

    elif data == 'fx:sync:+':
        screen_share.set_sync_offset(
            screen_share.SYNC_OFFSET_SAMPLES
            + screen_share.SYNC_OFFSET_STEP_FINE
        )

    # Level trim of the copied channel
    elif data == 'fx:trim:+':
        screen_share.set_copy_trim(
            screen_share.COPY_TRIM_DB + screen_share.COPY_TRIM_STEP
        )

    elif data == 'fx:trim:-':
        screen_share.set_copy_trim(
            screen_share.COPY_TRIM_DB - screen_share.COPY_TRIM_STEP
        )

    # Stop the relay and leave all VCs
    elif data == 'fx:stop':
        source = getattr(__main__, "relay_source", None)
        target = getattr(__main__, "relay_target", None)
        from xotik.plugins.jutsu.shadow_clone import _teardown
        left = await _teardown(source, target)
        await event.edit(f"Relay stopped. Left VCs: `{', '.join(left) or 'none'}`", buttons=None)
        return

    else:
        return

    # Refresh the panel
    await event.answer()
    try:
        await event.edit(panel_text(), buttons=panel_keyboard())
    except Exception:
        # Edit can fail if content is unchanged; safe to ignore
        pass
