# Import the bot command decorator and command prefix
from core import XotikBot, handler, owner

# Import relay control functions and the engine stack
from managers import start_relay, stop_relay, toggle_boost, stack

# Import relay state to force boost on with /relayboost
from managers import relay_state

# Import asyncio sleep for the sequential leave calls
from asyncio import sleep

# Import __main__ module to access global ghost client
import __main__

# Import the user account client (used to resolve group names)
from clients import xotik, xotik_bot

# Import Telethon events and inline buttons
from telethon import events
from telethon.errors import MessageNotModifiedError
from telethon.tl.custom import Button

# Import PyTgCalls media and recording types
from pytgcalls.types import MediaStream, ExternalMedia, RecordStream

# Import audio configuration parameters
from pytgcalls.types.raw import AudioParameters

# Import the FX panel text/keyboard (the panel is edited in place)
from xotik.plugins.jutsu.relay_panel import panel_keyboard, panel_text

# Import the persistent group memory and the screen-share bridge
from xotik.plugins.jutsu.relay_store import GROUPS, PENDING, remember
from xotik.plugins.jutsu import screen_share


# Audio format used everywhere (48 kHz mono - see the note below)
AUDIO = AudioParameters(48000, 1)

# Usage text shown on blank /relay
RELAY_USAGE = (
    "Usage: /relay <source_id> <target_id>\n\n"
    "Or tap SOURCE or TARGET below to open the remembered "
    "group list - the relay starts automatically once both "
    "are picked:"
)


# Short display name for a picker button
def _label(name):
    name = (name or "").strip() or "?"
    return name if len(name) <= 24 else name[:23] + "…"


# Top level of the picker: only the two role buttons
def relay_menu_buttons():
    return [
        [
            Button.inline("📡 Source", b'relay:list:source'),
            Button.inline("🔊 Target", b'relay:list:target'),
        ]
    ]


# Group list for one role, with a Back button on the last row
def relay_list_buttons(role):
    short = "src" if role == "source" else "tgt"
    icon = "📡" if role == "source" else "🔊"

    buttons = [
        Button.inline(f"{icon} {_label(n)}", f'relay:{short}:{cid}'.encode())
        for cid, n in sorted(GROUPS[role].items())
    ]

    rows = []
    for i in range(0, min(len(buttons), 12), 2):
        rows.append(buttons[i:i + 2])
    if not rows:
        rows.append([Button.inline("No groups remembered yet", b'relay:none')])
    rows.append([Button.inline("⬅️ Back", b'relay:back')])
    return rows


# Text shown above the group list
def relay_list_text(role):
    other = "target" if role == "source" else "source"
    picked = PENDING.get(role)
    line = f"Pick the {role.upper()} group:"
    if picked is not None:
        line += f"\n✅ {role.title()} set: {GROUPS[role].get(picked, picked)}"
    if PENDING.get(other) is not None:
        line += (
            f"\n✅ {other.title()} set: "
            f"{GROUPS[other].get(PENDING[other], PENDING[other])}"
        )
    return line


# Role from a callback payload. The payloads are:
#   relay:list:<role>  -> the role list to open
#   relay:<src|tgt>:<id> -> a group pick
def _role_from_data(data):
    parts = data.decode().split(":")
    if len(parts) < 3:
        return None
    # relay:list:<role>
    if parts[1] == "list":
        return parts[2] if parts[2] in ("source", "target") else None
    # relay:<src|tgt>:<chat_id>
    if parts[1] == "src":
        return "source"
    if parts[1] == "tgt":
        return "target"
    return None


# True while a picker-triggered relay start is running (double-tap guard)
_RELAY_STARTING = False


# Edit a bot message without failing on a no-op edit.
# Telegram rejects edits that change nothing with MessageNotModifiedError
# (e.g. a double-tapped list button or a retried callback). Treat that as
# success so the bot does not print an error for a harmless tap.
async def _edit_quiet(target, text, buttons=None):
    try:
        await target.edit(text, buttons=buttons)
    except MessageNotModifiedError:
        pass
    except Exception as e:
        print("Relay edit error:", e)


# Best-effort group name lookup through the user account
async def _chat_name(chat_id):
    try:
        ent = await xotik.get_entity(int(chat_id))
        return getattr(ent, "title", None) or getattr(
            ent, "first_name", None
        ) or str(chat_id)
    except Exception:
        return str(chat_id)


# Shared relay startup (used by both the command and the button picker)
async def _start_relay(carrier, source, target):
    # Reject relaying a chat into itself: the boosted output would loop
    # back into the same call (self-echo / runaway feedback)
    if source == target:
        return await carrier.respond("Source and target must be different.")

    ghost = getattr(__main__, "ghost", None)
    if ghost is None:
        return await carrier.respond(
            "User session is not active. Use /login, then restart the bot."
        )

    # Keep the whole start in ONE message: edit the picker message in
    # place for a button callback, or reply once for the /relay command.
    # The final edit turns that same message into the FX panel, so the
    # bot no longer sends extra "Establishing..." / "Activated" messages.
    if getattr(carrier, "query", None) is not None:
        status = carrier
        await _edit_quiet(status, "Establishing relay...")
    else:
        status = await carrier.respond("Establishing relay...")

    # NOTE on AUDIO above: the first AudioParameters argument is the
    # SAMPLE RATE, not an Opus bitrate. 48000 Hz mono is the required
    # Telegram VC format (ntgcalls consumes 10 ms = 480 int16 samples
    # per frame). A wrong sample rate shifts the pitch up (the old
    # "child voice" bug).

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
        await _edit_quiet(status, f"Error: {e}")
        return

    # Activate relay between source and target
    start_relay(source, target)

    # Remember the chats on __main__ so /relaystop knows what to leave
    __main__.relay_source = source
    __main__.relay_target = target

    # Store both groups (with names) so future blank /relay offers
    # one-tap picker buttons
    remember("source", source, await _chat_name(source))
    remember("target", target, await _chat_name(target))

    # Turn the same message into the live FX control panel (loudness /
    # bass / echo / boost / screen share / stop)
    await _edit_quiet(status, panel_text(), buttons=panel_keyboard())


# Bot command: /relay <source_chat_id> <target_chat_id>
# Live relay: records source VC frames and re-sends them into the target VC.
@XotikBot(pattern=rf"^\{handler}relay(?![A-Za-z])")
async def live_vc_fight(event):
    # Parse command arguments
    args = event.raw_text.split()

    # Blank /relay: show usage + the one-tap picker of remembered groups
    if len(args) < 3:
        return await event.reply(
            RELAY_USAGE,
            buttons=relay_menu_buttons(),
        )

    await _start_relay(event, int(args[1]), int(args[2]))


# Picker callbacks: tap SOURCE then TARGET; both set -> relay starts
@xotik_bot.on(events.CallbackQuery(pattern=b'^relay:(src|tgt):'))
async def relay_pick(event):
    global _RELAY_STARTING
    if event.original_update.user_id != owner:
        return

    # A double-tap on the last group can arrive after the relay has
    # already started; do not overwrite the new FX panel with a list.
    if _RELAY_STARTING:
        return await event.answer("Relay is starting...")

    _, short, cid = event.data.decode().split(":")
    role = "source" if short == "src" else "target"
    other = "target" if role == "source" else "source"

    PENDING[role] = int(cid)
    name = GROUPS[role].get(int(cid), str(cid))

    if PENDING[other] is None:
        await event.answer(
            f"{name} set as {role}. Now pick the {other}.",
        )
        # Swap the panel to the other role's list so the next tap is
        # one button away
        await _edit_quiet(
            event,
            relay_list_text(other),
            buttons=relay_list_buttons(other),
        )
        return

    source = PENDING["source"]
    target = PENDING["target"]
    PENDING["source"] = None
    PENDING["target"] = None

    _RELAY_STARTING = True
    try:
        await event.answer()
        await _start_relay(event, source, target)
    finally:
        _RELAY_STARTING = False


# Inert picker label buttons
@xotik_bot.on(events.CallbackQuery(pattern=b'^relay:none$'))
async def relay_pick_label(event):
    await event.answer()


# Open the remembered group list for one role
@xotik_bot.on(events.CallbackQuery(pattern=b'^relay:list:(source|target)$'))
async def relay_open_list(event):
    if event.original_update.user_id != owner:
        return

    role = _role_from_data(event.data)
    if role is None:
        return await event.answer("Unknown list.")

    await event.answer()
    await _edit_quiet(
        event,
        relay_list_text(role),
        buttons=relay_list_buttons(role),
    )


# Back button: return to the top-level Source/Target menu
@xotik_bot.on(events.CallbackQuery(pattern=b'^relay:back$'))
async def relay_back(event):
    if event.original_update.user_id != owner:
        return

    await event.answer()
    await _edit_quiet(
        event,
        RELAY_USAGE,
        buttons=relay_menu_buttons(),
    )


# Bot command: /relayboost — make sure boost is ON for the live relay
# (boost is enabled automatically by /relay; use the panel's Boost button
# to switch it off/on while the relay is running)
@XotikBot(pattern=rf"^\{handler}relayboost(?![A-Za-z])")
async def live_boost(event):
    # Turn boost on (idempotent)
    relay_state["boost"] = True
    await event.reply("Relay Boost Activated")


# Full relay teardown: DSP, screen share / presentation, VC leaves
async def _teardown(source, target):
    stop_relay()
    await screen_share.stop_all()

    ghost = getattr(__main__, "ghost", None)
    if ghost is None:
        return []

    # Leave every voice call the account joined for the relay.
    # Without this the account stays silently connected in both VCs.
    left = []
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

    return left


# Bot command: /relaystop — stop the live relay
@XotikBot(pattern=rf"^\{handler}relaystop(?![A-Za-z])")
async def stop_live(event):
    source = getattr(__main__, "relay_source", None)
    target = getattr(__main__, "relay_target", None)

    left = await _teardown(source, target)

    if left:
        await event.reply(f"Live Relay Stopped\nLeft VCs: `{', '.join(left)}`")
    else:
        await event.reply("Live Relay Stopped")
