"""xlrsync plugin: queue via triggers, extra stats and signed pushes to a fake b3pystats endpoint."""
from __future__ import annotations

import asyncio
import gzip
import hashlib
import hmac
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from b3.bot import Bot
from b3.config import dumps_pretty
from tests.fake_server import start_fake
from tests.test_e2e import PW, Harness, _Collect, cfg_load, make_config

KEY = "x" * 48


class Receiver:
    """Minimal b3pystats push endpoint: checks the signature like the PHP side and records the payloads."""

    def __init__(self):
        self.payloads: list[dict] = []
        self.bad = 0
        self.want_full = False
        rec = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                msg = "\n".join(("b3pystats", self.headers["X-B3-Server"], self.headers["X-B3-Time"],
                                 self.headers["X-B3-Nonce"], hashlib.sha256(body).hexdigest()))
                good = hmac.new(KEY.encode(), msg.encode(), hashlib.sha256).hexdigest()
                if not hmac.compare_digest(good, self.headers.get("X-B3-Signature", "")):
                    rec.bad += 1
                    answer = {"ok": False, "error": "bad signature"}
                else:
                    if self.headers.get("X-B3-Gzip") == "1":
                        body = gzip.decompress(body)
                    rec.payloads.append(json.loads(body))
                    answer = {"ok": True, "full": rec.want_full}
                    rec.want_full = False
                out = json.dumps(answer).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def rows(self, name):
        out = []
        for p in self.payloads:
            out += p["rows"].get(name, [])
        return out

    def deletes(self, name):
        out = []
        for p in self.payloads:
            out += p["deletes"].get(name, [])
        return out


@pytest.fixture
def run_sync(tmp_path):
    collector = _Collect()
    logging.getLogger().addHandler(collector)
    rec = Receiver()

    async def runner(scenario):
        log = tmp_path / "games.log"
        log.write_text("")
        transport, fake, port = await start_fake(PW, log)
        fake.players["0"] = dict(name="Alice", guid="A" * 32, ip="10.0.0.1", team="RED", ping=40, auth="alice")
        cfg = make_config(tmp_path, port, log)
        conf = cfg.parent
        b3 = cfg_load(conf, "b3.json")
        for e in b3["plugins"]:
            if e["name"] == "xlrsync":
                e["enabled"] = True
        (conf / "b3.json").write_text(dumps_pretty(b3), encoding="utf-8")
        x = cfg_load(conf, "plugin_xlrsync.json")
        x["settings"].update(url=f"http://127.0.0.1:{rec.port}/push.php", key=KEY, server_id="test", batch_size=50)
        (conf / "plugin_xlrsync.json").write_text(dumps_pretty(x), encoding="utf-8")
        bot = Bot(cfg)
        task = asyncio.create_task(bot.run())
        h = Harness(fake, bot)
        await h.settle(2.5)
        try:
            await scenario(h, rec)
        finally:
            bot.stop()
            await asyncio.wait_for(task, 5)
            transport.close()
            rec.httpd.shutdown()
        problems = [r for r in collector.records if r.levelno >= logging.ERROR or r.exc_info]
        assert not problems, [f"{r.name}: {r.getMessage()}" for r in problems]

    yield lambda sc: asyncio.run(runner(sc))
    logging.getLogger().removeHandler(collector)


def test_xlrsync_push(run_sync):
    async def scenario(h: Harness, rec: Receiver):
        f, bot = h.fake, h.bot
        p = bot.plugins["xlrsync"]
        assert p.ready
        f.connect(1, "Bob", "B" * 32, ip="10.0.0.2", team="RED")
        f.connect(2, "Charlie", "C" * 32, ip="10.0.0.3", team="BLUE")
        f.connect(3, "Dave", "D" * 32, ip="10.0.0.4", team="BLUE")
        await h.settle()
        assert bot.plugins["xlrstats"].active
        for _ in range(3):
            f.log("Hit: 2 1 1 8: Bob hit Charlie in the Head",
                  "Kill: 1 2 19: Bob killed Charlie by UT_MOD_LR300")
        f.log("Kill: 3 1 19: Dave killed Bob by UT_MOD_LR300")
        f.log("Flag: 1 2: team_CTF_blueflag")
        await h.settle()

        # extra stats collected
        assert h.db("SELECT kills FROM xlrsync_opponents WHERE killer_id=2 AND victim_id=3") == [(3,)]
        assert h.db("SELECT kills FROM xlrsync_bodyparts WHERE player_id=2 AND part='head'") == [(3,)]
        assert h.db("SELECT deaths FROM xlrsync_bodyparts WHERE player_id=3 AND part='head'") == [(3,)]
        assert p.queue_size() > 0

        result = await p.push()
        assert result.startswith("ok"), result
        assert rec.bad == 0 and rec.payloads
        assert p.queue_size() == 0
        last = rec.payloads[-1]
        assert last["v"] == 1 and len(last["epoch"]) == 16
        srv = last["server"]
        assert srv["map"] == "ut4_turnpike" and srv["xlr_active"] is True
        assert {pl["name"] for pl in srv["players"]} >= {"Alice", "Bob", "Charlie", "Dave"}
        # nothing private is sent
        blob = json.dumps(rec.payloads)
        assert "10.0.0." not in blob and "B" * 32 not in blob

        players = {r["id"]: r for r in rec.rows("players")}
        assert players[2]["name"] == "Bob" and players[2]["kills"] == 3 and players[2]["deaths"] == 1
        assert players[3]["deaths"] == 3
        assert any(w["name"] == "UT_MOD_LR300" for w in rec.rows("weapons"))
        assert any(r["killer_id"] == 2 and r["victim_id"] == 3 and r["kills"] == 3 for r in rec.rows("opponents"))
        assert any(r["part"] == "head" for r in rec.rows("bodyparts"))

        # rename -> player row queued again
        n = len(rec.payloads)
        f.log("ClientUserinfoChanged: 1 n\\Bobby\\t\\1\\r\\0\\tl\\0")
        await h.settle()
        await p.push()
        assert [r["name"] for r in rec.rows("players") if r["id"] == 2][-1] == "Bobby"

        # deleted stats -> deletes, extra stats are cleaned up
        bot.storage.execute("DELETE FROM xlr_playerstats WHERE client_id = 3")
        con_rows = h.db("SELECT COUNT(*) FROM xlrsync_opponents WHERE victim_id = 3")
        assert con_rows == [(0,)]
        n = len(rec.payloads)
        await p.push()
        assert 3 in rec.deletes("players")
        assert [2, 3] in rec.deletes("opponents")

        # website asks for a full resend
        rec.want_full = True
        n = len(rec.payloads)
        await p.push()
        assert any(r["id"] == 2 for pl in rec.payloads[n:] for r in pl["rows"].get("players", []))
        assert p.queue_size() == 0

        # heartbeat without changes still sends the status
        n = len(rec.payloads)
        await p.push()
        assert len(rec.payloads) == n + 1 and rec.payloads[-1]["rows"] == {}

        # command
        m = h.mark()
        f.say(0, "!xlrsync")
        await h.settle()
        assert any("xlrsync" in c for c in h.sent(m))

    run_sync(scenario)


def test_xlrsync_disabled_does_not_queue(tmp_path):
    """Triggers stay in the database, but queue nothing while the plugin is not running."""
    import sqlite3
    from b3.plugins.xlrsync import EXTRA_SCHEMA, trigger_sql
    from b3.plugins.xlrstats import SCHEMA
    from b3.storage import SCHEMA as CORE
    con = sqlite3.connect(tmp_path / "t.db")
    con.executescript(CORE + SCHEMA + EXTRA_SCHEMA + trigger_sql())
    con.execute("INSERT INTO clients (guid, name) VALUES ('g', 'n')")
    con.execute("INSERT INTO xlrsync_state VALUES ('active', '0')")
    con.execute("INSERT INTO xlr_playerstats (client_id) VALUES (1)")
    assert con.execute("SELECT COUNT(*) FROM xlrsync_queue").fetchone()[0] == 0
    con.execute("UPDATE xlrsync_state SET v = '1' WHERE k = 'active'")
    con.execute("UPDATE xlr_playerstats SET kills = 1")
    assert con.execute("SELECT tbl, k1, k2 FROM xlrsync_queue").fetchall() == [("players", 1, 0)]
