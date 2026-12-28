# Import the bot command decorator and command prefix
from core import XotikBot, handler

# Import utility to guess file extension from MIME type
from mimetypes import guess_extension

# Import the main module to access global variables
import __main__

# Import register_stream utility and stack playback
from managers import register_stream, play_on_stack

# Import directory creation utility
from os import makedirs


# Bot command: /loopmute <group_id> (reply to an audio file sent to the bot)
# Streams the audio like /loop, plus the mute glitch (muted shadow stream).
@XotikBot(pattern=rf"^\{handler}loopmute(?![A-Za-z])")
async def mute_glitch(event):
    # Get the ghost PyTgCalls instance from the main module
    ghost = getattr(__main__, "ghost", None)

    # Get the shadow PyTgCalls instance from the main module
    shadow = getattr(__main__, "shadow", None)

    # Both voice engines need an active user session
    if ghost is None or shadow is None:
        return await event.reply("User session is not active. Use /login, then restart the bot.")

    # Ensure the command is used as a reply
    if not event.reply_to:
        return await event.reply("This is not a reply message. Reply to an audio file with /loopmute <group_id>.")

    # Get the replied message
    get_audio = await event.get_reply_message()

    # Ensure the replied message contains media
    if not get_audio or not get_audio.media:
        return await event.reply("This is not an audio message. Reply to an audio file with /loopmute <group_id>.")

    # Access document object from media
    doc = get_audio.media.document

    # Ensure the replied media is a document (audio/voice file)
    if doc is None:
        return await event.reply("This is not an audio message. Reply to an audio file with /loopmute <group_id>.")

    filename = None

    # Extract original filename if available
    for attr in doc.attributes:
        if hasattr(attr, "file_name"):
            filename = attr.file_name

    # Generate filename if not present
    if not filename:
        ext = guess_extension(doc.mime_type) or ".ogg"
        filename = f"audio_{get_audio.id}{ext}"

    # Set path to store downloaded audio
    recorded_audio = f"records/{filename}"

    # Ensure the records directory exists
    makedirs("records", exist_ok=True)

    # Download the audio file
    await get_audio.download_media(file=recorded_audio)

    # Parse command arguments
    args = event.raw_text.split()

    # Ensure target group is provided
    if len(args) < 2:
        return await event.reply("Usage: /loopmute <group_id>")

    # Get target group ID or username
    get_target_group = args[1]

    # Path to silent audio file
    blank = "necessary/blank.mp3"

    # Play recorded audio on every engine (stack = +6 dB per engine)
    await play_on_stack(get_target_group, recorded_audio)

    # Play blank audio from shadow client
    await shadow.play(get_target_group, blank)

    # Mute shadow client stream
    await shadow.mute(get_target_group)

    # Register stream so it auto-replays when stream ends
    register_stream(get_target_group, recorded_audio)

    # Confirm
    await event.reply(f"Mute-glitch stream running in `{get_target_group}`")
