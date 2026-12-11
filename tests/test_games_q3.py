"""Smokin' Guns 1.1 and World of Padman 1.5 against simulated servers."""
from __future__ import annotations

import asyncio
import logging

from b3.bot import Bot
from b3.clients import Team
from b3.config import dumps_pretty
from b3.events import EventType as E
from tests.fake_server import FakeUrT
from tests.test_e2e import PW, Harness, _Collect, cfg_load, make_config


class FakeQ3(FakeUrT):
    """Plain Quake 3 server: no 'players' command, status/dumpuser only, vstr map rotation."""

    status_team_column = False

    def __init__(self, password, log_path):
        super().__init__(password, log_path)
        self.cvars.pop("g_nextmap", None)
        self.cvars.update({"nextmap": "vstr m2", "m2": "map dm_fort ; set nextmap vstr m3", "m3": "map dm_bank"})

    def handle(self, cmd: str) -> str:
        parts = cmd.split()
        name = parts[0] if parts else ""
        if name == "players":
            return 'Unknown command "players"\n'
        if name == "status":
            head = "num score team ping name" if self.status_team_column else "num score ping name"
            out = ["map: " + self.cvars["mapname"], head + "            lastmsg address               qport rate", "---"]
            for cid, p in self.players.items():
                team = {"FREE": 0, "RED": 1, "BLUE": 2, "SPECTATOR": 3}[p["team"]]
                tcol = f"{team:4d} " if self.status_team_column else ""
                ip = "bot" if p.get("bot") else f"{p['ip']}:27960"
                out.append(f"{int(cid):3d}     0 {tcol}{p['ping']:4d} {p['name']}^7      0 {ip}  1234 25000")
            return "\n".join(out) + "\n"
        if name == "dumpuser":
            p = self.players.get(parts[1])
            if not p:
                return f"Player {parts[1]} is not on the server\n"
            return ("userinfo\n--------\n"
                    f"{'name':<20}{p['name']}\n{'ip':<20}{p['ip']}:27960\n{'cl_guid':<20}{p['guid']}\n")
        if name in ("clientkick", "ssay", "stell", "scp"):
            if name == "clientkick":
                self.players.pop(parts[1], None)
            return ""
        return super().handle(cmd)


class FakeSmg(FakeQ3):
    def __init__(self, password, log_path):
        super().__init__(password, log_path)
        self.cvars.update({"g_gametype": "3", "mapname": "dm_ghost_town"})

    def connect(self, cid, name, guid, ip="10.0.0.5", team="RED", auth=""):
        self.players[str(cid)] = dict(name=name, guid=guid, ip=ip, team=team, ping=50, auth="")
        t = {"RED": "1", "BLUE": "2", "SPECTATOR": "3", "FREE": "0"}[team]
        # Smokin' Guns logs no IP - the bot has to ask with dumpuser
        self.log(f"ClientConnect: {cid}",
                 f"ClientUserinfoChanged: {cid} guid\\{guid}\\n\\{name}\\t\\{t}\\model\\wq_male2/red",
                 f"ClientBegin: {cid}")

    def say(self, cid, text):
        self.log(f"say: {self.players[str(cid)]['name']}: {text}")


class FakeWop(FakeQ3):
    status_team_column = True

    def __init__(self, password, log_path):
        super().__init__(password, log_path)
        self.cvars.update({"g_gametype": "5", "mapname": "wop_padcloisterctl"})

    def connect(self, cid, name, guid, ip="10.0.0.5", team="RED", auth=""):
        self.players[str(cid)] = dict(name=name, guid=guid, ip=ip, team=team, ping=50, auth="")
        t = {"RED": "1", "BLUE": "2", "SPECTATOR": "3", "FREE": "0"}[team]
        self.log(f"ClientConnect: {cid} {guid} {ip}",
                 f"ClientUserinfo: {cid} \\name\\{name}\\cl_guid\\{guid}\\ip\\{ip}:27960\\model\\padman",
                 f"ClientUserinfoChanged: {cid} n\\{name}\\t\\{t}\\model\\padman",
                 f"ClientBegin: {cid}")

    def say(self, cid, text):
        self.log(f"Say: {cid} {text}")


def run_game(tmp_path, parser: str, fake_cls, scenario, prepare=None, prepare_conf=None):
    collector = _Collect()
    logging.getLogger().addHandler(collector)

    async def main():
        log = tmp_path / "games.log"
        log.write_text("")
        loop = asyncio.get_running_loop()
        transport, fake = await loop.create_datagram_endpoint(lambda: fake_cls(PW, log),
                                                              local_addr=("127.0.0.1", 0))
        port = transport.get_extra_info("sockname")[1]
        fake.players["0"] = dict(name="Alice", guid="AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA", ip="10.0.0.1",
                                 team="RED", ping=40, auth="")
        cfg = make_config(tmp_path, port, log)
        b3 = cfg_load(cfg.parent, "b3.json")
        b3["b3"]["parser"] = parser
        if prepare:
            prepare(b3)
        if prepare_conf:
            prepare_conf(cfg.parent)
        cfg.write_text(dumps_pretty(b3), encoding="utf-8")
        bot = Bot(cfg)
        events: list = []
        for et in E:
            bot.events.subscribe(et, events.append, owner="test")
        task = asyncio.create_task(bot.run())
        h = Harness(fake, bot)
        h.events = events
        await h.settle(2.5)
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

    try:
        asyncio.run(main())
    finally:
        logging.getLogger().removeHandler(collector)


def _last(events, etype):
    hits = [e for e in events if e.type == etype]
    return hits[-1] if hits else None


def test_smokin_guns(tmp_path):
    async def scenario(h: Harness):
        f, bot = h.fake, h.bot
        assert bot.game.name == "smg11" and bot.game.line_length == 65
        assert any(c.startswith("set g_logsync") for c in f.received)
        alice = bot.clients.by_cid("0")
        assert alice and alice.name == "Alice" and alice.ip == "10.0.0.1"
        assert bot.state.game_type == "tdm" and bot.state.is_team_game
        # plugins only for Urban Terror are not loaded
        assert "poweradminurt" not in bot.plugins and "deathmsg" not in bot.plugins

        f.connect(1, "Bob", "BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB", ip="10.0.0.2", team="BLUE")
        await h.settle()
        bob = bot.clients.by_cid("1")
        assert bob and bob.ip == "10.0.0.2" and bob.team == Team.BLUE and bob.joined
        assert "dumpuser 1" in f.received

        # chat command, reply as tell
        mark = h.mark()
        f.say(1, "!help")
        await h.settle()
        assert any(c.startswith("tell 1 ") for c in h.sent(mark))

        # damage + kill
        f.log("468950: client:0 health:78 damage:21.6 where:head from:MOD_SCHOFIELD by:1",
              "Kill: 1 0 3: Bob killed Alice by MOD_SCHOFIELD")
        await h.settle()
        dmg = _last(h.events, E.CLIENT_DAMAGE)
        assert dmg and dmg.client is bob and dmg.target is alice and dmg.data["damage"] == 21.6
        kill = _last(h.events, E.CLIENT_KILL)
        assert kill and kill.client is bob and kill.target is alice
        assert kill.data["weapon_name"] == "MOD_SCHOFIELD" and kill.data["hitloc"] == "head"

        # falling = suicide, telefrag = world death, same team = team kill
        f.log("Kill: 1022 1 19: Bob was killed by MOD_FALLING", "Kill: 0 1 18: Bob was telefragged by Alice")
        await h.settle()
        assert _last(h.events, E.CLIENT_SUICIDE).client is bob
        assert _last(h.events, E.CLIENT_DEATH_WORLD).target is alice
        f.connect(2, "Carl", "CCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCC", ip="10.0.0.3", team="BLUE")
        await h.settle()
        f.log("Kill: 1 2 5: Bob killed Carl by MOD_WINCHESTER66")
        await h.settle()
        assert _last(h.events, E.CLIENT_KILL_TEAM).target is bot.clients.by_cid("2")

        # money
        f.log("Item: 1 pickup_money (5) picked up ($25)", "Item: 1 weapon_schofield bought ($18/$25)")
        await h.settle()
        assert bob.data["money"] == 7 and _last(h.events, E.CLIENT_ITEM_PICKUP).data == "weapon_schofield"

        # next map from the vstr rotation
        assert await bot.game.get_next_map() == "dm_fort"

        # new map, disconnect
        f.disconnect(2)
        f.log("InitGame: \\mapname\\dm_bank\\g_gametype\\5\\fs_game\\smokinguns")
        await h.settle()
        assert bot.state.map_name == "dm_bank" and bot.state.game_type == "br"
        assert bot.clients.by_cid("2") is None

    run_game(tmp_path, "smg11", FakeSmg, scenario)


def test_world_of_padman(tmp_path):
    async def scenario(h: Harness):
        f, bot = h.fake, h.bot
        assert bot.game.name == "wop15"
        alice = bot.clients.by_cid("0")
        assert alice and alice.team == Team.RED       # team from the extra status column
        assert bot.state.game_type == "tffa"

        f.connect(1, "Bob", "BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB", ip="10.0.0.2", team="BLUE")
        await h.settle()
        bob = bot.clients.by_cid("1")
        assert bob and bob.ip == "10.0.0.2" and bob.guid == "B" * 32 and bob.team == Team.BLUE

        # chat: replies use the WoP server commands
        mark = h.mark()
        f.say(1, "!help")
        await h.settle()
        assert any(c.startswith('stell 1 "') for c in h.sent(mark))
        f.log("SayTeam: 1 rush b", "Tell: 1 0 psst", "Tell: -1 1 from the server")
        await h.settle()
        assert _last(h.events, E.CLIENT_TEAM_SAY).data == "rush b"
        priv = [e for e in h.events if e.type == E.CLIENT_PRIVATE_SAY]
        assert len(priv) == 1 and priv[0].target is alice

        mark = h.mark()
        await bot.game.say("hello")
        await bot.game.bigtext("BIG")
        await asyncio.sleep(0.2)
        assert any(c.startswith('ssay "') for c in h.sent(mark)) and 'scp -1 "BIG"' in h.sent(mark)

        # kills: attacker, means of death (name), victim
        f.log("Damage: 0 1 1 50 14", "Kill: 1 MOD_INJECTOR 0", "Kill: 1022 MOD_LAVA 1", "Kill: 0 MOD_TELEFRAG 1")
        await h.settle()
        dmg = _last(h.events, E.CLIENT_DAMAGE)
        assert dmg and dmg.client is bob and dmg.data["weapon"] == "MOD_INJECTOR" and dmg.data["damage"] == 50
        kill = _last(h.events, E.CLIENT_KILL)
        assert kill and kill.client is bob and kill.target is alice and kill.data["weapon_name"] == "MOD_INJECTOR"
        assert _last(h.events, E.CLIENT_SUICIDE).client is bob
        assert _last(h.events, E.CLIENT_DEATH_WORLD).client is bob

        f.log("Award: 1 excellent", "Item: 1 ammo_spray_n")
        await h.settle()
        assert _last(h.events, E.CLIENT_ACTION).data == "award_excellent"
        assert _last(h.events, E.CLIENT_ITEM_PICKUP).data == "ammo_spray_n"

        assert await bot.game.get_next_map() == "dm_fort"

        f.disconnect(1)
        await h.settle()
        assert bot.clients.by_cid("1") is None

    run_game(tmp_path, "wop15", FakeWop, scenario)
