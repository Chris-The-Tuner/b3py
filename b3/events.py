"""Event types and event bus."""
from __future__ import annotations

import asyncio
import inspect
import logging
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any, Awaitable, Callable

log = logging.getLogger("b3.events")


class EventType(Enum):
    # Bot
    STARTUP = auto()
    STOP = auto()
    # Clients
    CLIENT_CONNECT = auto()        # client object created (slot taken)
    CLIENT_AUTH = auto()           # loaded from the database
    CLIENT_JOIN = auto()           # ClientBegin: in the game
    CLIENT_DISCONNECT = auto()
    CLIENT_NAME_CHANGE = auto()
    CLIENT_TEAM_CHANGE = auto()
    CLIENT_SAY = auto()
    CLIENT_TEAM_SAY = auto()
    CLIENT_PRIVATE_SAY = auto()
    CLIENT_KILL = auto()
    CLIENT_KILL_TEAM = auto()
    CLIENT_SUICIDE = auto()
    CLIENT_DEATH_WORLD = auto()    # killed by the "world": telefrag, admin slap/nuke/smite (client = victim)
    CLIENT_DAMAGE = auto()
    CLIENT_DAMAGE_TEAM = auto()
    CLIENT_ASSIST = auto()
    CLIENT_ACTION = auto()         # flag_captured, bomb_planted, ...
    CLIENT_ITEM_PICKUP = auto()
    CLIENT_RADIO = auto()
    CLIENT_CALLVOTE = auto()
    CLIENT_VOTE = auto()
    CLIENT_SPAWN = auto()
    CLIENT_GEAR_CHANGE = auto()
    CLIENT_FREEZE = auto()
    CLIENT_THAWOUT = auto()
    CLIENT_JUMP_RUN_START = auto()
    CLIENT_JUMP_RUN_STOP = auto()
    CLIENT_JUMP_RUN_CANCEL = auto()
    CLIENT_SURVIVOR_WINNER = auto()
    # penalties
    CLIENT_WARN = auto()
    CLIENT_KICK = auto()
    CLIENT_BAN = auto()
    CLIENT_BAN_TEMP = auto()
    CLIENT_UNBAN = auto()
    # game
    GAME_ROUND_START = auto()      # InitGame / InitRound
    GAME_ROUND_END = auto()
    GAME_WARMUP = auto()
    GAME_EXIT = auto()             # ShutdownGame / Exit
    GAME_FLAG_RETURNED = auto()
    VOTE_PASSED = auto()
    VOTE_FAILED = auto()
    SURVIVOR_WIN = auto()
    BOMB_EXPLODED = auto()


@dataclass
class Event:
    type: EventType
    client: Any = None
    target: Any = None
    data: Any = None
    extra: dict = field(default_factory=dict)

    def __repr__(self):
        c = getattr(self.client, "name", None)
        t = getattr(self.target, "name", None)
        return f"Event({self.type.name}, client={c!r}, target={t!r}, data={self.data!r})"


Handler = Callable[[Event], Any | Awaitable[Any]]


class EventBus:
    """Dispatches events one after another to all registered handlers.

    Events go through a queue so the order of the log lines is preserved.
    An error in one handler does not stop the others.
    """

    def __init__(self):
        self._handlers: dict[EventType, list[tuple[str, Handler]]] = {}
        self._queue: asyncio.Queue[Event] = asyncio.Queue()
        self._task: asyncio.Task | None = None

    def subscribe(self, etype: EventType, handler: Handler, owner: str = "?"):
        self._handlers.setdefault(etype, []).append((owner, handler))

    def unsubscribe_owner(self, owner: str):
        for lst in self._handlers.values():
            lst[:] = [h for h in lst if h[0] != owner]

    def queue(self, event: Event | None):
        if event is not None:
            self._queue.put_nowait(event)

    async def dispatch(self, event: Event):
        for owner, handler in list(self._handlers.get(event.type, [])):
            try:
                result = handler(event)
                if inspect.isawaitable(result):
                    await result
            except Exception:
                log.exception("Error in handler %s for %s", owner, event)

    async def run(self):
        while True:
            event = await self._queue.get()
            log.debug("%r", event)
            await self.dispatch(event)
            self._queue.task_done()

    async def drain(self):
        """Wait until all events are processed (for tests)."""
        await self._queue.join()
