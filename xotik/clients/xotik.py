# Import environment variable handling and dotenv support
from os import environ, remove
from dotenv import load_dotenv

# Import Telethon client libraries
from telethon import TelegramClient
from telethon.sessions import StringSession

# Import the current version
from __version__ import __version__

# Import the shared session path helper
from core_paths import session_file
from pathlib import Path

# Load environment variables
load_dotenv()

# API credentials stay server-side in .env; the user session is loaded from
# the local session store, never from .env and never through any chat.

# Get API ID (integer) from environment variables
api_id = int(environ["api_id"])

# Get API hash from environment variables
api_hash = environ["api_hash"]

# Get bot token from environment variables
token = environ["bot_token"]

# Local session files (written by the bot's /login and /login2 flows).
SESSION_FILE = session_file(1)
SESSION_FILE2 = session_file(2)


# Read the primary session string, or None if absent
def _read_session():
    path = SESSION_FILE
    if path.exists() and path.read_text().strip() != "":
        return path.read_text().strip()
    return None


# Read the second slot session string, or None if absent
def _read_session2():
    path = SESSION_FILE2
    if path.exists() and path.read_text().strip() != "":
        return path.read_text().strip()
    return None

# Always create the bot client (local bot session file "xotik").
# If the session file is corrupt or from an incompatible version
# (SQLite schema mismatch), discard it and retry: the bot re-authenticates
# from the token automatically, so nothing is lost.
def _make_bot_client():
    try:
        return TelegramClient("xotik", api_id, api_hash)
    except Exception:
        for stale in ("xotik.session", "xotik.session-journal"):
            try:
                remove(stale)
            except OSError:
                pass
        return TelegramClient("xotik", api_id, api_hash)

xotik_bot = _make_bot_client()

# Create the user client ONLY if a local session exists (/login flow).
# This stays None until the owner completes /login and restarts the bot.
xotik = None
if _read_session():
    xotik = TelegramClient(
        StringSession(_read_session()),
        api_id,
        api_hash,
        device_model="Xotik",
        app_version=__version__
    )

# SECOND account (optional): used for stream stacking. The far end of a
# Telegram group call sums all active streams, so a second account playing
# the same audio doubles the received loudness (+6 dB) without any extra
# distortion. Activated with /login2, needs a second Telegram account.
xotik2 = None
if _read_session2():
    xotik2 = TelegramClient(
        StringSession(_read_session2()),
        api_id,
        api_hash,
        device_model="Xotik",
        app_version=__version__
    )
