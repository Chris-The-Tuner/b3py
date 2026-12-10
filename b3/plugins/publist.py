"""Publist: regularly reports the bot to the b3py master (like the original publist plugin).

Only the server address, server name, b3py version and parser are sent. On shutdown the bot signs off.
"""
from __future__ import annotations

import asyncio
import json
import time
import urllib.error
import urllib.request

from .. import __version__
from ..events import EventType as E
from ..plugin import Plugin

DEFAULT_URL = "https://b3master.pro-gameservers.net/api/heartbeat.php"


class PublistPlugin(Plugin):
    name = "publist"

    def on_load(self):
        c = self.config
        self.url = c.getstr("settings", "url", DEFAULT_URL).strip() or DEFAULT_URL
        self.interval = max(60.0, c.getduration("settings", "interval", "5m") * 60)  # seconds
        self.last_result = "not sent yet"
        self.last_time = 0.0
        self.register_event(E.STOP, self.on_stop_event)
        self.register_commands_from_config()

    async def on_startup(self):
        self.every(self.interval, self.heartbeat, initial_delay=15)

    def payload(self, action: str) -> dict:
        cfg = self.bot.config
        return {
            "action": action,
            "ip": cfg.getstr("server", "public_ip", ""),
            "port": cfg.getint("server", "port", 27960),
            "hostname": self.bot.state.cvars.get("sv_hostname", ""),
            "b3_version": __version__,
            "parser": self.bot.game.name,
        }

    def _post(self, data: dict) -> str:
        req = urllib.request.Request(self.url, data=json.dumps(data).encode("utf-8"), method="POST", headers={
            "Content-Type": "application/json",
            "User-Agent": f"b3py/{__version__} (+publist)",
        })
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                text = r.read(4096).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            text = e.read(4096).decode("utf-8", "replace")
        try:
            j = json.loads(text)
            return "ok" if j.get("ok") else f"rejected: {j.get('error', text)}"
        except ValueError:
            return f"unexpected answer: {text[:80]}"

    async def send(self, action: str) -> str:
        try:
            result = await asyncio.to_thread(self._post, self.payload(action))
        except Exception as e:  # network errors must not disturb the bot
            result = f"error: {e}"
        self.last_result, self.last_time = result, time.time()
        (self.log.debug if result == "ok" else self.log.warning)("Master %s: %s", action, result)
        return result

    async def heartbeat(self):
        await self.send("update")

    async def on_stop_event(self, event):
        await self.send("shutdown")

    async def cmd_publist(self, data, client, cmd):
        """[now] - show master server status (or send a heartbeat now)"""
        if data.strip().lower() == "now":
            await self.send("update")
        ago = f" ({int(time.time() - self.last_time)}s ago)" if self.last_time else ""
        await client.message(f"^7Master: {self.url.split('/')[2]} - {self.last_result}{ago}")


PLUGIN = PublistPlugin
