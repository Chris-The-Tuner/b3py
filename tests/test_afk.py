"""AFK plugin: suspected players are moved to spectator (or kicked)."""
from __future__ import annotations

import time

import asyncio

from b3.clients import Team
from tests.fake_server import FakeUrT
from tests.test_e2e import Harness
from tests.test_games_q3 import run_game


def _enable(action: str):
    def prepare(b3):
        for entry in b3["plugins"]:
            if entry["name"] == "afk":
                entry["enabled"] = True
    return prepare


def _setup(bot, action="spec"):
    p = bot.plugins["afk"]
    p.inactivity, p.last_chance, p.action = 0.3, 0.4, action
    return p


async def wait_for(h: Harness, cond, timeout: float = 5.0) -> bool:
    """Wait until cond() is true (CI machines can be slow - no fixed sleeps for timers)."""
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while loop.time() < end:
        await h.settle(0.05)
        if cond():
            return True
    return cond()


def _idle(*clients):
    for c in clients:
        c.data["afk_last_activity"] = time.time() - 60


def test_afk_spec(tmp_path):
    async def scenario(h: Harness):
        f, bot = h.fake, h.bot
        p = _setup(bot)
        f.connect(1, "Bob", "B" * 32, ip="10.0.0.2", team="BLUE")
        f.connect(2, "Carl", "C" * 32, ip="10.0.0.3", team="BLUE")
        await h.settle()
        alice, bob, carl = (bot.clients.by_cid(x) for x in "012")

        # Bob dies three times in a row without doing anything -> asked, then moved to spectator
        _idle(bob)
        mark = h.mark()
        f.log(*["Kill: 0 1 19: Alice killed Bob by UT_MOD_LR300"] * 3)
        assert await wait_for(h, lambda: any(c.startswith("tell 1 ") and "AFK" in c for c in h.sent(mark)))
        assert await wait_for(h, lambda: h.said(mark, "seems to be AFK"))
        assert await wait_for(h, lambda: "forceteam 1 spectator" in h.sent(mark))
        assert await wait_for(h, lambda: h.said(mark, "moved to spectator") and bob.team == Team.SPEC)

        # Carl answers in time -> nothing happens (long answer time, so a slow machine can't miss it)
        p.last_chance = 3.0
        _idle(carl)
        mark = h.mark()
        f.say(0, "carl afk?")
        assert await wait_for(h, lambda: any(c.startswith("tell 2 ") and "AFK" in c for c in h.sent(mark)))
        f.say(2, "no I'm here")
        assert await wait_for(h, lambda: h.said(mark, "not AFK"))
        assert not p._timers and "forceteam 2 spectator" not in h.sent(mark)
        p.last_chance = 0.4

        # min_ingame_humans: Alice and Carl are left, with 1 required ... Carl alone would be left -> keep
        p.min_humans = 2
        _idle(carl)
        mark = h.mark()
        await p.ask(carl)
        await h.settle(0.8)
        assert "forceteam 2 spectator" not in h.sent(mark)
        p.min_humans = 1

        # !afk by an admin: no inactivity needed, only the answer counts
        alice.group_level = 100
        mark = h.mark()
        f.say(0, "!afk carl")
        assert await wait_for(h, lambda: "forceteam 2 spectator" in h.sent(mark))

        # map change forgets everything
        f.log("InitGame: \\mapname\\ut4_casa\\g_gametype\\7")
        await h.settle()
        assert not p._timers and "afk_last_activity" not in alice.data

    run_game(tmp_path, "iourt43", FakeUrT, scenario, prepare=_enable("spec"))


def test_afk_kick(tmp_path):
    async def scenario(h: Harness):
        f, bot = h.fake, h.bot
        _setup(bot, action="kick")
        f.connect(1, "Bob", "B" * 32, ip="10.0.0.2", team="BLUE")
        await h.settle()
        bob = bot.clients.by_cid("1")
        _idle(bob)
        mark = h.mark()
        f.log(*["Kill: 0 1 19: Alice killed Bob by UT_MOD_LR300"] * 3)
        assert await wait_for(h, lambda: any(c.startswith("kick 1 ") for c in h.sent(mark)))
        assert "forceteam 1 spectator" not in h.sent(mark)

    run_game(tmp_path, "iourt43", FakeUrT, scenario, prepare=_enable("kick"))
