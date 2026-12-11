"""Base class for game parsers.

A parser does two jobs:

* it turns lines of the game log into events (``parse_line``), and
* it controls the game server (``say``, ``kick``, ``get_players`` ...), usually via RCON.

Plugins only talk to the methods defined here, so every parser has to implement them.
Methods a game cannot support raise ``NotImplementedError``; plugins that need such a
feature declare the games they work with (``Plugin.games``).
"""
from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING

from ..clients import Client
from ..events import Event
from ..functions import fuzzy_best, sanitize_rcon, wrap_text

if TYPE_CHECKING:
    from ..bot import Bot

log = logging.getLogger("b3.game")


class GameState:
    """What the bot knows about the running game."""

    def __init__(self, team_game_types: set[str] | None = None):
        self.map_name = ""
        self.game_type = ""
        self.mod_name = ""
        self.timelimit = ""
        self.fraglimit = ""
        self.capturelimit = ""
        self.rounds = 0
        self.map_start = time.time()
        self.round_start = time.time()
        self.cvars: dict[str, str] = {}
        self.team_game_types = team_game_types or set()

    @property
    def is_team_game(self) -> bool:
        return self.game_type in self.team_game_types


class Game:
    """Interface every parser implements."""

    #: parser key used in b3.json ("parser": "...")
    name: str = ""
    #: human readable game name
    label: str = ""
    #: game types (short names) that are played in teams
    team_game_types: set[str] = set()
    #: prefixes tried when searching map names ("abbey" -> "ut4_abbey")
    map_prefixes: tuple[str, ...] = ()
    #: chat line length if server.line_length is not set
    default_line_length: int = 90

    def __init__(self, bot: "Bot"):
        self.bot = bot
        self.state = GameState(set(self.team_game_types))
        self.line_length = bot.config.getint("server", "line_length", 0) or self.default_line_length
        self.msg_prefix = bot.config.getstr("b3", "bot_prefix", "^0(^2b3^0)^7:")
        self._maps_cache: list[str] | None = None

    # ================================================================== output (must be implemented)
    async def write(self, command: str, **kw) -> str:
        """Send a raw console command and return the reply."""
        raise NotImplementedError

    async def say(self, text: str):
        raise NotImplementedError

    async def tell(self, cid, text: str):
        raise NotImplementedError

    async def kick(self, cid, reason: str = ""):
        raise NotImplementedError

    async def get_players(self) -> dict[str, dict]:
        """slot -> {"name", "team", "ping", "ip", ...} of everyone on the server."""
        raise NotImplementedError

    async def startup(self):
        """Called once after the RCON connection is up: read the state and sync players."""
        raise NotImplementedError

    async def parse_line(self, raw: str):
        """Turn one log line into events."""
        raise NotImplementedError

    # ================================================================== output (optional)
    async def bigtext(self, text: str):
        """Big centered message; falls back to a normal chat message."""
        await self.say(text)

    async def notice(self, text: str):
        """Short message in the notification area (top left), without the bot prefix;
        falls back to a normal chat message."""
        await self.say(text)

    async def get_cvar(self, name: str) -> str | None:
        return None

    async def set_cvar(self, name: str, value):
        raise NotImplementedError

    async def get_pings(self) -> dict[str, int]:
        players = await self.get_players()
        out = {}
        for cid, p in players.items():
            try:
                out[cid] = int(p.get("ping", 0))
            except (TypeError, ValueError):
                out[cid] = 999
        return out

    async def get_maps(self, refresh: bool = False) -> list[str]:
        return []

    async def find_map(self, name: str) -> list[str]:
        maps = await self.get_maps()
        if not maps:
            return [name]
        hits = fuzzy_best(name, maps)
        for prefix in self.map_prefixes:
            if hits:
                break
            hits = fuzzy_best(prefix + name, maps)
        return hits

    async def change_map(self, mapname: str):
        raise NotImplementedError

    async def cycle_map(self):
        raise NotImplementedError

    async def get_next_map(self) -> str | None:
        return None

    async def force_team(self, cid, team: str):
        raise NotImplementedError

    async def sync_players(self, initial: bool = False):
        """Bring the client list in line with the server (default: drop players that are gone)."""
        players = await self.get_players()
        if not players and not initial:
            return
        for client in list(self.bot.clients):
            if client.cid not in players and players:
                log.info("Sync: %s is no longer on the server", client)
                await self._disconnect(client.cid)

    # ================================================================== helpers for parsers
    def _lines(self, text: str, prefix: bool = True) -> list[str]:
        """Sanitize, prefix and wrap a chat message."""
        text = sanitize_rcon(text)
        if prefix and self.msg_prefix:
            text = f"{self.msg_prefix} {text}"
        return wrap_text(text, self.line_length)

    def _q(self, etype, **kw):
        self.bot.events.queue(Event(etype, **kw))

    def _client(self, cid) -> Client | None:
        return self.bot.clients.by_cid(cid)

    async def _disconnect(self, cid):
        client = self.bot.clients.remove(cid)
        if client:
            client.save()
            from ..events import EventType as E
            self._q(E.CLIENT_DISCONNECT, client=client, data=cid)
