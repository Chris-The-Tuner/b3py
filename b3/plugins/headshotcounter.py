"""Headshot counter: counts head/helmet hits per player and round, shows the count after every
headshot and names the player with the most headshots at the end of the round.

Port of the headshot counter of the original poweradminurt plugin. Needs hit lines in the log
(Urban Terror: g_loghits 1); in games without hit locations it stays silent.
"""
from __future__ import annotations

from string import Template

from ..events import EventType as E
from ..plugin import Plugin

HEADSHOT_HITLOCS = {"head", "helmet"}
OUTPUTS = ("notice", "say", "bigtext", "private")

DEFAULTS = {
    "headshot": "^2$name^7: ^3$count^7 headshots this round",
    "headshot_one": "^2$name^7: ^31^7 headshot this round",
    "headshot_percent": "^2$name^7: ^3$count^7 headshots this round ^7($percent% of hits)",
    "summary": "^7Most headshots this round: ^2$names^7 with ^3$count",
    "summary_none": "",
}


class HeadshotcounterPlugin(Plugin):
    name = "headshotcounter"
    requires = ("admin",)

    def on_load(self):
        c = self.config
        self.announce = c.getbool("settings", "announce_each", True)
        self.output = c.getstr("settings", "output", "notice").strip().lower()
        if self.output not in OUTPUTS:
            self.log.warning("settings.output must be one of %s, not %r - using notice", ", ".join(OUTPUTS), self.output)
            self.output = "notice"
        self.summary = c.getbool("settings", "round_summary", True)
        self.summary_output = c.getstr("settings", "summary_output", "say").strip().lower()
        if self.summary_output not in OUTPUTS:
            self.summary_output = "say"
        self.summary_min = max(1, c.getint("settings", "summary_min", 1))
        self.reset_on = c.getstr("settings", "reset", "round").strip().lower()
        if self.reset_on not in ("round", "map"):
            self.log.warning("settings.reset must be 'round' or 'map', not %r - using round", self.reset_on)
            self.reset_on = "round"
        self.percent = c.getbool("settings", "show_percentage", True)
        self.percent_after = c.getint("settings", "percent_after", 5)
        self.percent_min = c.getint("settings", "percent_min", 10)
        self.ignore_bots = c.getbool("settings", "ignore_bots", True)
        self.messages = dict(DEFAULTS)
        self.messages.update(c.section("messages"))
        self.register_event(E.CLIENT_DAMAGE, self.on_damage)
        self.register_event(E.GAME_ROUND_START, self.on_round_start)
        self.register_event(E.GAME_ROUND_END, self.on_round_end)
        self.register_event(E.GAME_EXIT, self.on_round_end)
        self.register_event(E.CLIENT_DISCONNECT, self.on_disconnect)
        self.register_commands_from_config()
        self.counts: dict[str, dict] = {}      # cid -> {"client", "hs", "hits"}
        self._summarized = False

    def m(self, key, **kw) -> str:
        return Template(self.messages.get(key, DEFAULTS.get(key, ""))).safe_substitute(**kw)

    async def send(self, how: str, text: str, client=None):
        if not text.strip():
            return
        if how == "private" and client is not None:
            await client.message(text)
        elif how == "bigtext":
            await self.bot.game.bigtext(text)
        elif how == "say":
            await self.bot.game.say(text)
        else:
            await self.bot.game.notice(text)

    def reset(self):
        self.counts.clear()
        self._summarized = False

    # ---------------------------------------------------------------- events
    async def on_damage(self, event):
        attacker, victim, data = event.client, event.target, event.data
        if attacker is None or victim is None or attacker is victim or not isinstance(data, dict):
            return
        if self.ignore_bots and attacker.is_bot:
            return
        entry = self.counts.setdefault(attacker.cid, {"client": attacker, "hs": 0, "hits": 0})
        if entry["client"] is not attacker:     # new player on the same slot
            entry.update(client=attacker, hs=0, hits=0)
        entry["hits"] += 1
        if str(data.get("hitloc", "")).lower() not in HEADSHOT_HITLOCS:
            return
        entry["hs"] += 1
        self._summarized = False
        if not self.announce:
            return
        count, hits = entry["hs"], entry["hits"]
        percent = int(count * 100 / hits) if hits else 0
        if count == 1:
            key = "headshot_one"
        elif self.percent and count > self.percent_after and percent >= self.percent_min:
            key = "headshot_percent"
        else:
            key = "headshot"
        await self.send(self.output, self.m(key, name=attacker.exact_name, count=count, percent=percent,
                                            hits=hits), attacker)

    def on_disconnect(self, event):
        if event.client is not None:
            entry = self.counts.get(event.client.cid)
            if entry and entry["client"] is event.client:
                del self.counts[event.client.cid]

    async def on_round_start(self, event):
        if self.reset_on == "round" or event.extra.get("new_map", True):
            self.reset()

    async def on_round_end(self, event):
        """Round end (or map end): name the best headshooter once, then start counting again."""
        if self._summarized:
            return
        self._summarized = True
        if self.summary:
            await self.publish_summary()
        if self.reset_on == "round" or event.type == E.GAME_EXIT:
            self.counts.clear()

    def leaders(self) -> tuple[int, list]:
        best = max((e["hs"] for e in self.counts.values()), default=0)
        return best, [e["client"] for e in self.counts.values() if e["hs"] == best and best > 0]

    async def publish_summary(self):
        best, clients = self.leaders()
        if best < self.summary_min or not clients:
            await self.send(self.summary_output, self.m("summary_none"))
            return
        names = "^7, ^2".join(c.exact_name for c in clients)
        await self.send(self.summary_output, self.m("summary", names=names, count=best,
                                                    headshots="headshot" if best == 1 else "headshots"))

    # ---------------------------------------------------------------- commands
    async def cmd_headshots(self, data, client, cmd):
        """[<player>] - show the headshots of this round"""
        target = client
        if data:
            target = await self.plugin("admin").find_target(client, data, cmd.reply)
            if not target:
                return
        entry = self.counts.get(target.cid)
        hs = entry["hs"] if entry and entry["client"] is target else 0
        hits = entry["hits"] if entry and entry["client"] is target else 0
        await cmd.reply(f"^2{target.exact_name}^7: ^3{hs}^7 headshot{'s' if hs != 1 else ''} this round"
                        + (f" ^7({int(hs * 100 / hits)}% of {hits} hits)" if hits else ""))


PLUGIN = HeadshotcounterPlugin
