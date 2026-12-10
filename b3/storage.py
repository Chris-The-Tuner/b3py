"""SQLite storage: players, aliases, IPs, penalties."""
from __future__ import annotations

import logging
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("b3.storage")

SCHEMA = """
CREATE TABLE IF NOT EXISTS clients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guid TEXT NOT NULL UNIQUE,
    auth TEXT DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    ip TEXT DEFAULT '',
    greeting TEXT DEFAULT '',
    connections INTEGER DEFAULT 0,
    group_level INTEGER DEFAULT 0,
    mask_level INTEGER DEFAULT 0,
    time_add INTEGER DEFAULT 0,
    time_edit INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_clients_name ON clients(name);
CREATE INDEX IF NOT EXISTS idx_clients_ip ON clients(ip);
CREATE INDEX IF NOT EXISTS idx_clients_auth ON clients(auth);

CREATE TABLE IF NOT EXISTS aliases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    alias TEXT NOT NULL,
    num_used INTEGER DEFAULT 1,
    time_add INTEGER DEFAULT 0,
    time_edit INTEGER DEFAULT 0,
    UNIQUE(client_id, alias)
);
CREATE INDEX IF NOT EXISTS idx_aliases_alias ON aliases(alias);

CREATE TABLE IF NOT EXISTS ipaliases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    ip TEXT NOT NULL,
    num_used INTEGER DEFAULT 1,
    time_add INTEGER DEFAULT 0,
    time_edit INTEGER DEFAULT 0,
    UNIQUE(client_id, ip)
);
CREATE INDEX IF NOT EXISTS idx_ipaliases_ip ON ipaliases(ip);

CREATE TABLE IF NOT EXISTS penalties (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    type TEXT NOT NULL,              -- Ban, TempBan, Kick, Warning, Notice
    client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    admin_id INTEGER DEFAULT 0,
    duration REAL DEFAULT 0,         -- minutes, -1 = permanent
    inactive INTEGER DEFAULT 0,
    keyword TEXT DEFAULT '',
    reason TEXT DEFAULT '',
    data TEXT DEFAULT '',
    time_add INTEGER DEFAULT 0,
    time_edit INTEGER DEFAULT 0,
    time_expire INTEGER DEFAULT -1   -- -1 = never expires
);
CREATE INDEX IF NOT EXISTS idx_pen_client ON penalties(client_id, type, inactive);
"""


@dataclass
class Penalty:
    id: int
    type: str
    client_id: int
    admin_id: int
    duration: float
    inactive: int
    keyword: str
    reason: str
    data: str
    time_add: int
    time_edit: int
    time_expire: int

    @property
    def is_active(self) -> bool:
        if self.inactive:
            return False
        return self.time_expire == -1 or self.time_expire > time.time()


class Storage:
    def __init__(self, path: str | Path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.execute("PRAGMA journal_mode = WAL")
        self.db.executescript(SCHEMA)
        self.db.commit()
        log.info("Database: %s", self.path)

    # ---------------------------------------------------------------- general
    def execute(self, sql: str, params=()) -> sqlite3.Cursor:
        cur = self.db.execute(sql, params)
        self.db.commit()
        return cur

    def query(self, sql: str, params=()) -> list[sqlite3.Row]:
        return self.db.execute(sql, params).fetchall()

    def query_one(self, sql: str, params=()) -> sqlite3.Row | None:
        return self.db.execute(sql, params).fetchone()

    def executescript(self, script: str):
        self.db.executescript(script)
        self.db.commit()

    def close(self):
        self.db.close()

    # ---------------------------------------------------------------- clients
    def get_client_by_guid(self, guid: str):
        return self.query_one("SELECT * FROM clients WHERE guid = ?", (guid,))

    def get_client(self, client_id: int):
        return self.query_one("SELECT * FROM clients WHERE id = ?", (client_id,))

    def create_client(self, guid: str, name: str, ip: str, auth: str = "") -> int:
        now = int(time.time())
        cur = self.execute(
            "INSERT INTO clients (guid, auth, name, ip, connections, time_add, time_edit) "
            "VALUES (?, ?, ?, ?, 0, ?, ?)",
            (guid, auth or "", name, ip, now, now),
        )
        return cur.lastrowid

    def save_client(self, client) -> None:
        self.execute(
            "UPDATE clients SET name=?, ip=?, auth=?, greeting=?, connections=?, group_level=?, "
            "mask_level=?, time_edit=? WHERE id=?",
            (client.name, client.ip, client.auth or "", client.greeting, client.connections,
             client.group_level, client.mask_level, int(time.time()), client.id),
        )

    def find_clients(self, term: str, limit: int = 15):
        like = f"%{term}%"
        return self.query(
            "SELECT DISTINCT c.* FROM clients c LEFT JOIN aliases a ON a.client_id = c.id "
            "WHERE c.name LIKE ? OR a.alias LIKE ? OR c.auth LIKE ? "
            "ORDER BY c.time_edit DESC LIMIT ?",
            (like, like, like, limit),
        )

    def clients_by_ip(self, ip: str, limit: int = 15):
        return self.query(
            "SELECT DISTINCT c.* FROM clients c LEFT JOIN ipaliases i ON i.client_id = c.id "
            "WHERE c.ip = ? OR i.ip = ? ORDER BY c.time_edit DESC LIMIT ?",
            (ip, ip, limit),
        )

    def clients_with_level(self, min_level: int):
        return self.query(
            "SELECT * FROM clients WHERE group_level >= ? ORDER BY group_level DESC, name",
            (min_level,),
        )

    def count_level(self, level: int) -> int:
        row = self.query_one("SELECT COUNT(*) FROM clients WHERE group_level >= ?", (level,))
        return int(row[0])

    # ---------------------------------------------------------------- aliases
    def add_alias(self, client_id: int, alias: str):
        now = int(time.time())
        self.execute(
            "INSERT INTO aliases (client_id, alias, num_used, time_add, time_edit) VALUES (?,?,1,?,?) "
            "ON CONFLICT(client_id, alias) DO UPDATE SET num_used = num_used + 1, time_edit = excluded.time_edit",
            (client_id, alias, now, now),
        )

    def add_ip_alias(self, client_id: int, ip: str):
        if not ip:
            return
        now = int(time.time())
        self.execute(
            "INSERT INTO ipaliases (client_id, ip, num_used, time_add, time_edit) VALUES (?,?,1,?,?) "
            "ON CONFLICT(client_id, ip) DO UPDATE SET num_used = num_used + 1, time_edit = excluded.time_edit",
            (client_id, ip, now, now),
        )

    def get_aliases(self, client_id: int):
        return self.query(
            "SELECT alias, num_used FROM aliases WHERE client_id = ? ORDER BY num_used DESC", (client_id,)
        )

    # ---------------------------------------------------------------- penalties
    def add_penalty(self, ptype: str, client_id: int, *, admin_id: int = 0, duration: float = 0,
                    keyword: str = "", reason: str = "", data: str = "") -> int:
        now = int(time.time())
        if duration is None or duration < 0:
            expire = -1
            duration = -1
        elif ptype in ("Kick", "Notice"):
            expire = now
        else:
            expire = now + int(duration * 60)
        cur = self.execute(
            "INSERT INTO penalties (type, client_id, admin_id, duration, keyword, reason, data, "
            "time_add, time_edit, time_expire) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (ptype, client_id, admin_id or 0, duration, keyword, reason, data, now, now, expire),
        )
        return cur.lastrowid

    @staticmethod
    def _pen(row) -> Penalty:
        return Penalty(**{k: row[k] for k in row.keys()})

    def get_penalties(self, client_id: int, types: tuple[str, ...], active_only: bool = True) -> list[Penalty]:
        q = ",".join("?" * len(types))
        sql = f"SELECT * FROM penalties WHERE client_id = ? AND type IN ({q})"
        params: list = [client_id, *types]
        if active_only:
            sql += " AND inactive = 0 AND (time_expire = -1 OR time_expire > ?)"
            params.append(int(time.time()))
        sql += " ORDER BY time_add DESC"
        return [self._pen(r) for r in self.query(sql, params)]

    def get_penalty(self, pid: int) -> Penalty | None:
        r = self.query_one("SELECT * FROM penalties WHERE id = ?", (pid,))
        return self._pen(r) if r else None

    def last_bans(self, limit: int = 5) -> list[Penalty]:
        rows = self.query(
            "SELECT * FROM penalties WHERE type IN ('Ban','TempBan') AND inactive = 0 "
            "AND (time_expire = -1 OR time_expire > ?) ORDER BY time_add DESC LIMIT ?",
            (int(time.time()), limit),
        )
        return [self._pen(r) for r in rows]

    def deactivate_penalties(self, client_id: int, types: tuple[str, ...]) -> int:
        q = ",".join("?" * len(types))
        cur = self.execute(
            f"UPDATE penalties SET inactive = 1, time_edit = ? WHERE client_id = ? AND type IN ({q}) AND inactive = 0",
            (int(time.time()), client_id, *types),
        )
        return cur.rowcount

    def deactivate_penalty(self, pid: int):
        self.execute("UPDATE penalties SET inactive = 1, time_edit = ? WHERE id = ?", (int(time.time()), pid))

    def banned_client_ids_by_ip(self, ip: str) -> list[int]:
        rows = self.query(
            "SELECT DISTINCT p.client_id FROM penalties p JOIN clients c ON c.id = p.client_id "
            "LEFT JOIN ipaliases i ON i.client_id = c.id "
            "WHERE p.type IN ('Ban','TempBan') AND p.inactive = 0 "
            "AND (p.time_expire = -1 OR p.time_expire > ?) AND (c.ip = ? OR i.ip = ?)",
            (int(time.time()), ip, ip),
        )
        return [r[0] for r in rows]
