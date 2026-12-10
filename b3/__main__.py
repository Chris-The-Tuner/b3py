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
from .config import Config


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


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="b3", description="b3py - Big Brother Bot for Urban Terror 4.3 (Python 3)")
    ap.add_argument("-c", "--config", default="conf/b3.json", help="path to b3.json")
    ap.add_argument("-v", "--verbose", action="store_true", help="debug output")
    ap.add_argument("--version", action="version", version=f"b3py {__version__}")
    args = ap.parse_args(argv)

    cfg_path = Path(args.config).resolve()
    try:
        cfg = Config(cfg_path)
    except (FileNotFoundError, ValueError) as e:
        print(e, file=sys.stderr)
        return 2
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
