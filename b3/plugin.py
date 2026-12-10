"""Plugin base class and command registry."""
from __future__ import annotations

import asyncio
import inspect
import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from .config import Config, parse_level
from .events import EventType

if TYPE_CHECKING:
    from .bot import Bot
    from .clients import Client


@dataclass
class Command:
    name: str
    handler: Callable[..., Any]
    level: int
    plugin: "Plugin"
    aliases: list[str] = field(default_factory=list)
    help: str = ""

    @property
    def usage(self) -> str:
        return self.help or "no help available"


class CommandCall:
    """Context of a command call. Depending on the prefix, ``reply`` answers
    privately (!), to everyone (@) or as bigtext (&)."""

    def __init__(self, bot: "Bot", command: Command, client: "Client", prefix: str, loud: bool, big: bool):
        self.bot = bot
        self.command = command
        self.client = client
        self.prefix = prefix
        self.loud = loud
        self.big = big

    @property
    def name(self) -> str:
        return self.command.name

    async def reply(self, text: str):
        if self.big:
            await self.bot.game.bigtext(text)
        elif self.loud:
            await self.bot.game.say(text)
        else:
            await self.client.message(text)

    async def usage(self):
        await self.client.message(f"^7Usage: {self.prefix}{self.command.name} {self.command.help}")


class Plugin:
    """Base class for all plugins.

    Commands listed under "commands" in the plugin's JSON config are bound
    automatically to methods named ``cmd_<name>``.
    The first paragraph of the method's docstring is the help text.
    """

    name: str = ""
    requires: tuple[str, ...] = ()
    #: parsers this plugin works with (empty = all games)
    games: tuple[str, ...] = ()

    def __init__(self, bot: "Bot", config: Config | None):
        self.bot = bot
        self.config = config or Config(data={})
        self.log = logging.getLogger(f"b3.plugin.{self.name}")
        self.enabled = True
        self._tasks: list[asyncio.Task] = []

    # ---------------------------------------------------------------- lifecycle
    def on_load(self):
        """Read the config, register events/commands (synchronous)."""

    async def on_startup(self):
        """Called once the bot is running (RCON available)."""

    async def on_stop(self):
        for t in self._tasks:
            t.cancel()

    # ---------------------------------------------------------------- helpers
    def register_event(self, etype: EventType, handler):
        async def guarded(event):
            if not self.enabled:
                return
            r = handler(event)
            if inspect.isawaitable(r):
                await r
        self.bot.events.subscribe(etype, guarded, owner=self.name)

    def register_command(self, name: str, handler, level: int | str = 100,
                         aliases: list[str] | None = None, help: str | None = None):
        if isinstance(level, str):
            level = parse_level(level)
        doc = help
        if doc is None:
            doc = (inspect.getdoc(handler) or "").split("\n\n")[0].replace("\n", " ")
        cmd = Command(name=name.lower(), handler=handler, level=level, plugin=self,
                      aliases=[a.lower() for a in (aliases or [])], help=doc)
        self.bot.commands.register(cmd)
        return cmd

    def register_commands_from_config(self, section: str = "commands"):
        # Forms:  "warn": "mod"
        #         "warn": {"level": "mod", "aliases": ["w"]}
        #         "warn-w": "mod"   (old B3 style)
        for key, spec in self.config.section(section).items():
            parts = str(key).lower().split("-")
            cname, aliases = parts[0], parts[1:]
            level = spec
            if isinstance(spec, dict):
                if spec.get("enabled", True) is False:
                    continue
                level = spec.get("level", 100)
                extra = spec.get("aliases", [])
                aliases += [extra] if isinstance(extra, str) else list(extra)
            func = getattr(self, f"cmd_{cname}", None)
            if func is None:
                self.log.warning("Command %s in config but no method cmd_%s", cname, cname)
                continue
            try:
                lvl = parse_level(level)
            except ValueError:
                self.log.error("Invalid level %r for command %s", level, cname)
                continue
            self.register_command(cname, func, lvl, aliases)

    def every(self, seconds: float, coro_fn: Callable[[], Awaitable[Any]], *, initial_delay: float | None = None):
        """Run ``coro_fn`` every ``seconds`` seconds."""
        async def loop():
            await asyncio.sleep(seconds if initial_delay is None else initial_delay)
            while True:
                if self.enabled:
                    try:
                        await coro_fn()
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        self.log.exception("Error in timer")
                await asyncio.sleep(seconds)
        t = asyncio.get_running_loop().create_task(loop())
        self._tasks.append(t)
        return t

    def later(self, seconds: float, coro_fn: Callable[[], Awaitable[Any]]):
        async def run():
            await asyncio.sleep(seconds)
            try:
                await coro_fn()
            except asyncio.CancelledError:
                raise
            except Exception:
                self.log.exception("Error in delayed task")
        t = asyncio.get_running_loop().create_task(run())
        self._tasks.append(t)
        self._tasks = [x for x in self._tasks if not x.done()]
        return t

    def plugin(self, name: str):
        return self.bot.plugins.get(name)


class CommandRegistry:
    def __init__(self):
        self._by_name: dict[str, Command] = {}
        self._alias: dict[str, str] = {}
        self.log = logging.getLogger("b3.commands")

    def register(self, cmd: Command):
        if cmd.name in self._by_name:
            self.log.warning("Command %s is overridden by %s", cmd.name, cmd.plugin.name)
        self._by_name[cmd.name] = cmd
        for a in cmd.aliases:
            if a in self._alias or a in self._by_name:
                self.log.warning("Alias %s for %s already taken - ignored", a, cmd.name)
                continue
            self._alias[a] = cmd.name

    def get(self, name: str) -> Command | None:
        name = name.lower()
        if name in self._by_name:
            return self._by_name[name]
        real = self._alias.get(name)
        return self._by_name.get(real) if real else None

    def all(self) -> list[Command]:
        return sorted(self._by_name.values(), key=lambda c: c.name)

    def remove_plugin(self, plugin_name: str):
        for n in [n for n, c in self._by_name.items() if c.plugin.name == plugin_name]:
            del self._by_name[n]
        self._alias = {a: n for a, n in self._alias.items() if n in self._by_name}
