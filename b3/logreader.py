"""Read games.log like ``tail -F`` (survives rotation and truncation)."""
from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from typing import AsyncIterator

log = logging.getLogger("b3.logreader")


class LogTail:
    def __init__(self, path: str | Path, *, encoding: str = "latin-1",
                 interval: float = 0.15, from_start: bool = False):
        self.path = Path(path)
        self.encoding = encoding
        self.interval = interval
        self.from_start = from_start

    async def lines(self) -> AsyncIterator[str]:
        fh = None
        inode = None
        buf = b""
        first_open = True
        while True:
            if fh is None:
                try:
                    fh = open(self.path, "rb")
                    st = os.fstat(fh.fileno())
                    inode = st.st_ino
                    if first_open and not self.from_start:
                        fh.seek(0, os.SEEK_END)
                    first_open = False
                    buf = b""
                    log.info("Reading log file %s from byte %d", self.path, fh.tell())
                except FileNotFoundError:
                    log.warning("Log file %s not found, waiting ...", self.path)
                    first_open = False  # read a new file from the start
                    await asyncio.sleep(2)
                    continue
            chunk = fh.read(65536)
            if chunk:
                buf += chunk
                *complete, buf = buf.split(b"\n")
                for raw in complete:
                    line = raw.rstrip(b"\r").decode(self.encoding, "replace")
                    if line.strip():
                        yield line
                continue
            # nothing new: check for rotation/truncation
            try:
                st = os.stat(self.path)
                if st.st_ino != inode or st.st_size < fh.tell():
                    log.info("Log file was rotated/truncated, reopening")
                    fh.close()
                    fh = None
                    continue
            except FileNotFoundError:
                pass
            await asyncio.sleep(self.interval)
