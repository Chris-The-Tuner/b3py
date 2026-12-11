"""IP -> country lookup with the free DB-IP "IP to Country Lite" database.

The database (CC BY 4.0, "IP Geolocation by DB-IP", https://db-ip.com) is not shipped with b3py.
``GeoIP.update()`` downloads the monthly CSV (dbip-country-lite-YYYY-MM.csv.gz) and converts it into
a compact binary file; lookups then need no network and only the standard library.

Binary format (all little endian):
    magic b"B3GEO1\\n", source line (e.g. b"dbip-country-lite-2026-12\\n"),
    uint32 n4, uint32 n6,
    n4 x uint32 start, n4 x uint32 end, n4 x 2-byte country code,      (IPv4)
    n6 x uint64 start, n6 x uint64 end, n6 x 2-byte country code       (IPv6, upper 64 bits = /64 precision)
Adjacent ranges of the same country are merged.
"""
from __future__ import annotations

import csv
import datetime as dt
import gzip
import io
import ipaddress
import logging
import os
import socket
import struct
import sys
import time
import urllib.request
from array import array
from bisect import bisect_right
from pathlib import Path

log = logging.getLogger("b3.geoip")

MAGIC = b"B3GEO1\n"
DEFAULT_URL = "https://download.db-ip.com/free/dbip-country-lite-{year}-{month}.csv.gz"
ATTRIBUTION = "IP Geolocation by DB-IP (https://db-ip.com), CC BY 4.0"


def _arr(code: str, data: bytes = b"") -> array:
    a = array(code)
    if data:
        a.frombytes(data)
        if sys.byteorder != "little":
            a.byteswap()
    return a


def _bytes(a: array) -> bytes:
    if sys.byteorder != "little":
        a = array(a.typecode, a)
        a.byteswap()
    return a.tobytes()


class _Table:
    """Sorted, non-overlapping ranges -> country code."""

    def __init__(self, starts: array, ends: array, codes: bytes):
        self.starts, self.ends, self.codes = starts, ends, codes

    def __len__(self):
        return len(self.starts)

    def find(self, n: int) -> str | None:
        i = bisect_right(self.starts, n) - 1
        if i >= 0 and n <= self.ends[i]:
            cc = self.codes[2 * i:2 * i + 2].decode("ascii")
            return cc if cc != "ZZ" else None
        return None


class _Builder:
    def __init__(self, code: str):
        self.starts, self.ends, self.codes = _arr(code), _arr(code), bytearray()

    def add(self, start: int, end: int, cc: bytes):
        if self.starts and self.codes[-2:] == cc and start <= self.ends[-1] + 1:
            self.ends[-1] = max(self.ends[-1], end)     # merge with the previous range
            return
        if self.starts and start <= self.ends[-1]:
            start = self.ends[-1] + 1                   # /64 rounding can overlap
            if start > end:
                return
        self.starts.append(start)
        self.ends.append(end)
        self.codes += cc


class _Unsorted(Exception):
    pass


def _parse(lines):
    """Yield (version, start, end, cc) from DB-IP CSV lines ('first_ip,last_ip,CC')."""
    for row in csv.reader(lines):
        if len(row) < 3:
            continue
        first, last, cc = row[0].strip(), row[1].strip(), row[2].strip().upper()
        if len(cc) != 2 or not cc.isalpha():
            continue
        try:
            if ":" in first:
                a = int.from_bytes(socket.inet_pton(socket.AF_INET6, first), "big") >> 64
                b = int.from_bytes(socket.inet_pton(socket.AF_INET6, last), "big") >> 64
                yield 6, a, b, cc.encode("ascii")
            else:
                a = int.from_bytes(socket.inet_aton(first), "big")
                b = int.from_bytes(socket.inet_aton(last), "big")
                yield 4, a, b, cc.encode("ascii")
        except OSError:
            continue


def _build(rows, presorted: bool) -> tuple[_Builder, _Builder]:
    v4, v6 = _Builder("I"), _Builder("Q")
    if not presorted:
        rows = sorted(rows)
    last = {4: -1, 6: -1}
    for ver, a, b, cc in rows:
        if a < last[ver]:
            raise _Unsorted()
        last[ver] = a
        (v4 if ver == 4 else v6).add(a, b, cc)
    return v4, v6


def convert_csv(open_lines, out_path: Path, source: str = "") -> tuple[int, int]:
    """DB-IP CSV -> binary file. ``open_lines()`` returns an iterable of CSV lines (called again
    if the file turns out not to be sorted). Returns (IPv4 ranges, IPv6 ranges)."""
    try:
        v4, v6 = _build(_parse(open_lines()), presorted=True)   # DB-IP is sorted: stream it
    except _Unsorted:
        log.debug("GeoIP CSV is not sorted - sorting in memory")
        v4, v6 = _build(_parse(open_lines()), presorted=False)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(out_path.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(MAGIC + source.encode("ascii", "replace").replace(b"\n", b" ") + b"\n")
        f.write(struct.pack("<II", len(v4.starts), len(v6.starts)))
        for b in (v4, v6):
            f.write(_bytes(b.starts))
            f.write(_bytes(b.ends))
            f.write(bytes(b.codes))
    os.replace(tmp, out_path)
    return len(v4.starts), len(v6.starts)


class GeoIP:
    """Loads the binary file and answers ``country_code(ip)``."""

    def __init__(self, path: Path, url: str = DEFAULT_URL):
        self.path = Path(path)
        self.url = url or DEFAULT_URL
        self.source = ""
        self._v4: _Table | None = None
        self._v6: _Table | None = None

    @property
    def loaded(self) -> bool:
        return self._v4 is not None

    def age_days(self) -> float | None:
        try:
            return (time.time() - self.path.stat().st_mtime) / 86400
        except OSError:
            return None

    def load(self) -> bool:
        try:
            data = self.path.read_bytes()
        except OSError:
            return False
        try:
            if not data.startswith(MAGIC):
                raise ValueError("not a b3py GeoIP file")
            pos = len(MAGIC)
            nl = data.index(b"\n", pos)
            source = data[pos:nl].decode("ascii", "replace")
            pos = nl + 1
            n4, n6 = struct.unpack_from("<II", data, pos)
            pos += 8
            tables = []
            for n, code, size in ((n4, "I", 4), (n6, "Q", 8)):
                starts = _arr(code, data[pos:pos + n * size]); pos += n * size
                ends = _arr(code, data[pos:pos + n * size]); pos += n * size
                codes = data[pos:pos + 2 * n]; pos += 2 * n
                if len(starts) != n or len(ends) != n or len(codes) != 2 * n:
                    raise ValueError("file is truncated")
                tables.append(_Table(starts, ends, codes))
        except (ValueError, struct.error) as e:
            log.error("GeoIP database %s is unusable (%s) - it will be downloaded again", self.path, e)
            return False
        self._v4, self._v6 = tables
        self.source = source
        log.info("GeoIP database loaded: %s (%d IPv4 / %d IPv6 ranges). %s",
                 source or self.path.name, len(self._v4), len(self._v6), ATTRIBUTION)
        return True

    def country_code(self, ip: str) -> str | None:
        """Two-letter code for an IPv4/IPv6 address, None if unknown, private or no database."""
        if not self.loaded or not ip:
            return None
        ip = ip.strip()
        if ip.startswith("[") and "]" in ip:
            ip = ip[1:ip.index("]")]
        elif ip.count(":") == 1:
            ip = ip.split(":")[0]          # 1.2.3.4:27960
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            return None
        if not addr.is_global:
            return None
        if addr.version == 4:
            return self._v4.find(int(addr))
        if addr.ipv4_mapped:
            return self._v4.find(int(addr.ipv4_mapped))
        return self._v6.find(int(addr) >> 64)

    # ------------------------------------------------------------------ download
    def _urls(self, today: dt.date | None = None) -> list[str]:
        """This month's file, then last month's (the new one appears some days into the month)."""
        today = today or dt.date.today()
        last = today.replace(day=1) - dt.timedelta(days=1)
        urls = []
        for d in (today, last):
            u = self.url.format(year=f"{d.year:04d}", month=f"{d.month:02d}")
            if u not in urls:
                urls.append(u)
        return urls

    def update(self, timeout: float = 60) -> bool:
        """Download and convert the newest database (blocking - run it in a thread)."""
        for url in self._urls():
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "b3py"})
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    raw = r.read()
            except Exception as e:   # noqa: BLE001 - try the next month, report below
                log.debug("GeoIP download %s failed: %s", url, e)
                continue
            def open_lines():
                stream = io.BytesIO(raw)
                if raw[:2] == b"\x1f\x8b":
                    stream = gzip.GzipFile(fileobj=stream)
                return io.TextIOWrapper(stream, encoding="utf-8", errors="replace", newline="")

            try:
                source = url.rsplit("/", 1)[-1].split(".csv")[0]
                n4, n6 = convert_csv(open_lines, self.path, source=source)
            except Exception as e:   # noqa: BLE001
                log.error("GeoIP database from %s could not be converted: %s", url, e)
                return False
            if n4 == 0:
                log.error("GeoIP database from %s contains no IPv4 ranges", url)
                return False
            log.info("GeoIP database downloaded: %s (%d IPv4 / %d IPv6 ranges)", url, n4, n6)
            return self.load()
        log.warning("GeoIP database could not be downloaded (%s)", ", ".join(self._urls()))
        return False
