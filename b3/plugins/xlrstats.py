"""XLRstats: persistent player statistics with ELO skill (like the original B3)."""
from __future__ import annotations

import time
from string import Template

from ..events import EventType as E
from ..plugin import Plugin

SCHEMA = """
CREATE TABLE IF NOT EXISTS xlr_playerstats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id INTEGER NOT NULL UNIQUE REFERENCES clients(id) ON DELETE CASCADE,
    kills INTEGER DEFAULT 0, deaths INTEGER DEFAULT 0,
    teamkills INTEGER DEFAULT 0, teamdeaths INTEGER DEFAULT 0, suicides INTEGER DEFAULT 0,
    ratio REAL DEFAULT 0, skill REAL DEFAULT 1000,
    assists INTEGER DEFAULT 0, assistskill REAL DEFAULT 0,
    curstreak INTEGER DEFAULT 0, winstreak INTEGER DEFAULT 0, losestreak INTEGER DEFAULT 0,
    rounds INTEGER DEFAULT 0, hide INTEGER DEFAULT 0, fixed_name TEXT DEFAULT '',
    time_edit INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_xlr_skill ON xlr_playerstats(skill);
CREATE TABLE IF NOT EXISTS xlr_weaponstats (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE,
    kills INTEGER DEFAULT 0, suicides INTEGER DEFAULT 0, teamkills INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS xlr_weaponusage (
    player_id INTEGER NOT NULL, weapon_id INTEGER NOT NULL,
    kills INTEGER DEFAULT 0, deaths INTEGER DEFAULT 0, suicides INTEGER DEFAULT 0,
    teamkills INTEGER DEFAULT 0, teamdeaths INTEGER DEFAULT 0,
    PRIMARY KEY (player_id, weapon_id)
);
CREATE TABLE IF NOT EXISTS xlr_mapstats (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE,
    kills INTEGER DEFAULT 0, suicides INTEGER DEFAULT 0, teamkills INTEGER DEFAULT 0, rounds INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS xlr_playermaps (
    player_id INTEGER NOT NULL, map_id INTEGER NOT NULL,
    kills INTEGER DEFAULT 0, deaths INTEGER DEFAULT 0, teamkills INTEGER DEFAULT 0,
    teamdeaths INTEGER DEFAULT 0, suicides INTEGER DEFAULT 0, rounds INTEGER DEFAULT 0,
    PRIMARY KEY (player_id, map_id)
);
"""

FIELDS = ("kills", "deaths", "teamkills", "teamdeaths", "suicides", "ratio", "skill", "assists",
          "assistskill", "curstreak", "winstreak", "losestreak", "rounds", "hide", "fixed_name")


class Stats(dict):
    """A row of xlr_playerstats (dict with attribute access)."""
    __getattr__ = dict.get

    def __setattr__(self, k, v):
        self[k] = v


class XlrstatsPlugin(Plugin):
    name = "xlrstats"

    def on_load(self):
        c = self.config
        self.min_players = c.getint("settings", "minplayers", 3)
        self.min_level = c.getlevel("settings", "minlevel", 0)
        self.default_skill = c.getfloat("settings", "defaultskill", 1000)
        self.k_high = c.getfloat("settings", "Kfactor_high", 16)
        self.k_low = c.getfloat("settings", "Kfactor_low", 4)
        self.k_switch = c.getint("settings", "Kswitch_confrontations", 50)
        self.steepness = c.getfloat("settings", "steepness", 600)
        self.kill_bonus = c.getfloat("settings", "kill_bonus", 1.5)
        self.assist_bonus = c.getfloat("settings", "assist_bonus", 0.5)
        self.suicide_penalty = c.getfloat("settings", "suicide_penalty_percent", 0.05)
        self.tk_penalty = c.getfloat("settings", "tk_penalty_percent", 0.1)
        self.provisional = c.getbool("settings", "provisional_ranking", True)
        self.exclude_bots = c.getbool("settings", "exclude_bots", True)
        self.announce = c.getbool("settings", "announce", False)
        self.silent = c.getbool("settings", "silent", False)
        self.weapon_factors = {}
        for k, v in c.section("weapons").items():
            try:
                self.weapon_factors[str(k).lower()] = float(v)
            except (TypeError, ValueError):
                self.log.warning("Invalid weapon factor %s = %r", k, v)
        self.messages = {
            "cmd_xlrstats": "^3XLR Stats: ^7$name ^7: K ^2$kills ^7D ^3$deaths ^7TK ^1$teamkills "
                            "^7Ratio ^5$ratio ^7Skill ^3$skill",
            "cmd_xlrtopstats": "^3# $number: ^7$name ^7: Skill ^3$skill ^7Ratio ^5$ratio ^7Kills: ^2$kills",
        }
        self.messages.update(c.section("messages"))
        self.active = False
        self.bot.storage.executescript(SCHEMA)

        self.register_event(E.CLIENT_KILL, self.on_kill)
        self.register_event(E.CLIENT_KILL_TEAM, self.on_teamkill)
        self.register_event(E.CLIENT_SUICIDE, self.on_suicide)
        self.register_event(E.CLIENT_ASSIST, self.on_assist)
        self.register_event(E.GAME_ROUND_START, self.on_round_start)
        self.register_event(E.CLIENT_AUTH, self.on_players_changed)
        self.register_event(E.CLIENT_DISCONNECT, self.on_players_changed)
        self.register_commands_from_config()

    async def on_startup(self):
        await self.check_min_players(round_start=True)

    # ================================================================== DB
    @property
    def db(self):
        return self.bot.storage

    def tracked(self, client) -> bool:
        if client is None or not client.id:
            return False
        if client.is_bot and self.exclude_bots:
            return False
        return client.max_level >= self.min_level

    def load(self, client) -> Stats | None:
        if not self.tracked(client):
            return None
        row = self.db.query_one("SELECT * FROM xlr_playerstats WHERE client_id = ?", (client.id,))
        if row is None:
            s = Stats({f: 0 for f in FIELDS})
            s.skill = self.default_skill
            s.fixed_name = ""
            s.client_id = client.id
            s._new = True
        else:
            s = Stats({k: row[k] for k in row.keys()})
            s._new = False
        s.Kfactor = self.k_low if (s.kills + s.deaths) > self.k_switch else self.k_high
        return s

    def save(self, s: Stats):
        vals = [s[f] for f in FIELDS]
        if s._new:
            self.db.execute(
                f"INSERT INTO xlr_playerstats (client_id, {', '.join(FIELDS)}, time_edit) "
                f"VALUES (?, {', '.join('?' * len(FIELDS))}, ?)",
                (s.client_id, *vals, int(time.time())))
            s._new = False
        else:
            self.db.execute(
                f"UPDATE xlr_playerstats SET {', '.join(f + '=?' for f in FIELDS)}, time_edit=? WHERE client_id=?",
                (*vals, int(time.time()), s.client_id))

    def _weapon_id(self, name: str) -> int:
        self.db.execute("INSERT OR IGNORE INTO xlr_weaponstats (name) VALUES (?)", (name,))
        return self.db.query_one("SELECT id FROM xlr_weaponstats WHERE name = ?", (name,))[0]

    def _map_id(self) -> int | None:
        name = self.bot.state.map_name
        if not name:
            return None
        self.db.execute("INSERT OR IGNORE INTO xlr_mapstats (name) VALUES (?)", (name,))
        return self.db.query_one("SELECT id FROM xlr_mapstats WHERE name = ?", (name,))[0]

    def _bump(self, table: str, keys: dict, field: str):
        cols = ", ".join(keys)
        self.db.execute(f"INSERT OR IGNORE INTO {table} ({cols}) VALUES ({', '.join('?' * len(keys))})",
                        tuple(keys.values()))
        where = " AND ".join(f"{k}=?" for k in keys)
        self.db.execute(f"UPDATE {table} SET {field} = {field} + 1 WHERE {where}", tuple(keys.values()))

    def record_weapon_map(self, weapon_name: str, killer, victim, kind: str):
        wid = self._weapon_id(weapon_name)
        mid = self._map_id()
        wfield = {"kill": "kills", "teamkill": "teamkills", "suicide": "suicides"}[kind]
        self.db.execute(f"UPDATE xlr_weaponstats SET {wfield} = {wfield} + 1 WHERE id = ?", (wid,))
        if mid:
            self.db.execute(f"UPDATE xlr_mapstats SET {wfield} = {wfield} + 1 WHERE id = ?", (mid,))
        if killer is not None and self.tracked(killer):
            self._bump("xlr_weaponusage", {"player_id": killer.id, "weapon_id": wid}, wfield)
            if mid:
                self._bump("xlr_playermaps", {"player_id": killer.id, "map_id": mid}, wfield)
        if victim is not None and kind != "suicide" and self.tracked(victim):
            vfield = "deaths" if kind == "kill" else "teamdeaths"
            self._bump("xlr_weaponusage", {"player_id": victim.id, "weapon_id": wid}, vfield)
            if mid:
                self._bump("xlr_playermaps", {"player_id": victim.id, "map_id": mid}, vfield)

    # ================================================================== logic
    def win_prob(self, player_skill: float, opponent_skill: float) -> float:
        return 1 / (10 ** ((opponent_skill - player_skill) / self.steepness) + 1)

    def weapon_factor(self, data: dict) -> float:
        for key in (data.get("weapon_name", ""), data.get("weapon", "")):
            if key and key.lower() in self.weapon_factors:
                return self.weapon_factors[key.lower()]
        return 1.0

    async def check_min_players(self, round_start=False):
        n = len([c for c in self.bot.clients if not (c.is_bot and self.exclude_bots)])
        if n < self.min_players and self.active and round_start:
            self.active = False
            self.log.info("XLRstats disabled: not enough players (%d)", n)
            if not self.silent:
                await self.bot.game.say("^5XLRstats^7 disabled: not enough players online!")
        elif n >= self.min_players and not self.active:
            self.active = True
            self.log.info("XLRstats active (%d players)", n)
            if not self.silent:
                await self.bot.game.say("^5XLRstats^7 enabled: now collecting stats!")

    async def on_players_changed(self, event):
        await self.check_min_players()

    async def on_round_start(self, event):
        await self.check_min_players(round_start=True)
        if not self.active:
            return
        mid = self._map_id()
        if mid and event.extra.get("new_map", True):
            self.db.execute("UPDATE xlr_mapstats SET rounds = rounds + 1 WHERE id = ?", (mid,))
        for c in self.bot.clients:
            s = self.load(c)
            if s:
                s.rounds += 1
                self.save(s)
                if mid:
                    self._bump("xlr_playermaps", {"player_id": c.id, "map_id": mid}, "rounds")

    async def on_kill(self, event):
        if not self.active:
            return
        killer, victim, data = event.client, event.target, event.data or {}
        ks, vs = self.load(killer), self.load(victim)
        if ks is None and vs is None:
            return
        anon_k, anon_v = ks is None, vs is None
        if anon_k:
            ks = Stats(skill=self.default_skill, kills=0, deaths=0, Kfactor=self.k_high)
        if anon_v:
            vs = Stats(skill=self.default_skill, kills=0, deaths=0, Kfactor=self.k_high)
        killer_prob = self.win_prob(ks.skill, vs.skill)
        victim_prob = 1 - killer_prob
        wf = self.weapon_factor(data)
        both_prov = (self.provisional and (ks.kills + ks.deaths) < self.k_switch
                     and (vs.kills + vs.deaths) < self.k_switch)
        victim_settled = (vs.kills + vs.deaths) > self.k_switch
        killer_settled = (ks.kills + ks.deaths) > self.k_switch

        if not anon_k:
            old = ks.skill
            ks.skill = ks.skill + self.kill_bonus * ks.Kfactor * wf * (1 - killer_prob)
            ks.kills += 1
            ks.ratio = ks.kills / ks.deaths if ks.deaths else 0.0
            ks.curstreak = ks.curstreak + 1 if ks.curstreak > 0 else 1
            ks.winstreak = max(ks.winstreak, ks.curstreak)
            if not (both_prov or victim_settled or not self.provisional or anon_v):
                ks.skill = old  # provisional ranking: the victim is not ranked yet
            self.save(ks)
            if self.announce and not ks.hide:
                await killer.message(f"^5XLRstats:^7 Killed {victim.exact_name}^7 -> skill: "
                                     f"^2{ks.skill - old:+.2f}^7 -> ^2{ks.skill:.2f}")
        if not anon_v:
            old = vs.skill
            vs.skill = vs.skill + vs.Kfactor * wf * (0 - victim_prob)
            vs.deaths += 1
            vs.ratio = vs.kills / vs.deaths
            vs.curstreak = vs.curstreak - 1 if vs.curstreak < 0 else -1
            vs.losestreak = min(vs.losestreak, vs.curstreak)
            if not (both_prov or killer_settled or not self.provisional or anon_k):
                vs.skill = old
            self.save(vs)
            if self.announce and not vs.hide:
                await victim.message(f"^5XLRstats:^7 Killed by {killer.exact_name}^7 -> skill: "
                                     f"^1{vs.skill - old:+.2f}^7 -> ^2{vs.skill:.2f}")
        self.record_weapon_map(data.get("weapon_name") or data.get("weapon", "?"), killer, victim, "kill")

    async def on_assist(self, event):
        if not self.active:
            return
        assister, victim = event.client, event.target
        s = self.load(assister)
        if s is None:
            return
        vs = self.load(victim)
        vskill = vs.skill if vs else self.default_skill
        bonus = self.assist_bonus * s.Kfactor * (1 - self.win_prob(s.skill, vskill))
        s.skill += bonus
        s.assistskill += bonus
        s.assists += 1
        self.save(s)

    async def on_teamkill(self, event):
        if not self.active:
            return
        killer, victim, data = event.client, event.target, event.data or {}
        ks, vs = self.load(killer), self.load(victim)
        if ks:
            ks.skill = (1 - self.tk_penalty / 100.0) * ks.skill
            ks.teamkills += 1
            ks.curstreak = 0
            self.save(ks)
        if vs:
            vs.teamdeaths += 1
            self.save(vs)
        self.record_weapon_map(data.get("weapon_name") or data.get("weapon", "?"), killer, victim, "teamkill")

    async def on_suicide(self, event):
        if not self.active:
            return
        client, data = event.client, event.data or {}
        s = self.load(client)
        if s:
            s.skill = (1 - self.suicide_penalty / 100.0) * s.skill
            s.suicides += 1
            s.curstreak = s.curstreak - 1 if s.curstreak < 0 else -1
            s.losestreak = min(s.losestreak, s.curstreak)
            self.save(s)
        self.record_weapon_map(data.get("weapon_name") or data.get("weapon", "?"), client, None, "suicide")

    # ================================================================== commands
    def m(self, key, **kw):
        return Template(self.messages.get(key, key)).safe_substitute(**kw)

    async def cmd_xlrstats(self, data, client, cmd):
        """[<player>] - show XLRstats"""
        t = client
        if data:
            t = await self.plugin("admin").find_target_db(client, data, cmd.reply)
            if not t:
                return
        s = self.load(t)
        if not s or s._new:
            await cmd.reply(f"^3XLR Stats: ^7{t.exact_name}^7 has no stats yet")
            return
        if s.hide and t is not client:
            await cmd.reply(f"^3XLR Stats: ^7stats of {t.exact_name}^7 are hidden")
            return
        await cmd.reply(self.m("cmd_xlrstats", name=s.fixed_name or t.exact_name, kills=s.kills, deaths=s.deaths,
                               teamkills=s.teamkills, ratio=f"{s.ratio:.2f}", skill=f"{s.skill:.2f}",
                               assists=s.assists))

    async def cmd_xlrtopstats(self, data, client, cmd):
        """[<number>] - list the top skilled players"""
        n = min(int(data), 10) if data.strip().isdigit() else 3
        rows = self.db.query(
            "SELECT s.*, c.name FROM xlr_playerstats s JOIN clients c ON c.id = s.client_id "
            "WHERE s.hide = 0 AND (s.kills + s.deaths) >= ? ORDER BY s.skill DESC LIMIT ?",
            (min(self.k_switch, 50), n))
        if not rows:
            await cmd.reply("^3XLR Stats: ^7no top players yet")
        for i, r in enumerate(rows, 1):
            await cmd.reply(self.m("cmd_xlrtopstats", number=i, name=r["fixed_name"] or r["name"],
                                   skill=f"{r['skill']:.2f}", ratio=f"{r['ratio']:.2f}", kills=r["kills"]))

    async def cmd_xlrhide(self, data, client, cmd):
        """<player> <on|off> - hide/show a player in XLRstats"""
        handle, onoff = self.plugin("admin").split(data)
        t = await self.plugin("admin").find_target_db(client, handle, cmd.reply) if handle else None
        if not t or onoff.lower() not in ("on", "off"):
            if not handle or onoff.lower() not in ("on", "off"):
                await cmd.usage()
            return
        s = self.load(t)
        if s:
            s.hide = 1 if onoff.lower() == "on" else 0
            self.save(s)
            await cmd.reply(f"^7XLRstats for {t.exact_name}^7 {'hidden' if s.hide else 'visible'}")

    async def cmd_xlrid(self, data, client, cmd):
        """<id> - link your XLRstats name to a fixed name"""
        name = data.strip()
        s = self.load(client)
        if not s:
            return
        s.fixed_name = name[:32]
        self.save(s)
        await client.message(f"^3XLR Stats:^7 name fixed to {name}" if name else "^3XLR Stats:^7 fixed name removed")

    async def cmd_xlrstatus(self, data, client, cmd):
        """- show XLRstats status"""
        await cmd.reply(f"^3XLR Stats:^7 {'^2active' if self.active else '^1inactive'}^7, "
                        f"min players {self.min_players}")

    async def cmd_xlrinit(self, data, client, cmd):
        """confirm - reset ALL XLRstats data"""
        if data.strip() != "confirm":
            await client.message("^7This deletes ALL stats. Type ^3!xlrinit confirm")
            return
        for t in ("xlr_playerstats", "xlr_weaponstats", "xlr_weaponusage", "xlr_mapstats", "xlr_playermaps"):
            self.db.execute(f"DELETE FROM {t}")
        await cmd.reply("^3XLR Stats:^7 all stats have been reset")


PLUGIN = XlrstatsPlugin
