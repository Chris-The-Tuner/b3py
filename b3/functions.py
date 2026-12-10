"""Helpers: color codes, durations, name matching, line wrapping."""
from __future__ import annotations

import difflib
import re
import time

_RE_COLOR = re.compile(r"\^[0-9a-zA-Z]")
_RE_DURATION = re.compile(r"^\s*(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>[smhdw]?)\s*$", re.I)


def strip_colors(text: str | None) -> str:
    """Remove Quake 3 color codes (^1, ^7 ...)."""
    if not text:
        return ""
    return _RE_COLOR.sub("", text)


def clean_name(name: str | None) -> str:
    """Name for comparisons: no color codes, lower case, no spaces."""
    return strip_colors(name).lower().replace(" ", "")


def parse_duration(value, default_unit: str = "m") -> float:
    """Convert '30s', '15m', '3h', '14d', '2w' or plain numbers to minutes.

    An empty or invalid value raises ValueError.
    """
    if isinstance(value, (int, float)):
        return float(value)
    m = _RE_DURATION.match(str(value))
    if not m:
        raise ValueError(f"Invalid duration: {value!r}")
    num = float(m.group("num"))
    unit = (m.group("unit") or default_unit).lower()
    factor = {"s": 1 / 60, "m": 1, "h": 60, "d": 1440, "w": 10080}[unit]
    return num * factor


def minutes_str(minutes: float) -> str:
    """Human readable duration."""
    if minutes < 0:
        return "permanent"
    if minutes < 1:
        return f"{round(minutes * 60)} seconds"
    if minutes < 60:
        v = round(minutes, 1)
        return f"{v:g} minute{'s' if v != 1 else ''}"
    if minutes < 1440:
        v = round(minutes / 60, 1)
        return f"{v:g} hour{'s' if v != 1 else ''}"
    if minutes < 10080:
        v = round(minutes / 1440, 1)
        return f"{v:g} day{'s' if v != 1 else ''}"
    v = round(minutes / 10080, 1)
    return f"{v:g} week{'s' if v != 1 else ''}"


def fmt_time(ts: float | int | None, fmt: str = "%d.%m.%Y %H:%M") -> str:
    if not ts:
        return "never"
    return time.strftime(fmt, time.localtime(ts))


def sanitize_rcon(text: str) -> str:
    """Remove characters that could do harm inside an RCON command.

    Player names and chat end up in say/tell commands; a ';' or a line break
    could append further console commands there.
    """
    return (
        text.replace('"', "'")
        .replace(";", ":")
        .replace("\n", " ")
        .replace("\r", " ")
        .replace("\x00", "")
    )


def wrap_text(text: str, width: int = 90) -> list[str]:
    """Wrap text at word boundaries and carry the last color over to the next line."""
    text = text.strip()
    if len(text) <= width:
        return [text] if text else []
    lines: list[str] = []
    current = ""
    for word in text.split(" "):
        candidate = f"{current} {word}" if current else word
        if len(candidate) <= width:
            current = candidate
            continue
        if current:
            lines.append(current)
        # hard-split very long words
        while len(word) > width:
            lines.append(word[:width])
            word = word[width:]
        current = word
    if current:
        lines.append(current)
    # carry the color over
    result = []
    last_color = ""
    for line in lines:
        if last_color and not line.startswith("^"):
            line = f"{last_color}{line}"
        result.append(line)
        colors = _RE_COLOR.findall(line)
        if colors:
            last_color = colors[-1]
    return result


def fuzzy_best(needle: str, haystack: list[str], cutoff: float = 0.6) -> list[str]:
    """Most similar entries (for map names etc.)."""
    needle = needle.lower()
    exact = [h for h in haystack if h.lower() == needle]
    if exact:
        return exact
    contains = [h for h in haystack if needle in h.lower()]
    if contains:
        return contains
    return difflib.get_close_matches(needle, haystack, n=5, cutoff=cutoff)


def to_bool(value, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "yes", "true", "on", "ja")
