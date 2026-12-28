# Live relay FX panel: inline buttons to control loudness, bass cut,
# echo and boost while the relay is running.
from core import owner

# Import relay control functions and FX setters
from managers import (
    relay_state,
    toggle_boost,
    stop_relay,
    set_loudness,
    set_bass,
    set_echo,
    stack,
    LOUDNESS_PRESETS,
)

# Import __main__ for the ghost client (used by stop-and-leave)
import __main__

# Import the bot client and Telethon events
from clients import xotik_bot
from telethon import events
from telethon.tl.custom import Button

# Live FX state mirrors (kept here for labels; setters live in stream_manager)
fx = {
    "loud": "HEAVY",         # NORMAL / HEAVY / PEAK (default preset)
    "bass": 0,               # 0 = off, 1 = medium (130 Hz), 2 = high (260 Hz)
    "echo": 0,               # 0 = off, 1 = light (0.35), 2 = heavy (0.6)
}

BASS_HZ = [60, 130, 260]
ECHO_GAIN = [0.0, 0.35, 0.6]


# Build the panel keyboard with current state in the labels
def panel_keyboard():
    boost_label = "ON" if relay_state["boost"] else "OFF"
    return [
        [Button.inline(f"Loudness: {fx['loud']}", b'fx:loud')],
        [Button.inline(f"Bass Cut: {['Off','Med','High'][fx['bass']]}", b'fx:bass')],
        [Button.inline(f"Echo: {['Off','Light','Heavy'][fx['echo']]}", b'fx:echo')],
        [Button.inline(f"Boost: {boost_label}", b'fx:boost')],
        [Button.inline("⏹ Stop Relay & Leave", b'fx:stop')],
    ]


# Build the panel text with current state
def panel_text():
    return (
        "🎚 Relay FX Panel\n\n"
        f"Loudness: {fx['loud']}\n"
        f"Bass Cut: {['Off (60 Hz)','Med (130 Hz)','High (260 Hz)'][fx['bass']]}\n"
        f"Echo: {['Off','Light (0.35)','Heavy (0.6)'][fx['echo']]}\n"
        f"Boost: {'ON' if relay_state['boost'] else 'OFF'}\n\n"
        "Tap a control to change it. Changes apply to the next audio frames."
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

    data = event.data

    # Cycle loudness preset
    if data == b'fx:loud':
        modes = list(LOUDNESS_PRESETS.keys())
        fx["loud"] = modes[(modes.index(fx["loud"]) + 1) % len(modes)]
        set_loudness(fx["loud"])

    # Cycle bass cut
    elif data == b'fx:bass':
        fx["bass"] = (fx["bass"] + 1) % 3
        set_bass(BASS_HZ[fx["bass"]])

    # Cycle echo
    elif data == b'fx:echo':
        fx["echo"] = (fx["echo"] + 1) % 3
        set_echo(ECHO_GAIN[fx["echo"]])

    # Toggle boost
    elif data == b'fx:boost':
        toggle_boost()

    # Stop the relay and leave all VCs
    elif data == b'fx:stop':
        ghost = getattr(__main__, "ghost", None)
        source = getattr(__main__, "relay_source", None)
        target = getattr(__main__, "relay_target", None)
        stop_relay()
        left = []
        if ghost is not None:
            from asyncio import sleep
            for chat in (source, target):
                if chat is None:
                    continue
                try:
                    await ghost.leave_call(chat)
                    left.append(str(chat))
                except Exception as e:
                    print("Panel leave error:", e)
                await sleep(0.3)
            for engine in stack:
                try:
                    await engine.leave_call(target)
                except Exception:
                    pass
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
