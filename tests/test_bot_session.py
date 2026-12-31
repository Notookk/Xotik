"""Offline test: the bot client must not depend on a SQLite session file.

Regression: startup crashed with
    sqlite3.OperationalError: database is locked
in TelegramClient.connect() -> SQLiteSession.auth_key -> 'delete from sessions'
when the bot session file (xotik.session) was locked by another connection.

The bot logs in from bot_token on every start, so it now uses MemorySession
and never opens xotik.session at all.
"""
import os
import pathlib
import sqlite3
import sys
import tempfile

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "xotik"))

# Credentials are required at import time by clients.xotik.
os.environ.setdefault("api_id", "12345")
os.environ.setdefault("api_hash", "0123456789abcdef0123456789abcdef")
os.environ.setdefault("bot_token", "12345:TEST-TOKEN")

failures = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f" ({detail})" if detail else ""))
    if not ok:
        failures.append(name)


with tempfile.TemporaryDirectory() as tmp:
    old_cwd = os.getcwd()
    os.chdir(tmp)
    lock_conn = None
    try:
        # Hold an EXCLUSIVE SQLite lock on the legacy bot session file, the
        # same condition that made Telethon fail while writing auth_key.
        lock_conn = sqlite3.connect("xotik.session")
        lock_conn.execute("create table if not exists sessions (x)")
        lock_conn.commit()
        lock_conn.execute("begin exclusive")

        from telethon.sessions import MemorySession
        import clients

        bot = clients.xotik_bot
        check(
            "bot client uses MemorySession (no SQLite file)",
            isinstance(bot.session, MemorySession),
            type(bot.session).__name__,
        )
        check(
            "importing clients did not touch the locked xotik.session",
            not hasattr(bot.session, "filename"),
        )
        check(
            "no SQLite connection is held by the bot session",
            getattr(bot.session, "_conn", None) is None,
        )
    except Exception as exc:  # noqa: BLE001 - report as test failure
        check("import clients under a locked xotik.session", False, repr(exc))
    finally:
        if lock_conn is not None:
            lock_conn.rollback()
            lock_conn.close()
        os.chdir(old_cwd)

print()
print("ALL PASS" if not failures else "SOME FAILED: " + ", ".join(failures))
sys.exit(1 if failures else 0)
