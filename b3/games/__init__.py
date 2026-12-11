"""Game parsers.

Each entry maps the value of "parser" in b3.json to "module:Class". To add a game, write a
subclass of ``b3.games.base.Game`` (or ``b3.games.q3a.Quake3Game`` for Quake 3 engine games)
and register it here.
"""
from __future__ import annotations

import importlib

PARSERS: dict[str, str] = {
    "iourt43": "b3.games.urt43:UrT43",
    "smg11": "b3.games.smg11:SmokinGuns11",
    "wop15": "b3.games.wop15:WorldOfPadman15",
}


def load_parser(name: str):
    """Return the parser class for ``name`` or raise ValueError."""
    key = (name or "").strip().lower()
    if key not in PARSERS:
        raise ValueError(f"Unknown parser {name!r} (available: {', '.join(sorted(PARSERS))})")
    module, _, cls = PARSERS[key].partition(":")
    return getattr(importlib.import_module(module), cls)
