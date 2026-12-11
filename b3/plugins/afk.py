"""AFK: finds inactive players and moves them to spectator (or kicks them).

Port of the afk plugin of the original B3, which could only kick.

How it works (like the original):
* A player is checked when he dies ``consecutive_deaths`` times in a row without doing anything
  else, or when someone writes "afk" in the chat (all players are checked, at most every 15 s).
* He counts as inactive if nothing came from him (chat, hits, kills, item pickup, team change,
  radio, vote, ...) for ``inactivity_threshold``. Bots, spectators and players from
  ``immunity_level`` up are never touched.
* An inactive player is asked "Are you AFK?" and has ``last_chance_delay`` seconds to show any
  sign of life. Otherwise ``action`` happens: "spec" (move to spectator, default) or "kick".
* ``min_ingame_humans``: never empties the playing teams below this number of humans.
* ``!afk <player>`` (mod) asks a player right away, without waiting for the inactivity threshold.
"""
from __future__ import annotations

import asyncio
import time

from ..clients import Team
from ..events import EventType as E
from ..plugin import Plugin

ACTIVITY_EVENTS = (
    E.CLIENT_CONNECT, E.CLIENT_AUTH, E.CLIENT_JOIN, E.CLIENT_TEAM_CHANGE, E.CLIENT_SAY, E.CLIENT_TEAM_SAY,
    E.CLIENT_PRIVATE_SAY, E.CLIENT_KILL_TEAM, E.CLIENT_DAMAGE, E.CLIENT_DAMAGE_TEAM, E.CLIENT_ASSIST,
    E.CLIENT_ITEM_PICKUP, E.CLIENT_ACTION, E.CLIENT_GEAR_CHANGE, E.CLIENT_RADIO, E.CLIENT_CALLVOTE,
    E.CLIENT_VOTE, E.CLIENT_JUMP_RUN_START, E.CLIENT_JUMP_RUN_STOP, E.CLIENT_JUMP_RUN_CANCEL,
)
GAME_BREAK_EVENTS = (E.GAME_ROUND_START, E.GAME_ROUND_END, E.GAME_WARMUP, E.GAME_EXIT)


class AfkPlugin(Plugin):
    name = "afk"
    requires = ("admin",)

    def on_load(self):
        c = self.config
        self.action = c.getstr("settings", "action", "spec").strip().lower()
        if self.action not in ("spec", "kick"):
            self.log.warning("settings.action must be 'spec' or 'kick', not %r - using spec", self.action)
            self.action = "spec"
        self.consecutive_deaths = max(0, c.getint("settings", "consecutive_deaths", 3))
        self.inactivity = max(30.0, c.getduration("settings", "inactivity_threshold", 50 / 60) * 60)
        self.last_chance = min(60, max(15, c.getint("settings", "last_chance_delay", 20)))
        self.min_humans = max(0, c.getint("settings", "min_ingame_humans", 1))
        self.immunity_level = c.getlevel("settings", "immunity_level", 100)
        m = "messages"
        self.msg_ask = c.getstr(m, "are_you_afk", "^7Are you AFK? Say something or you will be moved to spectator")
        self.msg_suspect = c.getstr(m, "suspicion_announcement",
                                    "^7$name^7 seems to be AFK - $action in ^3$delay^7s if no answer")
        self.msg_ok = c.getstr(m, "not_afk", "^7OK, you are not AFK")
        self.msg_moved = c.getstr(m, "moved", "^7$name^7 was moved to spectator (AFK)")
        self.msg_moved_player = c.getstr(m, "moved_player", "^7You were moved to spectator because you were AFK")
        self.kick_reason = c.getstr(m, "kick_reason", "AFK for too long on this server")
        self.register_commands_from_config()
        for et in ACTIVITY_EVENTS:
            self.register_event(et, self.on_activity)
        self.register_event(E.CLIENT_KILL, self.on_kill)
        self.register_event(E.CLIENT_SUICIDE, self.on_activity)
        self.register_event(E.CLIENT_SAY, self.on_say)
        self.register_event(E.CLIENT_DISCONNECT, self.on_disconnect)
        for et in GAME_BREAK_EVENTS:
            self.register_event(et, self.on_game_break)
        self._timers: dict[str, asyncio.Task] = {}      # cid -> pending action
        self._last_global_check = 0.0

    async def on_stop(self):
        self._cancel_all()
        await super().on_stop()

    # ---------------------------------------------------------------- state
    @staticmethod
    def _last(client) -> float | None:
        return client.data.get("afk_last_activity")

    def _cancel(self, client) -> bool:
        t = self._timers.pop(client.cid, None)
        if t:
            t.cancel()
            return True
        return False

    def _cancel_all(self):
        for t in self._timers.values():
            t.cancel()
        self._timers.clear()

    def ingame_humans(self) -> int:
        return len([c for c in self.bot.clients if not c.is_bot and c.team != Team.SPEC])

    # ---------------------------------------------------------------- events
    async def on_activity(self, event):
        client = event.client
        if client is None:
            return
        client.data["afk_last_activity"] = time.time()
        client.data["afk_deaths"] = 0
        if self._cancel(client) and event.type != E.CLIENT_TEAM_CHANGE:
            await client.message(self.msg_ok)

    async def on_kill(self, event):
        await self.on_activity(event)          # the killer is active
        victim = event.target
        if victim is None or victim is event.client or not self.consecutive_deaths:
            return
        victim.data["afk_deaths"] = victim.data.get("afk_deaths", 0) + 1
        if victim.data["afk_deaths"] >= self.consecutive_deaths and self.ingame_humans() > self.min_humans:
            await self.check(victim)

    async def on_say(self, event):
        if "afk" in str(event.data or "").lower() and time.time() - self._last_global_check > 15:
            self._last_global_check = time.time()
            for client in self.bot.clients:
                if client is not event.client:
                    await self.check(client)

    def on_disconnect(self, event):
        if event.client:
            self._cancel(event.client)

    def on_game_break(self, event):
        """Map/round change: forget everything, nobody is punished for a long loading time."""
        self._cancel_all()
        for client in self.bot.clients:
            client.data.pop("afk_last_activity", None)
            client.data.pop("afk_deaths", None)

    # ---------------------------------------------------------------- logic
    def protected(self, client) -> bool:
        return client.is_bot or client.team == Team.SPEC or client.max_level >= self.immunity_level

    def is_inactive(self, client) -> bool:
        if self.protected(client):
            return False
        last = self._last(client)
        if last is None:
            # nothing seen yet since the last map/round change: start counting now
            client.data["afk_last_activity"] = time.time()
            return False
        return time.time() - last > self.inactivity

    async def check(self, client):
        if self.is_inactive(client):
            await self.ask(client)

    async def ask(self, client):
        if client.cid in self._timers:
            return
        self.log.info("%s suspected of being AFK", client)
        await client.message(self.msg_ask)
        await self.bot.game.say(self.msg_suspect.replace("$name", client.exact_name)
                                .replace("$delay", str(self.last_chance))
                                .replace("$action", "spectator" if self.action == "spec" else "kick"))
        self._timers[client.cid] = self.later(self.last_chance, lambda: self.punish(client))

    async def punish(self, client, forced: bool = False):
        self._timers.pop(client.cid, None)
        if self.bot.clients.by_cid(client.cid) is not client or self.protected(client):
            return
        if not forced and not self.is_inactive(client):
            return
        if self.ingame_humans() <= self.min_humans:
            self.log.info("Not acting on %s: only %d human(s) left in the game", client, self.ingame_humans())
            return
        if self.action == "spec":
            try:
                await self.bot.game.force_team(client.cid, "spectator")
            except NotImplementedError:
                self.log.warning("This game cannot move players to spectator - kicking %s instead", client)
            else:
                self.log.info("%s moved to spectator (AFK)", client)
                client.data["afk_deaths"] = 0
                await client.message(self.msg_moved_player)
                await self.bot.game.say(self.msg_moved.replace("$name", client.exact_name))
                return
        self.log.info("Kicking %s (AFK)", client)
        await self.bot.kick(client, self.kick_reason, None, keyword="afk")

    # ---------------------------------------------------------------- commands
    async def cmd_afk(self, data, client, cmd):
        """<player> - ask a player if he is AFK; without an answer he is moved to spectator (or kicked)"""
        if not data:
            await cmd.usage()
            return
        t = await self.plugin("admin").find_target(client, data, cmd.reply)
        if not t:
            return
        if t.is_bot or t.team == Team.SPEC:
            await cmd.reply(f"^7{t.exact_name}^7 is a bot or already spectating")
            return
        if t.cid in self._timers:
            await cmd.reply(f"^7{t.exact_name}^7 has already been asked")
            return
        await self.ask(t)
        # an admin asked: no inactivity threshold, only the answer counts
        self._timers[t.cid].cancel()
        t.data["afk_last_activity"] = 0.0
        self._timers[t.cid] = self.later(self.last_chance, lambda: self.punish(t, forced=True))


PLUGIN = AfkPlugin
