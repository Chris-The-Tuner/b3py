"""Pingwatch: warns/kicks players with a constantly high ping or connection interrupted (999)."""
from __future__ import annotations

from ..plugin import Plugin


class PingwatchPlugin(Plugin):
    name = "pingwatch"

    def on_load(self):
        c = self.config
        self.interval = max(5, c.getint("settings", "interval", 30))
        self.max_ping = c.getint("settings", "max_ping", 250)
        self.strikes = c.getint("settings", "max_strikes", 3)
        self.ignore_level = c.getlevel("settings", "ignore_level", 20)
        self.ci_kick = c.getbool("settings", "kick_ci", True)
        self.register_commands_from_config()

    async def on_startup(self):
        self.every(self.interval, self.check)

    async def check(self):
        pings = await self.bot.game.get_pings()
        for cid, ping in pings.items():
            c = self.bot.clients.by_cid(cid)
            if not c or c.is_bot or c.max_level >= self.ignore_level:
                continue
            c.data["ping"] = ping
            if ping >= 999 and self.ci_kick:
                n = c.var("pingwatch", "ci", 0) + 1
                c.set_var("pingwatch", "ci", n)
                if n >= 2:
                    await self.bot.kick(c, "^7connection interrupted", None, keyword="ci")
                continue
            c.set_var("pingwatch", "ci", 0)
            if ping > self.max_ping:
                n = c.var("pingwatch", "strikes", 0) + 1
                c.set_var("pingwatch", "strikes", n)
                if n >= self.strikes:
                    await self.bot.kick(c, f"^7ping too high ({ping})", None, keyword="ping")
                else:
                    await c.message(f"^1Your ping is too high ^7({ping} > {self.max_ping}). "
                                    f"Warning {n}/{self.strikes}")
            else:
                c.set_var("pingwatch", "strikes", 0)

    async def cmd_ci(self, data, client, cmd):
        """<player> - kick a player with connection interrupted (ping 999)"""
        t = await self.plugin("admin").find_target(client, data, cmd.reply) if data else None
        if not t:
            return
        pings = await self.bot.game.get_pings()
        if pings.get(t.cid, 0) >= 500:
            await self.bot.kick(t, "^7connection interrupted", client, keyword="ci")
        else:
            await cmd.reply(f"^7{t.exact_name}^7 has a ping of {pings.get(t.cid, '?')}, not CI")

    async def cmd_ping(self, data, client, cmd):
        """[<player>] - show a player's ping"""
        pings = await self.bot.game.get_pings()
        if data:
            t = await self.plugin("admin").find_target(client, data, cmd.reply)
            if t:
                await cmd.reply(f"^7{t.exact_name}^7 ping: ^3{pings.get(t.cid, '?')}")
            return
        text = ", ".join(f"{c.name}: {pings.get(c.cid, '?')}" for c in self.bot.clients)
        await cmd.reply(f"^7{text}" if text else "^7No players")


PLUGIN = PingwatchPlugin
