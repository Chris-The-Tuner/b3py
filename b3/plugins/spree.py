"""Spree: killing/losing spree messages."""
from __future__ import annotations

from string import Template

from ..events import EventType as E
from ..plugin import Plugin


class SpreePlugin(Plugin):
    name = "spree"

    def on_load(self):
        c = self.config
        self.kill_msgs = self._read(c.section("killing_spree"))
        self.lose_msgs = self._read(c.section("losing_spree"))
        self.reset_on_map = c.getbool("settings", "reset_spree", True)
        self.register_event(E.CLIENT_KILL, self.on_kill)
        self.register_event(E.CLIENT_KILL_TEAM, self.on_other_death)
        self.register_event(E.CLIENT_SUICIDE, self.on_other_death)
        self.register_event(E.GAME_ROUND_START, self.on_map)
        self.register_commands_from_config()

    @staticmethod
    def _read(section: dict) -> dict[int, tuple[str, str]]:
        """{"5": {"start": "...", "end": "..."}} or the old form {"5": "start # end"}"""
        out = {}
        for key, val in section.items():
            if not str(key).isdigit():
                continue
            if isinstance(val, dict):
                out[int(key)] = (str(val.get("start", "")).strip(), str(val.get("end", "")).strip())
            else:
                start, _, end = str(val).partition("#")
                out[int(key)] = (start.strip(), end.strip())
        return out

    @staticmethod
    def t(text, **kw):
        return Template(text).safe_substitute(**kw)

    async def on_kill(self, event):
        killer, victim = event.client, event.target
        # Killer
        kills = killer.var("spree", "kills", 0) + 1
        killer.set_var("spree", "kills", kills)
        deaths = killer.var("spree", "deaths", 0)
        killer.set_var("spree", "deaths", 0)
        reached_lose = [k for k in self.lose_msgs if k <= deaths]
        if reached_lose:
            end = self.lose_msgs[max(reached_lose)][1]
            if end:
                await self.bot.game.say(self.t(end, player=killer.exact_name, victim=victim.exact_name))
        if kills in self.kill_msgs and self.kill_msgs[kills][0]:
            await self.bot.game.say(self.t(self.kill_msgs[kills][0], player=killer.exact_name,
                                           victim=victim.exact_name, kills=kills))
        await self._victim(victim, killer)

    async def on_other_death(self, event):
        await self._victim(event.target, None)

    async def _victim(self, victim, killer):
        kills = victim.var("spree", "kills", 0)
        victim.set_var("spree", "kills", 0)
        deaths = victim.var("spree", "deaths", 0) + 1
        victim.set_var("spree", "deaths", deaths)
        reached = [k for k in self.kill_msgs if k <= kills]
        if reached and killer is not None:
            end = self.kill_msgs[max(reached)][1]
            if end:
                await self.bot.game.say(self.t(end, player=killer.exact_name, victim=victim.exact_name,
                                               kills=kills))
        if deaths in self.lose_msgs and self.lose_msgs[deaths][0]:
            await self.bot.game.say(self.t(self.lose_msgs[deaths][0], player=victim.exact_name, deaths=deaths))

    async def on_map(self, event):
        if self.reset_on_map and event.extra.get("new_map"):
            for c in self.bot.clients:
                c.set_var("spree", "kills", 0)
                c.set_var("spree", "deaths", 0)

    async def cmd_spree(self, data, client, cmd):
        """- show your current spree"""
        k, d = client.var("spree", "kills", 0), client.var("spree", "deaths", 0)
        if k:
            await cmd.reply(f"^7{client.exact_name}^7 is on a ^2{k}^7 kill spree")
        elif d:
            await cmd.reply(f"^7{client.exact_name}^7 died ^1{d}^7 times in a row")
        else:
            await cmd.reply(f"^7{client.exact_name}^7 is not on a spree")


PLUGIN = SpreePlugin
