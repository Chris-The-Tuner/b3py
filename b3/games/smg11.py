"""Smokin' Guns 1.1: parse games.log and control the server via RCON.

Ported from the smg11 parser of the original B3. Log lines (examples):

    ClientConnect: 3
    ClientUserinfoChanged: 3 guid\\CAB616192CB5652375401264987A23D0\\n\\xlr8or\\t\\0\\model\\wq_male2/red
    ClientBegin: 3
    Kill: 1 3 9: klaus killed fox by MOD_REMINGTON_GAUGE
    468950: client:0 health:90 damage:21.6 where:arm from:MOD_SCHOFIELD by:2
    say: xlr8or: hello
    Item: 0 pickup_money (5) picked up ($25)
    Item: 0 weapon_schofield bought ($18/$20)
"""
from __future__ import annotations

import logging
import re
import time

from ..clients import Team
from ..events import EventType as E
from .q3a import Quake3Game, parse_infostring, team_from

log = logging.getLogger("b3.smg11")

WORLD = "1022"

# means of death
MOD_NAMES = {
    "0": "MOD_UNKNOWN", "1": "MOD_KNIFE", "2": "MOD_REM58", "3": "MOD_SCHOFIELD", "4": "MOD_PEACEMAKER",
    "5": "MOD_WINCHESTER66", "6": "MOD_LIGHTNING", "7": "MOD_SHARPS", "8": "MOD_REMINGTON_GAUGE",
    "9": "MOD_SAWEDOFF", "10": "MOD_WINCH97", "11": "MOD_GATLING", "12": "MOD_DYNAMITE", "13": "MOD_MOLOTOV",
    "14": "MOD_WATER", "15": "MOD_SLIME", "16": "MOD_LAVA", "17": "MOD_CRUSH", "18": "MOD_TELEFRAG",
    "19": "MOD_FALLING", "20": "MOD_SUICIDE", "21": "MOD_WORLD_DAMAGE", "22": "MOD_TRIGGER_HURT",
    "23": "MOD_NAIL", "24": "MOD_CHAINGUN", "25": "MOD_PROXIMITY_MINE", "26": "MOD_BOILER",
}
MOD_TELEFRAG = "18"
# deaths without a (real) killer
SUICIDES = {"14", "15", "16", "17", "19", "20", "21", "22", "23", "24", "25", "26"}

GAMETYPES = {"0": "dm", "1": "du", "3": "tdm", "4": "ts", "5": "br"}
TEAM_GAMETYPES = {"tdm", "ts", "br"}

RE_KILL = re.compile(r"^(?P<acid>\d+)\s+(?P<cid>\d+)\s+(?P<weap>\d+):\s*(?P<text>.*)$")
RE_DAMAGE = re.compile(r"^\d+:\s+client:(?P<cid>\d+)\s+health:(?P<health>-?\d+)\s+damage:(?P<damage>[\d.]+)\s+"
                       r"where:(?P<hitloc>\S+)\s+from:(?P<weap>\S+)\s+by:(?P<acid>\d+)$", re.I)
RE_MONEY_PICKUP = re.compile(r"^pickup_money \((?P<amount>\d+)\) picked up \(\$(?P<total>\d+)\)$")
RE_BOUGHT = re.compile(r"^(?P<item>.+) bought \(\$(?P<cost>\d+)/\$(?P<total>\d+)\)$")


class SmokinGuns11(Quake3Game):
    """Parser and control for a Smokin' Guns 1.1 server."""

    name = "smg11"
    label = "Smokin' Guns 1.1"
    gametypes = GAMETYPES
    team_game_types = TEAM_GAMETYPES
    map_prefixes = ("dm_", "br_")
    default_line_length = 65

    def __init__(self, bot):
        super().__init__(bot)
        self._handlers = {
            "clientconnect": self.on_clientconnect,
            "clientuserinfo": self.on_clientuserinfochanged,
            "clientuserinfochanged": self.on_clientuserinfochanged,
            "clientbegin": self.on_clientbegin,
            "clientdisconnect": self.on_clientdisconnect,
            "kill": self.on_kill,
            "say": self.on_say,
            "sayteam": self.on_say,
            "item": self.on_item,
            "initgame": self.on_initgame,
            "warmup": lambda d: self._q(E.GAME_WARMUP),
            "restartgame": lambda d: self._q(E.GAME_ROUND_END),
            "exit": lambda d: self._q(E.GAME_ROUND_END, data=d),
            "shutdowngame": lambda d: self._q(E.GAME_EXIT, data=self.state.map_name),
        }

    # ================================================================== control
    async def get_next_map(self) -> str | None:
        """The map rotation is a chain of vstr cvars ('nextmap' -> 'vstr m2' -> 'map dm_fort; ...')."""
        return await self.next_map_from_vstr("nextmap")

    async def startup(self):
        # write the log unbuffered, otherwise events arrive late (like the original B3)
        await self.set_cvar("g_logsync", 1)
        await super().startup()

    async def on_userinfo(self, cid: str, info: dict[str, str]):
        """Client from 'dumpuser' (startup/sync) or a userinfo log line."""
        guid = info.get("cl_guid") or info.get("guid") or ""
        bot_player = not guid and "skill" in info
        team = team_from(info["t"]) if "t" in info else (team_from(info["team"]) if "team" in info else None)
        name = info.get("name") or info.get("n") or ""
        ip = info.get("ip", "")
        client = self.bot.clients.by_cid(cid)
        if client is None and not ip and not bot_player:
            # userinfo in the log has no IP - ask the server
            dumped = await self.dumpuser(cid)
            if dumped:
                ip = dumped.get("ip", "")
                guid = guid or dumped.get("cl_guid", "")
                name = name or dumped.get("name", "")
        client = await self.upsert_client(cid, name=name, guid=guid, ip=ip, team=team, bot_player=bot_player)
        if client is not None:
            client.data.setdefault("money", 20)

    # ================================================================== log
    def parse_special(self, line: str) -> bool:
        m = RE_DAMAGE.match(line)
        if m:
            self.on_damage(m)
            return True
        return False

    def on_clientconnect(self, data):
        log.debug("ClientConnect %s", data)

    async def on_clientuserinfochanged(self, data):
        cid, _, info = data.strip().partition(" ")
        if cid.isdigit():
            await self.on_userinfo(cid, parse_infostring(info.strip()))

    def on_clientbegin(self, data):
        client = self._client(data.strip())
        if client:
            client.joined = True
            self._q(E.CLIENT_JOIN, client=client)

    async def on_clientdisconnect(self, data):
        await self._disconnect(data.strip())

    def _same_team(self, a, b) -> bool:
        return (self.state.is_team_game and a.team == b.team
                and a.team not in (Team.UNKNOWN, Team.FREE, Team.SPEC))

    def on_damage(self, m):
        victim, attacker = self._client(m["cid"]), self._client(m["acid"])
        if not victim or not attacker:
            return
        info = {"damage": round(float(m["damage"]), 1), "weapon": m["weap"], "weapon_name": m["weap"],
                "hitloc": m["hitloc"], "text": ""}
        victim.data["last_damage"] = info
        if attacker.cid == victim.cid:
            return
        etype = E.CLIENT_DAMAGE_TEAM if self._same_team(attacker, victim) else E.CLIENT_DAMAGE
        self._q(etype, client=attacker, target=victim, data=info)

    def on_kill(self, data):
        m = RE_KILL.match(data.strip())
        if not m:
            return
        victim = self._client(m["cid"])
        if victim is None:
            return
        weapon = m["weap"]
        weapon_name = MOD_NAMES.get(weapon) or (m["text"].split() or [weapon])[-1]
        last = victim.data.pop("last_damage", None)
        info = {"damage": 100, "weapon": weapon, "weapon_name": weapon_name,
                "hitloc": last["hitloc"] if last else "body", "text": m["text"]}
        if weapon == MOD_TELEFRAG:
            other = self._client(m["acid"])
            self._q(E.CLIENT_DEATH_WORLD, client=victim, target=other if other is not victim else None, data=info)
            return
        if weapon in SUICIDES or m["acid"] == WORLD:
            attacker = victim
        else:
            attacker = self._client(m["acid"])
        if attacker is None:
            return
        if attacker.cid == victim.cid:
            etype = E.CLIENT_SUICIDE
        elif self._same_team(attacker, victim):
            etype = E.CLIENT_KILL_TEAM
        else:
            etype = E.CLIENT_KILL
        self._q(etype, client=attacker, target=victim, data=info)

    def on_say(self, data):
        client, text = self.speaker_and_text(data.strip())
        if client:
            # the log line does not tell team chat apart (same as in the original B3)
            self._q(E.CLIENT_SAY, client=client, data=text)

    def on_item(self, data):
        cid, _, item = data.strip().partition(" ")
        client = self._client(cid)
        if not client:
            return
        m = RE_MONEY_PICKUP.match(item)
        if m:
            client.data["money"] = int(m["total"])
            self._q(E.CLIENT_ACTION, client=client, data="money_pickup")
            return
        m = RE_BOUGHT.match(item)
        if m:
            client.data["money"] = int(m["total"]) - int(m["cost"])
            self._q(E.CLIENT_ITEM_PICKUP, client=client, data=m["item"])
            return
        self._q(E.CLIENT_ITEM_PICKUP, client=client, data=item.split(" (")[0])

    def on_initgame(self, data):
        for k, v in parse_infostring(data).items():
            kl = k.lower()
            if kl == "mapname":
                self.state.map_name = v
            elif kl == "g_gametype":
                self.state.game_type = GAMETYPES.get(v, v)
            elif kl == "fs_game":
                self.state.mod_name = v
            elif kl in ("timelimit", "fraglimit", "capturelimit"):
                setattr(self.state, kl, v)
            self.state.cvars[kl] = v
        self.state.rounds = 0
        self.state.map_start = self.state.round_start = time.time()
        self._maps_cache = None
        self._q(E.GAME_ROUND_START, data=self.state, extra={"new_map": True})
        self.bot.spawn(self.sync_players())
