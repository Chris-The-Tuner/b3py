"""Common base for Quake 3 engine games (ioquake3 and derivatives).

Covers what all of them share: the RCON text protocol (say, tell, cvars, status,
dumpuser, fdir), the "  0:00 Action: data" log format and userinfo strings.
A concrete game (e.g. Urban Terror) subclasses this and adds its log handlers.
"""
from __future__ import annotations

import logging
import re

from ..clients import Client, Team
from ..events import EventType as E
from ..functions import sanitize_rcon, strip_colors
from .base import Game

log = logging.getLogger("b3.q3a")

RE_TIME = re.compile(r"^\s*(?:\d+:\d+(?:\.\d+)?\s+)?")
RE_INFOSTRING = re.compile(r"\\([^\\]+)\\([^\\]*)")
RE_CVAR = re.compile(r'"(?P<cvar>[a-z0-9_.]+)"\s+is:\s*"(?P<value>.*?)(?:\^7)?"', re.I)
# cvarlist line: flag columns, name, "value"   e.g. 'S     A  g_nextcyclemap "ut4_abbey"'
RE_CVARLIST_LINE = re.compile(r'(?P<cvar>[A-Za-z_][\w.]*)\s+"(?P<value>.*)"\s*$')
RE_STATUS_LINE = re.compile(
    r"^\s*(?P<slot>\d+)\s+(?P<score>-?\d+)\s+(?P<ping>\d+|CNCT|ZMBI)\s+(?P<name>.*?)\s+"
    r"(?P<last>\d+)\s+(?P<ip>\S+)\s+(?P<qport>\d+)\s+(?P<rate>\d+)$", re.I)


def parse_infostring(data: str) -> dict[str, str]:
    if not data.startswith("\\"):
        data = "\\" + data
    return {k: v for k, v in RE_INFOSTRING.findall(data)}


RE_NEXTMAP = re.compile(r"(?:^|;)\s*(?:(?P<vstr>vstr\s+(?P<var>[\w.]+))|(?:map|devmap)\s+(?P<map>[\w.-]+))", re.I)


def team_from(value) -> Team:
    v = str(value).strip().lower()
    return {"1": Team.RED, "red": Team.RED, "2": Team.BLUE, "blue": Team.BLUE,
            "3": Team.SPEC, "spectator": Team.SPEC, "0": Team.FREE, "free": Team.FREE}.get(v, Team.UNKNOWN)


class Quake3Game(Game):
    """Quake 3 engine defaults. Subclasses fill ``self._handlers`` and ``gametypes``."""

    #: g_gametype number -> short name
    gametypes: dict[str, str] = {}

    def __init__(self, bot):
        super().__init__(bot)
        # log action (lower case, without colon) -> handler(data)
        self._handlers: dict[str, object] = {}

    # ================================================================== RCON
    async def write(self, command: str, **kw) -> str:
        return await self.bot.rcon.send(command, **kw)

    async def say(self, text: str):
        for line in self._lines(text):
            await self.write(f"say {line}", want_reply=False)

    async def tell(self, cid, text: str):
        for line in self._lines(text):
            await self.write(f"tell {cid} {line}", want_reply=False)

    async def kick(self, cid, reason: str = ""):
        await self.write(f"clientkick {cid}")

    async def notice(self, text: str):
        """Plain text sent as console command: the game prints it to all players (top left).
        It always starts with a colour code, so it can never be read as a command."""
        text = sanitize_rcon(text).strip()
        if not text:
            return
        if not text.startswith("^"):
            text = "^7" + text
        await self.write(text[:self.line_length * 2], want_reply=False)

    async def get_cvar(self, name: str) -> str | None:
        data = await self.write(name)
        m = RE_CVAR.search(data)
        if m and m.group("cvar").lower() == name.lower():
            return m.group("value")
        log.debug("get_cvar(%s): unexpected reply %r", name, data[:200])
        return None

    async def get_cvars(self, prefix: str) -> dict[str, str]:
        """All cvars starting with ``prefix`` in one request ('cvarlist <prefix>'), names in lower case."""
        data = await self.write(f"cvarlist {prefix}")
        out: dict[str, str] = {}
        for line in data.splitlines():
            m = RE_CVARLIST_LINE.search(line)
            if m and m.group("cvar").lower().startswith(prefix.lower()):
                out[m.group("cvar").lower()] = m.group("value")
        if not out:
            log.debug("get_cvars(%s): unexpected reply %r", prefix, data[:200])
        return out

    async def set_cvar(self, name: str, value):
        await self.write(f'set {name} "{sanitize_rcon(str(value))}"')

    async def get_status(self) -> dict[str, dict]:
        """Parse the 'status' command: slot -> {name, score, ping, ip}."""
        out: dict[str, dict] = {}
        data = await self.write("status")
        for line in data.splitlines():
            m = RE_STATUS_LINE.match(line)
            if not m or m.group("ping") == "ZMBI":
                continue
            d = m.groupdict()
            d["ip"] = d["ip"].split(":")[0]
            d["ping"] = 999 if d["ping"] == "CNCT" else int(d["ping"])
            d["team"] = Team.UNKNOWN
            out[d["slot"]] = d
        return out

    async def get_players(self) -> dict[str, dict]:
        return await self.get_status()

    async def get_pings(self) -> dict[str, int]:
        return {cid: p["ping"] for cid, p in (await self.get_status()).items()}

    async def dumpuser(self, cid) -> dict[str, str] | None:
        data = await self.write(f"dumpuser {cid}")
        lines = data.splitlines()
        if not lines or lines[0].strip() != "userinfo":
            return None
        info: dict[str, str] = {}
        for line in lines[2:]:
            if line.strip():
                info[line[:20].strip()] = line[20:].strip()
        return info

    async def get_maps(self, refresh: bool = False) -> list[str]:
        if self._maps_cache is not None and not refresh:
            return self._maps_cache
        data = await self.write("fdir *.bsp", timeout=5)
        maps = []
        for line in data.splitlines():
            m = re.match(r"^maps/(?P<map>.+)\.bsp$", line.strip(), re.I)
            if m:
                maps.append(m.group("map"))
        self._maps_cache = sorted(set(maps))
        return self._maps_cache

    async def force_team(self, cid, team: str):
        """Quake 3 'forceteam <slot> <red|blue|spectator|free>'."""
        await self.write(f"forceteam {cid} {team}")

    async def change_map(self, mapname: str):
        await self.write(f"map {sanitize_rcon(mapname)}", want_reply=False)

    async def cycle_map(self):
        await self.write("vstr nextmap", want_reply=False)

    async def get_next_map(self) -> str | None:
        nm = strip_colors(await self.get_cvar("g_nextmap") or "").strip()
        return nm or None

    async def next_map_from_vstr(self, var: str = "nextmap", depth: int = 6) -> str | None:
        """Follow a classic Quake 3 map rotation ('set nextmap "vstr m2"', 'set m2 "map x; set nextmap vstr m3"')
        and return the map that 'vstr nextmap' would load."""
        for _ in range(depth):
            value = await self.get_cvar(var)
            if not value:
                return None
            m = RE_NEXTMAP.search(strip_colors(value))
            if not m:
                return None
            if m.group("map"):
                return m.group("map")
            var = m.group("var")
        return None

    # ================================================================== startup
    async def startup(self):
        hostname = await self.get_cvar("sv_hostname")
        if hostname is None:
            log.error("No RCON reply from the server - check password/IP/port. The bot keeps running.")
        else:
            self.state.cvars["sv_hostname"] = hostname
            log.info("Connected to server: %s", strip_colors(hostname))
        gt = await self.get_cvar("g_gametype")
        if gt is not None:
            self.state.game_type = self.gametypes.get(gt.strip(), gt.strip())
        mapname = await self.get_cvar("mapname")
        if mapname:
            self.state.map_name = mapname.strip()
        await self.sync_players(initial=True)

    async def sync_players(self, initial: bool = False):
        """Pick up players that are already connected (via dumpuser) and drop those that left."""
        players = await self.get_players()
        if not players and not initial:
            return  # no reply - better not remove anyone
        for cid, p in players.items():
            client = self.bot.clients.by_cid(cid)
            if client is None:
                info = await self.dumpuser(cid)
                if info:
                    await self.on_userinfo(cid, info)
                    client = self.bot.clients.by_cid(cid)
            if client is not None:
                self.update_from_players(client, p)
        for client in list(self.bot.clients):
            if client.cid not in players and players:
                log.info("Sync: %s is no longer on the server", client)
                await self._disconnect(client.cid)

    def update_from_players(self, client, info: dict):
        """Hook: copy extra data from get_players() onto a client."""
        if info.get("team") not in (None, Team.UNKNOWN):
            client.team = info["team"]

    async def on_userinfo(self, cid: str, info: dict[str, str]):
        """Hook: create/update a client from a userinfo dict. Implemented by the game."""
        raise NotImplementedError

    async def upsert_client(self, cid: str, *, name: str, guid: str = "", ip: str = "",
                            team: Team | None = None, bot_player: bool = False) -> Client | None:
        """Generic Quake 3 client handling: update the client on ``cid`` or create it.

        A different GUID on a known slot means the old player left. Without a GUID the IP is used
        (``IP:1.2.3.4``), bots get ``BOT:<NAME>``. Returns the client or None if it cannot be created.
        """
        name = (name or "").replace(" ", "") or "UnnamedPlayer"
        guid = (guid or "").strip().upper()
        ip = (ip or "").split(":")[0]
        if ip in ("loopback", "localhost"):
            ip = "127.0.0.1"
        if bot_player:
            ip = "0.0.0.0"
            guid = "BOT:" + strip_colors(name).upper()
        client = self.bot.clients.by_cid(cid)
        if client is not None:
            if guid and client.guid and guid != client.guid and not client.is_bot \
                    and not client.guid.startswith("IP:"):
                log.info("Slot %s: new GUID, previous player gone", cid)
                await self._disconnect(cid)
                client = None
            else:
                if name != client.exact_name:
                    await self.bot.rename_client(client, name)
                if ip and ip != "bot":
                    client.ip = ip
                if team is not None and team != client.team:
                    old, client.team = client.team, team
                    self._q(E.CLIENT_TEAM_CHANGE, client=client, data=team, extra={"old": old})
                return client
        if ip == "bot":
            ip = ""
        if not guid:
            if not ip:
                log.debug("Slot %s: neither GUID nor IP yet - waiting for more userinfo", cid)
                return None
            guid = f"IP:{ip}"
        client = Client(self.bot, cid, guid=guid, name=name, ip=ip, bot_player=bot_player)
        if team is not None:
            client.team = team
        self.bot.clients.add(client)
        self._q(E.CLIENT_CONNECT, client=client)
        await self.bot.auth_client(client)
        return client

    def speaker_and_text(self, data: str) -> tuple[Client | None, str]:
        """Find the speaker of a chat line. Accepts 'Name: text', '<cid> Name: text' and '<cid> text'."""
        m = re.match(r"^(?P<cid>\d+):?\s+(?P<rest>.*)$", data)
        if m:
            client = self.bot.clients.by_cid(m["cid"])
            if client is not None:
                rest = m["rest"]
                for n in (client.exact_name, client.name):
                    if rest.startswith(n + ":"):
                        return client, rest[len(n) + 1:].strip()
                if not self.bot.clients.by_name_exact(data.partition(":")[0]):
                    return client, rest.strip()
        name, sep, text = data.partition(":")
        if sep:
            client = self.bot.clients.by_name_exact(name.strip())
            if client is not None:
                return client, text.strip()
        return None, data

    # ================================================================== log
    def parse_special(self, line: str) -> bool:
        """Hook for lines that do not follow "Action: data". Return True if handled."""
        return False

    async def parse_line(self, raw: str):
        line = RE_TIME.sub("", raw, count=1).strip()
        if not line or line.startswith("---"):
            return
        if self.parse_special(line):
            return
        if ":" not in line:
            return
        action, _, data = line.partition(":")
        action = action.strip().lower()
        if " " in action:
            return
        handler = self._handlers.get(action)
        if handler is None:
            return
        try:
            r = handler(data.strip())
            if hasattr(r, "__await__"):
                await r
        except Exception:
            log.exception("Error while processing: %s", line)
