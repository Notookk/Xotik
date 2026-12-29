# Persistent memory of the groups used for relays.
#
# Two independent sets are kept:
#   "source" -> groups the relay LISTENS to
#   "target" -> groups the relay SPEAKS into
#
# Stored as JSON at ~/Xotik/relay_groups.json so the bot remembers past
# groups across restarts and can offer them as one-tap picker buttons.
# Values are {chat_id: display_name}.
from json import dump, load
from pathlib import Path


# Project root (~/Xotik on the VPS)
ROOT = Path(__file__).resolve().parents[3]

# Storage file
STORE_PATH = ROOT / "relay_groups.json"

# In-memory sets: role -> {chat_id: name}
GROUPS = {"source": {}, "target": {}}

# Groups picked via buttons but not yet paired into a relay
PENDING = {"source": None, "target": None}


# Load remembered groups from disk (missing/corrupt file = empty sets)
def _load():
    try:
        with open(STORE_PATH, "r", encoding="utf-8") as f:
            data = load(f)
        for role in ("source", "target"):
            for cid, name in (data.get(role) or {}).items():
                GROUPS[role][int(cid)] = str(name)
    except Exception:
        pass


# Persist both sets to disk
def save():
    try:
        with open(STORE_PATH, "w", encoding="utf-8") as f:
            dump(
                {r: {str(k): v for k, v in GROUPS[r].items()}
                 for r in ("source", "target")},
                f,
                ensure_ascii=False,
                indent=1,
            )
    except Exception as e:
        print("Relay store save error:", e)


# Remember a chat in a role's set (name is best-effort)
def remember(role, chat_id, name=None):
    GROUPS[role][int(chat_id)] = name or str(chat_id)
    save()


_load()
