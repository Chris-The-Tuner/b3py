"""Spamcontrol: punishes too many chat messages in a short time."""
from __future__ import annotations

import time

from ..events import EventType as E
from ..plugin import Plugin


class SpamcontrolPlugin(Plugin):
    name = "spamcontrol"
    requires = ("admin",)

    def on_load(self):
        c = self.config
        self.max_points = c.getint("settings", "max_spamins", 10)
        self.falloff_rate = max(0.1, c.getfloat("settings", "falloff_rate", 6.5))
        self.mod_level = c.getlevel("settings", "mod_level", 20)
        self.repeat_points = c.getint("settings", "repeat_points", 2)
        self.radio_points = c.getint("settings", "radio_points", 1)
        self.keyword = c.get("settings", "warn_keyword", "spam") or "spam"
        for ev in (E.CLIENT_SAY, E.CLIENT_TEAM_SAY):
            self.register_event(ev, self.on_say)
        if c.getbool("settings", "count_radio", True):
            self.register_event(E.CLIENT_RADIO, self.on_radio)
        self.register_commands_from_config()

    def _add(self, client, points: int) -> int:
        now = time.time()
        last = client.var("spamcontrol", "last", now)
        current = client.var("spamcontrol", "points", 0)
        current = max(0.0, current - (now - last) / self.falloff_rate)
        current += points
        client.set_var("spamcontrol", "points", current)
        client.set_var("spamcontrol", "last", now)
        return current

    async def _check(self, client, points):
        if client.max_level >= self.mod_level:
            return
        current = self._add(client, points)
        if current >= self.max_points:
            client.set_var("spamcontrol", "points", current / 2)
            await self.plugin("admin").warn(client, self.keyword, None)
        elif current >= self.max_points * 0.75:
            await client.message("^7Do not spam, shut-up!")

    async def on_say(self, event):
        client, text = event.client, (event.data or "").strip()
        points = 1
        if text and text == client.var("spamcontrol", "last_text", None):
            points += self.repeat_points
        client.set_var("spamcontrol", "last_text", text)
        if len(text) > 70:
            points += 1
        await self._check(client, points)

    async def on_radio(self, event):
        await self._check(event.client, self.radio_points)

    async def cmd_spamins(self, data, client, cmd):
        """[<player>] - show spam points of a player"""
        t = client
        if data:
            t = await self.plugin("admin").find_target(client, data, cmd.reply)
            if not t:
                return
        now = time.time()
        pts = max(0.0, t.var("spamcontrol", "points", 0) -
                  (now - t.var("spamcontrol", "last", now)) / self.falloff_rate)
        await cmd.reply(f"^7{t.exact_name}^7 has ^3{pts:.1f}^7 spamins (max {self.max_points})")


PLUGIN = SpamcontrolPlugin
