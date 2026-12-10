"""xlrsync: pushes XLRstats to the public stats website b3pystats (https://github.com/Chris-The-Tuner/b3pystats).

Push only: the bot sends its changes to the website, nothing connects to the bot and no port is opened.

* SQLite triggers write the key of every changed XLRstats row into a small queue table. Every ``interval``
  the plugin sends the current content of the queued rows (and deletions) in batches, plus a short server
  status (map, players online). The website keeps its own copy and serves all pages from it.
* Extra statistics only the website shows (collected while XLRstats is active): opponents (who killed whom),
  kills/deaths per body part and player actions (flag captures, bomb plants, ...).
* Requests are signed with HMAC-SHA256 (timestamp + nonce + body hash), the key itself is never sent.
  IPs and GUIDs are never sent.

Signed string (joined with ``\\n``): ``b3pystats``, server id, timestamp, nonce, sha256(body) as hex.
Headers: ``X-B3-Server``, ``X-B3-Time``, ``X-B3-Nonce``, ``X-B3-Signature`` (hex HMAC-SHA256), ``X-B3-Gzip``.
"""
from __future__ import annotations

import asyncio
import gzip
import hashlib
import hmac
import json
import re
import secrets
import time
import urllib.error
import urllib.request

from .. import __version__
from ..events import EventType as E
from ..plugin import Plugin

PROTOCOL = 1

EXTRA_SCHEMA = """
CREATE TABLE IF NOT EXISTS xlrsync_state (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS xlrsync_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tbl TEXT NOT NULL,
    k1 NOT NULL,
    k2 NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_xlrsync_queue ON xlrsync_queue(tbl, k1, k2);
CREATE TABLE IF NOT EXISTS xlrsync_opponents (
    killer_id INTEGER NOT NULL, victim_id INTEGER NOT NULL, kills INTEGER DEFAULT 0,
    PRIMARY KEY (killer_id, victim_id)
);
CREATE TABLE IF NOT EXISTS xlrsync_bodyparts (
    player_id INTEGER NOT NULL, part TEXT NOT NULL, kills INTEGER DEFAULT 0, deaths INTEGER DEFAULT 0,
    PRIMARY KEY (player_id, part)
);
CREATE TABLE IF NOT EXISTS xlrsync_actions (
    player_id INTEGER NOT NULL, action TEXT NOT NULL, count INTEGER DEFAULT 0,
    PRIMARY KEY (player_id, action)
);
"""

# name in the payload -> (table, key columns, SELECT for the current rows)
TABLES: dict[str, tuple[str, tuple[str, ...], str]] = {
    "players": ("xlr_playerstats", ("client_id",),
                "SELECT s.client_id AS id, CASE WHEN s.fixed_name != '' THEN s.fixed_name ELSE c.name END AS name, "
                "s.kills, s.deaths, s.teamkills, s.teamdeaths, s.suicides, s.ratio, s.skill, s.assists, "
                "s.assistskill, s.curstreak, s.winstreak, s.losestreak, s.rounds, s.hide, "
                "c.connections, c.time_add AS first_seen, s.time_edit AS last_seen "
                "FROM xlr_playerstats s JOIN clients c ON c.id = s.client_id WHERE s.client_id = ?"),
    "weapons": ("xlr_weaponstats", ("id",),
                "SELECT id, name, kills, suicides, teamkills FROM xlr_weaponstats WHERE id = ?"),
    "maps": ("xlr_mapstats", ("id",),
             "SELECT id, name, kills, suicides, teamkills, rounds FROM xlr_mapstats WHERE id = ?"),
    "weaponusage": ("xlr_weaponusage", ("player_id", "weapon_id"),
                    "SELECT player_id, weapon_id, kills, deaths, suicides, teamkills, teamdeaths "
                    "FROM xlr_weaponusage WHERE player_id = ? AND weapon_id = ?"),
    "playermaps": ("xlr_playermaps", ("player_id", "map_id"),
                   "SELECT player_id, map_id, kills, deaths, teamkills, teamdeaths, suicides, rounds "
                   "FROM xlr_playermaps WHERE player_id = ? AND map_id = ?"),
    "opponents": ("xlrsync_opponents", ("killer_id", "victim_id"),
                  "SELECT killer_id, victim_id, kills FROM xlrsync_opponents WHERE killer_id = ? AND victim_id = ?"),
    "bodyparts": ("xlrsync_bodyparts", ("player_id", "part"),
                  "SELECT player_id, part, kills, deaths FROM xlrsync_bodyparts WHERE player_id = ? AND part = ?"),
    "actions": ("xlrsync_actions", ("player_id", "action"),
                "SELECT player_id, action, count FROM xlrsync_actions WHERE player_id = ? AND action = ?"),
}

ACTIVE = "(SELECT v FROM xlrsync_state WHERE k = 'active') = '1'"


def trigger_sql() -> str:
    parts = []
    for name, (table, keys, _sql) in TABLES.items():
        for ev, ref in (("INSERT", "NEW"), ("UPDATE", "NEW"), ("DELETE", "OLD")):
            k1 = f"{ref}.{keys[0]}"
            k2 = f"{ref}.{keys[1]}" if len(keys) > 1 else "0"
            parts.append(
                f"CREATE TRIGGER IF NOT EXISTS xlrsync_{name}_{ev.lower()} AFTER {ev} ON {table} WHEN {ACTIVE} "
                f"BEGIN INSERT INTO xlrsync_queue (tbl, k1, k2) VALUES ('{name}', {k1}, {k2}); END;")
    # a renamed player: his name is part of the "players" row
    parts.append(
        f"CREATE TRIGGER IF NOT EXISTS xlrsync_clients_name AFTER UPDATE OF name ON clients "
        f"WHEN {ACTIVE} AND NEW.name IS NOT OLD.name "
        f"AND EXISTS (SELECT 1 FROM xlr_playerstats WHERE client_id = NEW.id) "
        f"BEGIN INSERT INTO xlrsync_queue (tbl, k1, k2) VALUES ('players', NEW.id, 0); END;")
    # a player's stats were removed (!xlrinit, deleted client): remove his extra stats too
    parts.append(
        "CREATE TRIGGER IF NOT EXISTS xlrsync_cleanup AFTER DELETE ON xlr_playerstats BEGIN "
        "DELETE FROM xlrsync_opponents WHERE killer_id = OLD.client_id OR victim_id = OLD.client_id; "
        "DELETE FROM xlrsync_bodyparts WHERE player_id = OLD.client_id; "
        "DELETE FROM xlrsync_actions WHERE player_id = OLD.client_id; END;")
    return "\n".join(parts)


RE_SERVER_ID = re.compile(r"^[A-Za-z0-9_-]{1,32}$")


class XlrsyncPlugin(Plugin):
    name = "xlrsync"
    requires = ("xlrstats",)

    def on_load(self):
        c = self.config
        self.url = c.getstr("settings", "url", "").strip()
        self.server_id = c.getstr("settings", "server_id", "main").strip()
        self.key = c.getstr("settings", "key", "").strip()
        self.interval = max(15.0, c.getduration("settings", "interval", "1m") * 60)  # seconds
        self.batch_size = max(50, min(5000, c.getint("settings", "batch_size", 500)))
        self.max_batches = max(1, c.getint("settings", "max_batches_per_run", 20))
        self.gzip = c.getbool("settings", "gzip", True)
        self.timeout = max(5, c.getint("settings", "timeout", 20))
        self.max_queue = max(10000, c.getint("settings", "max_queue", 300000))
        self.show_online = c.getbool("settings", "show_online_players", True)
        self.collect_extra = c.getbool("settings", "extra_stats", True)
        self.verify_tls = c.getbool("settings", "verify_tls", True)
        self.last_result = "not sent yet"
        self.last_time = 0.0
        self.sent_rows = 0
        self._lock = asyncio.Lock()
        self.ready = False

        problems = []
        if not self.url.startswith(("http://", "https://")):
            problems.append("settings.url is not set")
        if len(self.key) < 32:
            problems.append("settings.key is missing or shorter than 32 characters "
                            f"(example: {secrets.token_hex(32)})")
        if not RE_SERVER_ID.match(self.server_id):
            problems.append("settings.server_id may only contain letters, digits, - and _ (max. 32)")
        if problems:
            for p in problems:
                self.log.error("xlrsync: %s - nothing is pushed", p)
        else:
            self.ready = True

        db = self.bot.storage
        db.executescript(EXTRA_SCHEMA)
        db.executescript(trigger_sql())
        if db.query_one("SELECT v FROM xlrsync_state WHERE k = 'epoch'") is None:
            # first start: a new "epoch" tells the website to drop old data of this server id
            db.execute("INSERT OR REPLACE INTO xlrsync_state (k, v) VALUES ('epoch', ?)", (secrets.token_hex(8),))
            self.queue_all()
        self.set_active(self.ready)

        if self.collect_extra:
            self.register_event(E.CLIENT_KILL, self.on_kill)
            self.register_event(E.CLIENT_ACTION, self.on_action)
        self.register_commands_from_config()

    async def on_startup(self):
        if self.ready:
            self.every(self.interval, self.push, initial_delay=10)

    async def on_stop(self):
        await super().on_stop()
        # without the plugin running nothing is queued (the triggers check this flag)
        self.set_active(False)

    # ================================================================== queue
    @property
    def db(self):
        return self.bot.storage

    def set_active(self, on: bool):
        self.db.execute("INSERT OR REPLACE INTO xlrsync_state (k, v) VALUES ('active', ?)", ("1" if on else "0",))

    @property
    def epoch(self) -> str:
        row = self.db.query_one("SELECT v FROM xlrsync_state WHERE k = 'epoch'")
        return row[0] if row else ""

    def queue_all(self):
        """Queue every row (full resend)."""
        self.db.execute("DELETE FROM xlrsync_queue")
        for name, (table, keys, _sql) in TABLES.items():
            k2 = keys[1] if len(keys) > 1 else "0"
            self.db.execute(f"INSERT INTO xlrsync_queue (tbl, k1, k2) SELECT '{name}', {keys[0]}, {k2} FROM {table}")
        n = self.queue_size()
        self.log.info("xlrsync: %d rows queued for a full sync", n)
        return n

    def queue_size(self) -> int:
        return int(self.db.query_one("SELECT COUNT(*) FROM xlrsync_queue")[0])

    def build_batch(self) -> tuple[dict, list[tuple]]:
        """Up to ``batch_size`` distinct changed keys -> (rows/deletes, keys to remove after success)."""
        top = self.db.query_one("SELECT MAX(id) FROM xlrsync_queue")[0]
        if top is None:
            return {}, []
        keys = self.db.query(
            "SELECT tbl, k1, k2 FROM xlrsync_queue WHERE id <= ? GROUP BY tbl, k1, k2 ORDER BY MIN(id) LIMIT ?",
            (top, self.batch_size))
        rows: dict[str, list] = {}
        deletes: dict[str, list] = {}
        done = []
        for r in keys:
            name, k1, k2 = r["tbl"], r["k1"], r["k2"]
            done.append((top, name, k1, k2))
            spec = TABLES.get(name)
            if spec is None:
                continue
            params = (k1,) if len(spec[1]) == 1 else (k1, k2)
            row = self.db.query_one(spec[2], params)
            if row is None:
                deletes.setdefault(name, []).append(list(params) if len(params) > 1 else params[0])
            else:
                rows.setdefault(name, []).append({k: row[k] for k in row.keys()})
        return {"rows": rows, "deletes": deletes}, done

    def ack(self, done: list[tuple]):
        # rows changed again while sending got a higher id and stay in the queue
        self.db.db.executemany("DELETE FROM xlrsync_queue WHERE id <= ? AND tbl = ? AND k1 = ? AND k2 = ?", done)
        self.db.db.commit()

    # ================================================================== extra stats
    def _xlr(self):
        x = self.plugin("xlrstats")
        return x if x is not None and x.active else None

    def _bump(self, table: str, keys: dict, field: str):
        cols = ", ".join(keys)
        self.db.execute(f"INSERT OR IGNORE INTO {table} ({cols}) VALUES ({', '.join('?' * len(keys))})",
                        tuple(keys.values()))
        where = " AND ".join(f"{k} = ?" for k in keys)
        self.db.execute(f"UPDATE {table} SET {field} = {field} + 1 WHERE {where}", tuple(keys.values()))

    async def on_kill(self, event):
        x = self._xlr()
        if x is None:
            return
        killer, victim, data = event.client, event.target, event.data or {}
        k_ok, v_ok = x.tracked(killer), x.tracked(victim)
        part = str(data.get("hitloc") or "body")[:24]
        if k_ok and v_ok:
            self._bump("xlrsync_opponents", {"killer_id": killer.id, "victim_id": victim.id}, "kills")
        if k_ok:
            self._bump("xlrsync_bodyparts", {"player_id": killer.id, "part": part}, "kills")
        if v_ok:
            self._bump("xlrsync_bodyparts", {"player_id": victim.id, "part": part}, "deaths")

    async def on_action(self, event):
        x = self._xlr()
        if x is None or not x.tracked(event.client) or not event.data:
            return
        self._bump("xlrsync_actions", {"player_id": event.client.id, "action": str(event.data)[:40]}, "count")

    # ================================================================== push
    def server_info(self) -> dict:
        st = self.bot.state
        cfg = self.bot.config
        x = self.plugin("xlrstats")
        info = {
            "hostname": st.cvars.get("sv_hostname", ""),
            "map": st.map_name,
            "gametype": st.game_type,
            "address": f"{cfg.getstr('server', 'public_ip', '')}:{cfg.getint('server', 'port', 27960)}"
            if cfg.getstr("server", "public_ip", "") else "",
            "parser": self.bot.game.name,
            "version": __version__,
            "xlr_active": bool(x and x.active),
            "time": int(time.time()),
        }
        if self.show_online:
            info["players"] = [
                {"id": c.id, "name": c.name, "team": c.team.label, "bot": bool(c.is_bot)}
                for c in self.bot.clients if c.connected
            ]
        return info

    def sign(self, body: bytes) -> dict:
        ts = str(int(time.time()))
        nonce = secrets.token_hex(16)
        msg = "\n".join(("b3pystats", self.server_id, ts, nonce, hashlib.sha256(body).hexdigest()))
        sig = hmac.new(self.key.encode(), msg.encode(), hashlib.sha256).hexdigest()
        return {"X-B3-Server": self.server_id, "X-B3-Time": ts, "X-B3-Nonce": nonce, "X-B3-Signature": sig}

    def _post(self, payload: dict) -> dict:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        headers = {"Content-Type": "application/json", "User-Agent": f"b3py/{__version__} (+xlrsync)"}
        if self.gzip and len(body) > 2048:
            body = gzip.compress(body, 6)
            headers["X-B3-Gzip"] = "1"
        headers.update(self.sign(body))
        req = urllib.request.Request(self.url, data=body, method="POST", headers=headers)
        ctx = None
        if self.url.startswith("https://") and not self.verify_tls:
            import ssl
            ctx = ssl._create_unverified_context()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=ctx) as r:
                text = r.read(65536).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            text = e.read(65536).decode("utf-8", "replace")
        try:
            return json.loads(text)
        except ValueError:
            return {"ok": False, "error": f"unexpected answer: {text[:120]!r}"}

    async def push(self) -> str:
        """Send the server status and all queued changes (in batches)."""
        if not self.ready:
            return "not configured"
        async with self._lock:
            if self.queue_size() > self.max_queue:
                self.log.warning("xlrsync: queue larger than %d rows - switching to a full sync", self.max_queue)
                self.queue_all()
            sent = 0
            result = "ok"
            for i in range(self.max_batches):
                batch, done = self.build_batch()
                payload = {"v": PROTOCOL, "epoch": self.epoch, "server": self.server_info(),
                           "rows": batch.get("rows", {}), "deletes": batch.get("deletes", {})}
                try:
                    answer = await asyncio.to_thread(self._post, payload)
                except Exception as e:  # network problems must never disturb the bot
                    answer = {"ok": False, "error": str(e)}
                if not answer.get("ok"):
                    result = f"error: {answer.get('error', 'unknown')}"
                    break
                if done:
                    self.ack(done)
                    sent += len(done)
                if answer.get("full"):
                    # the website has no (or other) data for this server: send everything
                    self.queue_all()
                    continue
                if not done or self.queue_size() == 0:
                    break
            self.sent_rows += sent
            self.last_result, self.last_time = (f"ok ({sent} rows)" if result == "ok" else result), time.time()
            (self.log.debug if result == "ok" else self.log.warning)("xlrsync push: %s", self.last_result)
            return self.last_result

    # ================================================================== commands
    async def cmd_xlrsync(self, data, client, cmd):
        """[now|full] - show the stats push status, push now or resend everything"""
        arg = data.strip().lower()
        if not self.ready:
            await client.message("^7xlrsync: ^1not configured^7 (url/key/server_id) - see the bot log")
            return
        if arg == "full":
            n = self.queue_all()
            await client.message(f"^7xlrsync: ^3{n}^7 rows queued, pushing...")
            arg = "now"
        if arg == "now":
            await self.push()
        ago = f" ({int(time.time() - self.last_time)}s ago)" if self.last_time else ""
        host = self.url.split("/")[2] if "//" in self.url else self.url
        await client.message(f"^7xlrsync: {host} - {self.last_result}{ago}, queue ^3{self.queue_size()}")


PLUGIN = XlrsyncPlugin
