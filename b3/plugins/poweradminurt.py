"""PowerAdminUrT: Urban Terror admin commands, name checker, team balancer, spectator check, bot support."""
from __future__ import annotations

import asyncio
import random
import string
import time

from ..clients import Team
from ..events import EventType as E
from ..functions import clean_name
from ..games.urt43 import GAMETYPE_IDS
from ..plugin import Plugin

ON = ("on", "1", "yes", "true")
OFF = ("off", "0", "no", "false")



# Urban Terror bot files (q3ut4/botfiles/bots/<type>_c.c)
BOT_TYPES = ["boa", "cheetah", "chicken", "cobra", "cockroach", "cougar", "goose", "mantis", "penguin", "puma",
             "python", "raven", "scarab", "scorpion", "tiger", "widow"]
BOT_NAMES = ["Rusty", "Blinky", "Sparky", "Gizmo", "Turbo", "Nugget", "Pixel", "Widget", "Bolt", "Dozer",
             "Socket", "Bleep", "Gadget", "Rivet", "Sprocket", "Tinker", "Circuit", "Chip", "Zappy", "Clank"]


def bot_name(value) -> str:
    """Bot names go unquoted into addbot: no spaces, quotes or semicolons, at most 20 characters."""
    name = "".join(ch for ch in str(value or "") if ch.isprintable() and ch not in ' "\\;')
    return name[:20]

class PowerAdminUrtPlugin(Plugin):
    name = "poweradminurt"
    requires = ("admin",)
    games = ("iourt43",)

    def on_load(self):
        c = self.config
        # Namechecker
        self.nc_enabled = c.getbool("namechecker", "enabled", True)
        self.nc_interval = c.getint("namechecker", "ninterval", 2) * 60
        self.nc_max_changes = c.getint("namechecker", "checkallowedchanges", 4)
        self.nc_check_changes = c.getbool("namechecker", "checkchanges", True)
        self.nc_check_dupes = c.getbool("namechecker", "checkdupes", True)
        self.nc_check_unknown = c.getbool("namechecker", "checkunknown", True)
        self.nc_unknown_names = [clean_name(n) for n in
                                 c.getlist("namechecker", "unknown_names", ["New UrT Player", "UnnamedPlayer", "player"])]
        # Teambalancer
        self.tb_enabled = c.getbool("teambalancer", "enabled", False)
        self.tb_interval = c.getint("teambalancer", "tinterval", 30)
        self.tb_difference = c.getint("teambalancer", "teamdifference", 1)
        self.tb_max_level = c.getlevel("teambalancer", "maxlevel", 60)
        self.tb_gametypes = set(c.getlist("teambalancer", "autobalance_gametypes", ["tdm", "ctf", "cah", "ftl"]))
        self.tb_delay = c.getint("teambalancer", "timedelay", 60)
        # Speccheck
        self.sc_enabled = c.getbool("speccheck", "enabled", True)
        self.sc_interval = c.getint("speccheck", "sinterval", 2) * 60
        self.sc_max_time = c.getint("speccheck", "maxspectime", 5) * 60
        self.sc_max_players = c.getint("speccheck", "maxplayers", 14)
        self.sc_max_level = c.getlevel("speccheck", "maxlevel", 20)
        # misc
        self.default_gravity = c.getint("settings", "default_gravity", 800)
        self.moon_gravity = c.getint("settings", "moon_gravity", 100)
        self.public_password = c.get("settings", "match_password", "") or ""

        # bot support (like [botsupport] in the original)
        self.bots_enabled = c.getbool("botsupport", "enabled", False)
        self.bot_skill = min(5, max(1, c.getint("botsupport", "skill", 4)))
        self.bot_minplayers = min(16, max(0, c.getint("botsupport", "minplayers", 4)))
        self.bot_maps = [m.lower() for m in c.getlist("botsupport", "maps", [])]
        self.bot_kick_on_disable = c.getbool("botsupport", "kick_bots_when_disabled", True)
        self.bot_ping = min(999, max(0, c.getint("botsupport", "ping", 10)))
        self.bot_types = [t.lower() for t in c.getlist("botsupport", "bot_types", BOT_TYPES) if t.isalnum()] or BOT_TYPES
        self.bot_names = [n for n in (bot_name(x) for x in c.getlist("botsupport", "names", BOT_NAMES)) if n]
        self.bot_check = max(5, c.getint("botsupport", "check_interval", 15))
        self._bot_pending: dict[str, tuple[float, str]] = {}   # name -> (time of addbot, team) until the bot shows up
        self._bot_fill_lock = asyncio.Lock()
        self._bots_paused = False                    # !kickbots: no new bots until the next map

        self._unbalanced_since: float | None = None
        self.register_commands_from_config()
        self.register_event(E.CLIENT_NAME_CHANGE, self.on_name_change)
        self.register_event(E.CLIENT_TEAM_CHANGE, self.on_team_change)
        self.register_event(E.GAME_ROUND_START, self.on_map)
        for et in (E.CLIENT_JOIN, E.CLIENT_DISCONNECT, E.CLIENT_TEAM_CHANGE, E.CLIENT_NAME_CHANGE):
            self.register_event(et, self.on_bot_relevant)

    async def on_startup(self):
        if self.nc_enabled:
            self.every(self.nc_interval, self.namecheck)
        self.every(self.tb_interval, self.teambalance_guard)
        if self.sc_enabled:
            self.every(self.sc_interval, self.speccheck)
        mm = await self.g().get_cvar("g_matchmode")
        if mm is not None:
            self.bot.state.cvars["g_matchmode"] = mm.strip()
        if self.bots_enabled:
            # bot_enable only takes effect after the next map change
            await self.g().set_cvar("bot_enable", 1)
            await self.g().set_cvar("g_spskill", self.bot_skill)
            await self.botsupport()
        self.every(self.bot_check, self.fill_bots)

    # ================================================================== helpers
    @property
    def admin(self):
        return self.plugin("admin")

    def g(self):
        return self.bot.game

    async def target(self, client, handle, cmd):
        if not handle:
            await cmd.usage()
            return None
        return await self.admin.find_target(client, handle, cmd.reply)

    async def set_and_tell(self, cmd, cvar, value, label=None):
        await self.g().set_cvar(cvar, value)
        await cmd.reply(f"^7{label or cvar} set to ^2{value}")

    async def onoff(self, data, cmd, cvar, label):
        v = data.strip().lower()
        if v in ON:
            await self.set_and_tell(cmd, cvar, 1, label)
        elif v in OFF:
            await self.set_and_tell(cmd, cvar, 0, label)
        else:
            cur = await self.g().get_cvar(cvar)
            await cmd.reply(f"^7{label} is ^2{cur}^7. Use on/off")

    async def int_cvar(self, data, cmd, cvar, label, minimum=0):
        v = data.strip()
        if not v.lstrip("-").isdigit() or int(v) < minimum:
            cur = await self.g().get_cvar(cvar)
            await cmd.reply(f"^7{label} is ^2{cur}")
            return
        await self.set_and_tell(cmd, cvar, int(v), label)

    async def gametype(self, cmd, name):
        await self.g().set_cvar("g_gametype", GAMETYPE_IDS[name])
        await cmd.reply(f"^7Game type changed to ^2{name.upper()}^7 - applies on next map (use !maprestart)")

    def team_sizes(self):
        red = self.bot.clients.by_team(Team.RED)
        blue = self.bot.clients.by_team(Team.BLUE)
        return red, blue

    # ================================================================== Events/Checks
    async def on_name_change(self, event):
        if not (self.nc_enabled and self.nc_check_changes):
            return
        c = event.client
        if c.max_level >= 20:
            return
        n = c.var("poweradminurt", "namechanges", 0) + 1
        c.set_var("poweradminurt", "namechanges", n)
        if n > self.nc_max_changes:
            await self.bot.kick(c, "^7too many name changes", None, keyword="badname")
        elif n == self.nc_max_changes:
            await c.message("^1WARNING: ^7one more name change and you will be kicked")

    async def on_team_change(self, event):
        event.client.set_var("poweradminurt", "team_since", time.time())

    async def on_map(self, event):
        if event.extra.get("new_map"):
            for c in self.bot.clients:
                c.set_var("poweradminurt", "namechanges", 0)
            self._bots_paused = False
            if self.bots_enabled:
                await self.botsupport()

    # ================================================================== Bots
    def bots_allowed_here(self) -> bool:
        """Bots only on allowed maps ("*" = all) and never in match mode."""
        if not self.bots_enabled:
            return False
        if str(self.bot.state.cvars.get("g_matchmode", "0")) not in ("0", ""):
            return False
        mapname = (self.bot.state.map_name or "").lower()
        return "*" in self.bot_maps or mapname in self.bot_maps

    async def botsupport(self):
        """The bot itself keeps the player count at bot_minplayers (the engine's own bot_minplayers stays 0:
        it would add bots without a name of our choice, and they could take the names of players)."""
        await self.g().set_cvar("bot_minplayers", 0)
        if self.bots_allowed_here():
            self.log.info("Bots active on %s (fill up to %d players)", self.bot.state.map_name, self.bot_minplayers)
            await self.fill_bots()
        else:
            await self.bots_off()

    async def bots_off(self):
        await self.g().set_cvar("bot_minplayers", 0)
        self._bot_pending.clear()
        if self.bot_kick_on_disable and any(c.is_bot for c in self.bot.clients):
            await self.g().write("kick allbots")

    def on_bot_relevant(self, event):
        if self.bots_enabled:
            self.later(2, self.fill_bots)

    def _expire_pending(self):
        now = time.time()
        for name, (t, _) in list(self._bot_pending.items()):
            if now - t > 20:      # never showed up (e.g. server full)
                del self._bot_pending[name]

    def _free_bot_name(self) -> str | None:
        """A name from the list that nobody on the server uses (and no bot that is just being added)."""
        self._expire_pending()
        taken = {clean_name(c.exact_name) for c in self.bot.clients}
        taken |= {clean_name(n) for n in self._bot_pending}
        free = [n for n in self.bot_names if clean_name(n) not in taken]
        if free:
            return random.choice(free)
        for i in range(1, 100):
            name = f"Bot{i}"
            if clean_name(name) not in taken:
                return name
        return None

    def _bot_team(self) -> str:
        if not self.bot.state.is_team_game:
            return "free"
        red = sum(1 for c in self.bot.clients if c.team == Team.RED)
        blue = sum(1 for c in self.bot.clients if c.team == Team.BLUE)
        red += sum(1 for _, t in self._bot_pending.values() if t == "red")
        blue += sum(1 for _, t in self._bot_pending.values() if t == "blue")
        return "red" if red <= blue else "blue"

    async def add_bot(self, bot_type: str | None = None, skill: int | None = None, team: str | None = None,
                      name: str | None = None) -> str | None:
        """addbot <type> <skill> <team> <ping> <name> - the name always comes from our list."""
        name = bot_name(name) if name else self._free_bot_name()
        if not name:
            self.log.warning("No free bot name left")
            return None
        bot_type = (bot_type or random.choice(self.bot_types)).lower()
        team = team or self._bot_team()
        self._bot_pending[name] = (time.time(), team)
        await self.g().write(f"addbot {bot_type} {skill or self.bot_skill} {team} {self.bot_ping} {name}",
                             want_reply=False)
        return name

    async def fill_bots(self):
        """Add or kick bots so that humans + bots in the teams = bot_minplayers."""
        if not self.bots_enabled or self._bots_paused or not self.bots_allowed_here():
            return
        async with self._bot_fill_lock:
            clients = list(self.bot.clients)
            for c in clients:
                if c.is_bot:
                    self._bot_pending.pop(c.exact_name, None)
            self._expire_pending()
            bots = [c for c in clients if c.is_bot]
            humans = [c for c in clients if not c.is_bot and c.team != Team.SPEC]
            # a player uses the name of a bot -> the bot goes (it comes back with another name)
            human_names = {clean_name(c.exact_name) for c in clients if not c.is_bot}
            for b in [b for b in bots if clean_name(b.exact_name) in human_names]:
                self.log.info("Bot %s has the name of a player - replacing it", b.exact_name)
                await self.g().write(f"kick {b.cid}", want_reply=False)
                bots.remove(b)
            total = len(humans) + len(bots) + len(self._bot_pending)
            if total < self.bot_minplayers:
                for _ in range(self.bot_minplayers - total):
                    if not await self.add_bot():
                        break
            elif total > self.bot_minplayers and bots:
                # kick bots from the bigger team first
                def team_size(t):
                    return sum(1 for c in clients if c.team == t)
                bots.sort(key=lambda b: team_size(b.team), reverse=True)
                for b in bots[:total - self.bot_minplayers]:
                    await self.g().write(f"kick {b.cid}", want_reply=False)

    async def namecheck(self):
        clients = [c for c in self.bot.clients if not c.is_bot]
        if self.nc_check_dupes:
            seen: dict[str, list] = {}
            for c in clients:
                seen.setdefault(clean_name(c.exact_name), []).append(c)
            for name, lst in seen.items():
                if len(lst) > 1:
                    for c in lst:
                        if c.max_level < 20:
                            await c.message("^7Another player is using your name. ^1Change it now or get kicked!")
                            if c.var("poweradminurt", "dupe_warned", False):
                                await self.bot.kick(c, "^7duplicate name", None, keyword="badname")
                            c.set_var("poweradminurt", "dupe_warned", True)
                else:
                    lst[0].set_var("poweradminurt", "dupe_warned", False)
        if self.nc_check_unknown:
            for c in clients:
                if clean_name(c.exact_name) in self.nc_unknown_names and c.max_level < 20:
                    if c.var("poweradminurt", "unknown_warned", False):
                        await self.bot.kick(c, "^7please set a player name", None, keyword="badname")
                    else:
                        c.set_var("poweradminurt", "unknown_warned", True)
                        await c.message("^7Please set a name (/name YourName) or you will be kicked")

    async def teambalance(self):
        if self.bot.state.game_type not in self.tb_gametypes:
            return
        red, blue = self.team_sizes()
        if abs(len(red) - len(blue)) <= self.tb_difference:
            self._unbalanced_since = None
            return
        if self._unbalanced_since is None:
            self._unbalanced_since = time.time()
            await self.g().say("^7Teams are unbalanced - autobalance in "
                               f"^3{self.tb_delay}^7 seconds if not fixed")
            return
        if time.time() - self._unbalanced_since >= self.tb_delay:
            moved = await self.balance()
            self._unbalanced_since = None
            if moved:
                await self.g().say(f"^7Autobalance: moved {moved} player(s)")

    async def balance(self) -> int:
        red, blue = self.team_sizes()
        moved = 0
        while abs(len(red) - len(blue)) > self.tb_difference:
            big, small, small_name = (red, blue, "blue") if len(red) > len(blue) else (blue, red, "red")
            cands = [c for c in big if c.max_level < self.tb_max_level] or big
            cands.sort(key=lambda c: c.var("poweradminurt", "team_since", c.time_connect), reverse=True)
            mover = cands[0]
            await self.g().force_team(mover.cid, small_name)
            mover.team = Team.BLUE if small_name == "blue" else Team.RED
            await mover.message(f"^7You were moved to team ^2{small_name}^7 for balance")
            big.remove(mover)
            small.append(mover)
            moved += 1
        return moved

    async def speccheck(self):
        if len(self.bot.clients) < self.sc_max_players:
            return
        now = time.time()
        for c in self.bot.clients.by_team(Team.SPEC):
            if c.max_level >= self.sc_max_level or c.is_bot:
                continue
            since = c.var("poweradminurt", "team_since", c.time_connect)
            if now - since > self.sc_max_time:
                await self.admin.warn(c, "spectator", None)

    # ================================================================== commands
    async def cmd_pacyclemap(self, data, client, cmd):
        """- cycle to the next map"""
        await self.g().cycle_map()

    async def cmd_pamaprestart(self, data, client, cmd):
        """- restart the current map"""
        await self.g().write("restart")

    async def cmd_pamapreload(self, data, client, cmd):
        """- reload the current map"""
        await self.g().write("reload")

    async def cmd_pamute(self, data, client, cmd):
        """<player> [<seconds>] - mute/unmute a player"""
        handle, secs = self.admin.split(data)
        t = await self.target(client, handle, cmd)
        if not t:
            return
        if t is not client and not self.admin.can_act(client, t):
            await client.message("^7You can't mute a higher level player")
            return
        secs = secs if secs.isdigit() else ""
        await self.g().write(f"mute {t.cid} {secs}".strip())
        await cmd.reply(f"^7{t.exact_name}^7 muted/unmuted")

    async def _punish(self, data, client, cmd, rcon_cmd, label):
        t = await self.target(client, data.split()[0] if data else "", cmd)
        if not t:
            return
        if t is not client and not self.admin.can_act(client, t):
            await client.message(f"^7You can't {label} a higher level player")
            return
        await self.g().write(f"{rcon_cmd} {t.cid}")

    async def cmd_panuke(self, data, client, cmd):
        """<player> - nuke a player"""
        await self._punish(data, client, cmd, "nuke", "nuke")

    async def cmd_paslap(self, data, client, cmd):
        """<player> [<times>] - slap a player"""
        handle, times = self.admin.split(data)
        n = min(int(times), 15) if times.isdigit() else 1
        for _ in range(n):
            await self._punish(handle, client, cmd, "slap", "slap")
            await asyncio.sleep(0.2)

    async def cmd_pakill(self, data, client, cmd):
        """<player> - kill a player"""
        await self._punish(data, client, cmd, "smite", "kill")

    async def cmd_paveto(self, data, client, cmd):
        """- veto the current vote"""
        await self.g().write("veto")

    async def cmd_pabigtext(self, data, client, cmd):
        """<text> - print a big message in the center of the screen"""
        if data:
            await self.g().bigtext(data)

    async def cmd_pashuffleteams(self, data, client, cmd):
        """- shuffle the teams"""
        await self.g().write("shuffleteams")

    async def cmd_paswapteams(self, data, client, cmd):
        """- swap red and blue"""
        await self.g().write("swapteams")

    async def cmd_paforce(self, data, client, cmd):
        """<player> <red|blue|spec|free> - force a player into a team"""
        handle, team = self.admin.split(data)
        team = {"r": "red", "red": "red", "b": "blue", "blue": "blue", "s": "spectator", "spec": "spectator",
                "spectator": "spectator", "f": "free", "free": "free"}.get(team.lower())
        if not team:
            await cmd.usage()
            return
        t = await self.target(client, handle, cmd)
        if t:
            await self.g().force_team(t.cid, team)
            await cmd.reply(f"^7{t.exact_name}^7 forced to ^2{team}")

    async def cmd_paswap(self, data, client, cmd):
        """<player1> <player2> - swap two players between teams"""
        h1, h2 = self.admin.split(data)
        a = await self.target(client, h1, cmd)
        b = await self.target(client, h2, cmd) if a else None
        if not a or not b:
            return
        if a.team == b.team or a.team not in (Team.RED, Team.BLUE) or b.team not in (Team.RED, Team.BLUE):
            await cmd.reply("^7Players must be in opposite teams")
            return
        await self.g().force_team(a.cid, b.team.label)
        await self.g().force_team(b.cid, a.team.label)
        a.team, b.team = b.team, a.team
        await cmd.reply(f"^7Swapped {a.exact_name}^7 and {b.exact_name}")

    async def cmd_pateams(self, data, client, cmd):
        """- balance teams by player count"""
        red, blue = self.team_sizes()
        if abs(len(red) - len(blue)) <= self.tb_difference:
            await cmd.reply(f"^7Teams are balanced (^1{len(red)}^7 vs ^4{len(blue)}^7)")
            return
        moved = await self.balance()
        await self.g().say(f"^7Teams balanced, moved {moved} player(s)")

    async def cmd_paadvise(self, data, client, cmd):
        """- report team balance"""
        red, blue = self.team_sizes()
        await cmd.reply(f"^7Red ^1{len(red)}^7 vs Blue ^4{len(blue)}^7"
                        + (" - ^3teams need balancing" if abs(len(red) - len(blue)) > self.tb_difference else ""))

    async def cmd_paskuffle(self, data, client, cmd):
        """- shuffle teams (random)"""
        await self.g().write("shuffleteams")
        await self.g().say("^7Teams shuffled")

    async def cmd_paautobalance(self, data, client, cmd):
        """<on|off> - toggle automatic team balancing"""
        v = data.strip().lower()
        if v in ON:
            self.tb_enabled = True
        elif v in OFF:
            self.tb_enabled = False
            self._unbalanced_since = None
        await cmd.reply(f"^7Autobalance is {'^2on' if self.tb_enabled else '^1off'}")

    async def teambalance_guard(self):
        if self.tb_enabled:
            await self.teambalance()

    async def cmd_papause(self, data, client, cmd):
        """- pause/unpause the game (match mode)"""
        await self.g().write("pause")

    async def cmd_paset(self, data, client, cmd):
        """<cvar> <value> - set a server cvar"""
        name, value = self.admin.split(data)
        if not name:
            await cmd.usage()
            return
        await self.set_and_tell(cmd, name, value)

    async def cmd_paget(self, data, client, cmd):
        """<cvar> - show a server cvar"""
        if not data:
            await cmd.usage()
            return
        await cmd.reply(f"^7{data.split()[0]} = ^2{await self.g().get_cvar(data.split()[0])}")

    async def cmd_paexec(self, data, client, cmd):
        """<file.cfg> - execute a server config file"""
        f = data.strip()
        if not f or "/" in f or "\\" in f or ";" in f:
            await cmd.usage()
            return
        await self.g().write(f"exec {f}")
        await cmd.reply(f"^7Executed {f}")

    async def cmd_paident(self, data, client, cmd):
        """[<player>] - show a player's identity"""
        t = client if not data else await self.target(client, data, cmd)
        if not t:
            return
        guid = t.guid[-8:] if client.max_level >= 20 else "********"
        await cmd.reply(f"^7ID: ^2{t.cid}^7 {t.exact_name}^7 @{t.id} lvl {t.masked_level} "
                        f"auth: {t.auth or '-'} guid: ...{guid}")

    async def cmd_pasetnextmap(self, data, client, cmd):
        """<map> - set the next map"""
        if not data:
            await cmd.usage()
            return
        hits = await self.g().find_map(data.strip())
        if len(hits) != 1:
            await cmd.reply("^7Maps matching: " + (", ".join(hits[:10]) if hits else "none"))
            return
        await self.set_and_tell(cmd, "g_nextmap", hits[0], "Next map")

    async def cmd_pagear(self, data, client, cmd):
        """[<g_gear value>|all] - show or set allowed gear (g_gear)"""
        v = data.strip()
        if not v:
            await cmd.reply(f"^7g_gear is ^2{await self.g().get_cvar('g_gear')}")
            return
        await self.set_and_tell(cmd, "g_gear", "0" if v.lower() == "all" else v, "g_gear")

    async def cmd_pamatch(self, data, client, cmd):
        """<on|off> - toggle match mode"""
        await self.onoff(data, cmd, "g_matchmode", "Match mode")
        v = data.strip().lower()
        if v in ON or v in OFF:
            self.bot.state.cvars["g_matchmode"] = "1" if v in ON else "0"
            if self.bots_enabled:
                await self.botsupport()   # no bots in match mode

    async def cmd_pabots(self, data, client, cmd):
        """[on|off] - show or toggle bot support"""
        v = data.strip().lower()
        if v in ON:
            self.bots_enabled = True
            self._bots_paused = False
            await self.g().set_cvar("bot_enable", 1)
            await self.g().set_cvar("g_spskill", self.bot_skill)
            await self.botsupport()
        elif v in OFF:
            self.bots_enabled = False
            await self.bots_off()
        bots = [c.name for c in self.bot.clients if c.is_bot]
        maps = "all maps" if "*" in self.bot_maps else (", ".join(self.bot_maps) or "no maps")
        await cmd.reply(f"^7Bots: {'^2on' if self.bots_enabled else '^1off'}^7, min players ^3{self.bot_minplayers}"
                        f"^7, skill ^3{self.bot_skill}^7, maps: {maps}"
                        + (f"^7. Online: {', '.join(bots)}" if bots else ""))
        if v in ON and not self.bots_allowed_here():
            await cmd.reply("^7Bots are not allowed on this map (or match mode is on)")

    async def cmd_paaddbot(self, data, client, cmd):
        """[<type>] [<skill 1-5>] [<red|blue|free>] [<name>] - add a bot (types e.g. boa, cheetah, cobra, raven, tiger; name from the list if not given)"""
        parts = data.split()
        bot_type = parts.pop(0).lower() if parts and parts[0].isalpha() and parts[0].lower() in self.bot_types \
            else None
        skill = int(parts.pop(0)) if parts and parts[0] in ("1", "2", "3", "4", "5") else None
        team = parts.pop(0).lower() if parts and parts[0].lower() in ("red", "blue", "free") else None
        name = bot_name(parts[0]) if parts else None
        if len(parts) > 1:
            await cmd.usage()
            return
        if name and any(clean_name(c.exact_name) == clean_name(name) for c in self.bot.clients):
            await cmd.reply(f"^7The name ^2{name}^7 is already used on the server")
            return
        added = await self.add_bot(bot_type, skill, team, name)
        if added:
            self._bots_paused = False
            await cmd.reply(f"^7Bot ^2{added}^7 added (skill {skill or self.bot_skill})")
        else:
            await cmd.reply("^7No free bot name left - add more names to botsupport.names")

    async def cmd_pakickbots(self, data, client, cmd):
        """- kick all bots (no new bots until the next map or !bots on)"""
        self._bots_paused = True
        self._bot_pending.clear()
        await self.g().set_cvar("bot_minplayers", 0)
        await self.g().write("kick allbots")
        await cmd.reply("^7All bots kicked")

    async def cmd_pabotskill(self, data, client, cmd):
        """[<1-5>] - show or set the skill of new bots"""
        v = data.strip()
        if v not in ("1", "2", "3", "4", "5"):
            await cmd.reply(f"^7Bot skill is ^3{self.bot_skill}^7 (1-5)")
            return
        self.bot_skill = int(v)
        await self.set_and_tell(cmd, "g_spskill", v, "Bot skill")

    async def cmd_paminbots(self, data, client, cmd):
        """[<number>] - fill the server with bots up to this many players"""
        v = data.strip()
        if not v.isdigit() or int(v) > 16:
            await cmd.reply(f"^7Bots fill up to ^3{self.bot_minplayers}^7 players")
            return
        self.bot_minplayers = int(v)
        await self.fill_bots()
        await cmd.reply(f"^7Bots fill up to ^3{self.bot_minplayers}^7 players")

    async def cmd_papublic(self, data, client, cmd):
        """<on|off> - make the server public (no password) or private (random password)"""
        v = data.strip().lower()
        if v in ON:
            await self.g().set_cvar("g_password", "")
            await cmd.reply("^7Server is now ^2public")
        elif v in OFF:
            pw = self.public_password or "".join(random.choices(string.ascii_lowercase + string.digits, k=6))
            await self.g().set_cvar("g_password", pw)
            await client.message(f"^7Server is now ^1private^7, password: ^3{pw}")
        else:
            await cmd.usage()

    async def cmd_pamoon(self, data, client, cmd):
        """<on|off> - moon mode (low gravity)"""
        v = data.strip().lower()
        if v in ON:
            await self.set_and_tell(cmd, "g_gravity", self.moon_gravity, "Moon mode ^2on^7, gravity")
        elif v in OFF:
            await self.set_and_tell(cmd, "g_gravity", self.default_gravity, "Moon mode ^1off^7, gravity")
        else:
            await cmd.usage()

    async def cmd_pasetgravity(self, data, client, cmd):
        """<value|def> - set gravity"""
        v = data.strip().lower()
        if v == "def":
            v = str(self.default_gravity)
        await self.int_cvar(v, cmd, "g_gravity", "Gravity")

    async def cmd_pavote(self, data, client, cmd):
        """<on|off> - allow or disallow voting"""
        v = data.strip().lower()
        if v in ON:
            await self.set_and_tell(cmd, "g_allowvote", 536870910, "Voting ^2on^7, g_allowvote")
        elif v in OFF:
            await self.set_and_tell(cmd, "g_allowvote", 0, "Voting ^1off^7, g_allowvote")
        else:
            await cmd.reply(f"^7g_allowvote is {await self.g().get_cvar('g_allowvote')}")

    async def cmd_pacaptain(self, data, client, cmd):
        """[<player>] - set a player as team captain (match mode)"""
        t = client if not data else await self.target(client, data, cmd)
        if t:
            await self.g().write(f"captain {t.cid}")

    async def cmd_pasub(self, data, client, cmd):
        """[<player>] - set a player as substitute (match mode)"""
        t = client if not data else await self.target(client, data, cmd)
        if t:
            await self.g().write(f"substitute {t.cid}")

    async def cmd_pastamina(self, data, client, cmd):
        """<default|regain|infinite> - set stamina behaviour"""
        v = {"default": 0, "regain": 1, "infinite": 2}.get(data.strip().lower())
        if v is None:
            await cmd.usage()
            return
        await self.set_and_tell(cmd, "g_stamina", v, "Stamina")

    # game types
    async def cmd_paffa(self, d, c, cmd):
        """- change game type to Free For All"""
        await self.gametype(cmd, "ffa")

    async def cmd_patdm(self, d, c, cmd):
        """- change game type to Team Death Match"""
        await self.gametype(cmd, "tdm")

    async def cmd_pats(self, d, c, cmd):
        """- change game type to Team Survivor"""
        await self.gametype(cmd, "ts")

    async def cmd_paftl(self, d, c, cmd):
        """- change game type to Follow The Leader"""
        await self.gametype(cmd, "ftl")

    async def cmd_pacah(self, d, c, cmd):
        """- change game type to Capture And Hold"""
        await self.gametype(cmd, "cah")

    async def cmd_pactf(self, d, c, cmd):
        """- change game type to Capture The Flag"""
        await self.gametype(cmd, "ctf")

    async def cmd_pabomb(self, d, c, cmd):
        """- change game type to Bomb"""
        await self.gametype(cmd, "bm")

    async def cmd_palms(self, d, c, cmd):
        """- change game type to Last Man Standing"""
        await self.gametype(cmd, "lms")

    async def cmd_pajump(self, d, c, cmd):
        """- change game type to Jump"""
        await self.gametype(cmd, "jump")

    async def cmd_pafreeze(self, d, c, cmd):
        """- change game type to Freeze Tag"""
        await self.gametype(cmd, "freeze")

    async def cmd_pagungame(self, d, c, cmd):
        """- change game type to Gun Game"""
        await self.gametype(cmd, "gungame")

    # cvar toggles
    async def cmd_pagoto(self, d, c, cmd):
        """<on|off> - allow goto (jump mode)"""
        await self.onoff(d, cmd, "g_allowgoto", "Goto")

    async def cmd_paskins(self, d, c, cmd):
        """<on|off> - allow client skins"""
        await self.onoff(d, cmd, "g_skins", "Client skins")

    async def cmd_pafunstuff(self, d, c, cmd):
        """<on|off> - allow funstuff"""
        await self.onoff(d, cmd, "g_funstuff", "Funstuff")

    async def cmd_painstagib(self, d, c, cmd):
        """<on|off> - instagib mode"""
        await self.onoff(d, cmd, "g_instagib", "Instagib")

    async def cmd_pahardcore(self, d, c, cmd):
        """<on|off> - hardcore mode"""
        await self.onoff(d, cmd, "g_hardcore", "Hardcore")

    async def cmd_pawaverespawns(self, d, c, cmd):
        """<on|off> - wave respawns"""
        await self.onoff(d, cmd, "g_waverespawns", "Wave respawns")

    async def cmd_parespawngod(self, d, c, cmd):
        """<seconds> - respawn protection time"""
        await self.int_cvar(d, cmd, "g_respawnprotection", "Respawn protection")

    async def cmd_parespawndelay(self, d, c, cmd):
        """<seconds> - respawn delay"""
        await self.int_cvar(d, cmd, "g_respawndelay", "Respawn delay")

    async def cmd_pacaplimit(self, d, c, cmd):
        """<number> - capture limit"""
        await self.int_cvar(d, cmd, "capturelimit", "Capture limit")

    async def cmd_patimelimit(self, d, c, cmd):
        """<minutes> - time limit"""
        await self.int_cvar(d, cmd, "timelimit", "Time limit")

    async def cmd_pafraglimit(self, d, c, cmd):
        """<number> - frag limit"""
        await self.int_cvar(d, cmd, "fraglimit", "Frag limit")

    async def cmd_pabluewave(self, d, c, cmd):
        """<seconds> - blue team wave respawn delay"""
        await self.int_cvar(d, cmd, "g_bluewave", "Blue wave")

    async def cmd_paredwave(self, d, c, cmd):
        """<seconds> - red team wave respawn delay"""
        await self.int_cvar(d, cmd, "g_redwave", "Red wave")

    async def cmd_pasetwave(self, d, c, cmd):
        """<seconds> - set both wave respawn delays"""
        await self.int_cvar(d, cmd, "g_bluewave", "Blue wave")
        await self.int_cvar(d, cmd, "g_redwave", "Red wave")

    async def cmd_pahotpotato(self, d, c, cmd):
        """<minutes> - hot potato time (bomb mode)"""
        await self.int_cvar(d, cmd, "g_hotpotato", "Hot potato")


PLUGIN = PowerAdminUrtPlugin
