"""webapi: small JSON API for an external web admin (b3pyweb, an Echelon-like front end:
https://github.com/Chris-The-Tuner/b3pyweb).

The API is meant to be called by a web server, never by a browser directly:

* every request is signed with HMAC-SHA256 using a shared key (the key itself is never sent),
* requests carry a timestamp and a one-time nonce, so captured requests cannot be replayed,
* optional IP allow list, blocking after repeated failed signatures, optional TLS.

The plugin only opens a port while it is enabled in b3.json.

Signature (all parts joined with a newline, body hash as lowercase hex):

    METHOD \\n PATH?QUERY \\n TIMESTAMP \\n NONCE \\n sha256(body)

sent as the headers ``X-B3-Time``, ``X-B3-Nonce`` and ``X-B3-Signature`` (hex HMAC-SHA256).
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import re
import secrets
import ssl
import time
from collections import deque
from urllib.parse import parse_qs, unquote, urlsplit

from .. import __version__
from ..clients import Client
from ..config import GROUPS, group_by_level, parse_level
from ..events import EventType as E
from ..functions import parse_duration, strip_colors
from ..plugin import Plugin

API_PREFIX = "/api/v1"
MAX_BODY = 64 * 1024
MAX_HEADER_BYTES = 16 * 1024

CHAT_SCHEMA = """
CREATE TABLE IF NOT EXISTS chatlog (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id INTEGER DEFAULT 0,
    name TEXT DEFAULT '',
    team TEXT DEFAULT '',
    type TEXT DEFAULT 'say',        -- say, team, tell, web
    target_id INTEGER DEFAULT 0,
    target_name TEXT DEFAULT '',
    msg TEXT DEFAULT '',
    time_add INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_chatlog_client ON chatlog(client_id);
CREATE INDEX IF NOT EXISTS idx_chatlog_time ON chatlog(time_add);
"""

PENALTY_FILTERS = {
    "all": ("Ban", "TempBan", "Kick", "Warning", "Notice"),
    "bans": ("Ban", "TempBan"),
    "ban": ("Ban",),
    "tempban": ("TempBan",),
    "kick": ("Kick",),
    "warning": ("Warning",),
    "notice": ("Notice",),
}

RE_GUID = re.compile(r"^[0-9a-f]{32}$", re.I)
RE_IP = re.compile(r"^\d{1,3}(\.\d{1,3}){1,3}\.?$")


class HttpError(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status = status
        self.msg = msg


REASONS = {200: "OK", 400: "Bad Request", 401: "Unauthorized", 403: "Forbidden", 404: "Not Found",
           405: "Method Not Allowed", 409: "Conflict", 413: "Payload Too Large", 429: "Too Many Requests",
           500: "Internal Server Error", 503: "Service Unavailable"}


def _int(value, default: int, lo: int | None = None, hi: int | None = None) -> int:
    try:
        v = int(value)
    except (TypeError, ValueError):
        v = default
    if lo is not None:
        v = max(lo, v)
    if hi is not None:
        v = min(hi, v)
    return v


class WebapiPlugin(Plugin):
    name = "webapi"

    # ================================================================== lifecycle
    def on_load(self):
        c = self.config
        self.bind = c.getstr("settings", "bind", "127.0.0.1") or "127.0.0.1"
        self.port = c.getint("settings", "port", 8730)
        self.key = c.getstr("settings", "key", "").strip()
        self.max_skew = max(5, c.getint("settings", "max_clock_skew", 60))
        self.max_failures = max(1, c.getint("settings", "max_failures", 10))
        self.block_minutes = c.getduration("settings", "block_duration", "15m")
        self.protect_level = c.getlevel("settings", "protect_level", 100)
        self.say_format = c.getstr("settings", "say_format", "^7(web) $name^7: $text") or "$text"
        self.tls_cert = c.getstr("settings", "tls_cert", "").strip()
        self.tls_key = c.getstr("settings", "tls_key", "").strip()
        self.allow: list = []
        for entry in c.getlist("settings", "allow_ips", []):
            try:
                self.allow.append(ipaddress.ip_network(str(entry).strip(), strict=False))
            except ValueError:
                self.log.error("allow_ips: invalid entry %r - ignored", entry)

        self.chat_store = c.getbool("chatlog", "enabled", True)
        self.chat_keep_days = c.getint("chatlog", "keep_days", 30)
        self.chat_buffer: deque = deque(maxlen=max(20, c.getint("chatlog", "live_buffer", 200)))
        self._chat_seq = 0

        self._nonces: dict[str, float] = {}
        self._failures: dict[str, list[float]] = {}   # ip -> [count, first, blocked_until]
        self._server: asyncio.AbstractServer | None = None

        if self.chat_store:
            self.bot.storage.executescript(CHAT_SCHEMA)
        for ev, kind in ((E.CLIENT_SAY, "say"), (E.CLIENT_TEAM_SAY, "team"), (E.CLIENT_PRIVATE_SAY, "tell")):
            self.register_event(ev, lambda event, k=kind: self.on_chat(event, k))

        self.routes = [
            ("GET", r"/status", self.api_status),
            ("GET", r"/meta", self.api_meta),
            ("GET", r"/players", self.api_players),
            ("GET", r"/clients", self.api_clients),
            ("GET", r"/clients/(\d+)", self.api_client),
            ("GET", r"/clients/(\d+)/chat", self.api_client_chat),
            ("POST", r"/clients/(\d+)/kick", self.api_kick),
            ("POST", r"/clients/(\d+)/tempban", self.api_tempban),
            ("POST", r"/clients/(\d+)/ban", self.api_ban),
            ("POST", r"/clients/(\d+)/unban", self.api_unban),
            ("POST", r"/clients/(\d+)/warn", self.api_warn),
            ("POST", r"/clients/(\d+)/notice", self.api_notice),
            ("POST", r"/clients/(\d+)/group", self.api_group),
            ("GET", r"/penalties", self.api_penalties),
            ("POST", r"/penalties/(\d+)/disable", self.api_penalty_disable),
            ("GET", r"/admins", self.api_admins),
            ("GET", r"/chat", self.api_chat),
            ("GET", r"/chat/search", self.api_chat_search),
            ("POST", r"/say", self.api_say),
            ("GET", r"/maps", self.api_maps),
            ("POST", r"/map", self.api_map),
            ("GET", r"/stats/top", self.api_top),
        ]
        self.routes = [(m, re.compile(f"^{API_PREFIX}{p}$"), h) for m, p, h in self.routes]

    async def on_startup(self):
        if len(self.key) < 32:
            self.log.error("webapi: no key set (or shorter than 32 characters) - API NOT started. "
                           "Put a key into conf/plugin_webapi.json, for example: %s", secrets.token_hex(32))
            return
        ctx = None
        if self.tls_cert and self.tls_key:
            ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
            ctx.load_cert_chain(str(self.bot.path(self.tls_cert)), str(self.bot.path(self.tls_key)))
        try:
            self._server = await asyncio.start_server(self.handle, self.bind, self.port, ssl=ctx,
                                                      limit=MAX_HEADER_BYTES)
        except OSError as e:
            self.log.error("webapi: cannot listen on %s:%s - %s", self.bind, self.port, e)
            return
        self.log.info("webapi listening on %s://%s:%s%s", "https" if ctx else "http", self.bind, self.port,
                      "" if self.allow else " (no allow_ips set - any address may connect)")
        if self.chat_store and self.chat_keep_days > 0:
            self.every(6 * 3600, self.purge_chat, initial_delay=60)

    async def on_stop(self):
        if self._server:
            self._server.close()
            try:
                await asyncio.wait_for(self._server.wait_closed(), 2)
            except (asyncio.TimeoutError, Exception):
                pass
            self._server = None
        await super().on_stop()

    # ================================================================== chat
    def _chat_entry(self, *, client_id=0, name="", team="", kind="say", target_id=0, target_name="", msg=""):
        now = int(time.time())
        if self.chat_store:
            cur = self.bot.storage.execute(
                "INSERT INTO chatlog (client_id, name, team, type, target_id, target_name, msg, time_add) "
                "VALUES (?,?,?,?,?,?,?,?)", (client_id, name, team, kind, target_id, target_name, msg, now))
            self._chat_seq = cur.lastrowid
        else:
            self._chat_seq += 1
        self.chat_buffer.append({"id": self._chat_seq, "client_id": client_id, "name": name, "team": team,
                                 "type": kind, "target_id": target_id, "target_name": target_name,
                                 "msg": msg, "time": now})

    def on_chat(self, event, kind: str):
        c: Client = event.client
        if c is None:
            return
        target = event.target if kind == "tell" else None
        self._chat_entry(client_id=c.id, name=c.name, team=c.team.label, kind=kind,
                         target_id=getattr(target, "id", 0) or 0, target_name=getattr(target, "name", "") or "",
                         msg=str(event.data or ""))

    async def purge_chat(self):
        limit = int(time.time() - self.chat_keep_days * 86400)
        n = self.bot.storage.execute("DELETE FROM chatlog WHERE time_add < ?", (limit,)).rowcount
        if n:
            self.log.info("chatlog: %s old lines removed", n)

    # ================================================================== HTTP
    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        peer = (writer.get_extra_info("peername") or ("?",))[0]
        status, payload = 500, {"ok": False, "error": "internal error"}
        try:
            method, target, headers, body = await asyncio.wait_for(self.read_request(reader), 10)
            status, payload = await self.dispatch(peer, method, target, headers, body)
        except HttpError as e:
            status, payload = e.status, {"ok": False, "error": e.msg}
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, ConnectionError, ValueError):
            status, payload = 400, {"ok": False, "error": "bad request"}
        except asyncio.CancelledError:
            writer.close()
            raise
        except Exception:
            self.log.exception("webapi: error while handling a request")
        try:
            data = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
            head = (f"HTTP/1.1 {status} {REASONS.get(status, 'Error')}\r\n"
                    "Content-Type: application/json; charset=utf-8\r\n"
                    f"Content-Length: {len(data)}\r\n"
                    "Cache-Control: no-store\r\n"
                    "Connection: close\r\n\r\n")
            writer.write(head.encode("latin-1") + data)
            await asyncio.wait_for(writer.drain(), 10)
        except Exception:
            pass
        finally:
            writer.close()

    async def read_request(self, reader: asyncio.StreamReader):
        line = (await reader.readline()).decode("latin-1").strip()
        parts = line.split()
        if len(parts) != 3 or not parts[2].startswith("HTTP/"):
            raise HttpError(400, "bad request line")
        method, target = parts[0].upper(), parts[1]
        headers: dict[str, str] = {}
        size = 0
        while True:
            raw = await reader.readline()
            size += len(raw)
            if size > MAX_HEADER_BYTES or len(headers) > 60:
                raise HttpError(400, "headers too large")
            h = raw.decode("latin-1").strip()
            if not h:
                break
            k, sep, v = h.partition(":")
            if sep:
                headers[k.strip().lower()] = v.strip()
        length = _int(headers.get("content-length"), 0, lo=0)
        if length > MAX_BODY:
            raise HttpError(413, "body too large")
        body = await reader.readexactly(length) if length else b""
        return method, target, headers, body

    # ------------------------------------------------------------------ security
    def _allowed_ip(self, ip: str) -> bool:
        if not self.allow:
            return True
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            return False
        if addr.version == 6 and addr.ipv4_mapped:
            addr = addr.ipv4_mapped
        return any(addr in net for net in self.allow)

    def _blocked(self, ip: str) -> bool:
        f = self._failures.get(ip)
        return bool(f and f[2] > time.time())

    def _fail(self, ip: str, why: str):
        now = time.time()
        f = self._failures.get(ip)
        if not f or now - f[1] > 600:
            f = [0, now, 0]
        f[0] += 1
        if f[0] >= self.max_failures:
            f[2] = now + self.block_minutes * 60
            self.log.warning("webapi: %s blocked for %s min after %s failed requests", ip,
                             round(self.block_minutes), f[0])
        self._failures[ip] = f
        self.log.warning("webapi: rejected request from %s (%s)", ip, why)

    def signature(self, method: str, target: str, ts: str, nonce: str, body: bytes) -> str:
        msg = "\n".join((method, target, ts, nonce, hashlib.sha256(body).hexdigest()))
        return hmac.new(self.key.encode("utf-8"), msg.encode("utf-8"), hashlib.sha256).hexdigest()

    def verify(self, peer: str, method: str, target: str, headers: dict, body: bytes):
        if not self._allowed_ip(peer):
            self.log.warning("webapi: %s is not in allow_ips", peer)
            raise HttpError(403, "forbidden")
        if self._blocked(peer):
            raise HttpError(429, "too many failed requests")
        ts, nonce, sig = (headers.get("x-b3-time", ""), headers.get("x-b3-nonce", ""),
                          headers.get("x-b3-signature", ""))
        if not (ts.isdigit() and 16 <= len(nonce) <= 128 and sig):
            self._fail(peer, "missing signature headers")
            raise HttpError(401, "unauthorized")
        expected = self.signature(method, target, ts, nonce, body)
        if not hmac.compare_digest(expected, sig.lower()):
            self._fail(peer, "wrong signature")
            raise HttpError(401, "unauthorized")
        now = time.time()
        if abs(now - int(ts)) > self.max_skew:
            raise HttpError(401, "timestamp out of range (check the clocks of both servers)")
        for n, t in list(self._nonces.items()):
            if now - t > self.max_skew * 2:
                del self._nonces[n]
        if nonce in self._nonces:
            self._fail(peer, "replayed nonce")
            raise HttpError(401, "nonce already used")
        self._nonces[nonce] = now
        self._failures.pop(peer, None)

    async def dispatch(self, peer, method, target, headers, body):
        if self._server is None:
            raise HttpError(503, "api not running")
        self.verify(peer, method, target, headers, body)
        url = urlsplit(target)
        path = unquote(url.path).rstrip("/") or "/"
        query = {k: v[-1] for k, v in parse_qs(url.query, keep_blank_values=True).items()}
        data: dict = {}
        if body:
            try:
                data = json.loads(body.decode("utf-8"))
            except ValueError:
                raise HttpError(400, "body is not valid JSON")
            if not isinstance(data, dict):
                raise HttpError(400, "body must be a JSON object")
        path_known = False
        for m, rx, handler in self.routes:
            match = rx.match(path)
            if not match:
                continue
            path_known = True
            if m != method:
                continue
            result = await handler(*match.groups(), query=query, body=data)
            out = {"ok": True}
            out.update(result or {})
            return 200, out
        if path_known:
            raise HttpError(405, "method not allowed")
        raise HttpError(404, "unknown endpoint")

    # ================================================================== helpers
    def ser_client(self, row, online: Client | None = None) -> dict:
        lvl = row["group_level"]
        online = online or self.bot.clients.by_db_id(row["id"])
        return {
            "id": row["id"], "name": row["name"], "guid": row["guid"], "auth": row["auth"] or "",
            "ip": row["ip"] or "", "level": lvl, "group": group_by_level(lvl)[2],
            "mask_level": row["mask_level"], "connections": row["connections"],
            "greeting": row["greeting"] or "", "first_seen": row["time_add"], "last_seen": row["time_edit"],
            "online": bool(online and online.connected),
            "cid": online.cid if online and online.connected else None,
            "team": online.team.label if online and online.connected else None,
        }

    def _names(self, ids) -> dict[int, str]:
        ids = sorted({int(i) for i in ids if i})
        if not ids:
            return {}
        rows = self.bot.storage.query(f"SELECT id, name FROM clients WHERE id IN ({','.join('?' * len(ids))})", ids)
        return {r["id"]: r["name"] for r in rows}

    def ser_penalties(self, rows) -> list[dict]:
        names = self._names([r["client_id"] for r in rows] + [r["admin_id"] for r in rows])
        now = time.time()
        out = []
        for r in rows:
            active = not r["inactive"] and (r["time_expire"] == -1 or r["time_expire"] > now)
            if r["type"] in ("Kick", "Notice"):
                active = False
            out.append({
                "id": r["id"], "type": r["type"], "client_id": r["client_id"],
                "client_name": names.get(r["client_id"], ""), "admin_id": r["admin_id"],
                "admin_name": names.get(r["admin_id"], "") if r["admin_id"] else "",
                "duration": r["duration"], "reason": r["reason"], "keyword": r["keyword"], "data": r["data"],
                "time_add": r["time_add"], "time_expire": r["time_expire"], "inactive": bool(r["inactive"]),
                "active": active,
            })
        return out

    def target(self, client_id) -> Client:
        row = self.bot.storage.get_client(int(client_id))
        if row is None:
            raise HttpError(404, "client not found")
        return self.bot.client_from_row(row)

    def admin_of(self, body: dict) -> tuple[Client | None, str]:
        """The web user behind an action: optional linked b3 client id plus a display name."""
        a = body.get("admin") or {}
        if not isinstance(a, dict):
            a = {}
        name = str(a.get("name") or "web").strip()[:40] or "web"
        aid = _int(a.get("id"), 0, lo=0)
        if aid:
            row = self.bot.storage.get_client(aid)
            if row is None:
                raise HttpError(400, f"admin client @{aid} does not exist")
            return self.bot.client_from_row(row), name
        return None, name

    def check_act(self, admin: Client | None, target: Client):
        if target.max_level >= self.protect_level:
            raise HttpError(403, f"{target.name} is protected (level {target.max_level})")
        if admin is not None and admin.max_level < 100 and admin.max_level <= target.max_level:
            raise HttpError(403, f"{target.name} has the same or a higher level than {admin.name}")

    def tag_penalty(self, client_id: int, ptype: str, user: str, since: float):
        """Mark the penalty that was just created as coming from the web admin."""
        self.bot.storage.execute(
            "UPDATE penalties SET data = ? WHERE id = (SELECT MAX(id) FROM penalties "
            "WHERE client_id = ? AND type = ? AND time_add >= ?)",
            (f"web:{user}", client_id, ptype, int(since) - 1))

    @staticmethod
    def text(body: dict, key: str, maxlen: int = 250) -> str:
        return " ".join(str(body.get(key) or "").split())[:maxlen]

    def admin_plugin(self):
        return self.bot.plugins.get("admin")

    # ================================================================== read endpoints
    async def api_status(self, query, body):
        st = self.bot.state
        host = st.cvars.get("sv_hostname", "")
        try:
            nextmap = await self.bot.game.get_next_map()
        except Exception:
            nextmap = None
        return {
            "version": __version__, "parser": self.bot.game.name, "game": self.bot.game.label,
            "hostname": strip_colors(host), "hostname_raw": host,
            "address": f"{self.bot.config.getstr('server', 'public_ip', '')}:"
                       f"{self.bot.config.getint('server', 'port', 27960)}",
            "map": st.map_name, "gametype": st.game_type, "nextmap": nextmap,
            "map_start": int(st.map_start), "players": len(self.bot.clients.list(include_bots=False)),
            "bots": len([c for c in self.bot.clients.list() if c.is_bot]),
            "uptime": int(time.time() - self.bot.started), "time": int(time.time()),
            "plugins": sorted(self.bot.plugins),
        }

    async def api_meta(self, query, body):
        adm = self.admin_plugin()
        reasons = []
        if adm:
            for kw in sorted(adm.warn_reasons):
                minutes, text, _ = adm.resolve_reason(kw)
                reasons.append({"keyword": kw, "duration": minutes, "text": strip_colors(text)})
        return {
            "groups": [{"keyword": k, "level": lvl, "name": n} for k, lvl, n in GROUPS],
            "warn_reasons": reasons,
            "admins_level": getattr(adm, "admins_level", 20),
            "protect_level": self.protect_level,
            "chatlog": self.chat_store,
            "xlrstats": "xlrstats" in self.bot.plugins,
        }

    async def api_players(self, query, body):
        try:
            live = await self.bot.game.get_players()
        except Exception:
            live = {}
        out = []
        for c in sorted(self.bot.clients.list(), key=lambda x: int(x.cid) if x.cid.isdigit() else 99):
            p = live.get(c.cid, {})
            out.append({
                "cid": c.cid, "id": c.id, "name": c.name, "name_raw": c.exact_name, "team": c.team.label,
                "level": c.group_level, "group": c.group_name, "ip": c.ip, "guid": c.guid, "auth": c.auth,
                "is_bot": c.is_bot, "connected_since": int(c.time_connect),
                "ping": _int(p.get("ping"), -1), "kills": _int(p.get("kills"), 0),
                "deaths": _int(p.get("deaths"), 0),
            })
        return {"players": out}

    async def api_clients(self, query, body):
        q = (query.get("q") or "").strip()
        by = (query.get("by") or "auto").lower()
        limit = _int(query.get("limit"), 25, 1, 100)
        offset = _int(query.get("offset"), 0, 0)
        s = self.bot.storage
        if by == "auto":
            if not q:
                by = "recent"
            elif q.startswith("@") and q[1:].isdigit():
                by, q = "id", q[1:]
            elif RE_IP.match(q):
                by = "ip"
            elif RE_GUID.match(q):
                by = "guid"
            else:
                by = "name"
        if by == "id":
            where, params, join = "c.id = ?", [_int(q, 0)], ""
        elif by == "ip":
            join = "LEFT JOIN ipaliases i ON i.client_id = c.id"
            where, params = "(c.ip LIKE ? OR i.ip LIKE ?)", [f"{q}%", f"{q}%"]
        elif by == "guid":
            where, params, join = "c.guid LIKE ?", [f"{q}%"], ""
        elif by == "admins":
            where, params, join = "c.group_level >= ?", [_int(q, 20)], ""
        elif by == "recent":
            where, params, join = "1 = 1", [], ""
        else:
            join = "LEFT JOIN aliases a ON a.client_id = c.id"
            where, params = "(c.name LIKE ? OR a.alias LIKE ? OR c.auth LIKE ?)", [f"%{q}%"] * 3
        total = s.query_one(f"SELECT COUNT(DISTINCT c.id) FROM clients c {join} WHERE {where}", params)[0]
        rows = s.query(f"SELECT DISTINCT c.* FROM clients c {join} WHERE {where} "
                       "ORDER BY c.time_edit DESC LIMIT ? OFFSET ?", [*params, limit, offset])
        return {"by": by, "total": total, "clients": [self.ser_client(r) for r in rows]}

    async def api_client(self, client_id, query, body):
        s = self.bot.storage
        row = s.get_client(int(client_id))
        if row is None:
            raise HttpError(404, "client not found")
        cid = row["id"]
        aliases = [dict(r) for r in s.query(
            "SELECT alias, num_used, time_add, time_edit FROM aliases WHERE client_id = ? "
            "ORDER BY time_edit DESC LIMIT 200", (cid,))]
        ips = [dict(r) for r in s.query(
            "SELECT ip, num_used, time_add, time_edit FROM ipaliases WHERE client_id = ? "
            "ORDER BY time_edit DESC LIMIT 200", (cid,))]
        for ip in ips:   # other players seen with the same IP
            ip["others"] = s.query_one("SELECT COUNT(DISTINCT client_id) FROM ipaliases WHERE ip = ? "
                                       "AND client_id != ?", (ip["ip"], cid))[0]
        pens = s.query("SELECT * FROM penalties WHERE client_id = ? ORDER BY time_add DESC LIMIT 300", (cid,))
        given = s.query_one("SELECT COUNT(*) FROM penalties WHERE admin_id = ?", (cid,))[0]
        out = {"client": self.ser_client(row), "aliases": aliases, "ip_aliases": ips,
               "penalties": self.ser_penalties(pens), "penalties_given": given}
        if "xlrstats" in self.bot.plugins:
            st = s.query_one("SELECT * FROM xlr_playerstats WHERE client_id = ?", (cid,))
            out["xlrstats"] = dict(st) if st else None
        return out

    async def api_client_chat(self, client_id, query, body):
        if not self.chat_store:
            return {"total": 0, "chat": []}
        return self._chat_query("client_id = ?", [int(client_id)], query)

    def _chat_query(self, where: str, params: list, query: dict) -> dict:
        limit = _int(query.get("limit"), 50, 1, 200)
        offset = _int(query.get("offset"), 0, 0)
        total = self.bot.storage.query_one(f"SELECT COUNT(*) FROM chatlog WHERE {where}", params)[0]
        rows = self.bot.storage.query(f"SELECT * FROM chatlog WHERE {where} ORDER BY id DESC LIMIT ? OFFSET ?",
                                      [*params, limit, offset])
        chat = [{"id": r["id"], "client_id": r["client_id"], "name": r["name"], "team": r["team"],
                 "type": r["type"], "target_id": r["target_id"], "target_name": r["target_name"],
                 "msg": r["msg"], "time": r["time_add"]} for r in rows]
        return {"total": total, "chat": chat}

    async def api_chat(self, query, body):
        since = _int(query.get("since"), 0, 0)
        return {"chat": [e for e in self.chat_buffer if e["id"] > since], "last_id": self._chat_seq}

    async def api_chat_search(self, query, body):
        if not self.chat_store:
            raise HttpError(409, "chatlog is disabled in plugin_webapi.json")
        where, params = ["1 = 1"], []
        q = (query.get("q") or "").strip()
        if q:
            where.append("(msg LIKE ? OR name LIKE ?)")
            params += [f"%{q}%", f"%{q}%"]
        if query.get("client_id"):
            where.append("client_id = ?")
            params.append(_int(query["client_id"], 0))
        return self._chat_query(" AND ".join(where), params, query)

    async def api_penalties(self, query, body):
        types = PENALTY_FILTERS.get((query.get("type") or "all").lower())
        if types is None:
            raise HttpError(400, "unknown type (all, bans, ban, tempban, kick, warning, notice)")
        limit = _int(query.get("limit"), 25, 1, 100)
        offset = _int(query.get("offset"), 0, 0)
        where = [f"type IN ({','.join('?' * len(types))})"]
        params: list = list(types)
        if query.get("active") in ("1", "true"):
            where.append("inactive = 0 AND (time_expire = -1 OR time_expire > ?)")
            params.append(int(time.time()))
        if query.get("client_id"):
            where.append("client_id = ?")
            params.append(_int(query["client_id"], 0))
        if query.get("admin_id"):
            where.append("admin_id = ?")
            params.append(_int(query["admin_id"], 0))
        if query.get("web") in ("1", "true"):
            where.append("data LIKE 'web:%'")
        w = " AND ".join(where)
        total = self.bot.storage.query_one(f"SELECT COUNT(*) FROM penalties WHERE {w}", params)[0]
        rows = self.bot.storage.query(f"SELECT * FROM penalties WHERE {w} ORDER BY time_add DESC, id DESC "
                                      "LIMIT ? OFFSET ?", [*params, limit, offset])
        return {"total": total, "penalties": self.ser_penalties(rows)}

    async def api_admins(self, query, body):
        adm = self.admin_plugin()
        lvl = _int(query.get("level"), getattr(adm, "admins_level", 20), 0, 100)
        rows = self.bot.storage.clients_with_level(lvl)
        return {"admins": [self.ser_client(r) for r in rows]}

    async def api_maps(self, query, body):
        try:
            maps = await self.bot.game.get_maps(refresh=query.get("refresh") == "1")
        except Exception:
            maps = []
        return {"maps": maps, "current": self.bot.state.map_name}

    async def api_top(self, query, body):
        if "xlrstats" not in self.bot.plugins:
            raise HttpError(409, "xlrstats is not loaded")
        limit = _int(query.get("limit"), 25, 1, 100)
        offset = _int(query.get("offset"), 0, 0)
        rows = self.bot.storage.query(
            "SELECT s.*, c.name FROM xlr_playerstats s JOIN clients c ON c.id = s.client_id "
            "WHERE s.hide = 0 ORDER BY s.skill DESC LIMIT ? OFFSET ?", (limit, offset))
        return {"top": [dict(r) for r in rows]}

    # ================================================================== actions
    def _log_action(self, user: str, action: str, target: Client | None, extra: str = ""):
        who = f"{target.name} (@{target.id})" if target else ""
        self.log.info("web: %s -> %s %s %s", user, action, who, extra)

    async def api_kick(self, client_id, query, body):
        t = self.target(client_id)
        admin, user = self.admin_of(body)
        self.check_act(admin, t)
        if not t.connected:
            raise HttpError(409, f"{t.name} is not online")
        reason = self.text(body, "reason")
        since = time.time()
        await self.bot.kick(t, reason, admin, silent=bool(body.get("silent")))
        self.tag_penalty(t.id, "Kick", user, since)
        self._log_action(user, "kick", t, reason)
        return {"done": "kick"}

    async def api_tempban(self, client_id, query, body):
        t = self.target(client_id)
        admin, user = self.admin_of(body)
        self.check_act(admin, t)
        try:
            minutes = parse_duration(body.get("duration", "2h"))
        except ValueError:
            raise HttpError(400, "invalid duration (e.g. 30m, 2h, 7d)")
        if minutes <= 0:
            raise HttpError(400, "duration must be positive")
        reason = self.text(body, "reason")
        since = time.time()
        await self.bot.tempban(t, reason, minutes, admin, silent=bool(body.get("silent")))
        self.tag_penalty(t.id, "TempBan", user, since)
        self._log_action(user, "tempban", t, f"{minutes:g}m {reason}")
        return {"done": "tempban", "minutes": minutes}

    async def api_ban(self, client_id, query, body):
        t = self.target(client_id)
        admin, user = self.admin_of(body)
        self.check_act(admin, t)
        reason = self.text(body, "reason")
        since = time.time()
        await self.bot.ban(t, reason, admin, silent=bool(body.get("silent")))
        self.tag_penalty(t.id, "Ban", user, since)
        self._log_action(user, "ban", t, reason)
        return {"done": "ban"}

    async def api_unban(self, client_id, query, body):
        t = self.target(client_id)
        admin, user = self.admin_of(body)
        reason = self.text(body, "reason")
        n = await self.bot.unban(t, reason, admin, silent=bool(body.get("silent")))
        self._log_action(user, "unban", t, f"{n} penalties")
        return {"done": "unban", "count": n}

    async def api_warn(self, client_id, query, body):
        t = self.target(client_id)
        admin, user = self.admin_of(body)
        self.check_act(admin, t)
        reason = self.text(body, "reason") or "default"
        duration = None
        if body.get("duration") not in (None, ""):
            try:
                duration = parse_duration(body["duration"])
            except ValueError:
                raise HttpError(400, "invalid duration")
        adm = self.admin_plugin()
        since = time.time()
        if adm and t.connected:
            await adm.warn(t, reason, admin, duration=duration, data=f"web:{user}")
        else:
            if adm:
                minutes, text, kw = adm.resolve_reason(reason)
            else:
                minutes, text, kw = 60.0, reason, ""
            self.bot.storage.add_penalty("Warning", t.id, admin_id=admin.id if admin else 0,
                                         duration=duration if duration is not None else minutes,
                                         keyword=kw, reason=text, data=f"web:{user}")
        self.tag_penalty(t.id, "Warning", user, since)
        self._log_action(user, "warn", t, reason)
        return {"done": "warn"}

    async def api_notice(self, client_id, query, body):
        t = self.target(client_id)
        admin, user = self.admin_of(body)
        text = self.text(body, "text", 500)
        if not text:
            raise HttpError(400, "text is empty")
        self.bot.storage.add_penalty("Notice", t.id, admin_id=admin.id if admin else 0, reason=text,
                                     data=f"web:{user}")
        self._log_action(user, "notice", t, text)
        return {"done": "notice"}

    async def api_group(self, client_id, query, body):
        t = self.target(client_id)
        admin, user = self.admin_of(body)
        try:
            level = parse_level(body.get("level"), -1)
        except ValueError:
            raise HttpError(400, "unknown group")
        if level < 0 or level > 100:
            raise HttpError(400, "level must be 0-100 or a group keyword")
        if admin is not None and admin.max_level < 100:
            if level >= admin.max_level or (t.max_level >= admin.max_level and t is not admin):
                raise HttpError(403, "group is beyond the reach of the linked admin")
        if t.max_level >= 100 and level < 100 and self.bot.storage.count_level(100) <= 1:
            raise HttpError(409, "cannot remove the last superadmin")
        old = t.group_level
        t.group_level = level
        t.mask_level = 0
        t.save()
        if t.connected and level > old:
            await t.message(f"^7You were put into the group {group_by_level(level)[2]} (web)")
        self._log_action(user, "group", t, f"{old} -> {level}")
        return {"done": "group", "level": level, "group": group_by_level(level)[2]}

    async def api_penalty_disable(self, penalty_id, query, body):
        p = self.bot.storage.get_penalty(int(penalty_id))
        if p is None:
            raise HttpError(404, "penalty not found")
        _, user = self.admin_of(body)
        self.bot.storage.deactivate_penalty(p.id)
        self._log_action(user, "disable penalty", None, f"#{p.id} {p.type} @{p.client_id}")
        return {"done": "disable", "id": p.id}

    async def api_say(self, query, body):
        _, user = self.admin_of(body)
        text = self.text(body, "text", 300)
        if not text:
            raise HttpError(400, "text is empty")
        msg = self.say_format.replace("$name", user).replace("$text", text)
        await self.bot.game.say(msg)
        self._chat_entry(name=user, kind="web", msg=text)
        self._log_action(user, "say", None, text)
        return {"done": "say"}

    async def api_map(self, query, body):
        _, user = self.admin_of(body)
        if body.get("cycle"):
            await self.bot.game.cycle_map()
            self._log_action(user, "cyclemap", None)
            return {"done": "cyclemap"}
        name = self.text(body, "map", 64)
        if not name:
            raise HttpError(400, "map is empty")
        hits = await self.bot.game.find_map(name)
        if len(hits) != 1:
            raise HttpError(409, f"map not found or ambiguous: {', '.join(hits[:5]) or name}")
        await self.bot.game.change_map(hits[0])
        self._log_action(user, "map", None, hits[0])
        return {"done": "map", "map": hits[0]}


PLUGIN = WebapiPlugin
