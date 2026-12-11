"""Geolocation: country of each player from the free DB-IP database, !locate.

The database is not part of the repository: the plugin downloads it on the first start and then
every ``update_interval`` (DB-IP publishes a new one each month) into ``data/geoip/``.
Data: "IP Geolocation by DB-IP" (https://db-ip.com), CC BY 4.0.

Every client gets ``client.data["country_code"]`` and ``client.data["country"]``; the welcome
plugin uses them for $country / $country_code.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

from ..countries import country_name
from ..events import EventType as E
from ..geoip import DEFAULT_URL, GeoIP
from ..plugin import Plugin


class GeolocationPlugin(Plugin):
    name = "geolocation"
    requires = ("admin",)

    def on_load(self):
        c = self.config
        path = c.getstr("settings", "database", "") or "../data/geoip/dbip-country.dat"
        self.db = GeoIP(self.bot.path(path), url=c.getstr("settings", "url", DEFAULT_URL))
        self.update_days = max(1.0, c.getduration("settings", "update_interval", "30d") / 1440)
        self.msg_locate = c.getstr("messages", "locate", "^7$name^7 is connecting from ^3$country")
        self.msg_unknown = c.getstr("messages", "unknown", "^7Country of $name^7 is unknown")
        self.register_event(E.CLIENT_CONNECT, self.on_connect)
        self.register_commands_from_config()
        self._updating: asyncio.Task | None = None

    async def on_startup(self):
        await asyncio.to_thread(self.db.load)
        self._tag_all()
        # check once a day whether the database is due; the first check runs right away
        self.every(86400, self.maybe_update, initial_delay=1)

    async def maybe_update(self):
        age = self.db.age_days()
        if self.db.loaded and age is not None and age < self.update_days:
            return
        if self._updating and not self._updating.done():
            return
        self.log.info("Downloading the GeoIP database (DB-IP Country Lite) ...")
        self._updating = asyncio.ensure_future(asyncio.to_thread(self.db.update))
        if await self._updating:
            self._tag_all(force=True)

    # ---------------------------------------------------------------- lookups
    def country_code(self, client) -> str | None:
        return self.db.country_code(client.ip) if client and client.ip else None

    def tag(self, client, force: bool = False):
        if client.is_bot or (not force and client.data.get("country_code")):
            return
        cc = self.country_code(client)
        if cc:
            client.data["country_code"] = cc
            client.data["country"] = country_name(cc)

    def _tag_all(self, force: bool = False):
        for client in self.bot.clients:
            self.tag(client, force)

    def on_connect(self, event):
        if event.client:
            self.tag(event.client)

    # ---------------------------------------------------------------- commands
    async def cmd_locate(self, data, client, cmd):
        """<player> - show the country a player is connecting from"""
        if not data:
            await cmd.usage()
            return
        t = await self.plugin("admin").find_target(client, data, cmd.reply)
        if not t:
            return
        self.tag(t)
        country = t.data.get("country")
        if not self.db.loaded:
            await cmd.reply("^7The GeoIP database is not loaded yet")
        elif country:
            await cmd.reply(self.msg_locate.replace("$name", t.exact_name).replace("$country", country)
                            .replace("$country_code", t.data["country_code"]))
        else:
            await cmd.reply(self.msg_unknown.replace("$name", t.exact_name))


PLUGIN = GeolocationPlugin
