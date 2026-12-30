"""Offline test of the screen_share presentation-join recovery."""
import asyncio
import pathlib
import sys
import types

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from xotik.plugins.jutsu import screen_share as ss

print("module imported OK")
print("STATS:", ss.STATS)
print("DIAG:", ss.DIAG)

CHAT = 777


class FakeJoinMissing(Exception):
    """Stands in for Telegram's PARTICIPANT_JOIN_MISSING."""


class FakeCall:
    def __init__(self):
        self.input = types.SimpleNamespace(id=111, access_hash=222)
        self.join_ssrc = 4242
        self.discarded = False
        self.in_call = True
        self._version = 7


class FakeCache:
    def __init__(self, chat_id, call):
        self._calls = {chat_id: call}

    def get_call(self, chat_id):
        return self._calls.get(chat_id)

    def set_call(self, chat_id, input_call):
        c = FakeCall()
        c.input = input_call
        self._calls[chat_id] = c
        return c


class FakeBind:
    def __init__(self, bridge):
        self._bridge = bridge
        self.sources = []
        self.stopped = []

    async def calls(self):
        return list(self._bridge.calls)

    async def set_stream_sources(self, chat_id, mode, desc):
        self.sources.append((chat_id, mode))

    async def stop_presentation(self, chat_id):
        self.stopped.append(chat_id)


class FakeBridge:
    """Models the server side.

    The presentation join succeeds only while the account is a
    participant of the group call the server knows about.
    """

    def __init__(self, ghost):
        self._ghost = ghost
        self._cache = FakeCache(CHAT, ghost.call)
        self.server_call = types.SimpleNamespace(id=111, access_hash=222)
        self.calls = {CHAT}
        self.joined = True

    async def get_call(self, chat_id):
        return self.server_call


class FakeGhost:
    def __init__(self):
        self.call = FakeCall()
        self._my_id = 555
        self._presentations = set()
        self._app = types.SimpleNamespace(_bind_client=None)
        self._bridge = FakeBridge(self)
        self._app._bind_client = self._bridge
        self._binding = FakeBind(self._bridge)
        self.join_calls = 0
        self.rejoin_calls = 0
        self.play_calls = 0
        self.rejoin_drops_call = False

    async def _join_presentation(self, chat_id, join):
        self.join_calls += 1
        if join:
            if not self._bridge.joined:
                raise FakeJoinMissing("join missing")
            self._presentations.add(chat_id)

    async def _rejoin_call(self, chat_id):
        self.rejoin_calls += 1
        if self.rejoin_drops_call:
            self._bridge.calls = set()
            self._bridge.joined = False
            raise RuntimeError("rejoin failed")
        self._bridge.joined = True

    async def play(self, chat_id, stream):
        self.play_calls += 1
        self._bridge.calls = {CHAT}
        self._bridge.joined = True

    async def get_participants(self, chat_id):
        return [
            types.SimpleNamespace(
                user_id=555, source=4242, screen_sharing=False, muted=False
            )
        ]


ss.ParticipantJoinMissingError = FakeJoinMissing


async def run(name, setup, expect_ok, expect_recoveries):
    ghost = FakeGhost()
    setup(ghost)
    ss.STATS["recoveries"] = 0
    ss.DIAG["recovery"] = ""
    ss.DIAG["last_error"] = ""
    ok = True
    err = ""
    try:
        await ss._join_presentation_safe(ghost, CHAT)
    except Exception as e:
        ok = False
        err = f"{type(e).__name__}: {e}"
    passed = ok == expect_ok and ss.STATS["recoveries"] == expect_recoveries
    print(f"[{'PASS' if passed else 'FAIL'}] {name}")
    print(f"        recovery: {ss.DIAG['recovery']}")
    print(f"        error: {err}")
    print(f"        recoveries: {ss.STATS['recoveries']}")
    return passed


async def main():
    results = []

    results.append(await run("no error", lambda g: None, True, 0))

    def s_server_refuses(g):
        g._bridge.joined = False

    results.append(await run(
        "server refuses, rejoin re-registers us",
        s_server_refuses,
        True,
        1,
    ))

    def s_never(g):
        g._bridge.joined = False

        async def rejoin(chat_id):
            g.rejoin_calls += 1
            g._bridge.joined = False

        g._rejoin_call = rejoin

    results.append(await run(
        "server refuses, unrecoverable",
        s_never,
        False,
        0,
    ))

    def s_other(g):
        async def jp(chat_id, join):
            raise ValueError("something else")

        g._join_presentation = jp

    results.append(await run("other error is not recovered", s_other, False, 0))

    def s_rejoin_drops(g):
        g._bridge.joined = False
        g.rejoin_drops_call = True

    results.append(await run(
        "server refuses, rejoin drops the call",
        s_rejoin_drops,
        True,
        1,
    ))

    def s_stale_call(g):
        # Server now reports a different group call id/access hash.
        g._bridge.joined = False
        g._bridge.server_call = types.SimpleNamespace(
            id=999, access_hash=888
        )

        async def jp(chat_id, join):
            g.join_calls += 1
            # The presentation only works with the current call id.
            cached = g._bridge._cache.get_call(CHAT)
            if cached.input.id != 999:
                raise FakeJoinMissing("join missing")
            g._presentations.add(chat_id)

        g._join_presentation = jp

    results.append(await run(
        "stale call id, cache refresh fixes it",
        s_stale_call,
        True,
        1,
    ))

    print()
    print("ALL PASS" if all(results) else "SOME FAILED")
    return 0 if all(results) else 1


sys.exit(asyncio.run(main()))
