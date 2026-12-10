"""JSON configuration for the bot and its plugins.

The files are plain JSON. The loader additionally accepts // and /* */ comments
and a trailing comma after the last element, which is handy when editing by hand.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .functions import parse_duration, to_bool

# Groups as in the original B3: (keyword, level, display name)
GROUPS: list[tuple[str, int, str]] = [
    ("guest", 0, "Guest"),
    ("user", 1, "User"),
    ("reg", 2, "Regular"),
    ("mod", 20, "Moderator"),
    ("admin", 40, "Admin"),
    ("fulladmin", 60, "Full Admin"),
    ("senioradmin", 80, "Senior Admin"),
    ("superadmin", 100, "Super Admin"),
]


def group_by_keyword(keyword: str):
    keyword = str(keyword).strip().lower()
    for g in GROUPS:
        if g[0] == keyword:
            return g
    return None


def group_by_level(level: int):
    """Highest group whose level is <= level."""
    best = GROUPS[0]
    for g in GROUPS:
        if g[1] <= level:
            best = g
    return best


def parse_level(value, default: int = 100) -> int:
    """'mod' -> 20, '40' / 40 -> 40."""
    if value is None or str(value).strip() == "":
        return default
    if isinstance(value, bool):
        raise ValueError(f"Invalid level: {value!r}")
    if isinstance(value, (int, float)):
        return int(value)
    value = str(value).strip()
    if value.lstrip("-").isdigit():
        return int(value)
    g = group_by_keyword(value)
    if g is None:
        raise ValueError(f"Unknown group/level: {value!r}")
    return g[1]


def strip_jsonc(text: str) -> str:
    """Strip comments and trailing commas without touching strings."""
    out: list[str] = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
        elif text.startswith("//", i) or ch == "#":
            while i < n and text[i] != "\n":
                i += 1
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end == -1 else end + 2
        elif ch == ",":
            j = i + 1
            # skip comments/whitespace after the comma and check whether } or ] follows
            while j < n:
                if text[j].isspace():
                    j += 1
                elif text.startswith("//", j) or text[j] == "#":
                    while j < n and text[j] != "\n":
                        j += 1
                elif text.startswith("/*", j):
                    e = text.find("*/", j + 2)
                    j = n if e == -1 else e + 2
                else:
                    break
            if j < n and text[j] in "}]":
                i += 1  # drop the trailing comma
            else:
                out.append(ch)
                i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def dumps_pretty(obj, width: int = 110, _indent: int = 0) -> str:
    """Indented JSON, but small objects/lists stay on one line."""
    flat = json.dumps(obj, ensure_ascii=False, separators=(", ", ": "))
    if not isinstance(obj, (dict, list)) or (_indent and len(flat) + _indent <= width) or not obj:
        return flat
    pad = " " * (_indent + 2)
    if isinstance(obj, dict):
        items = [f"{pad}{json.dumps(str(k), ensure_ascii=False)}: "
                 f"{dumps_pretty(v, width, _indent + 2)}" for k, v in obj.items()]
        return "{\n" + ",\n".join(items) + "\n" + " " * _indent + "}"
    items = [f"{pad}{dumps_pretty(v, width, _indent + 2)}" for v in obj]
    return "[\n" + ",\n".join(items) + "\n" + " " * _indent + "]"


def load_json(path: str | Path) -> Any:
    p = Path(path)
    text = p.read_text(encoding="utf-8-sig")
    try:
        return json.loads(strip_jsonc(text))
    except json.JSONDecodeError as e:
        raise ValueError(f"{p}: JSON error in line {e.lineno}, column {e.colno}: {e.msg}") from None


def _ci(d: dict, key: str):
    """Case-insensitive key lookup."""
    if key in d:
        return d[key]
    kl = key.lower()
    for k, v in d.items():
        if str(k).lower() == kl:
            return v
    return None


class Config:
    """Wrapper around a JSON object of the form {"section": {"key": value}}."""

    def __init__(self, path: str | Path | None = None, data: dict | None = None):
        self.path = Path(path) if path else None
        self.data: dict = {}
        if data is not None:
            self.data = data
        elif self.path is not None:
            self.reload()

    def reload(self):
        if self.path is None:
            return
        if not self.path.exists():
            raise FileNotFoundError(f"Config file missing: {self.path}")
        data = load_json(self.path)
        if not isinstance(data, dict):
            raise ValueError(f"{self.path}: top level must be an object {{...}}")
        self.data = data

    def save(self):
        """Write the data back (valid JSON; comments are lost)."""
        if self.path is None:
            return
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(dumps_pretty(self.data) + "\n", encoding="utf-8")
        tmp.replace(self.path)

    # ---------------------------------------------------------------- access
    def raw_section(self, section: str):
        """A section in its original form (dict, list, ...) or None."""
        return _ci(self.data, section)

    def has(self, section: str, key: str | None = None) -> bool:
        sec = self.raw_section(section)
        if key is None:
            return sec is not None
        return isinstance(sec, dict) and _ci(sec, key) is not None

    def section(self, section: str) -> dict:
        sec = self.raw_section(section)
        return dict(sec) if isinstance(sec, dict) else {}

    def get(self, section: str, key: str, default=None):
        sec = self.raw_section(section)
        if not isinstance(sec, dict):
            return default
        v = _ci(sec, key)
        return default if v is None else v

    def getstr(self, section: str, key: str, default: str = "") -> str:
        v = self.get(section, key)
        return default if v is None else str(v)

    def getint(self, section: str, key: str, default: int = 0) -> int:
        v = self.get(section, key)
        try:
            return int(v) if v not in (None, "") else default
        except (TypeError, ValueError):
            return default

    def getfloat(self, section: str, key: str, default: float = 0.0) -> float:
        v = self.get(section, key)
        try:
            return float(v) if v not in (None, "") else default
        except (TypeError, ValueError):
            return default

    def getbool(self, section: str, key: str, default: bool = False) -> bool:
        return to_bool(self.get(section, key), default)

    def getduration(self, section: str, key: str, default: str | float = 0) -> float:
        """Duration in minutes ('30s', '15m', '3h', '14d' or a number = minutes)."""
        v = self.get(section, key)
        if v in (None, ""):
            return parse_duration(default)
        try:
            return parse_duration(v)
        except ValueError:
            return parse_duration(default)

    def getlevel(self, section: str, key: str, default: int = 100) -> int:
        try:
            return parse_level(self.get(section, key), default)
        except ValueError:
            return default

    def getlist(self, section: str, key: str, default=None) -> list[str]:
        v = self.get(section, key)
        if v in (None, ""):
            return list(default or [])
        if isinstance(v, list):
            return [str(x).strip() for x in v if str(x).strip()]
        return [x.strip() for x in str(v).split(",") if x.strip()]
