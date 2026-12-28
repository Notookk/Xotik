# Shared session path helpers.
# PRIVACY: session strings (full account keys) live ONLY in the local
# sessions/ directory on this machine. They are never sent to any chat.
from pathlib import Path


# Path of the session file for a given account slot:
#   slot 1 -> sessions/user_session.txt   (primary account, used by /login)
#   slot N -> sessions/user_sessionN.txt  (extra accounts, e.g. /login2)
def session_file(slot=1):
    if slot == 1:
        name = "user_session.txt"
    else:
        name = f"user_session{slot}.txt"
    return Path("sessions") / name
