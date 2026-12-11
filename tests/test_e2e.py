"""End-to-end tests against a simulated UrT 4.3 server (RCON + games.log)."""
from __future__ import annotations

import asyncio
import logging
import re
import shutil
import sqlite3
from pathlib import Path

import pytest

from b3 import __version__
from b3.bot import Bot
from b3.config import dumps_pretty, load_json
from tests.fake_server import start_fake

ROOT = Path(__file__).resolve().parent.parent
PW = "secret"


def cfg_load(conf: Path, name: str) -> dict:
    """Your settings file if present, otherwise the shipped example."""
    p = conf / name
    return load_json(p if p.exists() else conf / "examples" / name)


def make_config(tmp: Path, port: int, log: Path) -> Path:
    conf = tmp / "conf"
    shutil.copytree(ROOT / "conf", conf)
    b3 = cfg_load(conf, "b3.json")
    b3["server"].update(port=port, rcon_password=PW, game_log=str(log), rcon_delay=0.005, rcon_timeout=0.4)
    b3["b3"].update(database=str(tmp / "b3.db"), logfile="")
    (conf / "b3.json").write_text(dumps_pretty(b3), encoding="utf-8")
    w = cfg_load(conf, "plugin_welcome.json")
    w["settings"]["delay"] = 0
    (conf / "plugin_welcome.json").write_text(dumps_pretty(w), encoding="utf-8")
    # feed from a local file
    feed = tmp / "feed.xml"
    feed.write_text('<?xml version="1.0"?><rss><channel><title>x</title>'
                    '<item><title>Server update tonight</title></item>'
                    '<item><title>New maps online</title></item></channel></rss>', encoding="utf-8")
    a = cfg_load(conf, "plugin_adv.json")
    a["settings"]["rate"] = "10m"   # ticks are triggered manually in the test
    a["newsfeed"]["url"] = feed.as_uri()
    a["ads"] = ["^7Hello world", "@feed 1", "@nextmap", "/spam#rule2", "@regulars"]
    (conf / "plugin_adv.json").write_text(dumps_pretty(a), encoding="utf-8")
    # the shipped b3.json only enables admin and publist - the tests use the classic set
    classic = {"admin", "poweradminurt", "censor", "spamcontrol", "tk", "welcome", "pingwatch", "spree",
               "stats", "xlrstats", "adv", "deathmsg"}
    for entry in b3["plugins"]:
        entry["enabled"] = entry["name"] in classic
    (conf / "b3.json").write_text(dumps_pretty(b3), encoding="utf-8")
    pa = cfg_load(conf, "plugin_poweradminurt.json")
    pa["botsupport"]["enabled"] = True
    (conf / "plugin_poweradminurt.json").write_text(dumps_pretty(pa), encoding="utf-8")
    return conf / "b3.json"


class Harness:
    def __init__(self, fake, bot):
        self.fake = fake
        self.bot = bot

    async def settle(self, t=0.6):
        await asyncio.sleep(t)
        await self.bot.events.drain()
        await asyncio.sleep(0.15)

    def sent(self, start: int = 0) -> list[str]:
        return self.fake.received[start:]

    def mark(self) -> int:
        return len(self.fake.received)

    def said(self, start: int, needle: str) -> bool:
        return any(needle.lower() in c.lower() for c in self.sent(start) if c.split()[0] in ("say", "tell", "bigtext"))

    def db(self, sql, params=()):
        con = sqlite3.connect(self.bot.storage.path)
        try:
            return con.execute(sql, params).fetchall()
        finally:
            con.close()


class _Collect(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.records: list[logging.LogRecord] = []

    def emit(self, record):
        self.records.append(record)


@pytest.fixture
def run(tmp_path):
    collector = _Collect()
    logging.getLogger().addHandler(collector)
    logging.getLogger().setLevel(logging.INFO)

    async def runner(scenario):
        log = tmp_path / "games.log"
        log.write_text("")
        transport, fake, port = await start_fake(PW, log)
        # one player is already on the server before the bot starts
        fake.players["0"] = dict(name="Alice", guid="AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA", ip="10.0.0.1",
                                 team="RED", ping=40, auth="alice")
        bot = Bot(make_config(tmp_path, port, log))
        task = asyncio.create_task(bot.run())
        h = Harness(fake, bot)
        await h.settle(2.5)   # startup: sync, plugin startup, autodoc
        try:
            await scenario(h)
        finally:
            bot.stop()
            await asyncio.wait_for(task, 5)
            transport.close()
            for c in fake.received:
                print("RCON>", c)
        problems = [r for r in collector.records if r.levelno >= logging.ERROR or r.exc_info]
        assert not problems, [f"{r.name}: {r.getMessage()}" for r in problems]
    yield lambda sc: asyncio.run(runner(sc))
    logging.getLogger().removeHandler(collector)


def test_full_scenario(run):
    async def scenario(h: Harness):
        f, bot = h.fake, h.bot
        # --- startup: Alice picked up via players/dumpuser
        alice = bot.clients.by_cid("0")
        assert alice and alice.name == "Alice" and alice.id == 1 and alice.auth == "alice"
        assert "players" in f.received and "dumpuser 0" in f.received
        assert bot.state.map_name == "ut4_turnpike" and bot.state.game_type == "ctf"

        # --- autodoc generated at startup
        doc = Path(bot.config_path).parent.parent / "autodoc" / "commands.html"
        assert doc.exists()
        page = doc.read_text(encoding="utf-8")
        assert "!tempban" in page and "!advadd" in page and "Test Server" in page
        assert "$json_data" not in page and "const byId" in page

        # --- !iamgod
        m = h.mark()
        f.say(0, "!iamgod")
        await h.settle()
        assert alice.group_level == 100
        assert h.said(m, "Super Admin")
        # a second time is refused
        m = h.mark()
        f.say(0, "!iamgod")
        await h.settle()
        assert h.said(m, "already a superadmin")

        # --- Bob, Charlie and Dave connect
        f.connect(1, "Bob", "BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB", ip="10.0.0.2", team="RED")
        f.connect(2, "Charlie", "CCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCC", ip="10.0.0.3", team="BLUE")
        f.connect(3, "Dave", "DDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDD", ip="10.0.0.4", team="RED")
        await h.settle(1.0)
        bob, charlie, dave = (bot.clients.by_cid(c) for c in "123")
        assert bob.id == 2 and charlie.id == 3 and dave.id == 4
        assert bob.team.label == "red" and charlie.team.label == "blue" and bob.joined
        assert bot.plugins["xlrstats"].active
        assert h.said(0, "this must be your first visit")

        # --- unknown command / missing rights
        m = h.mark()
        f.say(1, "!kick charlie")
        await h.settle()
        assert h.said(m, "You need to be in group")

        # --- censor -> warning
        m = h.mark()
        f.say(1, "what the fuck man")
        await h.settle()
        assert h.said(m, "WARNING")
        assert h.db("SELECT COUNT(*) FROM penalties WHERE type='Warning' AND client_id=2")[0][0] == 1

        # --- !warn within warn_delay -> too fast
        m = h.mark()
        f.say(0, "!w bob spam")
        await h.settle()
        assert h.said(m, "Only one warning per")

        # --- !help as guest
        m = h.mark()
        f.say(1, "!help")
        await h.settle()
        assert h.said(m, "Available commands") and h.said(m, "register")

        # --- Kills -> XLRstats, Spree
        for _ in range(5):
            f.log("Hit: 2 1 1 8: Bob hit Charlie in the Head",
                  "Kill: 1 2 19: Bob killed Charlie by UT_MOD_LR300")
        await h.settle(1.0)
        rows = dict(h.db("SELECT client_id, kills FROM xlr_playerstats"))
        assert rows.get(2) == 5
        deaths = h.db("SELECT deaths, skill FROM xlr_playerstats WHERE client_id=3")[0]
        assert deaths[0] == 5 and deaths[1] < 1000
        assert h.said(0, "killing spree")
        assert h.db("SELECT kills FROM xlr_weaponstats WHERE name='UT_MOD_LR300'")[0][0] == 5

        # --- Teamkill -> TK-Plugin, !fp
        m = h.mark()
        f.log("Kill: 1 3 19: Bob killed Dave by UT_MOD_LR300")
        await h.settle()
        assert h.said(m, "to forgive")
        assert bot.plugins["tk"].points(bob) == 100
        m = h.mark()
        f.say(3, "!fp")
        await h.settle()
        assert h.said(m, "has forgiven")
        assert bot.plugins["tk"].points(bob) == 0

        # --- tempban + reconnect gets kicked
        m = h.mark()
        f.say(0, "!tb charlie 2h camping")
        await h.settle()
        assert any(c.startswith("kick 2") for c in h.sent(m))
        assert h.said(m, "temp banned")
        assert h.db("SELECT COUNT(*) FROM penalties WHERE type='TempBan' AND client_id=3")[0][0] == 1
        f.log("ClientDisconnect: 2")
        await h.settle()
        assert bot.clients.by_cid("2") is None
        m = h.mark()
        f.connect(2, "Charlie2", "CCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCC", ip="10.0.0.3", team="BLUE")
        await h.settle()
        assert any(c.startswith("kick 2") and "banned" in c for c in h.sent(m))
        f.log("ClientDisconnect: 2")
        await h.settle()

        # --- ban by IP with a different GUID is detected too
        m = h.mark()
        f.connect(2, "Sneaky", "EEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEE", ip="10.0.0.3", team="BLUE")
        await h.settle()
        assert any(c.startswith("kick 2") for c in h.sent(m))
        f.log("ClientDisconnect: 2")
        await h.settle()

        # --- !unban @3, !lastbans
        m = h.mark()
        f.say(0, "!unban @3 sorry")
        await h.settle()
        assert h.said(m, "un-banned")
        assert h.db("SELECT COUNT(*) FROM penalties WHERE type IN ('Ban','TempBan') AND inactive=0 "
                    "AND client_id=3")[0][0] == 0

        # --- name change -> alias, !aliases
        f.log("ClientUserinfoChanged: 1 n\\Bobby\\t\\1\\r\\0\\tl\\0")
        await h.settle()
        assert bob.name == "Bobby"
        m = h.mark()
        f.say(0, "!aliases bobby")
        await h.settle()
        assert h.said(m, "Bob")

        # --- groups
        m = h.mark()
        f.say(0, "!putgroup bobby mod")
        await h.settle()
        assert bob.group_level == 20 and h.said(m, "You are now a Moderator")
        m = h.mark()
        f.say(1, "!kick alice test")
        await h.settle()
        assert h.said(m, "You need to be in group")

        # --- hidden command via /tell to yourself
        m = h.mark()
        f.log("saytell: 0 0 Alice: !leveltest bobby")
        await h.settle()
        assert any(c.startswith("tell 0") and "Moderator" in c for c in h.sent(m))

        # --- loud command (@) goes to everyone
        m = h.mark()
        f.say(0, "@time")
        await h.settle()
        assert any(c.startswith("say ") and "beep" in c for c in h.sent(m))

        # --- XLRstats command, stats command
        m = h.mark()
        f.say(0, "!xlrstats bobby")
        await h.settle()
        assert h.said(m, "K ^25")
        m = h.mark()
        f.say(1, "!mapstats")
        await h.settle()
        assert h.said(m, "K ^25")

        # --- change map (fuzzy)
        m = h.mark()
        f.say(0, "!map abbey")
        await h.settle(1.6)
        assert "map ut4_abbey" in h.sent(m)

        # --- PowerAdminUrT
        m = h.mark()
        f.say(0, "!slap bobby")
        f.say(0, "!force dave blue")
        f.say(0, "!setnextmap uptown")
        f.say(0, "!ctf")
        await h.settle(1.0)
        s = h.sent(m)
        assert "slap 1" in s and "forceteam 3 blue" in s
        assert f.cvars["g_nextmap"] == "ut4_uptown" and f.cvars["g_gametype"] == "7"

        # --- new map: InitGame + sync
        m = h.mark()
        f.cvars["mapname"] = "ut4_abbey"
        f.log("InitGame: \\sv_hostname\\Test\\g_gametype\\4\\mapname\\ut4_abbey\\timelimit\\20")
        await h.settle(1.0)
        assert bot.state.map_name == "ut4_abbey" and bot.state.game_type == "ts"
        assert "players" in h.sent(m)

        # --- a player no longer listed in "players" is removed on sync
        f.players.pop("3", None)
        await bot.game.sync_players()
        assert bot.clients.by_cid("3") is None

        # --- adv: rotation with text, feed, nextmap, rule; an empty @regulars is skipped
        adv = bot.plugins["adv"]
        m = h.mark()
        for _ in range(5):
            await adv.tick()
        await asyncio.sleep(0.2)   # let the UDP packets arrive
        says = [c for c in h.sent(m) if c.startswith("say ^0(")]   # only the first line of each message
        assert "Hello world" in says[0]
        assert "News: ^7New maps online" in says[1]
        assert "Next map" in says[2] and "ut4_uptown" in says[2]
        assert "Rule #2" in says[3]
        assert "Hello world" in says[4]        # @regulars empty -> next message
        m = h.mark()
        f.say(0, "!advadd ^3Visit our website")
        f.say(0, "!advrem 1")
        f.say(0, "!advsave")
        await h.settle()
        saved = load_json(Path(bot.config_path).parent / "plugin_adv.json")["ads"]   # !advsave writes your conf/ file
        assert saved[0] == "@feed 1" and saved[-1] == "^3Visit our website"
        assert h.said(m, "5 ads saved")
        m = h.mark()
        f.say(0, "!advrate 45s")
        await h.settle()
        assert h.said(m, "45 seconds") and abs(adv.rate - 0.75) < 1e-9

        # --- RCON text is sanitized
        m = h.mark()
        await bot.game.say('hi"; quit')
        assert all("quit" not in c or ";" not in c for c in h.sent(m))

    run(scenario)


def test_parser_lines():
    """Single log lines without a server."""
    from b3.functions import parse_duration, strip_colors, wrap_text
    from b3.games.urt43 import RE_PLAYERS_LINE, parse_infostring

    assert parse_duration("2h") == 120 and parse_duration("30s") == 0.5 and parse_duration("14d") == 20160
    assert strip_colors("^1Red^7Name") == "RedName"
    lines = wrap_text("^3" + "word " * 40, 50)
    assert all(len(line) <= 52 for line in lines) and all(line.startswith("^3") for line in lines)
    info = parse_infostring("\\ip\\1.2.3.4:27960\\name\\Foo\\cl_guid\\ABC")
    assert info == {"ip": "1.2.3.4:27960", "name": "Foo", "cl_guid": "ABC"}
    m = RE_PLAYERS_LINE.match("4:yene TEAM:RED KILLS:16 DEATHS:8 ASSISTS:0 PING:50 AUTH:yene IP:92.104.110.192:63496")
    assert m and m["name"] == "yene" and m["auth"] == "yene"


def test_json_config(tmp_path):
    from b3.config import Config, parse_level

    p = tmp_path / "x.json"
    p.write_text("""{
      // comment
      "settings": {
        "url": "http://example.com/a//b",   /* Block */
        "rate": "2m", "flag": true, "lvl": "mod", "num": 7,
        "list": ["a", "b",],
      },
      # this works too
      "Commands": {"warn": {"level": "mod", "aliases": ["w"]}, "kick-k": "admin"},
    }""", encoding="utf-8")
    c = Config(p)
    assert c.getstr("settings", "url") == "http://example.com/a//b"
    assert c.getduration("settings", "rate") == 2 and c.getbool("settings", "flag")
    assert c.getlevel("settings", "lvl") == 20 and c.getint("settings", "NUM") == 7
    assert c.getlist("settings", "list") == ["a", "b"]
    assert c.section("commands")["kick-k"] == "admin"
    assert parse_level(40) == 40
    bad = tmp_path / "bad.json"
    bad.write_text('{"a": {"b": 1,,}}', encoding="utf-8")
    with pytest.raises(ValueError, match="line 1"):
        Config(bad)


def test_warn_reason_formats():
    from b3.config import Config
    from b3.plugins.admin import AdminPlugin

    class FakeBot:
        def __init__(self):
            from b3.plugin import CommandRegistry
            from b3.events import EventBus
            self.commands = CommandRegistry()
            self.events = EventBus()

    cfg = Config(data={
        "rules": ["^3Rule 1", "^3Rule 2"],
        "spam_messages": {"stack": "^7no stacking"},
        "warn_reasons": {
            "generic": {"duration": "1h", "text": "^7"},
            "tk": {"duration": "1d", "text": "^7stop team killing!"},
            "r2": {"duration": "2h", "rule": 2},
            "st": {"duration": "30m", "spam": "stack"},
            "alias": {"see": "tk"},
            "old": "3h, ^7old style",
            "oldref": "/old",
            "oldspam": "1d, /spam#rule1",
        },
    })
    a = AdminPlugin(FakeBot(), cfg)
    a.on_load()
    assert a.resolve_reason("tk") == (1440, "^7stop team killing!", "tk")
    assert a.resolve_reason("r2") == (120, "^3Rule 2", "r2")
    assert a.resolve_reason("st") == (30, "^7no stacking", "st")
    assert a.resolve_reason("alias") == (1440, "^7stop team killing!", "tk")
    assert a.resolve_reason("oldref") == (180, "^7old style", "old")
    assert a.resolve_reason("oldspam") == (1440, "^3Rule 1", "oldspam")
    assert a.resolve_reason("whatever") == (60, "^7 whatever", "")


def test_autodoc_formats(tmp_path):
    import json as _json
    import xml.etree.ElementTree as ET
    from b3.autodoc import AutoDoc
    from b3.config import Config
    from b3.plugin import CommandRegistry, Plugin

    class P(Plugin):
        name = "admin"
        prefix = "!"

        async def cmd_kick(self, *a):
            """<player> <reason> - kick a player"""

        async def cmd_help(self, *a):
            """- show help </script><b>"""

    class FakeState:
        cvars = {"sv_hostname": "^1My ^7Server"}

    class FakeBot:
        def __init__(self):
            self.commands = CommandRegistry()
            self.config = Config(data={"server": {"public_ip": "1.2.3.4", "port": 27960},
                                       "autodoc": {"maxlevel": "admin", "destination": "out.html"}})
            self.state = FakeState()
            self.plugins = {}
            self.events = None

        def path(self, p):
            return tmp_path / p

    bot = FakeBot()
    p = P(bot, None)
    bot.plugins["admin"] = p
    p.register_command("kick", p.cmd_kick, "admin", ["k"])
    p.register_command("help", p.cmd_help, "guest")
    p.register_command("die", p.cmd_help, "superadmin")
    doc = AutoDoc(bot)
    cmds = doc.commands()
    assert [c["name"] for c in cmds] == ["!help", "!kick"]          # !die is above maxlevel
    assert cmds[1]["usage"] == "<player> <reason>" and cmds[1]["aliases"] == ["!k"]
    page = doc.html_page(doc.data())
    assert "<\\/script>" in page and "My Server" in page          # no escape from <script>
    doc.type = "json"
    assert _json.loads(doc.render())["commands"][1]["group"] == "Admin"
    doc.type = "xml"
    assert ET.fromstring(doc.render()).find("commands/command").get("name") == "!help"
    doc.type = "htmltable"
    assert "&lt;player&gt;" in doc.render()
    asyncio.run(doc.save())
    assert (tmp_path / "out.html").exists()


def test_bot_support(run):
    async def scenario(h: Harness):
        f, bot = h.fake, h.bot
        pa = bot.plugins["poweradminurt"]

        async def until(cond, timeout=8.0):
            for _ in range(int(timeout / 0.1)):
                if cond():
                    return True
                await asyncio.sleep(0.1)
            return cond()

        def nbots():
            return len([c for c in bot.clients if c.is_bot])
        # startup: bot_enable + skill set, ut4_turnpike is not a bot map, the engine never fills by itself
        assert 'set bot_enable "1"' in f.received and 'set g_spskill "4"' in f.received
        assert f.cvars["bot_minplayers"] == "0"
        f.say(0, "!iamgod")
        await h.settle()

        # a bot connects: detected, not greeted, not counted in XLRstats
        m = h.mark()
        f.connect_bot(5, "Boa")
        await h.settle()
        boa = bot.clients.by_cid("5")
        assert boa and boa.is_bot and boa.guid == "BOT:BOA" and boa.team.label == "blue"
        assert not h.said(m, "Boa")
        assert bot.plugins["xlrstats"].load(boa) is None

        # map change to a bot map: the bot fills up to 4 players itself - addbot <type> <skill> <team> 10 <name>
        f.cvars["mapname"] = "ut4_abbey"
        f.log("InitGame: \\sv_hostname\\Test\\g_gametype\\7\\mapname\\ut4_abbey\\g_matchmode\\0")
        await h.settle(1.0)
        assert f.cvars["bot_minplayers"] == "0"
        added = f.bots_added[:]
        assert len(added) == 2                                   # Alice + Boa + 2 = 4
        for typ, skill, team, ping, name in added:
            assert typ in pa.bot_types and skill == "4" and team in ("red", "blue") and ping == "10"
            assert name in pa.bot_names
        assert added[0][4] != added[1][4]
        assert sorted([added[0][2], added[1][2]]) == ["blue", "red"]    # Alice red, Boa blue -> one each
        await h.settle(0.5)
        assert len([c for c in bot.clients if c.is_bot]) == 3 and len(f.bots_added) == 2   # no overshoot
        await pa.fill_bots()
        await h.settle()
        assert len(f.bots_added) == 2

        # a player joins -> one bot leaves; a player takes the name of a bot -> that bot is replaced
        botname = added[0][4]
        m = h.mark()
        f.connect(9, botname, "D" * 32, ip="10.0.0.9", team="RED")
        assert await until(lambda: botname not in [c.exact_name for c in bot.clients if c.is_bot])
        assert await until(lambda: len([c for c in bot.clients if c.team.label in ("red", "blue")]) == 4)
        assert len([c for c in bot.clients if c.team.label in ("red", "blue")]) == 4

        # match mode -> bots off and kicked
        m = h.mark()
        f.say(0, "!match on")
        await h.settle(1.0)
        assert f.cvars["bot_minplayers"] == "0" and "kick allbots" in h.sent(m)
        assert not any(c.is_bot for c in bot.clients)
        f.disconnect(9)
        f.say(0, "!match off")
        assert await until(lambda: nbots() == 3)

        # commands: !addbot with type, skill, team and own name; !minbots; !kickbots pauses
        m = h.mark()
        f.say(0, "!addbot cheetah 3 red Kevin")
        f.say(0, "!botskill 2")
        await h.settle()
        assert "addbot cheetah 3 red 10 Kevin" in h.sent(m) and f.cvars["g_spskill"] == "2"
        f.say(0, "!minbots 6")
        assert await until(lambda: nbots() == 5) and f.cvars["bot_minplayers"] == "0"
        m = h.mark()
        f.say(0, "!kickbots")
        assert await until(lambda: "kick allbots" in h.sent(m) and nbots() == 0)
        await h.settle(2.5)
        assert nbots() == 0                                   # paused: nothing is added again
        m = h.mark()
        f.say(0, "!bots off")
        await h.settle()
        assert h.said(m, "Bots: ^1off")

        # non-bot map after switching back on
        f.say(0, "!bots on")
        f.cvars["mapname"] = "ut4_casa"
        f.log("InitGame: \\sv_hostname\\Test\\g_gametype\\7\\mapname\\ut4_casa")
        await h.settle(1.0)
        assert not any(c.is_bot for c in bot.clients)

    run(scenario)


@pytest.mark.skipif(shutil.which("php") is None, reason="PHP not installed")
def test_master_server(tmp_path):
    """b3py publist -> PHP master (php -S): sign on, list, sign off."""
    import json as _json
    import socket
    import subprocess
    import time as _time
    import urllib.request

    master_dir = ROOT.parent / "b3master" / "httpdocs"
    if not master_dir.exists():
        pytest.skip("b3master not found next to b3py")
    web = tmp_path / "web"
    shutil.copytree(master_dir, web)
    (web / "inc" / "config.php").write_text(
        "<?php $c = require __DIR__ . '/config.sample.php';"
        f"$c['db_path'] = '{tmp_path / 'master.sqlite'}'; $c['min_interval'] = 0; return $c;")
    s = socket.socket(); s.bind(("127.0.0.1", 0)); wport = s.getsockname()[1]; s.close()
    php = subprocess.Popen(["php", "-S", f"127.0.0.1:{wport}", "-t", str(web)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{wport}"

    def get(path):
        with urllib.request.urlopen(base + path, timeout=5) as r:
            return r.read().decode()

    try:
        for _ in range(50):
            try:
                get("/api/servers.php")
                break
            except OSError:
                _time.sleep(0.1)

        async def main():
            log = tmp_path / "games.log"
            log.write_text("")
            transport, fake, port = await start_fake(PW, log)
            fake.cvars["sv_hostname"] = "^1Click ^7UrT"
            cfgp = make_config(tmp_path, port, log)
            b3 = load_json(cfgp)
            for entry in b3["plugins"]:
                if entry["name"] == "publist":
                    entry["enabled"] = True
            cfgp.write_text(dumps_pretty(b3), encoding="utf-8")
            pl = cfg_load(cfgp.parent, "plugin_publist.json")
            pl["settings"]["url"] = base + "/api/heartbeat.php"
            (cfgp.parent / "plugin_publist.json").write_text(dumps_pretty(pl), encoding="utf-8")
            bot = Bot(cfgp)
            task = asyncio.create_task(bot.run())
            await asyncio.sleep(2.5)
            assert await bot.plugins["publist"].send("update") == "ok"

            lst = _json.loads(await asyncio.to_thread(get, "/api/servers.php"))
            assert lst["active"] == 1
            b = lst["bots"][0]
            assert b["hostname_plain"] == "Click UrT" and b["b3_version"] == __version__ and b["parser"] == "iourt43"
            assert b["address"] == f"127.0.0.1:{port}" and "remote_addr" not in b
            page = await asyncio.to_thread(get, "/")
            assert "Click" in page and "iourt43" in page and f"127.0.0.1:{port}" in page

            bot.stop()
            await asyncio.wait_for(task, 20)
            transport.close()
            lst = _json.loads(await asyncio.to_thread(get, "/api/servers.php?all=1"))
            assert lst["active"] == 0 and lst["bots"][0]["online"] is False

        asyncio.run(main())
    finally:
        php.terminate()
        php.wait(5)


class OtherGame:
    """Placeholder parser class for the registry test (set up in the test)."""


def test_parser_registry_and_plugin_gating(tmp_path, monkeypatch):
    from b3 import games
    from b3.games.urt43 import UrT43

    with pytest.raises(ValueError, match="Unknown parser"):
        games.load_parser("doom3")
    assert games.load_parser("iourt43") is UrT43

    # a different game: UrT-only plugins must be skipped, the rest loads
    global OtherGame

    class OtherGame(UrT43):
        name = "othergame"

    monkeypatch.setitem(games.PARSERS, "othergame", "tests.test_e2e:OtherGame")
    log = tmp_path / "games.log"
    log.write_text("")
    cfgp = make_config(tmp_path, 27999, log)
    b3 = load_json(cfgp)
    b3["b3"]["parser"] = "othergame"
    cfgp.write_text(dumps_pretty(b3), encoding="utf-8")
    bot = Bot(cfgp)
    assert bot.game.name == "othergame"
    bot.load_plugins()
    assert "poweradminurt" not in bot.plugins
    assert {"admin", "censor", "xlrstats", "adv", "welcome"} <= set(bot.plugins)
    bot.storage.close()


def test_deathmsg(run):
    async def scenario(h: Harness):
        f, bot = h.fake, h.bot
        dm = bot.plugins["deathmsg"]
        dm.cooldown = 0
        f.connect(1, "Bob", "B" * 32, team="RED")
        f.connect(2, "Charlie", "C" * 32, team="BLUE")
        await h.settle(1.0)
        # drowning (world kill -> suicide event)
        m = h.mark()
        f.log("Kill: 1022 1 1: <world> killed Bob by MOD_WATER")
        await h.settle()
        assert any(c.startswith("say ") and "Bob" in c and "^4" in c for c in h.sent(m))
        # goomba stomp by another player
        m = h.mark()
        f.log("Kill: 2 1 48: Charlie killed Bob by UT_MOD_GOOMBA")
        await h.settle()
        assert any(c.startswith("say ") and "Charlie" in c and "Bob" in c for c in h.sent(m))
        # telefrag: no kill in the stats, but a message
        m = h.mark()
        f.log("Kill: 2 1 5: Charlie killed Bob by MOD_TELEFRAG")
        await h.settle()
        assert any(c.startswith("say ") and "Charlie" in c and "Bob" in c for c in h.sent(m))
        # a normal kill stays quiet
        m = h.mark()
        f.log("Kill: 2 1 19: Charlie killed Bob by UT_MOD_LR300")
        await h.settle()
        assert not any(c.startswith("say ") for c in h.sent(m))
        # cooldown
        dm.cooldown = 60
        dm._last = 0.0
        m = h.mark()
        f.log("Kill: 1022 1 6: <world> killed Bob by MOD_FALLING",
              "Kill: 1022 2 6: <world> killed Charlie by MOD_FALLING")
        await h.settle()
        assert len([c for c in h.sent(m) if c.startswith("say ")]) == 1

    run(scenario)


def test_local_config_layer(tmp_path):
    from b3.config import Config, deep_merge

    assert deep_merge({"a": {"x": 1, "y": 2}, "l": [1, 2]}, {"a": {"y": 3}, "l": [9]}) == {"a": {"x": 1, "y": 3}, "l": [9]}
    base_plugins = [{"name": "admin", "config": "a.json"}, {"name": "publist", "config": "p.json"}]
    merged = deep_merge(base_plugins, [{"name": "publist", "enabled": False}, {"name": "mine"}])
    assert merged == [{"name": "admin", "config": "a.json"},
                      {"name": "publist", "config": "p.json", "enabled": False}, {"name": "mine"}]

    (tmp_path / "examples").mkdir()
    default = tmp_path / "examples" / "plugin_x.json"
    local = tmp_path / "plugin_x.json"
    default.write_text('{"settings": {"rate": "2m", "Flag": true}, "ads": ["a", "b"]}')
    local.write_text('{"settings": {"flag": false}, "extra": 1}')
    c = Config(default, local_path=local)
    assert c.getduration("settings", "rate") == 2 and c.getbool("settings", "flag") is False
    assert c.get("extra", "x") is None and c.raw_section("extra") == 1
    c.data["ads"] = ["c"]
    c.save_keys(["ads"])
    assert load_json(local) == {"settings": {"flag": False}, "extra": 1, "ads": ["c"]}
    assert load_json(default)["ads"] == ["a", "b"]          # shipped default untouched
    # a plugin config may exist only in conf/ (no example)
    only = tmp_path / "plugin_only.json"
    only.write_text('{"settings": {"a": 1}}')
    assert Config(tmp_path / "examples" / "plugin_only.json", local_path=only).getint("settings", "a") == 1
    with pytest.raises(FileNotFoundError):
        Config(tmp_path / "examples" / "nope.json", local_path=tmp_path / "nope.json")


def test_first_start(tmp_path, capsys):
    from b3.__main__ import main

    shutil.copytree(ROOT / "conf" / "examples", tmp_path / "conf" / "examples")
    cfg = tmp_path / "conf" / "b3.json"
    assert main(["-c", str(cfg)]) == 1                       # creates a starter file and stops
    assert load_json(cfg)["server"]["rcon_password"] == "CHANGEME"
    assert "Created" in capsys.readouterr().out
    assert main(["-c", str(cfg)]) == 1                       # refuses to run with CHANGEME
    assert "rcon_password" in capsys.readouterr().err


def test_nextmap_from_mapcycle(run):
    async def scenario(h: Harness):
        f, bot = h.fake, h.bot
        f.say(0, "!iamgod")
        await h.settle()
        # nothing voted: the map cycle decides (server writes the name as g_nextCycleMap)
        f.cvars["g_nextmap"] = ""
        f.cvars["g_nextcyclemap"] = "q_1upxmas"
        m = h.mark()
        f.say(0, "!nextmap")
        await h.settle()
        assert "cvarlist g_next" in h.sent(m) and h.said(m, "Next Map: ^2q_1upxmas")
        # a voted / !setnextmap map wins
        f.cvars["g_nextmap"] = "ut4_casa"
        assert await bot.game.get_next_map() == "ut4_casa"
        # server without cvarlist answer: single cvar queries as fallback
        f.cvars["g_nextmap"] = ""
        orig = f.handle
        f.handle = lambda cmd: "" if cmd.startswith("cvarlist") else orig(cmd)
        assert await bot.game.get_next_map() == "q_1upxmas"

    run(scenario)


def test_plugin_entries_need_enabled(tmp_path):
    """Every plugin entry must say "enabled": true/false - otherwise the bot does not start."""
    conf = tmp_path / "conf"
    shutil.copytree(ROOT / "conf", conf)
    (conf / "b3.json").write_text(dumps_pretty({
        "server": {"rcon_password": "x", "game_log": str(tmp_path / "g.log")},
        "b3": {"database": str(tmp_path / "b3.db"), "logfile": ""},
        "plugins": [{"name": "afk", "config": "plugin_afk.json"}],
    }), encoding="utf-8")
    with pytest.raises(ValueError) as err:
        Bot(conf / "b3.json")
    assert 'plugin "afk" needs "enabled": true or "enabled": false' in str(err.value)
    # with the key it starts, and every shipped entry has it
    (conf / "b3.json").write_text(dumps_pretty({
        "server": {"rcon_password": "x", "game_log": str(tmp_path / "g.log")},
        "b3": {"database": str(tmp_path / "b3.db"), "logfile": ""},
        "plugins": [{"name": "afk", "config": "plugin_afk.json", "enabled": True}],
    }), encoding="utf-8")
    Bot(conf / "b3.json")
    shipped = cfg_load(conf / "examples", "b3.json")["plugins"]
    assert shipped and all(isinstance(e.get("enabled"), bool) for e in shipped)
