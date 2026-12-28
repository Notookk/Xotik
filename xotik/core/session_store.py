# Local session storage for the user account.
# PRIVACY: the session string (a full account key) is written ONLY to this
# file on the hosting machine. It is never sent to any Telegram chat.
from os import remove
from pathlib import Path

# Stored next to the project root: sessions/user_session.txt
SESSION_FILE = Path("sessions") / "user_session.txt"


# Check whether a user session exists locally
def has_session():
    return SESSION_FILE.exists() and SESSION_FILE.read_text().strip() != ""


# Read the stored session string, or None if absent
def get_session():
    if has_session():
        return SESSION_FILE.read_text().strip()
    return None


# Write a new session string locally
def set_session(string):
    SESSION_FILE.parent.mkdir(parents=True, exist_ok=True)
    SESSION_FILE.write_text(string)


# Remove the local session file
def clear_session():
    if SESSION_FILE.exists():
        remove(SESSION_FILE)
