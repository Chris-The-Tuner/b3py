"""Firstkill: first kill / headshot / team kill per map, output as bigtext or chat."""
from __future__ import annotations

from b3.config import dumps_pretty
from tests.fake_server import FakeUrT
from tests.test_e2e import Harness, cfg_load
from tests.test_games_q3 import run_game


def _enable(b3):
    for entry in b3["plugins"]:
        if entry["name"] == "firstkill":
            entry["enabled"] = True


def _output(value):
    def prepare_conf(conf):
        fk = cfg_load(conf, "plugin_firstkill.json")
        fk["settings"]["output"] = value
        fk["messages"]["first_teamkill"] = "^1Oops^7: $client hit $target"
        (conf / "plugin_firstkill.json").write_text(dumps_pretty(fk), encoding="utf-8")
    return prepare_conf


def test_firstkill_bigtext(tmp_path):
    async def scenario(h: Harness):
        f, bot = h.fake, h.bot
        f.connect(1, "Bob", "B" * 32, ip="10.0.0.2", team="BLUE")
        f.connect(2, "Carl", "C" * 32, ip="10.0.0.3", team="BLUE")
        await h.settle()

        # first kill of the map is a headshot (Hit on the head with the same weapon before the kill)
        mark = h.mark()
        f.log("Hit: 1 0 1 8: Alice hit Bob in the Head", "Kill: 0 1 19: Alice killed Bob by UT_MOD_LR300",
              "Kill: 0 2 19: Alice killed Carl by UT_MOD_LR300")
        await h.settle()
        big = [c for c in h.sent(mark) if c.startswith("bigtext")]
        assert len(big) == 1 and "by Headshot" in big[0] and "Alice" in big[0] and "Bob" in big[0]
        assert not any(c.startswith("say") and "First" in c for c in h.sent(mark))   # output = bigtext only

        # first team kill, custom message
        mark = h.mark()
        f.log("Kill: 1 2 19: Bob killed Carl by UT_MOD_LR300", "Kill: 2 1 19: Carl killed Bob by UT_MOD_LR300")
        await h.settle()
        assert [c for c in h.sent(mark) if c.startswith("bigtext")] == ['bigtext "^1Oops^7: Bob hit Carl"']

        # first HE grenade kill (not the first kill of the map) gets its own message, only once
        mark = h.mark()
        f.log("Kill: 1 0 25: Bob killed Alice by UT_MOD_HEGRENADE", "Kill: 2 0 25: Carl killed Alice by UT_MOD_HEGRENADE")
        await h.settle()
        big = [c for c in h.sent(mark) if c.startswith("bigtext")]
        assert len(big) == 1 and "First HE Grenade Kill" in big[0] and "Bob" in big[0]

        # new map: counters reset, normal first kill
        f.log("InitGame: \\mapname\\ut4_casa\\g_gametype\\7")
        await h.settle()
        mark = h.mark()
        f.log("Kill: 1 0 19: Bob killed Alice by UT_MOD_LR300")
        await h.settle()
        assert any(c.startswith("bigtext") and "First Kill^3" in c and "Bob" in c for c in h.sent(mark))

        # !firstkill off (superadmin) is saved to the user config
        bot.clients.by_cid("0").group_level = 100
        f.say(0, "!firstkill off")
        await h.settle()
        assert bot.plugins["firstkill"].switch["firstkill"] is False
        saved = cfg_load(bot.config_path.parent, "plugin_firstkill.json")
        assert saved["settings"]["firstkill"] is False and saved["settings"]["output"] == "bigtext"
        f.log("InitGame: \\mapname\\ut4_abbey\\g_gametype\\7")
        await h.settle()
        mark = h.mark()
        f.log("Kill: 0 1 19: Alice killed Bob by UT_MOD_LR300")
        await h.settle()
        assert not any(c.startswith("bigtext") for c in h.sent(mark))

    run_game(tmp_path, "iourt43", FakeUrT, scenario, prepare=_enable, prepare_conf=_output("bigtext"))


def test_firstkill_nade_first_and_empty_text(tmp_path):
    def prepare_conf(conf):
        fk = cfg_load(conf, "plugin_firstkill.json")
        fk["messages"]["first_teamkill"] = ""          # empty text = off
        (conf / "plugin_firstkill.json").write_text(dumps_pretty(fk), encoding="utf-8")

    async def scenario(h: Harness):
        f = h.fake
        f.connect(1, "Bob", "B" * 32, ip="10.0.0.2", team="BLUE")
        f.connect(2, "Carl", "C" * 32, ip="10.0.0.3", team="RED")
        await h.settle()
        mark = h.mark()
        # first kill of the map is a grenade kill: only the grenade message, no extra "First Kill"
        f.log("Kill: 0 1 25: Alice killed Bob by UT_MOD_HEGRENADE")
        await h.settle()
        big = [c for c in h.sent(mark) if c.startswith("bigtext")]
        assert len(big) == 1 and "First HE Grenade Kill" in big[0]
        # first team kill: its text is empty -> nothing
        mark = h.mark()
        f.log("Kill: 0 2 19: Alice killed Carl by UT_MOD_LR300")
        await h.settle()
        assert not any(c.startswith("bigtext") for c in h.sent(mark))

    run_game(tmp_path, "iourt43", FakeUrT, scenario, prepare=_enable, prepare_conf=prepare_conf)


def test_firstkill_chat(tmp_path):
    async def scenario(h: Harness):
        f = h.fake
        f.connect(1, "Bob", "B" * 32, ip="10.0.0.2", team="BLUE")
        await h.settle()
        mark = h.mark()
        f.log("Kill: 0 1 19: Alice killed Bob by UT_MOD_LR300")
        await h.settle()
        assert h.said(mark, "First Kill") and not any(c.startswith("bigtext") for c in h.sent(mark))

    run_game(tmp_path, "iourt43", FakeUrT, scenario, prepare=_enable, prepare_conf=_output("say"))
