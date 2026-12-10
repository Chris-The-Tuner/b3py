"""TK: count team kills/team damage, forgive (!forgive) and punish."""
from __future__ import annotations

from ..events import EventType as E
from ..plugin import Plugin


class TkPlugin(Plugin):
    name = "tk"
    requires = ("admin",)

    def on_load(self):
        c = self.config
        self.max_level = c.getlevel("settings", "max_level", 40)
        self.kill_points = c.getint("settings", "kill_points", 100)
        self.damage_multiplier = c.getfloat("settings", "damage_multiplier", 1.0)
        self.warn_points = c.getint("settings", "warn_points", 200)
        self.ban_points = c.getint("settings", "ban_points", 400)
        self.ban_duration = c.getduration("settings", "ban_duration", "1h")
        self.round_decay = c.getfloat("settings", "round_decay", 0.5)
        self.announce = c.getbool("settings", "announce", True)
        self.gametypes = set(c.getlist("settings", "gametypes",
                                       ["tdm", "ts", "ftl", "cah", "ctf", "bm", "freeze"]))
        self.register_event(E.CLIENT_KILL_TEAM, self.on_teamkill)
        self.register_event(E.CLIENT_DAMAGE_TEAM, self.on_teamdamage)
        self.register_event(E.GAME_ROUND_START, self.on_round)
        self.register_event(E.CLIENT_DISCONNECT, self.on_disconnect)
        self.register_commands_from_config()

    # storage: attacker.vars['tk']['grudges'] = {victim_cid: points}
    def _grudges(self, attacker) -> dict[str, float]:
        return attacker.var("tk", "grudges", {})

    def points(self, attacker) -> float:
        return sum(self._grudges(attacker).values())

    def _active(self) -> bool:
        return self.bot.state.game_type in self.gametypes

    async def _add(self, attacker, victim, points: float, kill: bool):
        if not self._active() or attacker.max_level >= self.max_level or attacker is victim:
            return
        g = self._grudges(attacker)
        g[victim.cid] = g.get(victim.cid, 0) + points
        victim.set_var("tk", "last_attacker", attacker.cid)
        total = self.points(attacker)
        if kill:
            await victim.message(f"^7Type ^3!fp ^7to forgive {attacker.exact_name}^7 or ^3!grudge ^7to hold it")
            if self.announce:
                await attacker.message(f"^1Do not team kill! ^7TK points: ^3{int(total)}")
        await self.check(attacker)

    async def check(self, attacker):
        total = self.points(attacker)
        if total >= self.ban_points:
            self._grudges(attacker).clear()
            await self.bot.tempban(attacker, "^7too many team kills", self.ban_duration, None, keyword="tk")
        elif total >= self.warn_points and not attacker.var("tk", "warned", False):
            attacker.set_var("tk", "warned", True)
            await self.plugin("admin").warn(attacker, "tk", None, timer=False)

    async def on_teamkill(self, event):
        await self._add(event.client, event.target, self.kill_points, kill=True)

    async def on_teamdamage(self, event):
        dmg = (event.data or {}).get("damage", 10) * self.damage_multiplier
        await self._add(event.client, event.target, dmg, kill=False)

    async def on_round(self, event):
        for c in self.bot.clients:
            g = self._grudges(c)
            for k in list(g):
                g[k] *= self.round_decay
                if g[k] < 1:
                    del g[k]
            if self.points(c) < self.warn_points:
                c.set_var("tk", "warned", False)

    async def on_disconnect(self, event):
        cid = event.client.cid
        for c in self.bot.clients:
            self._grudges(c).pop(cid, None)

    def forgive(self, victim, attacker) -> bool:
        g = self._grudges(attacker)
        if victim.cid in g and not victim.var("tk", f"grudge_{attacker.cid}", False):
            del g[victim.cid]
            return True
        return False

    def forgive_all(self, attacker):
        self._grudges(attacker).clear()
        attacker.set_var("tk", "warned", False)

    def attackers_of(self, victim):
        return [c for c in self.bot.clients if victim.cid in self._grudges(c)]

    # ------------------------------------------------------------------ commands
    async def cmd_forgive(self, data, client, cmd):
        """[<player>] - forgive a player for team killing/damaging you"""
        if data:
            attacker = await self.plugin("admin").find_target(client, data, cmd.reply)
        else:
            attacker = self.bot.clients.by_cid(client.var("tk", "last_attacker", ""))
        if not attacker:
            await client.message("^7Nobody to forgive")
            return
        client.set_var("tk", f"grudge_{attacker.cid}", False)
        if self.forgive(client, attacker):
            await self.bot.game.say(f"{client.exact_name}^7 has forgiven {attacker.exact_name}")
        else:
            await client.message(f"^7{attacker.exact_name}^7 has no TK points with you")

    async def cmd_forgiveall(self, data, client, cmd):
        """- forgive everyone"""
        names = []
        for a in self.attackers_of(client):
            client.set_var("tk", f"grudge_{a.cid}", False)
            if self.forgive(client, a):
                names.append(a.exact_name)
        if names:
            await self.bot.game.say(f"{client.exact_name}^7 has forgiven: " + "^7, ".join(names))
        else:
            await client.message("^7Nobody to forgive")

    async def cmd_forgivelist(self, data, client, cmd):
        """- list who you can forgive"""
        lst = [f"^3{a.cid}^7 {a.exact_name}^7 [{int(self._grudges(a)[client.cid])}]"
               for a in self.attackers_of(client)]
        await client.message("^7Forgive who? " + ", ".join(lst) if lst else "^7Nobody to forgive")

    async def cmd_forgiveinfo(self, data, client, cmd):
        """<player> - show a player's TK points"""
        t = await self.plugin("admin").find_target(client, data, cmd.reply) if data else client
        if t:
            await cmd.reply(f"^7{t.exact_name}^7 has ^3{int(self.points(t))}^7 TK points")

    async def cmd_grudge(self, data, client, cmd):
        """[<player>] - hold a grudge (you won't forgive)"""
        if data:
            attacker = await self.plugin("admin").find_target(client, data, cmd.reply)
        else:
            attacker = self.bot.clients.by_cid(client.var("tk", "last_attacker", ""))
        if not attacker or client.cid not in self._grudges(attacker):
            await client.message("^7No one to grudge")
            return
        client.set_var("tk", f"grudge_{attacker.cid}", True)
        await self.bot.game.say(f"{client.exact_name}^7 has a ^1grudge ^7against {attacker.exact_name}")


PLUGIN = TkPlugin
