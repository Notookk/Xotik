# Import the bot command decorator and command prefix
from core import XotikBot, handler

# Import utility to guess file extension from MIME type
from mimetypes import guess_extension

# Import function to get user's display name
from telethon.utils import get_display_name

# Import HTML escape function for safe formatting
from html import escape

# Import system, file removal and directory creation utilities
from os import system, remove, makedirs


# Bot command: /boost (reply to an audio file sent to the bot)
# Produces a louder, heavily-processed version of the audio and sends it back.
@XotikBot(pattern=rf"^\{handler}boost(?![A-Za-z])")
async def boost_audio(event):
    # Show processing message
    processing = await event.reply("Amplifying audio...")

    # Ensure command is used as reply
    if not event.reply_to:
        return await processing.edit("This is not a reply message. Reply to an audio file with /boost.")

    # Get replied message
    get_audio = await event.get_reply_message()

    # Ensure replied message contains media
    if not get_audio or not get_audio.media:
        return await processing.edit("This is not an audio message. Reply to an audio file with /boost.")

    # Access document from media
    doc = get_audio.media.document

    # Ensure the replied media is a document (audio/voice file)
    if doc is None:
        return await processing.edit("This is not an audio message. Reply to an audio file with /boost.")

    # Initialize filename variable
    filename = None

    # Extract original filename if available
    for attr in doc.attributes:
        if hasattr(attr, "file_name"):
            filename = attr.file_name

    # Generate filename if not present
    if not filename:
        ext = guess_extension(doc.mime_type) or ".ogg"
        filename = f"xotik_{get_audio.id}{ext}"

    # Define path for original audio
    recorded_audio = f"records/{filename}"

    # Define path for boosted audio
    boosted_audio = f"boosted/{filename}"

    # Ensure working directories exist
    makedirs("records", exist_ok=True)
    makedirs("boosted", exist_ok=True)

    # Download the audio file
    await get_audio.download_media(file=recorded_audio)

    # Run ffmpeg command to amplify and enhance audio
    system(
    f'ffmpeg -i "{recorded_audio}" '
    f'-af "volume=25dB,'
    f'equalizer=f=32:t=q:w=1:g=20,'
    f'equalizer=f=62:t=q:w=1:g=20,'
    f'equalizer=f=125:t=q:w=1:g=20,'
    f'equalizer=f=250:t=q:w=1:g=20,'
    f'equalizer=f=500:t=q:w=1:g=20,'
    f'equalizer=f=1000:t=q:w=1:g=20,'
    f'equalizer=f=2000:t=q:w=1:g=20,'
    f'equalizer=f=4000:t=q:w=1:g=20,'
    f'equalizer=f=8000:t=q:w=1:g=20,'
    f'equalizer=f=16000:t=q:w=1:g=20,'
    f'acrusher=bits=6" '
    f'-ar 44100 -ac 2 "{boosted_audio}" -y'
    )

    # Get sender of the message
    user = await get_audio.get_sender()

    # Get safe display name
    name = escape(get_display_name(user))

    # Create mention link
    mention = f"<a href='tg://user?id={user.id}'>{name}</a>"

    # Send boosted audio with caption
    await processing.edit(
        file=boosted_audio,
        text=f"Author: {mention}\nBoosted by Xotik",
        parse_mode="html"
    )

    # Remove boosted audio file after sending
    remove(boosted_audio)
