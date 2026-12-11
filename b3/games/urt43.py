"""Urban Terror 4.3 (ioUrT): parse games.log and control the server via RCON."""
from __future__ import annotations

import logging
import re
import time
from typing import TYPE_CHECKING

from ..clients import Client, Team
from ..events import Event, EventType as E
from ..functions import sanitize_rcon, strip_colors
from .q3a import Quake3Game, parse_infostring, team_from

if TYPE_CHECKING:
    from ..bot import Bot

log = logging.getLogger("b3.urt43")

WORLD = "1022"

# means of death (mod ids from Kill: lines)
MOD_WATER, MOD_LAVA, MOD_TELEFRAG, MOD_FALLING, MOD_SUICIDE = "1", "3", "5", "6", "7"
MOD_TRIGGER_HURT, MOD_CHANGE_TEAM = "9", "10"
UT_MOD_KNIFE, UT_MOD_KNIFE_THROWN, UT_MOD_BERETTA, UT_MOD_DEAGLE = "12", "13", "14", "15"
UT_MOD_SPAS, UT_MOD_UMP45, UT_MOD_MP5K, UT_MOD_LR300, UT_MOD_G36 = "16", "17", "18", "19", "20"
UT_MOD_PSG1, UT_MOD_HK69, UT_MOD_BLED, UT_MOD_KICKED, UT_MOD_HEGRENADE = "21", "22", "23", "24", "25"
UT_MOD_SR8, UT_MOD_AK103, UT_MOD_SPLODED, UT_MOD_SLAPPED, UT_MOD_SMITED = "28", "30", "31", "32", "33"
UT_MOD_BOMBED, UT_MOD_NUKED, UT_MOD_NEGEV, UT_MOD_HK69_HIT, UT_MOD_M4 = "34", "35", "36", "37", "38"
UT_MOD_GLOCK, UT_MOD_COLT1911, UT_MOD_MAC11, UT_MOD_FRF1, UT_MOD_BENELLI = "39", "40", "41", "42", "43"
UT_MOD_P90, UT_MOD_MAGNUM, UT_MOD_TOD50, UT_MOD_FLAG, UT_MOD_GOOMBA = "44", "45", "46", "47", "48"

# weapon ids in Hit: lines -> kill mod
HIT_TO_KILL_WEAPON = {
    1: UT_MOD_KNIFE, 2: UT_MOD_BERETTA, 3: UT_MOD_DEAGLE, 4: UT_MOD_SPAS, 5: UT_MOD_MP5K,
    6: UT_MOD_UMP45, 8: UT_MOD_LR300, 9: UT_MOD_G36, 10: UT_MOD_PSG1, 14: UT_MOD_SR8,
    15: UT_MOD_AK103, 17: UT_MOD_NEGEV, 19: UT_MOD_M4, 20: UT_MOD_GLOCK, 21: UT_MOD_COLT1911,
    22: UT_MOD_MAC11, 23: UT_MOD_FRF1, 24: UT_MOD_BENELLI, 25: UT_MOD_P90, 26: UT_MOD_MAGNUM,
    27: UT_MOD_TOD50, 28: UT_MOD_KICKED, 29: UT_MOD_KNIFE_THROWN,
}

# estimated damage per weapon and hit location (index = hitloc - 1), values from B3
DAMAGE = {
    MOD_TELEFRAG: [0] * 14,
    UT_MOD_KNIFE: [100, 60, 44, 35, 20, 20, 40, 37, 20, 20, 18, 18, 15, 15],
    UT_MOD_KNIFE_THROWN: [100, 60, 44, 35, 20, 20, 40, 37, 20, 20, 18, 18, 15, 15],
    UT_MOD_BERETTA: [100, 40, 33, 22, 13, 13, 22, 22, 15, 15, 13, 13, 11, 11],
    UT_MOD_DEAGLE: [100, 66, 57, 38, 22, 22, 42, 38, 28, 28, 22, 22, 18, 18],
    UT_MOD_SPAS: [100, 80, 80, 40, 32, 32, 59, 59, 40, 40, 40, 40, 40, 40],
    UT_MOD_UMP45: [100, 51, 44, 29, 17, 17, 31, 28, 20, 20, 17, 17, 14, 14],
    UT_MOD_MP5K: [50, 34, 30, 22, 13, 13, 22, 20, 15, 15, 13, 13, 11, 11],
    UT_MOD_LR300: [100, 51, 44, 29, 17, 17, 31, 28, 20, 20, 17, 17, 14, 14],
    UT_MOD_G36: [100, 51, 44, 29, 17, 17, 29, 28, 20, 20, 17, 17, 14, 14],
    UT_MOD_PSG1: [100, 100, 97, 70, 36, 36, 75, 70, 41, 41, 36, 36, 29, 29],
    UT_MOD_HK69: [50] * 14,
    UT_MOD_BLED: [15] * 14,
    UT_MOD_KICKED: [30] + [20] * 13,
    UT_MOD_HEGRENADE: [50] * 14,
    UT_MOD_SR8: [100, 100, 100, 100, 50, 50, 100, 100, 60, 60, 50, 50, 40, 40],
    UT_MOD_AK103: [100, 58, 51, 34, 19, 19, 39, 35, 22, 22, 19, 19, 15, 15],
    UT_MOD_NEGEV: [50, 34, 30, 22, 11, 11, 23, 21, 13, 13, 11, 11, 9, 9],
    UT_MOD_HK69_HIT: [20] * 14,
    UT_MOD_M4: [100, 51, 44, 29, 17, 17, 31, 28, 20, 20, 17, 17, 14, 14],
    UT_MOD_GLOCK: [100, 45, 29, 35, 15, 15, 29, 27, 20, 20, 15, 15, 11, 11],
    UT_MOD_COLT1911: [100, 60, 40, 30, 15, 15, 32, 29, 22, 22, 15, 15, 11, 11],
    UT_MOD_MAC11: [50, 29, 20, 16, 13, 13, 16, 15, 15, 15, 13, 13, 11, 11],
    UT_MOD_GOOMBA: [100] * 14,
    UT_MOD_TOD50: [100] * 14,
    UT_MOD_FRF1: [100, 100, 96, 76, 40, 40, 76, 74, 50, 50, 40, 40, 30, 30],
    UT_MOD_BENELLI: [100, 100, 90, 67, 32, 32, 60, 50, 35, 35, 30, 30, 20, 20],
    UT_MOD_P90: [50, 40, 33, 27, 16, 16, 27, 25, 17, 17, 15, 15, 12, 12],
    UT_MOD_MAGNUM: [100, 82, 66, 50, 33, 33, 57, 52, 40, 33, 25, 25, 20, 20],
}

HITLOCS = {
    "1": "head", "2": "helmet", "3": "torso", "4": "vest", "5": "left_arm", "6": "right_arm",
    "7": "groin", "8": "butt", "9": "left_upper_leg", "10": "right_upper_leg",
    "11": "left_lower_leg", "12": "right_lower_leg", "13": "left_foot", "14": "right_foot",
}

GAMETYPES = {
    "0": "ffa", "1": "lms", "2": "dm", "3": "tdm", "4": "ts", "5": "ftl", "6": "cah",
    "7": "ctf", "8": "bm", "9": "jump", "10": "freeze", "11": "gungame",
}
GAMETYPE_IDS = {v: k for k, v in GAMETYPES.items()}
TEAM_GAMETYPES = {"tdm", "ts", "ftl", "cah", "ctf", "bm", "freeze"}

# --- regexes for single actions
RE_KILL = re.compile(r"^(?P<acid>\d+)\s(?P<cid>\d+)\s(?P<weap>\d+):\s*(?P<text>.*)$")
RE_HIT = re.compile(r"^(?P<cid>\d+)\s(?P<acid>\d+)\s(?P<hitloc>\d+)\s(?P<weap>\d+):\s*(?P<text>.*)$")
RE_ASSIST = re.compile(r"^(?P<acid>\d+)\s(?P<kcid>\d+)\s(?P<dcid>\d+):\s*(?P<text>.*)$")
RE_SAY = re.compile(r"^(?P<cid>\d+)\s(?P<rest>.*)$")
RE_SAYTELL = re.compile(r"^(?P<cid>\d+)\s(?P<tcid>\d+)\s(?P<rest>.*)$")
RE_FLAG = re.compile(r"^(?P<cid>\d+)\s(?P<sub>\d+):\s*(?P<text>.*)$")
RE_RADIO = re.compile(r'^(?P<cid>\d+) - (?P<grp>\d+) - (?P<msg>\d+) - "(?P<loc>.*)" - "(?P<text>.*)"$')
RE_CALLVOTE = re.compile(r'^(?P<cid>\d+) - "(?P<vote>.*)"$')
RE_VOTE = re.compile(r"^(?P<cid>\d+) - (?P<value>.*)$")
RE_VOTERESULT = re.compile(r'^(?P<yes>\d+) - (?P<no>\d+) - "(?P<what>.*)"$')
RE_THAW = re.compile(r"^(?P<cid>\d+)\s(?P<tcid>\d+):\s*(?P<text>.*)$")
RE_JUMP = re.compile(r"^(?P<cid>\d+) - way: (?P<way>\d+)(?: - time: (?P<time>\d+))?"
                     r"(?: - attempt: (?P<num>\d+) of (?P<max>\d+))?$")
RE_BOMB = re.compile(r"^Bomb (?:was|has been) (?P<sub>[a-z]+) by (?P<cid>\d+)", re.I)
RE_BOMBHOLDER = re.compile(r"^Bombholder is (?P<cid>\d+)", re.I)
RE_PLAYERS_LINE = re.compile(
    r"^(?P<slot>\d+):(?P<name>.*)\s+TEAM:(?P<team>RED|BLUE|SPECTATOR|FREE)\s+KILLS:(?P<kills>-?\d+)\s+"
    r"DEATHS:(?P<deaths>\d+)\s+ASSISTS:(?P<assists>\d+)\s+PING:(?P<ping>\d+|CNCT|ZMBI)\s+"
    r"AUTH:(?P<auth>.*?)\s+IP:(?P<ip>.*)$", re.I)


class UrT43(Quake3Game):
    """Parser and control for an Urban Terror 4.3 server."""

    name = "iourt43"
    label = "Urban Terror 4.3"
    gametypes = GAMETYPES
    team_game_types = TEAM_GAMETYPES
    map_prefixes = ("ut4_", "ut_")

    def __init__(self, bot: "Bot"):
        super().__init__(bot)
        self.use_auth_as_guid = bot.config.getbool("server", "use_auth_as_guid", False)
        self._handlers = {
            "clientconnect": self.on_clientconnect,
            "clientuserinfo": self.on_clientuserinfo,
            "clientuserinfochanged": self.on_clientuserinfochanged,
            "clientbegin": self.on_clientbegin,
            "clientdisconnect": self.on_clientdisconnect,
            "kill": self.on_kill,
            "hit": self.on_hit,
            "assist": self.on_assist,
            "say": self.on_say,
            "sayteam": self.on_sayteam,
            "saytell": self.on_saytell,
            "initgame": self.on_initgame,
            "initround": self.on_initround,
            "warmup": self.on_warmup,
            "shutdowngame": self.on_shutdowngame,
            "exit": self.on_exit,
            "survivorwinner": self.on_survivorwinner,
            "flag": self.on_flag,
            "item": self.on_item,
            "radio": self.on_radio,
            "callvote": self.on_callvote,
            "vote": self.on_vote,
            "votepassed": self.on_votepassed,
            "votefailed": self.on_votefailed,
            "clientspawn": self.on_clientspawn,
            "clientmelted": self.on_clientmelted,
            "freeze": self.on_freeze,
            "thawoutstarted": self.on_thawout,
            "thawoutfinished": self.on_thawout,
            "clientjumprunstarted": lambda d: self.on_jumprun(d, E.CLIENT_JUMP_RUN_START),
            "clientjumprunstopped": lambda d: self.on_jumprun(d, E.CLIENT_JUMP_RUN_STOP),
            "clientjumpruncanceled": lambda d: self.on_jumprun(d, E.CLIENT_JUMP_RUN_CANCEL),
        }

    # ================================================================== output
    async def bigtext(self, text: str):
        await self.write(f'bigtext "{sanitize_rcon(text)}"', want_reply=False)

    async def kick(self, cid, reason: str = ""):
        reason = sanitize_rcon(strip_colors(reason))[:60]
        await self.write(f'kick {cid} "{reason}"' if reason else f"kick {cid}")

    async def get_players(self) -> dict[str, dict]:
        """'players' (UrT 4.2+): slot -> {name, team, kills, deaths, ping, auth, ip}."""
        data = await self.write("players")
        result: dict[str, dict] = {}
        for line in data.splitlines():
            line = line.strip()
            if line.lower().startswith("map:"):
                self.state.map_name = line.split(":", 1)[1].strip()
                continue
            m = RE_PLAYERS_LINE.match(line)
            if m:
                d = m.groupdict()
                d["ip"] = d["ip"].split(":")[0]
                d["team"] = team_from(d["team"])
                result[d["slot"]] = d
        return result

    async def cycle_map(self):
        await self.write("cyclemap", want_reply=False)

    async def get_next_map(self) -> str | None:
        """g_nextmap (set by vote or !setnextmap) wins, otherwise g_nextcyclemap from the map cycle.
        Both are read with one 'cvarlist g_next' request like the original B3; single cvar
        queries are the fallback."""
        cvars = await self.get_cvars("g_next")
        if not cvars:
            cvars = {"g_nextmap": await self.get_cvar("g_nextmap") or "",
                     "g_nextcyclemap": await self.get_cvar("g_nextcyclemap") or ""}
        for key in ("g_nextmap", "g_nextcyclemap"):
            nm = strip_colors(cvars.get(key, "")).strip()
            if nm:
                return nm
        return None

    async def force_team(self, cid, team: str):
        await self.write(f"forceteam {cid} {team}")

    # ================================================================== start/sync
    def update_from_players(self, client, info: dict):
        client.team = info["team"]
        if info.get("auth") and info["auth"] not in ("---", "") and not client.auth:
            client.auth = info["auth"]

    # ================================================================== log
    def parse_special(self, line: str) -> bool:
        """Lines without "action: data"."""
        if line.startswith("Flag Return:"):
            self.bot.events.queue(Event(E.GAME_FLAG_RETURNED, data=line.split(":", 1)[1].strip()))
            return True
        if line.startswith("Bombholder"):
            m = RE_BOMBHOLDER.match(line)
            if m:
                self._action(m.group("cid"), "bomb_holder_spawn")
            return True
        if line.startswith("Bomb "):
            m = RE_BOMB.match(line)
            if m:
                self._action(m.group("cid"), f"bomb_{m.group('sub').lower()}")
            return True
        if line.startswith("Pop!"):
            self.bot.events.queue(Event(E.BOMB_EXPLODED))
            return True
        return False

    # ------------------------------------------------------------------ Clients
    def on_clientconnect(self, data):
        log.debug("ClientConnect %s", data)

    async def on_clientuserinfo(self, data):
        cid, _, info = data.partition(" ")
        if not cid.isdigit():
            return
        await self.on_userinfo(cid, parse_infostring(info.strip()))

    async def on_userinfo(self, cid: str, info: dict[str, str]):
        bot_player = False
        if "cl_guid" not in info and "skill" in info:
            bot_player = True
            info["ip"] = "0.0.0.0"
            # one DB entry per bot name (boa, cheetah, ...) instead of per slot
            info["cl_guid"] = "BOT:" + strip_colors(info.get("name", f"bot{cid}")).upper()
        ip = info.get("ip", "").split(":")[0]
        if ip in ("loopback", "localhost"):
            ip = "127.0.0.1"
        name = info.get("name", "").replace(" ", "") or "UnnamedPlayer"
        guid = info.get("cl_guid", "").strip().upper()
        auth = info.get("authl", "").strip()
        if auth in ("---",):
            auth = ""
        client = self.bot.clients.by_cid(cid)
        if client is not None:
            # update - but it may be a new player on the same slot
            if guid and client.guid and guid != client.guid and not client.is_bot:
                log.info("Slot %s: new GUID, previous player gone", cid)
                await self._disconnect(cid)
                client = None
            else:
                if "gear" in info and client.data.get("gear") != info["gear"]:
                    client.data["gear"] = info["gear"]
                    self._q(E.CLIENT_GEAR_CHANGE, client=client, data=info["gear"])
                if name and name != client.exact_name:
                    await self.bot.rename_client(client, name)
                if ip:
                    client.ip = ip
                if auth and not client.auth:
                    client.auth = auth
                if "team" in info:
                    client.team = team_from(info["team"])
                return
        if not ip and not bot_player:
            log.debug("Userinfo for slot %s without IP - ignored (probably already kicked)", cid)
            return
        if not guid:
            guid = f"IP:{ip}"
        if self.use_auth_as_guid and auth:
            guid = f"AUTH:{auth.lower()}"
        client = Client(self.bot, cid, guid=guid, name=name, ip=ip, auth=auth, bot_player=bot_player)
        if "team" in info:
            client.team = team_from(info["team"])
        client.data["gear"] = info.get("gear", "")
        self.bot.clients.add(client)
        self._q(E.CLIENT_CONNECT, client=client)
        await self.bot.auth_client(client)

    async def on_clientuserinfochanged(self, data):
        cid, _, info = data.partition(" ")
        client = self.bot.clients.by_cid(cid)
        if client is None:
            return
        parsed = parse_infostring(info.strip())
        if "n" in parsed and parsed["n"] and parsed["n"] != client.exact_name:
            await self.bot.rename_client(client, parsed["n"].replace(" ", ""))
        if "t" in parsed:
            team = team_from(parsed["t"])
            if team != client.team:
                old = client.team
                client.team = team
                self._q(E.CLIENT_TEAM_CHANGE, client=client, data=team, extra={"old": old})

    def on_clientbegin(self, data):
        client = self.bot.clients.by_cid(data.strip())
        if client:
            client.joined = True
            self._q(E.CLIENT_JOIN, client=client)

    async def on_clientdisconnect(self, data):
        await self._disconnect(data.strip())

    # ------------------------------------------------------------------ combat
    def on_hit(self, data):
        m = RE_HIT.match(data)
        if not m:
            return
        victim, attacker = self._client(m["cid"]), self._client(m["acid"])
        if not victim or not attacker:
            return
        weapon = HIT_TO_KILL_WEAPON.get(int(m["weap"]), m["weap"])
        hitloc = m["hitloc"]
        try:
            points = DAMAGE[weapon][int(hitloc) - 1]
        except (KeyError, IndexError):
            points = 15
        info = {"damage": points, "weapon": weapon, "hitloc": HITLOCS.get(hitloc, hitloc),
                "weapon_name": "", "text": m["text"]}
        victim.data["last_damage"] = info
        etype = E.CLIENT_DAMAGE
        if attacker.cid != victim.cid and self.state.is_team_game and attacker.team == victim.team \
                and attacker.team not in (Team.UNKNOWN, Team.FREE):
            etype = E.CLIENT_DAMAGE_TEAM
        self._q(etype, client=attacker, target=victim, data=info)

    def on_kill(self, data):
        m = RE_KILL.match(data)
        if not m:
            return
        weapon = m["weap"]
        victim = self._client(m["cid"])
        if victim is None:
            return
        if weapon in (UT_MOD_SLAPPED, UT_MOD_NUKED, MOD_TELEFRAG, UT_MOD_SMITED):
            attacker = None  # "World"
        elif weapon in (MOD_WATER, MOD_LAVA, MOD_FALLING, MOD_TRIGGER_HURT, UT_MOD_BOMBED, UT_MOD_FLAG,
                        MOD_SUICIDE, UT_MOD_SPLODED):
            attacker = victim
        elif m["acid"] == WORLD:
            attacker = victim
        else:
            attacker = self._client(m["acid"])
        weapon_name = m["text"].split()[-1] if m["text"].split() else weapon
        last = victim.data.pop("last_damage", None)
        info = {
            "damage": 100,
            "weapon": weapon,
            "weapon_name": weapon_name,
            "hitloc": last["hitloc"] if last and last["weapon"] == weapon else "body",
            "text": m["text"],
        }
        if attacker is None:
            # telefrag or admin punishment: not counted as a kill, but announced as a world death
            other = self._client(m["acid"]) if m["acid"] != WORLD else None
            self._q(E.CLIENT_DEATH_WORLD, client=victim, target=other if other is not victim else None,
                    data=info)
            return
        if attacker.cid == victim.cid:
            if weapon == MOD_CHANGE_TEAM:
                return
            etype = E.CLIENT_SUICIDE
        elif self.state.is_team_game and attacker.team == victim.team \
                and attacker.team not in (Team.UNKNOWN, Team.FREE):
            etype = E.CLIENT_KILL_TEAM
        else:
            etype = E.CLIENT_KILL
        self._q(etype, client=attacker, target=victim, data=info)

    def on_assist(self, data):
        m = RE_ASSIST.match(data)
        if not m:
            return
        assister, killer, victim = self._client(m["acid"]), self._client(m["kcid"]), self._client(m["dcid"])
        if assister and victim:
            self._q(E.CLIENT_ASSIST, client=assister, target=victim, data=killer)

    def on_freeze(self, data):
        m = RE_KILL.match(data)
        if not m:
            return
        attacker, victim = self._client(m["acid"]), self._client(m["cid"])
        if attacker and victim:
            self._q(E.CLIENT_FREEZE, client=attacker, target=victim,
                    data={"weapon": m["weap"], "text": m["text"]})

    def on_thawout(self, data):
        m = RE_THAW.match(data)
        if m and self._client(m["cid"]):
            self._q(E.CLIENT_THAWOUT, client=self._client(m["cid"]), target=self._client(m["tcid"]), data=m["text"])

    def on_clientmelted(self, data):
        c = self._client(data.strip())
        if c:
            self._q(E.CLIENT_ACTION, client=c, data="melted")

    def on_clientspawn(self, data):
        c = self._client(data.strip())
        if c:
            self._q(E.CLIENT_SPAWN, client=c)

    # ------------------------------------------------------------------ Chat
    def _split_name_text(self, client: Client | None, rest: str) -> tuple[str, str]:
        if client:
            for n in (client.exact_name, client.name):
                if rest.startswith(n + ":"):
                    return n, rest[len(n) + 1:].strip()
        name, _, text = rest.partition(":")
        return name, text.strip()

    @staticmethod
    def _clean_text(text: str) -> str:
        if text and ord(text[0]) == 21:
            text = text[1:]
        return text

    def _speaker(self, cid: str, name: str) -> Client | None:
        client = self._client(cid)
        if client is None or strip_colors(name).lower() != client.name.lower():
            alt = self.bot.clients.by_name_exact(name)
            client = alt or client
        return client

    def on_say(self, data, etype=E.CLIENT_SAY):
        m = RE_SAY.match(data)
        if not m:
            return
        client = self._client(m["cid"])
        name, text = self._split_name_text(client, m["rest"])
        client = self._speaker(m["cid"], name)
        if client:
            target = client.team if etype == E.CLIENT_TEAM_SAY else None
            self._q(etype, client=client, data=self._clean_text(text), target=target)

    def on_sayteam(self, data):
        self.on_say(data, E.CLIENT_TEAM_SAY)

    def on_saytell(self, data):
        m = RE_SAYTELL.match(data)
        if not m:
            return
        client = self._client(m["cid"])
        name, text = self._split_name_text(client, m["rest"])
        client = self._speaker(m["cid"], name)
        if client:
            self._q(E.CLIENT_PRIVATE_SAY, client=client, target=self._client(m["tcid"]),
                    data=self._clean_text(text))

    def on_radio(self, data):
        m = RE_RADIO.match(data)
        if m and self._client(m["cid"]):
            self._q(E.CLIENT_RADIO, client=self._client(m["cid"]),
                    data={"group": m["grp"], "id": m["msg"], "location": m["loc"], "text": m["text"]})

    # ------------------------------------------------------------------ game
    def _apply_options(self, data: str):
        opts = parse_infostring(data)
        for k, v in opts.items():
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

    def on_initgame(self, data):
        self._apply_options(data)
        self.state.rounds = 0
        self.state.map_start = self.state.round_start = time.time()
        self._maps_cache = None
        self._q(E.GAME_ROUND_START, data=self.state, extra={"new_map": True})
        self.bot.spawn(self.sync_players())

    def on_initround(self, data):
        self._apply_options(data)
        self.state.rounds += 1
        self.state.round_start = time.time()
        self._q(E.GAME_ROUND_START, data=self.state, extra={"new_map": False})

    def on_warmup(self, data):
        self.state.rounds = 0
        self._q(E.GAME_WARMUP)

    def on_exit(self, data):
        self._q(E.GAME_ROUND_END, data=data)

    def on_shutdowngame(self, data):
        self._q(E.GAME_EXIT, data=self.state.map_name)

    def on_survivorwinner(self, data):
        data = data.strip()
        self._q(E.GAME_ROUND_END)
        if data in ("Red", "Blue"):
            self._q(E.SURVIVOR_WIN, data=data)
        else:
            c = self._client(data)
            if c:
                self._q(E.CLIENT_SURVIVOR_WINNER, client=c)

    def _action(self, cid, action: str):
        c = self._client(cid)
        if c:
            self._q(E.CLIENT_ACTION, client=c, data=action)

    def on_flag(self, data):
        m = RE_FLAG.match(data)
        if not m:
            return
        action = {"0": "flag_dropped", "1": "flag_returned", "2": "flag_captured"}.get(m["sub"])
        if action:
            self._action(m["cid"], action)

    def on_item(self, data):
        cid, _, item = data.partition(" ")
        c = self._client(cid)
        if not c:
            return
        if "flag" in item or "bomb" in item:
            self._action(cid, item)
        else:
            self._q(E.CLIENT_ITEM_PICKUP, client=c, data=item)

    def on_callvote(self, data):
        m = RE_CALLVOTE.match(data)
        if m and self._client(m["cid"]):
            self._q(E.CLIENT_CALLVOTE, client=self._client(m["cid"]), data=m["vote"])

    def on_vote(self, data):
        m = RE_VOTE.match(data)
        if m and self._client(m["cid"]):
            self._q(E.CLIENT_VOTE, client=self._client(m["cid"]), data=m["value"])

    def on_votepassed(self, data):
        m = RE_VOTERESULT.match(data)
        if m:
            self._q(E.VOTE_PASSED, data={"yes": int(m["yes"]), "no": int(m["no"]), "what": m["what"]})

    def on_votefailed(self, data):
        m = RE_VOTERESULT.match(data)
        if m:
            self._q(E.VOTE_FAILED, data={"yes": int(m["yes"]), "no": int(m["no"]), "what": m["what"]})

    def on_jumprun(self, data, etype):
        m = RE_JUMP.match(data)
        if not m or not self._client(m["cid"]):
            return
        self._q(etype, client=self._client(m["cid"]), data=m.groupdict())
