"""Offline test of the relay picker / FX panel message handling.

Covers:
- a no-op edit (double-tapped list button) raises MessageNotModifiedError
  from Telegram and must be ignored silently (no "Relay list edit error").
- starting a relay edits ONE message (the picker message for callbacks,
  or one reply for the /relay command) into the FX panel instead of
  sending extra "Establishing..." / "Live Relay Activated" messages.
- panel_text shows the active source and target.
"""
import asyncio
import contextlib
import io
import os
import pathlib
import sys
import types

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "xotik"))

os.environ.setdefault("api_id", "12345")
os.environ.setdefault("api_hash", "0123456789abcdef0123456789abcdef")
os.environ.setdefault("bot_token", "12345:TEST-TOKEN")
os.environ.setdefault("owner", "111")
os.environ.setdefault("handler", "/")
os.environ["MONGO_URI"] = ""

import __main__ as main_mod
from telethon.errors import MessageNotModifiedError
from xotik.plugins.jutsu import shadow_clone as sc
from xotik.plugins.jutsu import relay_panel as rp

OWNER = 111
failures = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f" ({detail})" if detail else ""))
    if not ok:
        failures.append(name)


def not_modified():
    return MessageNotModifiedError(request=None)


class FakeCallback:
    """Models the clicked message with buttons (Telegram edit semantics)."""

    def __init__(self, data=b"relay:list:source"):
        self.data = data
        self.query = object()  # marks this as a CallbackQuery event
        self.original_update = types.SimpleNamespace(user_id=OWNER)
        self.text = None
        self.buttons = None
        self.edits = []
        self.answers = []
        self.responds = 0

    async def answer(self, *args, **kwargs):
        self.answers.append((args, kwargs))

    async def edit(self, text, buttons=None, **kwargs):
        if text == self.text and buttons == self.buttons:
            raise not_modified()
        self.text = text
        self.buttons = buttons
        self.edits.append((text, buttons))

    async def respond(self, *args, **kwargs):
        self.responds += 1
        raise AssertionError("callback flow must not send extra messages")


class FakeStatus:
    def __init__(self, text):
        self.text = text
        self.edits = []

    async def edit(self, text, buttons=None, **kwargs):
        if text == self.text and buttons is None:
            raise not_modified()
        self.text = text
        self.buttons = buttons
        self.edits.append((text, buttons))


class FakeCommand:
    def __init__(self):
        self.sent = []

    async def respond(self, text, **kwargs):
        status = FakeStatus(text)
        self.sent.append(status)
        return status


class FakeGhost:
    def __init__(self):
        self.calls = []

    async def play(self, chat, stream):
        self.calls.append(("play", chat))

    async def record(self, chat, stream):
        self.calls.append(("record", chat))


async def _chat_name(chat_id):
    return f"group {chat_id}"


async def main():
    # 1. A double-tapped list button must not print "Relay list edit error".
    ev = FakeCallback(b"relay:list:source")
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        await sc.relay_open_list(ev)
        await sc.relay_open_list(ev)  # identical edit -> MessageNotModifiedError
    check(
        "double-tapped list edit is ignored silently",
        "Relay list edit error" not in out.getvalue(),
        repr(out.getvalue()),
    )
    check(
        "list opened on first tap (one successful edit)",
        len(ev.edits) == 1,
        str(len(ev.edits)),
    )

    # Same for Back.
    back = FakeCallback(b"relay:back")
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        await sc.relay_back(back)
        await sc.relay_back(back)
    check(
        "double-tapped Back edit is ignored silently",
        "Relay list edit error" not in out.getvalue(),
        repr(out.getvalue()),
    )

    # 2. Callback start edits the picker message into the FX panel only.
    old_start, old_remember, old_chat = sc.start_relay, sc.remember, sc._chat_name
    old_stack = sc.stack
    old_ghost = getattr(main_mod, "ghost", None)
    old_src = getattr(main_mod, "relay_source", None)
    old_tgt = getattr(main_mod, "relay_target", None)
    try:
        started = []
        sc.start_relay = lambda s, t: started.append((s, t))
        sc.remember = lambda *a, **k: None
        sc._chat_name = _chat_name
        sc.stack = []
        main_mod.ghost = FakeGhost()

        cb = FakeCallback(b"relay:tgt:-1002")
        await sc._start_relay(cb, -1001, -1002)
        check("callback start sent no extra chat messages", cb.responds == 0)
        check(
            "callback start edited the same message twice (status -> panel)",
            len(cb.edits) == 2,
            str([t.splitlines()[0] for t, _ in cb.edits]),
        )
        check(
            "final callback edit is the FX panel with buttons",
            cb.edits and "Relay FX Panel" in cb.edits[-1][0]
            and cb.edits[-1][1] is not None,
        )
        check("relay actually activated", started == [(-1001, -1002)])

        # 3. Command start sends ONE message and edits it into the panel.
        cmd = FakeCommand()
        await sc._start_relay(cmd, -1001, -1002)
        check(
            "command start sends exactly one message",
            len(cmd.sent) == 1,
            str(len(cmd.sent)),
        )
        check(
            "that message becomes the FX panel (no separate status msg)",
            len(cmd.sent[0].edits) == 1
            and "Relay FX Panel" in cmd.sent[0].text,
        )
        check(
            "panel shows Source and Target",
            "Source: -1001" in cmd.sent[0].text
            and "Target: -1002" in cmd.sent[0].text,
        )

        # 4. Double-tap on the last group while starting is ignored.
        sc._RELAY_STARTING = True
        try:
            dup = FakeCallback(b"relay:tgt:-1002")
            await sc.relay_pick(dup)
        finally:
            sc._RELAY_STARTING = False
        check(
            "double-tap during start does not overwrite the panel",
            dup.edits == [] and dup.answers,
        )
    finally:
        sc.start_relay, sc.remember, sc._chat_name = old_start, old_remember, old_chat
        sc.stack = old_stack
        if old_ghost is None:
            del main_mod.ghost
        else:
            main_mod.ghost = old_ghost
        main_mod.relay_source = old_src
        main_mod.relay_target = old_tgt

    # 5. panel_text itself includes source/target.
    main_mod.relay_source = -1001
    main_mod.relay_target = -1002
    text = rp.panel_text()
    check(
        "panel_text includes Source/Target lines",
        "Source: -1001" in text and "Target: -1002" in text,
    )

    print()
    print("ALL PASS" if not failures else "SOME FAILED: " + ", ".join(failures))
    return 1 if failures else 0


sys.exit(asyncio.run(main()))
