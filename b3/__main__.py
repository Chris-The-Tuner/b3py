"""Entry point: python -m b3 -c conf/b3.json"""
from __future__ import annotations

import argparse
import asyncio
import logging
import logging.handlers
import sys
from pathlib import Path

from . import __version__
from .bot import Bot
from .config import Config, dumps_pretty


def setup_logging(config: Config, base: Path, verbose: bool):
    level_name = "DEBUG" if verbose else (config.getstr("b3", "log_level", "INFO") or "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    root = logging.getLogger()
    root.setLevel(level)
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    root.addHandler(console)
    logfile = config.getstr("b3", "logfile", "")
    if logfile:
        p = Path(logfile).expanduser()
        if not p.is_absolute():
            p = base / p
        p.parent.mkdir(parents=True, exist_ok=True)
        fh = logging.handlers.RotatingFileHandler(p, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8")
        fh.setFormatter(fmt)
        root.addHandler(fh)


def first_start(cfg_path: Path) -> int:
    """No conf/b3.json yet: create a minimal one with the settings everyone has to change."""
    defaults = Config(Bot.defaults_path(cfg_path))
    starter = {
        "server": {
            "public_ip": defaults.getstr("server", "public_ip", "127.0.0.1"),
            "port": defaults.getint("server", "port", 27960),
            "rcon_password": "CHANGEME",
            "game_log": defaults.getstr("server", "game_log", "games.log"),
        },
        # all shipped plugins with their switch, so you see at once what you can turn on
        "plugins": [{"name": e["name"], "enabled": bool(e.get("enabled"))}
                    for e in (defaults.raw_section("plugins") or []) if isinstance(e, dict) and e.get("name")],
    }
    cfg_path.write_text(dumps_pretty(starter) + "\n", encoding="utf-8")
    print(f"Created {cfg_path} - set your server address, rcon_password and game_log there, then start again.")
    print(f"All other settings and their defaults: {Bot.defaults_path(cfg_path).parent}/ (see CONFIG.md)")
    return 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="b3", description="b3py - Big Brother Bot for Urban Terror 4.3 (Python 3)")
    ap.add_argument("-c", "--config", default="conf/b3.json", help="path to b3.json")
    ap.add_argument("-v", "--verbose", action="store_true", help="debug output")
    ap.add_argument("--version", action="version", version=f"b3py {__version__}")
    args = ap.parse_args(argv)

    cfg_path = Path(args.config).resolve()
    try:
        if not cfg_path.exists() and Bot.defaults_path(cfg_path).exists():
            return first_start(cfg_path)
        cfg = Config(Bot.defaults_path(cfg_path), local_path=cfg_path)
    except (FileNotFoundError, ValueError) as e:
        print(e, file=sys.stderr)
        return 2
    if cfg.getstr("server", "rcon_password", "") in ("", "CHANGEME"):
        print(f"Please set server.rcon_password in {cfg_path} first.", file=sys.stderr)
        return 1
    setup_logging(cfg, cfg_path.parent, args.verbose)
    try:
        bot = Bot(cfg_path)
    except ValueError as e:      # e.g. unknown parser
        print(e, file=sys.stderr)
        return 2
    try:
        return asyncio.run(bot.run())
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
