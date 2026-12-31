# Persistent memory of the groups used for relays, stored in MongoDB.
#
# Two independent sets are kept:
#   "source" -> groups the relay LISTENS to
#   "target" -> groups the relay SPEAKS into
#
# The bot remembers past groups across restarts AND across hosting
# changes, and offers them as one-tap picker buttons. Values are
# {chat_id: display_name}.
#
# Connection string comes from the MONGO_URI environment variable in the
# server's .env (gitignored - the credentials must never enter git).
#
# Writes are fire-and-forget on a background thread: the relay path must
# never wait on the network. The in-memory copy is updated synchronously
# first, so the picker is correct even if Mongo is unreachable.
from json import load
from os import environ
from threading import Thread

from pymongo import MongoClient


# Database and collection names on the Atlas cluster
DB_NAME = "xotik"
COLLECTION_NAME = "relay_groups"

# In-memory sets: role -> {chat_id: name}
GROUPS = {"source": {}, "target": {}}

# Groups picked via buttons but not yet paired into a relay
PENDING = {"source": None, "target": None}


COLLECTION = None


def _load_from_mongo(col):
    doc = col.find_one({"_id": "groups"})
    if not doc:
        return False
    for role in ("source", "target"):
        for cid, name in (doc.get(role) or {}).items():
            GROUPS[role][int(cid)] = str(name)
    return True


def _load_from_json_fallback():
    # Legacy local file, kept as a one-time seed for the first run
    # against a fresh database and as a fallback when Mongo is down.
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    path = root / "relay_groups.json"
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = load(f)
        for role in ("source", "target"):
            for cid, name in (data.get(role) or {}).items():
                GROUPS[role][int(cid)] = str(name)
    except Exception:
        pass


def _push_to_mongo(col):
    """Write the current in-memory sets to Mongo (one document)."""
    payload = {
        r: {str(k): v for k, v in GROUPS[r].items()}
        for r in ("source", "target")
    }
    col.replace_one({"_id": "groups"}, payload, upsert=True)


def _push_async(col):
    Thread(target=_push_to_mongo, args=(col,), daemon=True).start()


def save():
    """Persist the in-memory sets to Mongo in the background."""
    if COLLECTION is not None:
        _push_async(COLLECTION)


# Remember a chat in a role's set (name is best-effort)
def remember(role, chat_id, name=None):
    GROUPS[role][int(chat_id)] = name or str(chat_id)
    save()


# Startup: Mongo first; if it yields nothing, seed from the legacy JSON
# and immediately write the seed up to Mongo.
def _init():
    global COLLECTION
    uri = environ.get("MONGO_URI")
    if not uri:
        print("MONGO_URI not set: relay groups stay on the local JSON file")
        _load_from_json_fallback()
        return
    try:
        client = MongoClient(
            uri,
            serverSelectionTimeoutMS=8000,
            connectTimeoutMS=8000,
        )
        client.admin.command("ping")
    except Exception as e:
        print(
            "Mongo unreachable, falling back to the JSON file:",
            type(e).__name__, str(e)[:120],
        )
        _load_from_json_fallback()
        return
    COLLECTION = client[DB_NAME][COLLECTION_NAME]
    try:
        if _load_from_mongo(COLLECTION):
            return
    except Exception as e:
        print("Mongo load failed:", type(e).__name__, str(e)[:120])
    _load_from_json_fallback()
    if GROUPS["source"] or GROUPS["target"]:
        try:
            _push_to_mongo(COLLECTION)
            print("Relay groups seeded into Mongo")
        except Exception as e:
            print("Mongo seed failed:", type(e).__name__, str(e)[:120])


_init()
