"""Stats: simple per-map statistics (kills, deaths, TKs, damage, points)."""
from __future__ import annotations

from ..events import EventType as E
from ..plugin import Plugin


class StatsPlugin(Plugin):
    name = "stats"

    def on_load(self):
        c = self.config
        self.start_points = c.getfloat("settings", "startPoints", 100)
        self.reset_on_map = c.getbool("settings", "resetscore", True)
        self.show_awards = c.getbool("settings", "show_awards", True)
        self.register_event(E.CLIENT_KILL, self.on_kill)
        self.register_event(E.CLIENT_KILL_TEAM, self.on_teamkill)
        self.register_event(E.CLIENT_SUICIDE, self.on_suicide)
        self.register_event(E.CLIENT_DAMAGE, self.on_damage)
        self.register_event(E.CLIENT_DAMAGE_TEAM, self.on_damage_team)
        self.register_event(E.CLIENT_ASSIST, self.on_assist)
        self.register_event(E.GAME_ROUND_START, self.on_map)
        self.register_event(E.GAME_EXIT, self.on_exit)
        self.register_commands_from_config()

    def s(self, client) -> dict:
        st = client.vars.setdefault("stats", {})
        if not st:
            st.update(kills=0, deaths=0, teamkills=0, suicides=0, assists=0, damage=0,
                      teamdamage=0, points=self.start_points, headshots=0)
        return st

    async def on_kill(self, ev):
        a, v = self.s(ev.client), self.s(ev.target)
        a["kills"] += 1
        v["deaths"] += 1
        # points depend on the opponent's strength (simplified like B3 stats)
        gain = max(1.0, v["points"] / max(a["points"], 1.0) * 5)
        a["points"] += gain
        v["points"] = max(0.0, v["points"] - gain * 0.5)
        if (ev.data or {}).get("hitloc") in ("head", "helmet"):
            a["headshots"] += 1

    async def on_teamkill(self, ev):
        self.s(ev.client)["teamkills"] += 1
        self.s(ev.client)["points"] -= 10
        self.s(ev.target)["deaths"] += 1

    async def on_suicide(self, ev):
        st = self.s(ev.client)
        st["suicides"] += 1
        st["deaths"] += 1

    async def on_damage(self, ev):
        self.s(ev.client)["damage"] += (ev.data or {}).get("damage", 0)

    async def on_damage_team(self, ev):
        self.s(ev.client)["teamdamage"] += (ev.data or {}).get("damage", 0)

    async def on_assist(self, ev):
        self.s(ev.client)["assists"] += 1

    async def on_map(self, ev):
        if self.reset_on_map and ev.extra.get("new_map"):
            for c in self.bot.clients:
                c.vars.pop("stats", None)

    async def on_exit(self, ev):
        if not self.show_awards:
            return
        players = [c for c in self.bot.clients if c.vars.get("stats")]
        if not players:
            return
        best = max(players, key=lambda c: c.vars["stats"]["kills"])
        if best.vars["stats"]["kills"]:
            await self.bot.game.say(f"^7Most kills: {best.exact_name}^7 (^2{best.vars['stats']['kills']}^7)")
        hs = max(players, key=lambda c: c.vars["stats"]["headshots"])
        if hs.vars["stats"]["headshots"]:
            await self.bot.game.say(f"^7Most headshots: {hs.exact_name}^7 (^2{hs.vars['stats']['headshots']}^7)")

    async def cmd_mapstats(self, data, client, cmd):
        """[<player>] - show map statistics"""
        t = client
        if data:
            t = await self.plugin("admin").find_target(client, data, cmd.reply)
            if not t:
                return
        st = self.s(t)
        ratio = st["kills"] / st["deaths"] if st["deaths"] else float(st["kills"])
        await cmd.reply(f"^7{t.exact_name}^7: K ^2{st['kills']}^7 D ^3{st['deaths']}^7 A {st['assists']} "
                        f"TK ^1{st['teamkills']}^7 Ratio ^5{ratio:.2f}^7 Dmg {st['damage']} "
                        f"HS {st['headshots']} Pts ^3{st['points']:.1f}")

    async def cmd_testscore(self, data, client, cmd):
        """<player> - show what you'd gain by killing a player"""
        t = await self.plugin("admin").find_target(client, data, cmd.reply) if data else None
        if t:
            gain = max(1.0, self.s(t)["points"] / max(self.s(client)["points"], 1.0) * 5)
            await cmd.reply(f"^7Killing {t.exact_name}^7 would give you ^2{gain:.1f}^7 points")

    async def cmd_topstats(self, data, client, cmd):
        """- show the top 5 players of this map"""
        players = sorted((c for c in self.bot.clients if c.vars.get("stats")),
                         key=lambda c: c.vars["stats"]["points"], reverse=True)[:5]
        if not players:
            await cmd.reply("^7No stats yet")
        for i, c in enumerate(players, 1):
            st = c.vars["stats"]
            await cmd.reply(f"^3#{i}^7 {c.exact_name}^7: ^3{st['points']:.1f}^7 pts, K {st['kills']} D {st['deaths']}")


PLUGIN = StatsPlugin
