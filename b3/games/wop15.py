"""World of Padman 1.5: parse games.log and control the server via RCON.

Ported from the wop15 parser of the original B3. Log lines (examples):

    ClientConnect: 0 014D28A78B194CDA9CED1344D47B903B 84.167.190.158
    ClientUserinfo: 0 \\name\\PadPlayer\\cl_guid\\014D...\\ip\\84.167.190.158:27960 ...
    ClientUserinfoChanged: 0 n\\PadPlayer\\t\\1\\...
    Kill: 2 MOD_INJECTOR 0                  (attacker, means of death, victim)
    Damage: 2 1022 2 50 7                   (victim, inflictor, attacker, damage, means of death)
    Say: 1 general chat / SayTeam: 1 team chat / Tell: 1 3 hello  (-1 = server)
    Item: 3 ammo_spray_n
    Award: 3 excellent

Server chat uses the WoP commands ssay, stell and scp (center print).
"""
from __future__ import annotations

import logging
import re
import time

from ..clients import Team
from ..events import EventType as E
from ..functions import sanitize_rcon
from .q3a import Quake3Game, parse_infostring, team_from

log = logging.getLogger("b3.wop15")

MOD_LIST = [
    "MOD_UNKNOWN", "MOD_PUMPER", "MOD_PUNCHY", "MOD_NIPPER", "MOD_BALLOONY", "MOD_BALLOONY_SPLASH",
    "MOD_BETTY", "MOD_BETTY_SPLASH", "MOD_BUBBLEG", "MOD_BUBBLEG_SPLASH", "MOD_SPLASHER", "MOD_BOASTER",
    "MOD_IMPERIUS", "MOD_IMPERIUS_SPLASH", "MOD_INJECTOR", "MOD_KILLERDUCKS", "MOD_WATER", "MOD_SLIME",
    "MOD_LAVA", "MOD_CRUSH", "MOD_TELEFRAG", "MOD_FALLING", "MOD_SUICIDE", "MOD_TARGET_LASER",
    "MOD_TRIGGER_HURT", "MOD_GRAPPLE", "MOD_BAMBAM", "MOD_BOOMIES",
]
MOD_NAMES = {str(i): n for i, n in enumerate(MOD_LIST)}
SUICIDES = {"MOD_WATER", "MOD_SLIME", "MOD_LAVA", "MOD_CRUSH", "MOD_FALLING", "MOD_SUICIDE",
            "MOD_TARGET_LASER", "MOD_TRIGGER_HURT", "MOD_UNKNOWN"}

GAMETYPES = {"0": "ffa", "1": "1vs1", "2": "sp", "3": "syc", "4": "lps", "5": "tffa", "6": "ctl",
             "7": "tsyc", "8": "bb"}
TEAM_GAMETYPES = {"tffa", "ctl", "tsyc", "bb"}

RE_KILL = re.compile(r"^(?P<acid>-?\d+)\s+(?P<weap>[A-Za-z_]\w*|\d+)\s+(?P<cid>-?\d+)(?:\s*:.*)?$")
RE_KILL_Q3 = re.compile(r"^(?P<acid>-?\d+)\s+(?P<cid>-?\d+)\s+(?P<weap>\d+):\s*(?P<text>.*)$")
RE_DAMAGE = re.compile(r"^(?P<cid>-?\d+)\s+(?P<inflictor>-?\d+)\s+(?P<acid>-?\d+)\s+(?P<damage>\d+)\s+(?P<mod>\w+)$")
RE_TELL = re.compile(r"^(?P<cid>-?\d+)\s+(?P<tcid>\d+)\s+(?P<text>.*)$")
RE_CONNECT = re.compile(r"^(?P<cid>\d+)(?:\s+(?P<guid>[0-9A-Fa-f]{32}))?(?:\s+(?P<ip>[0-9a-fA-F.:]+))?\s*$")
RE_STATUS_LINE = re.compile(
    r"^\s*(?P<slot>\d+)\s+(?P<score>-?\d+)\s+(?P<team>\d+)\s+(?P<ping>\d+|CNCT|ZMBI)\s+(?P<name>.*?)\s+"
    r"(?P<last>\d+)\s+(?P<ip>\S+)\s+(?P<qport>\d+)\s+(?P<rate>\d+)$", re.I)


def _player_cid(cid: str) -> str | None:
    """Slot numbers are 0..63, everything else (-1, 1022) is the world."""
    try:
        return cid if 0 <= int(cid) < 64 else None
    except ValueError:
        return None


class WorldOfPadman15(Quake3Game):
    """Parser and control for a World of Padman 1.5 server."""

    name = "wop15"
    label = "World of Padman 1.5"
    gametypes = GAMETYPES
    team_game_types = TEAM_GAMETYPES
    map_prefixes = ("wop_",)
    default_line_length = 65

    def __init__(self, bot):
        super().__init__(bot)
        self._connecting: dict[str, dict] = {}    # cid -> guid/ip from the ClientConnect line
        self._handlers = {
            "clientconnect": self.on_clientconnect,
            "clientuserinfo": self.on_clientuserinfo,
            "clientuserinfochanged": self.on_clientuserinfochanged,
            "clientbegin": self.on_clientbegin,
            "clientdisconnect": self.on_clientdisconnect,
            "kill": self.on_kill,
            "damage": self.on_damage,
            "say": lambda d: self.on_say(d, E.CLIENT_SAY),
            "sayteam": lambda d: self.on_say(d, E.CLIENT_TEAM_SAY),
            "tell": self.on_tell,
            "item": self.on_item,
            "award": self.on_award,
            "callvote": self.on_callvote,
            "initgame": self.on_initgame,
            "warmup": lambda d: self._q(E.GAME_WARMUP),
            "exit": lambda d: self._q(E.GAME_ROUND_END, data=d),
            "shutdowngame": lambda d: self._q(E.GAME_EXIT, data=self.state.map_name),
        }

    # ================================================================== control
    async def say(self, text: str):
        for line in self._lines(text):
            await self.write(f'ssay "{line}"', want_reply=False)

    async def tell(self, cid, text: str):
        for line in self._lines(text):
            await self.write(f'stell {cid} "{line}"', want_reply=False)

    async def bigtext(self, text: str):
        await self.write(f'scp -1 "{sanitize_rcon(text)}"', want_reply=False)

    async def get_status(self) -> dict[str, dict]:
        """WoP's 'status' has an extra team column."""
        out: dict[str, dict] = {}
        data = await self.write("status")
        for line in data.splitlines():
            m = RE_STATUS_LINE.match(line)
            if not m or m.group("ping") == "ZMBI":
                continue
            d = m.groupdict()
            d["ip"] = d["ip"] if d["ip"].count(":") > 1 else d["ip"].split(":")[0]   # keep IPv6 as is
            d["ping"] = 999 if d["ping"] == "CNCT" else int(d["ping"])
            d["team"] = team_from(d["team"])
            out[d["slot"]] = d
        return out

    async def get_next_map(self) -> str | None:
        return await self.next_map_from_vstr("nextmap")

    async def startup(self):
        await self.set_cvar("g_logsync", 1)
        await super().startup()

    async def on_userinfo(self, cid: str, info: dict[str, str]):
        pending = self._connecting.get(cid, {})
        guid = info.get("cl_guid") or pending.get("guid") or ""
        bot_player = not info.get("cl_guid") and "skill" in info
        ip = info.get("ip") or pending.get("ip") or ""
        team = team_from(info["t"]) if "t" in info else (team_from(info["team"]) if "team" in info else None)
        name = info.get("name") or info.get("n") or ""
        client = await self.upsert_client(cid, name=name, guid=guid, ip=ip, team=team, bot_player=bot_player)
        if client is not None:
            self._connecting.pop(cid, None)

    def update_from_players(self, client, info: dict):
        if info.get("team") not in (None, Team.UNKNOWN):
            client.team = info["team"]

    # ================================================================== log
    def on_clientconnect(self, data):
        m = RE_CONNECT.match(data.strip())
        if m:
            self._connecting[m["cid"]] = {"guid": m["guid"] or "", "ip": m["ip"] or ""}

    async def on_clientuserinfo(self, data):
        cid, _, info = data.strip().partition(" ")
        if cid.isdigit():
            await self.on_userinfo(cid, parse_infostring(info.strip()))

    async def on_clientuserinfochanged(self, data):
        cid, _, info = data.strip().partition(" ")
        if not cid.isdigit():
            return
        parsed = parse_infostring(info.strip())
        if self._client(cid) is None:
            # no ClientUserinfo seen (e.g. bot was started before) - create from what we have
            if "n" in parsed:
                parsed.setdefault("name", parsed["n"])
            await self.on_userinfo(cid, parsed)
            return
        client = self._client(cid)
        if parsed.get("n") and parsed["n"].replace(" ", "") != client.exact_name:
            await self.bot.rename_client(client, parsed["n"].replace(" ", ""))
        if "t" in parsed:
            team = team_from(parsed["t"])
            if team != client.team:
                old, client.team = client.team, team
                self._q(E.CLIENT_TEAM_CHANGE, client=client, data=team, extra={"old": old})

    def on_clientbegin(self, data):
        client = self._client(data.strip())
        if client:
            client.joined = True
            self._q(E.CLIENT_JOIN, client=client)

    async def on_clientdisconnect(self, data):
        self._connecting.pop(data.strip(), None)
        await self._disconnect(data.strip())

    def _same_team(self, a, b) -> bool:
        return (self.state.is_team_game and a.team == b.team
                and a.team not in (Team.UNKNOWN, Team.FREE, Team.SPEC))

    def on_damage(self, data):
        m = RE_DAMAGE.match(data.strip())
        if not m:
            return
        vcid, acid = _player_cid(m["cid"]), _player_cid(m["acid"])
        victim = self._client(vcid) if vcid else None
        attacker = self._client(acid) if acid else None
        if not victim or not attacker or attacker.cid == victim.cid:
            return
        mod = MOD_NAMES.get(m["mod"], m["mod"])
        info = {"damage": float(m["damage"]), "weapon": mod, "weapon_name": mod, "hitloc": "body", "text": ""}
        etype = E.CLIENT_DAMAGE_TEAM if self._same_team(attacker, victim) else E.CLIENT_DAMAGE
        self._q(etype, client=attacker, target=victim, data=info)

    def on_kill(self, data):
        data = data.strip()
        m = RE_KILL_Q3.match(data) or RE_KILL.match(data)
        if not m:
            return
        vcid = _player_cid(m["cid"])
        victim = self._client(vcid) if vcid else None
        if victim is None:
            return
        weapon = MOD_NAMES.get(m["weap"], m["weap"]).upper()
        info = {"damage": 100, "weapon": weapon, "weapon_name": weapon, "hitloc": "body",
                "text": m.groupdict().get("text") or ""}
        acid = _player_cid(m["acid"])
        if weapon == "MOD_TELEFRAG":
            other = self._client(acid) if acid else None
            self._q(E.CLIENT_DEATH_WORLD, client=victim, target=other if other is not victim else None, data=info)
            return
        if weapon in SUICIDES or acid is None:
            attacker = victim
        else:
            attacker = self._client(acid)
        if attacker is None:
            return
        if attacker.cid == victim.cid:
            etype = E.CLIENT_SUICIDE
        elif self._same_team(attacker, victim):
            etype = E.CLIENT_KILL_TEAM
        else:
            etype = E.CLIENT_KILL
        self._q(etype, client=attacker, target=victim, data=info)

    def on_say(self, data, etype):
        cid, _, text = data.strip().partition(" ")
        client = self._client(cid) if _player_cid(cid) else None
        if client:
            target = client.team if etype == E.CLIENT_TEAM_SAY else None
            self._q(etype, client=client, data=text.strip(), target=target)

    def on_tell(self, data):
        m = RE_TELL.match(data.strip())
        if not m or not _player_cid(m["cid"]):
            return  # -1 = message from the server
        client = self._client(m["cid"])
        if client:
            self._q(E.CLIENT_PRIVATE_SAY, client=client, target=self._client(m["tcid"]), data=m["text"].strip())

    def on_item(self, data):
        cid, _, item = data.strip().partition(" ")
        client = self._client(cid)
        if client:
            self._q(E.CLIENT_ITEM_PICKUP, client=client, data=item.strip())

    def on_award(self, data):
        cid, _, award = data.strip().partition(" ")
        client = self._client(cid)
        if client:
            self._q(E.CLIENT_ACTION, client=client, data=f"award_{award.strip().lower()}")

    def on_callvote(self, data):
        cid, _, vote = data.strip().partition(" ")
        client = self._client(cid)
        if client:
            self._q(E.CLIENT_CALLVOTE, client=client, data=vote.strip())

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
