"""Deathmsg: funny chat messages for unusual deaths (drowning, falling, goomba stomps, telefrags, ...).

Messages are configured per means of death (the last word of the Kill: log line, e.g. MOD_WATER
or UT_MOD_GOOMBA). One message is picked at random. Placeholders: $victim, $killer.
"""
from __future__ import annotations

import random
import time
from string import Template

from ..events import EventType as E
from ..plugin import Plugin


class DeathmsgPlugin(Plugin):
    name = "deathmsg"
    games = ("iourt43",)

    def on_load(self):
        c = self.config
        self.chance = max(0, min(100, c.getint("settings", "chance", 100)))
        self.cooldown = c.getfloat("settings", "cooldown", 5.0)
        self.output = c.getstr("settings", "output", "say").lower()
        self.active = c.getbool("settings", "enabled", True)
        self.messages: dict[str, list[str]] = {}
        for cause, texts in c.section("messages").items():
            if isinstance(texts, str):
                texts = [texts]
            texts = [str(t) for t in texts if str(t).strip()]
            if texts:
                self.messages[str(cause).upper()] = texts
        self._last = 0.0
        self.register_event(E.CLIENT_SUICIDE, self.on_death)
        self.register_event(E.CLIENT_KILL, self.on_death)
        self.register_event(E.CLIENT_KILL_TEAM, self.on_death)
        self.register_event(E.CLIENT_DEATH_WORLD, self.on_world_death)
        self.register_commands_from_config()

    def pick(self, cause: str) -> str | None:
        texts = self.messages.get(cause.upper())
        return random.choice(texts) if texts else None

    async def announce(self, cause: str, victim, killer):
        if not self.active or not cause:
            return
        text = self.pick(cause)
        if text is None:
            return
        now = time.monotonic()
        if now - self._last < self.cooldown or random.randint(1, 100) > self.chance:
            return
        self._last = now
        text = Template(text).safe_substitute(
            victim=f"{victim.exact_name}^7",
            killer=f"{killer.exact_name}^7" if killer else "someone")
        if self.output == "bigtext":
            await self.bot.game.bigtext(text)
        else:
            await self.bot.game.say(text)

    async def on_death(self, event):
        data = event.data or {}
        killer = None if event.type == E.CLIENT_SUICIDE else event.client
        await self.announce(data.get("weapon_name", ""), event.target, killer)

    async def on_world_death(self, event):
        data = event.data or {}
        await self.announce(data.get("weapon_name", ""), event.client, event.target)

    async def cmd_deathmsg(self, data, client, cmd):
        """[on|off] - show or toggle funny death messages"""
        v = data.strip().lower()
        if v in ("on", "off"):
            self.active = v == "on"
        await cmd.reply(f"^7Death messages are {'^2on' if self.active else '^1off'}")


PLUGIN = DeathmsgPlugin
