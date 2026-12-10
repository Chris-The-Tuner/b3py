"""Player objects and management of the occupied slots."""
from __future__ import annotations

import logging
import time
from enum import IntEnum
from typing import TYPE_CHECKING, Any

from .config import group_by_level
from .functions import clean_name, strip_colors

if TYPE_CHECKING:
    from .bot import Bot

log = logging.getLogger("b3.clients")


class Team(IntEnum):
    UNKNOWN = -1
    FREE = 0
    RED = 1
    BLUE = 2
    SPEC = 3

    @property
    def label(self) -> str:
        return {Team.UNKNOWN: "unknown", Team.FREE: "free", Team.RED: "red",
                Team.BLUE: "blue", Team.SPEC: "spectator"}[self]


class Client:
    def __init__(self, bot: "Bot", cid: str, *, guid: str, name: str, ip: str = "",
                 auth: str = "", bot_player: bool = False):
        self.bot = bot
        self.cid = str(cid)
        self.guid = guid
        self.auth = auth or ""            # FrozenSand account (authl)
        self.ip = ip
        self._name = name
        self.is_bot = bot_player
        self.team = Team.UNKNOWN
        self.connected = True
        self.authed = False
        self.joined = False
        self.time_connect = time.time()
        # from the database
        self.id: int = 0
        self.group_level = 0
        self.mask_level = 0
        self.greeting = ""
        self.connections = 0
        self.time_add = 0
        self.last_visit = 0
        # storage for plugins
        self.vars: dict[str, dict[str, Any]] = {}
        self.data: dict[str, Any] = {}

    # ------------------------------------------------------------ properties
    @property
    def name(self) -> str:
        return strip_colors(self._name)

    @property
    def exact_name(self) -> str:
        return self._name

    @property
    def max_level(self) -> int:
        return self.group_level

    @property
    def masked_level(self) -> int:
        return self.mask_level if self.mask_level else self.group_level

    @property
    def group_name(self) -> str:
        return group_by_level(self.group_level)[2]

    @property
    def masked_group_name(self) -> str:
        return group_by_level(self.masked_level)[2]

    def var(self, plugin: str, key: str, default=None):
        return self.vars.setdefault(plugin, {}).setdefault(key, default)

    def set_var(self, plugin: str, key: str, value):
        self.vars.setdefault(plugin, {})[key] = value

    def __repr__(self):
        return f"<Client cid={self.cid} id={self.id} name={self.name!r} lvl={self.group_level}>"

    # ------------------------------------------------------------ actions
    async def message(self, text: str):
        await self.bot.game.tell(self.cid, text)

    def set_name(self, new_name: str):
        self._name = new_name

    def save(self):
        if self.id:
            self.bot.storage.save_client(self)


class ClientManager:
    """Holds the currently connected players, keyed by slot number (cid)."""

    def __init__(self, bot: "Bot"):
        self.bot = bot
        self._clients: dict[str, Client] = {}

    def __iter__(self):
        return iter(list(self._clients.values()))

    def __len__(self):
        return len(self._clients)

    def list(self, include_bots: bool = True) -> list[Client]:
        return [c for c in self._clients.values() if include_bots or not c.is_bot]

    def by_cid(self, cid) -> Client | None:
        return self._clients.get(str(cid))

    def by_db_id(self, client_id: int) -> Client | None:
        for c in self._clients.values():
            if c.id == client_id:
                return c
        return None

    def add(self, client: Client):
        self._clients[client.cid] = client

    def remove(self, cid) -> Client | None:
        c = self._clients.pop(str(cid), None)
        if c:
            c.connected = False
        return c

    def by_name_exact(self, name: str) -> Client | None:
        n = clean_name(name)
        for c in self._clients.values():
            if clean_name(c.exact_name) == n:
                return c
        return None

    def by_level(self, min_level: int, masked: bool = True) -> list[Client]:
        return [c for c in self._clients.values()
                if (c.masked_level if masked else c.group_level) >= min_level]

    def by_team(self, team: Team) -> list[Client]:
        return [c for c in self._clients.values() if c.team == team]

    def find(self, handle: str) -> list[Client]:
        """Find players like B3's getByMagic.

        - slot number: '3'
        - database id: '@12'
        - exact name, otherwise partial name (colors stripped, case-insensitive)
        """
        handle = handle.strip()
        if not handle:
            return []
        if handle.isdigit():
            c = self.by_cid(handle)
            return [c] if c else []
        if handle.startswith("@") and handle[1:].isdigit():
            c = self.by_db_id(int(handle[1:]))
            return [c] if c else []
        exact = self.by_name_exact(handle)
        if exact:
            return [exact]
        needle = clean_name(handle)
        return [c for c in self._clients.values() if needle in clean_name(c.exact_name)]
