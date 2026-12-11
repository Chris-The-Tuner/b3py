"""Geolocation: database download/convert, country lookup, !locate and welcome with country."""
from __future__ import annotations

import datetime as dt
import gzip
import io

from b3.config import dumps_pretty
from b3.geoip import GeoIP, convert_csv
from tests.fake_server import FakeUrT
from tests.test_e2e import Harness, cfg_load
from tests.test_games_q3 import run_game

CSV = """1.0.0.0,1.0.0.255,AU
5.1.0.0,5.1.255.255,DE
5.2.0.0,5.2.255.255,DE
8.8.8.0,8.8.8.255,US
2a00:1450::,2a00:1450:ffff:ffff:ffff:ffff:ffff:ffff,IE
"""


def test_geoip_convert_and_lookup(tmp_path):
    path = tmp_path / "geo.dat"
    assert convert_csv(lambda: io.StringIO(CSV), path, "test") == (3, 1)   # the two DE ranges are merged
    g = GeoIP(path)
    assert g.load() and g.source == "test"
    assert g.country_code("5.2.9.9") == "DE" and g.country_code("8.8.8.8:27960") == "US"
    assert g.country_code("[2a00:1450::5]:27960") == "IE" and g.country_code("::ffff:1.0.0.7") == "AU"
    assert g.country_code("5.3.0.0") is None and g.country_code("192.168.0.10") is None
    assert g.country_code("bot") is None and g.country_code("") is None
    # unsorted input works too
    convert_csv(lambda: io.StringIO("8.8.8.0,8.8.8.255,US\n1.0.0.0,1.0.0.255,AU\n"), path)
    assert g.load() and g.country_code("1.0.0.1") == "AU"
    # broken file: not loaded, no exception
    path.write_bytes(b"garbage")
    assert not GeoIP(path).load()


def test_geoip_download_falls_back_to_last_month(tmp_path):
    last = dt.date.today().replace(day=1) - dt.timedelta(days=1)
    (tmp_path / f"dbip-{last:%Y}-{last:%m}.csv.gz").write_bytes(gzip.compress(CSV.encode()))
    g = GeoIP(tmp_path / "out" / "geo.dat", url=(tmp_path / "dbip-{year}-{month}.csv.gz").as_uri()
              .replace("%7B", "{").replace("%7D", "}"))
    assert g.update() and g.country_code("5.1.1.1") == "DE" and g.source == f"dbip-{last:%Y}-{last:%m}"


def test_geolocation_plugin(tmp_path):
    src = tmp_path / "dl"
    src.mkdir()
    today = dt.date.today()
    (src / f"dbip-{today:%Y}-{today:%m}.csv.gz").write_bytes(gzip.compress(CSV.encode()))
    url = (src / "dbip-{year}-{month}.csv.gz").as_uri().replace("%7B", "{").replace("%7D", "}")

    def prepare(b3):
        for entry in b3["plugins"]:
            if entry["name"] == "geolocation":
                entry["enabled"] = True

    def prepare_conf(conf):
        g = cfg_load(conf, "plugin_geolocation.json")
        g["settings"]["url"] = url
        (conf / "plugin_geolocation.json").write_text(dumps_pretty(g), encoding="utf-8")

    async def scenario(h: Harness):
        f, bot = h.fake, h.bot
        geo = bot.plugins["geolocation"]
        await h.settle(1.5)                       # first start: download + convert
        assert geo.db.loaded and geo.db.path.exists()
        assert geo.db.path.parent.name == "geoip" and geo.db.path.parent.parent.name == "data"

        mark = h.mark()
        f.connect(1, "Bob", "B" * 32, ip="5.1.2.3", team="BLUE")
        await h.settle(1.0)
        bob = bot.clients.by_cid("1")
        assert bob.data["country_code"] == "DE" and bob.data["country"] == "Germany"
        assert h.said(mark, "welcome Bob^7 from ^3Germany")      # welcome uses announce_first_geo

        # Alice (private IP) has no country: !locate says unknown (!locate needs level user)
        bob.group_level = bot.clients.by_cid("0").group_level = 1
        mark = h.mark()
        f.say(1, "!locate alice")
        await h.settle()
        assert any("unknown" in c for c in h.sent(mark))
        mark = h.mark()
        f.say(0, "!locate bob")
        await h.settle()
        assert any(c.startswith("tell 0 ") and "Germany" in c for c in h.sent(mark))

        # database is fresh: no new download
        mtime = geo.db.path.stat().st_mtime
        await geo.maybe_update()
        assert geo.db.path.stat().st_mtime == mtime

    run_game(tmp_path, "iourt43", FakeUrT, scenario, prepare=prepare, prepare_conf=prepare_conf)
