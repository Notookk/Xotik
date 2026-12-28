# Import the bot command decorator and command prefix
from core import XotikBot, handler

# Import relay control functions and the engine stack
from managers import start_relay, stop_relay, toggle_boost, stack

# Import relay state to force boost on with /relayboost
from managers import relay_state

# Import asyncio sleep for the sequential leave calls
from asyncio import sleep

# Import __main__ module to access global ghost client
import __main__

# Import PyTgCalls media and recording types
from pytgcalls.types import MediaStream, ExternalMedia, RecordStream

# Import audio configuration parameters
from pytgcalls.types.raw import AudioParameters

# Import the FX panel
from xotik.plugins.jutsu.relay_panel import show_fx_panel


# Bot command: /relay <source_chat_id> <target_chat_id>
# Live relay: records source VC frames and re-sends them into the target VC.
@XotikBot(pattern=rf"^\{handler}relay(?![A-Za-z])")
async def live_vc_fight(event):
    # Parse command arguments
    args = event.raw_text.split()

    # Ensure source and target are provided
    if len(args) < 3:
        return await event.reply("Usage: /relay <source> <target>")

    # Extract source and target chat IDs
    source = int(args[1])
    target = int(args[2])

    # Reject relaying a chat into itself: the boosted output would loop
    # back into the same call (self-echo / runaway feedback)
    if source == target:
        return await event.reply("Source and target must be different chats.")

    # Get ghost client instance
    ghost = getattr(__main__, "ghost", None)

    # The voice engine needs an active user session
    if ghost is None:
        return await event.reply("User session is not active. Use /login, then restart the bot.")

    # Notify initialization
    await event.reply("Establishing relay...")

    # Define audio parameters.
    # IMPORTANT: in pytgcalls 2.x the first argument is the SAMPLE RATE
    # (see AudioQuality: STUDIO=96000, HIGH=48000), NOT an Opus bitrate.
    # 48000 Hz mono is the required Telegram VC format: 20 ms = 960 int16
    # samples, which is exactly what the boost chain and send_frame expect.
    # A wrong sample rate (e.g. 64000) makes the relay play fast and shifts
    # the voice pitch up - the "child voice" bug.
    AUDIO = AudioParameters(48000, 1)

    try:
        # Start audio stream and recording on source
        await ghost.play(source, MediaStream(ExternalMedia.AUDIO, AUDIO))
        await ghost.record(source, RecordStream(True, AUDIO))

        # Start audio stream and recording on target
        await ghost.play(target, MediaStream(ExternalMedia.AUDIO, AUDIO))
        await ghost.record(target, RecordStream(True, AUDIO))

        # Join every stacked engine to the target call so its frames
        # are summed with the primary stream at the far end
        for engine in stack:
            await engine.play(target, MediaStream(ExternalMedia.AUDIO, AUDIO))

    except Exception as e:
        # Handle errors during setup
        return await event.reply(f"Error: {e}")

    # Activate relay between source and target
    start_relay(source, target)

    # Remember the chats on __main__ so /relaystop knows what to leave
    __main__.relay_source = source
    __main__.relay_target = target

    # Confirm relay activation
    panel = await event.reply(
        f"Live Relay Activated\n\nSource: `{source}`\nTarget: `{target}`"
    )

    # Show the live FX control panel (loudness / bass / echo / boost / stop)
    await show_fx_panel(event)


# Bot command: /relayboost — make sure boost is ON for the live relay
# (boost is enabled automatically by /relay; use the panel's Boost button
# to switch it off/on while the relay is running)
@XotikBot(pattern=rf"^\{handler}relayboost(?![A-Za-z])")
async def live_boost(event):
    # Turn boost on (idempotent)
    relay_state["boost"] = True
    await event.reply("Relay Boost Activated")


# Bot command: /relaystop — stop the live relay
@XotikBot(pattern=rf"^\{handler}relaystop(?![A-Za-z])")
async def stop_live(event):
    # Get ghost client instance
    ghost = getattr(__main__, "ghost", None)

    # Get the relay's source/target before stopping it
    source = getattr(__main__, "relay_source", None)
    target = getattr(__main__, "relay_target", None)

    # Stop active relay
    stop_relay()

    # Leave every voice call the account joined for the relay.
    # Without this the account stays silently connected in both VCs.
    left = []
    if ghost is not None:
        for chat in (source, target):
            if chat is None:
                continue
            try:
                await ghost.leave_call(chat)
                left.append(str(chat))
            except Exception as e:
                # A failed leave must not abort the others
                print("Relay leave error:", e)
            await sleep(0.3)

        # Also remove any stacked engines from the target call
        for engine in stack:
            try:
                await engine.leave_call(target)
            except Exception as e:
                print("Stack leave error:", e)

    # Confirm relay stopped
    if left:
        await event.reply(f"Live Relay Stopped\nLeft VCs: `{', '.join(left)}`")
    else:
        await event.reply("Live Relay Stopped")
