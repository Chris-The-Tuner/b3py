"""Headshot counter: count per round, notice after each headshot, summary at round end."""
from __future__ import annotations

from tests.fake_server import FakeUrT
from tests.test_e2e import Harness
from tests.test_games_q3 import run_game


def _enable(b3):
    for entry in b3["plugins"]:
        if entry["name"] == "headshotcounter":
            entry["enabled"] = True


def test_headshotcounter(tmp_path):
    async def scenario(h: Harness):
        f, bot = h.fake, h.bot
        f.cvars["g_gametype"] = "4"
        f.log("InitGame: \\mapname\\ut4_abbey\\g_gametype\\4")          # Team Survivor (rounds)
        f.connect(1, "Bob", "B" * 32, ip="10.0.0.2", team="BLUE")
        f.connect(2, "Carl", "C" * 32, ip="10.0.0.3", team="BLUE")
        await h.settle()

        mark = h.mark()
        f.log("Hit: 1 0 1 8: Alice hit Bob in the Head",        # Alice: head
              "Hit: 2 0 3 8: Alice hit Carl in the Torso",       # torso: no headshot
              "Hit: 2 0 2 8: Alice hit Carl in the Helmet",      # helmet counts
              "Hit: 0 1 1 8: Bob hit Alice in the Head")
        await h.settle()
        notices = [c for c in h.sent(mark) if c.startswith("^")]   # raw text = top left
        assert notices == ["^2Alice^7: ^31^7 headshot this round", "^2Alice^7: ^32^7 headshots this round",
                           "^2Bob^7: ^31^7 headshot this round"]

        # percentage after more than 5 headshots
        mark = h.mark()
        f.log(*["Hit: 1 0 1 8: Alice hit Bob in the Head"] * 4)
        await h.settle()
        assert h.sent(mark)[-1] == "^2Alice^7: ^36^7 headshots this round ^7(85% of hits)"

        # round end: summary once in the chat (Exit right after does not repeat it), then reset
        mark = h.mark()
        f.log("SurvivorWinner: Red", "InitRound: \\g_gametype\\4")
        await h.settle()
        summary = [c for c in h.sent(mark) if c.startswith("say") and "Most headshots" in c]
        assert len(summary) == 1 and "Alice" in summary[0] and "6" in summary[0]
        assert bot.plugins["headshotcounter"].counts == {}

        # tie: both are named
        mark = h.mark()
        f.log("Hit: 1 0 1 8: Alice hit Bob in the Head", "Hit: 0 2 1 8: Carl hit Alice in the Head",
              "SurvivorWinner: Blue", "Exit: Timelimit hit.")
        await h.settle()
        summary = [c for c in h.sent(mark) if c.startswith("say") and "Most headshots" in c]
        assert len(summary) == 1 and "Alice" in summary[0] and "Carl" in summary[0]

        # !hs for yourself
        bot.clients.by_cid("1").group_level = 1
        f.log("InitRound: \\g_gametype\\4", "Hit: 0 1 2 8: Bob hit Alice in the Helmet")
        await h.settle()
        mark = h.mark()
        f.say(1, "!hs")
        await h.settle()
        assert any(c.startswith("tell 1 ") and "1^7 headshot this round" in c for c in h.sent(mark))

    run_game(tmp_path, "iourt43", FakeUrT, scenario, prepare=_enable)
