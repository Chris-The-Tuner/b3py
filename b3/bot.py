"""Bot core: ties together config, RCON, log, database, events and plugins."""
from __future__ import annotations

import asyncio
import importlib
import importlib.util
import inspect
import logging
import signal
import time
from pathlib import Path

from . import __version__
from .autodoc import AutoDoc
from .clients import Client, ClientManager
from .config import Config
from .events import Event, EventBus, EventType as E
from .functions import minutes_str
from .games import load_parser
from .logreader import LogTail
from .plugin import CommandRegistry, Plugin
from .rcon import Rcon
from .storage import Storage

log = logging.getLogger("b3")

DEFAULT_MESSAGES = {
    "kicked_by": "$clientname^7 was kicked by $adminname^7 $reason",
    "kicked": "$clientname^7 was kicked $reason",
    "banned_by": "$clientname^7 was banned by $adminname^7 $reason",
    "banned": "$clientname^7 was banned $reason",
    "temp_banned_by": "$clientname^7 was temp banned by $adminname^7 for ^3$banduration^7 $reason",
    "temp_banned": "$clientname^7 was temp banned for ^3$banduration^7 $reason",
    "unbanned_by": "$clientname^7 was un-banned by $adminname^7 $reason",
    "unbanned": "$clientname^7 was un-banned $reason",
}


def _fmt(template: str, **values) -> str:
    out = template
    for k, v in sorted(values.items(), key=lambda kv: -len(kv[0])):
        out = out.replace(f"${k}", str(v))
    return " ".join(out.split())


class Bot:
    def __init__(self, config_path: str | Path):
        self.config_path = Path(config_path).resolve()
        self.config = Config(self.defaults_path(self.config_path), local_path=self.config_path)
        self.base_dir = self.config_path.parent
        self.started = time.time()
        self.events = EventBus()
        self.clients = ClientManager(self)
        self.commands = CommandRegistry()
        self.plugins: dict[str, Plugin] = {}
        self._bg: set[asyncio.Task] = set()
        self._stop: asyncio.Event | None = None
        self.exit_code = 0

        enc = self.config.get("b3", "encoding", "latin-1")
        db_path = self.config.get("b3", "database", "b3.db")
        self.storage = Storage(db_path if db_path == ":memory:" else self.path(db_path))
        self.rcon = Rcon(
            self.config.get("server", "rcon_ip", None) or self.config.get("server", "public_ip", "127.0.0.1"),
            self.config.getint("server", "port", 27960),
            self.config.getstr("server", "rcon_password", ""),
            encoding=enc,
            delay=self.config.getfloat("server", "rcon_delay", 0.3),
            timeout=self.config.getfloat("server", "rcon_timeout", 1.5),
        )
        self.check_plugin_entries()
        self.game = load_parser(self.config.getstr("b3", "parser", "iourt43"))(self)
        self.autodoc = AutoDoc(self)
        self.messages = dict(DEFAULT_MESSAGES)
        self.messages.update(self.config.section("messages"))

    # ------------------------------------------------------------ helpers
    @staticmethod
    def defaults_path(user_file: Path) -> Path:
        """conf/b3.json (your settings) -> conf/examples/b3.json (shipped defaults)"""
        return user_file.parent / "examples" / user_file.name

    def path(self, p: str) -> Path:
        """Relative paths are relative to b3.json."""
        pp = Path(p).expanduser()
        return pp if pp.is_absolute() else (self.base_dir / pp)

    @property
    def state(self):
        return self.game.state

    @property
    def time_format(self) -> str:
        return self.config.get("b3", "time_format", "%d.%m.%Y %H:%M") or "%d.%m.%Y %H:%M"

    def spawn(self, coro) -> asyncio.Task:
        t = asyncio.get_running_loop().create_task(coro)
        self._bg.add(t)

        def done(task: asyncio.Task):
            self._bg.discard(task)
            if not task.cancelled() and task.exception():
                log.error("Background task failed", exc_info=task.exception())
        t.add_done_callback(done)
        return t

    def msg(self, key: str, **values) -> str:
        return _fmt(self.messages.get(key, key), **values)

    # ------------------------------------------------------------ Plugins
    def check_plugin_entries(self):
        """Every plugin entry in b3.json must say "enabled": true or false.

        Otherwise an entry in conf/b3.json would silently take over the value from
        conf/examples/b3.json and nobody can tell whether a plugin runs. Raises ValueError."""
        problems = []
        files = [p for p in (self.config.path, self.config.local_path) if p is not None and p.exists()]
        for f in files:
            raw = Config._load_obj(f)
            plugins = next((v for k, v in raw.items() if str(k).lower() == "plugins"), None)
            if plugins is None:
                continue
            if not isinstance(plugins, list):
                problems.append(f'{f}: "plugins" must be a list of {{"name": ..., "enabled": true/false}} entries')
                continue
            for entry in plugins:
                if not isinstance(entry, dict) or not entry.get("name"):
                    problems.append(f"{f}: invalid plugin entry {entry!r}")
                elif not isinstance(entry.get("enabled"), bool):
                    problems.append(f'{f}: plugin "{entry["name"]}" needs "enabled": true or "enabled": false')
        if problems:
            raise ValueError("Plugin list:\n  " + "\n  ".join(problems))

    def load_plugins(self):
        ext_dir = self.config.getstr("b3", "external_plugins", "")
        for name, conf_file in self._plugin_list():
            conf = None
            if conf_file and conf_file.strip():
                rel = conf_file.strip()
                cp = self.path(rel)   # your file in conf/, merged over conf/examples/<same name>
                defaults = None if Path(rel).expanduser().is_absolute() else self.base_dir / "examples" / rel
                try:
                    conf = Config(defaults, local_path=cp)
                except FileNotFoundError:
                    log.error("Plugin %s: config %s missing - plugin not loaded", name, cp)
                    continue
                except ValueError as e:
                    log.error("Plugin %s not loaded: %s", name, e)
                    continue
            try:
                module = self._import_plugin(name, ext_dir)
            except Exception:
                log.exception("Plugin %s could not be imported", name)
                continue
            cls = getattr(module, "PLUGIN", None)
            if cls is None:
                cands = [c for c in vars(module).values()
                         if inspect.isclass(c) and issubclass(c, Plugin) and c is not Plugin]
                cls = cands[0] if cands else None
            if cls is None:
                log.error("Plugin %s: no plugin class found", name)
                continue
            if cls.games and self.game.name not in cls.games:
                log.warning("Plugin %s only works with %s - skipped for parser %s",
                            name, ", ".join(cls.games), self.game.name)
                continue
            plugin = cls(self, conf)
            plugin.name = plugin.name or name
            missing = [r for r in cls.requires if r not in self.plugins]
            if missing:
                log.error("Plugin %s requires %s (load it first!)", name, ", ".join(missing))
                continue
            try:
                plugin.on_load()
            except Exception:
                log.exception("Plugin %s: error in on_load", name)
                self.commands.remove_plugin(plugin.name)
                self.events.unsubscribe_owner(plugin.name)
                continue
            self.plugins[plugin.name] = plugin
            log.info("Plugin loaded: %s", plugin.name)
        log.info("Plugins on: %s", ", ".join(self.plugins) or "-")
        log.info("Plugins off: %s", ", ".join(self._plugins_off) or "-")

    def _plugin_list(self) -> list[tuple[str, str]]:
        """"plugins": [{"name": "admin", "config": "plugin_admin.json"}, "spree", ...]"""
        raw = self.config.raw_section("plugins") or []
        out = []
        self._plugins_off: list[str] = []
        if isinstance(raw, dict):  # {"admin": "plugin_admin.json"} is accepted too
            raw = [{"name": k, "config": v} for k, v in raw.items()]
        for entry in raw:
            if isinstance(entry, str):
                entry = {"name": entry}
            if not isinstance(entry, dict) or not entry.get("name"):
                log.error("Invalid plugin entry: %r", entry)
                continue
            if entry.get("enabled", True) is False:
                self._plugins_off.append(str(entry["name"]).strip().lower())
                continue
            out.append((str(entry["name"]).strip().lower(), str(entry.get("config") or "")))
        return out

    def _import_plugin(self, name: str, ext_dir: str):
        if ext_dir:
            d = self.path(ext_dir)
            for candidate in (d / f"{name}.py", d / name / "__init__.py"):
                if candidate.exists():
                    spec = importlib.util.spec_from_file_location(f"b3ext_{name}", candidate)
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    return mod
        return importlib.import_module(f"b3.plugins.{name}")

    # ------------------------------------------------------------ players
    async def auth_client(self, client: Client):
        """Load or create the player in the database and check for bans."""
        row = self.storage.get_client_by_guid(client.guid)
        if row is None:
            client.id = self.storage.create_client(client.guid, client.name, client.ip, client.auth)
            client.time_add = int(time.time())
            client.last_visit = 0
            log.info("New player @%s %s (%s)", client.id, client.name, client.ip)
        else:
            client.id = row["id"]
            client.group_level = row["group_level"]
            client.mask_level = row["mask_level"]
            client.greeting = row["greeting"] or ""
            client.connections = row["connections"]
            client.time_add = row["time_add"]
            client.last_visit = row["time_edit"]
            if not client.auth and row["auth"]:
                client.auth = row["auth"]
        client.connections += 1
        client.save()
        self.storage.add_alias(client.id, client.name)
        self.storage.add_ip_alias(client.id, client.ip)
        client.authed = True

        # ban check
        bans = self.storage.get_penalties(client.id, ("Ban", "TempBan"))
        if not bans and client.ip and self.config.getbool("b3", "ban_by_ip", True) and not client.is_bot:
            other = [cid for cid in self.storage.banned_client_ids_by_ip(client.ip) if cid != client.id]
            if other:
                bans = self.storage.get_penalties(other[0], ("Ban", "TempBan"))
        if bans and client.group_level < 100:
            ban = bans[0]
            if ban.time_expire == -1:
                reason = "banned"
            else:
                left = (ban.time_expire - time.time()) / 60
                reason = f"banned, {minutes_str(left)} left"
            log.info("%s is banned (penalty #%s) - kick", client, ban.id)
            await self.game.kick(client.cid, reason)
            return
        self.events.queue(Event(E.CLIENT_AUTH, client=client))

    async def rename_client(self, client: Client, new_name: str):
        old = client.name
        client.set_name(new_name)
        if client.name != old:
            if client.id:
                self.storage.add_alias(client.id, client.name)
                client.save()
            self.events.queue(Event(E.CLIENT_NAME_CHANGE, client=client, data=client.name, extra={"old": old}))

    # ------------------------------------------------------------ penalties
    async def kick(self, client: Client, reason: str = "", admin: Client | None = None,
                   silent: bool = False, keyword: str = ""):
        if client.id:
            self.storage.add_penalty("Kick", client.id, admin_id=admin.id if admin else 0,
                                     reason=reason, keyword=keyword)
        if not silent:
            if admin:
                await self.game.say(self.msg("kicked_by", clientname=client.exact_name,
                                             adminname=admin.exact_name, reason=reason))
            else:
                await self.game.say(self.msg("kicked", clientname=client.exact_name, reason=reason))
        await self.game.kick(client.cid, reason)
        self.events.queue(Event(E.CLIENT_KICK, client=client, target=admin, data=reason))

    async def tempban(self, client: Client, reason: str = "", minutes: float = 120,
                      admin: Client | None = None, silent: bool = False, keyword: str = ""):
        minutes = max(1.0, float(minutes))
        self.storage.add_penalty("TempBan", client.id, admin_id=admin.id if admin else 0,
                                 duration=minutes, reason=reason, keyword=keyword)
        if not silent:
            key = "temp_banned_by" if admin else "temp_banned"
            await self.game.say(self.msg(key, clientname=client.exact_name,
                                         adminname=admin.exact_name if admin else "",
                                         banduration=minutes_str(minutes), reason=reason))
        if client.connected:
            await self.game.kick(client.cid, f"temp banned {minutes_str(minutes)}")
        self.events.queue(Event(E.CLIENT_BAN_TEMP, client=client, target=admin,
                                data={"reason": reason, "duration": minutes}))

    async def ban(self, client: Client, reason: str = "", admin: Client | None = None,
                  silent: bool = False, keyword: str = ""):
        self.storage.add_penalty("Ban", client.id, admin_id=admin.id if admin else 0,
                                 duration=-1, reason=reason, keyword=keyword)
        if not silent:
            key = "banned_by" if admin else "banned"
            await self.game.say(self.msg(key, clientname=client.exact_name,
                                         adminname=admin.exact_name if admin else "", reason=reason))
        if client.connected:
            await self.game.kick(client.cid, "banned")
        self.events.queue(Event(E.CLIENT_BAN, client=client, target=admin, data=reason))

    async def unban(self, client: Client, reason: str = "", admin: Client | None = None,
                    silent: bool = False) -> int:
        n = self.storage.deactivate_penalties(client.id, ("Ban", "TempBan"))
        if n and not silent:
            key = "unbanned_by" if admin else "unbanned"
            await self.game.say(self.msg(key, clientname=client.exact_name,
                                         adminname=admin.exact_name if admin else "", reason=reason))
        self.events.queue(Event(E.CLIENT_UNBAN, client=client, target=admin, data=reason))
        return n

    def client_from_row(self, row) -> Client:
        """Offline player from a DB row (for !ban @12 etc.)."""
        online = self.clients.by_db_id(row["id"])
        if online:
            return online
        c = Client(self, "-1", guid=row["guid"], name=row["name"], ip=row["ip"], auth=row["auth"])
        c.connected = False
        c.authed = True
        c.id = row["id"]
        c.group_level = row["group_level"]
        c.mask_level = row["mask_level"]
        c.greeting = row["greeting"] or ""
        c.connections = row["connections"]
        c.time_add = row["time_add"]
        c.last_visit = row["time_edit"]
        return c

    # ------------------------------------------------------------ runtime
    def stop(self, code: int = 0):
        self.exit_code = code
        if self._stop is not None:
            self._stop.set()

    async def _read_log(self):
        tail = LogTail(self.path(self.config.get("server", "game_log", "games.log")),
                       encoding=self.config.get("b3", "encoding", "latin-1"),
                       from_start=self.config.getbool("server", "read_log_from_start", False))
        async for line in tail.lines():
            await self.game.parse_line(line)

    async def run(self) -> int:
        self._stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self.stop)
            except (NotImplementedError, RuntimeError):
                pass
        log.info("b3py %s starting (config: %s)", __version__, self.config_path)
        self.load_plugins()
        await self.rcon.connect()
        bus = loop.create_task(self.events.run())
        await self.game.startup()
        for p in self.plugins.values():
            try:
                await p.on_startup()
            except Exception:
                log.exception("Plugin %s: error in on_startup", p.name)
        self.events.queue(Event(E.STARTUP))
        self.spawn(self.autodoc.save())
        reader = loop.create_task(self._read_log())
        name = self.config.get("b3", "bot_name", "b3")
        if self.config.getbool("b3", "announce_start", True):
            await self.game.say(f"^2{name} ^7v{__version__} online")
        await self._stop.wait()
        log.info("Shutting down ...")
        reader.cancel()
        await self.events.dispatch(Event(E.STOP))
        for p in self.plugins.values():
            try:
                await p.on_stop()
            except Exception:
                log.exception("Plugin %s: error while stopping", p.name)
        for c in self.clients:
            c.save()
        bus.cancel()
        for t in list(self._bg):
            t.cancel()
        self.rcon.close()
        self.storage.close()
        return self.exit_code
