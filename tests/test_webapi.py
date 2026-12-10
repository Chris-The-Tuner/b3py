"""webapi plugin: signed requests against a running bot (simulated UrT server)."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import secrets
import socket
import time

import pytest

from b3.bot import Bot
from b3.config import dumps_pretty
from tests.fake_server import start_fake
from tests.test_e2e import PW, Harness, _Collect, cfg_load, make_config

KEY = "k" * 48


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def request(port, method, target, body=None, *, key=KEY, ts=None, nonce=None, raw_sig=None):
    """Minimal signed HTTP client (same algorithm as the PHP front end)."""
    data = json.dumps(body).encode() if body is not None else b""
    ts = str(int(time.time()) if ts is None else ts)
    nonce = nonce or secrets.token_hex(16)
    msg = "\n".join((method, target, ts, nonce, hashlib.sha256(data).hexdigest()))
    sig = raw_sig or hmac.new(key.encode(), msg.encode(), hashlib.sha256).hexdigest()
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    head = (f"{method} {target} HTTP/1.1\r\nHost: x\r\nX-B3-Time: {ts}\r\nX-B3-Nonce: {nonce}\r\n"
            f"X-B3-Signature: {sig}\r\nContent-Type: application/json\r\nContent-Length: {len(data)}\r\n\r\n")
    writer.write(head.encode() + data)
    await writer.drain()
    resp = await reader.read()
    writer.close()
    head, _, payload = resp.partition(b"\r\n\r\n")
    status = int(head.split()[1])
    return status, json.loads(payload)


@pytest.fixture
def run_api(tmp_path):
    collector = _Collect()
    logging.getLogger().addHandler(collector)

    async def runner(scenario):
        log = tmp_path / "games.log"
        log.write_text("")
        transport, fake, port = await start_fake(PW, log)
        fake.players["0"] = dict(name="Alice", guid="A" * 32, ip="10.0.0.1", team="RED", ping=40, auth="alice")
        cfg = make_config(tmp_path, port, log)
        conf = cfg.parent
        b3 = cfg_load(conf, "b3.json")
        for entry in b3["plugins"]:
            if entry["name"] == "webapi":
                entry["enabled"] = True
        (conf / "b3.json").write_text(dumps_pretty(b3), encoding="utf-8")
        api_port = free_port()
        w = cfg_load(conf, "plugin_webapi.json")
        w["settings"].update(port=api_port, key=KEY, max_failures=3)
        (conf / "plugin_webapi.json").write_text(dumps_pretty(w), encoding="utf-8")
        bot = Bot(cfg)
        task = asyncio.create_task(bot.run())
        h = Harness(fake, bot)
        await h.settle(2.5)
        try:
            await scenario(h, api_port)
        finally:
            bot.stop()
            await asyncio.wait_for(task, 5)
            transport.close()
        problems = [r for r in collector.records if r.levelno >= logging.ERROR or r.exc_info]
        assert not problems, [f"{r.name}: {r.getMessage()}" for r in problems]
    yield lambda sc: asyncio.run(runner(sc))
    logging.getLogger().removeHandler(collector)


def test_webapi(run_api):
    async def scenario(h: Harness, port: int):
        f, bot = h.fake, h.bot
        assert "webapi" in bot.plugins
        f.say(0, "!iamgod")
        f.connect(1, "Bob", "B" * 32, ip="10.0.0.2", team="BLUE")
        f.connect(2, "Charlie", "C" * 32, ip="10.0.0.3", team="RED")
        await h.settle(1.0)
        f.say(1, "hello from bob")
        await h.settle()

        # --- read endpoints
        st, r = await request(port, "GET", "/api/v1/status")
        assert st == 200 and r["ok"] and r["map"] == "ut4_turnpike" and r["players"] == 3
        assert r["hostname"] == "Test Server" and "webapi" in r["plugins"]
        st, r = await request(port, "GET", "/api/v1/meta")
        assert any(g["keyword"] == "superadmin" for g in r["groups"]) and r["warn_reasons"]
        st, r = await request(port, "GET", "/api/v1/players")
        assert [p["name"] for p in r["players"]] == ["Alice", "Bob", "Charlie"]
        assert r["players"][0]["level"] == 100
        st, r = await request(port, "GET", "/api/v1/clients?q=bo")
        assert r["by"] == "name" and r["total"] == 1 and r["clients"][0]["online"]
        bob_id = r["clients"][0]["id"]
        st, r = await request(port, "GET", "/api/v1/clients?q=10.0.0.3")
        assert r["by"] == "ip" and r["clients"][0]["name"] == "Charlie"
        charlie_id = r["clients"][0]["id"]
        st, r = await request(port, "GET", f"/api/v1/clients?q=@{bob_id}")
        assert r["by"] == "id" and r["clients"][0]["name"] == "Bob"
        st, r = await request(port, "GET", "/api/v1/chat?since=0")
        assert any(e["msg"] == "hello from bob" and e["name"] == "Bob" for e in r["chat"])
        st, r = await request(port, "GET", "/api/v1/chat/search?q=hello")
        assert r["total"] == 1

        # --- actions (linked admin = Alice, @1)
        admin = {"id": 1, "name": "chris"}
        m = h.mark()
        st, r = await request(port, "POST", "/api/v1/say", {"text": "hi all", "admin": admin})
        assert st == 200
        await h.settle(0.3)
        assert h.said(m, "(web) chris")
        st, r = await request(port, "POST", f"/api/v1/clients/{bob_id}/warn", {"reason": "tk", "admin": admin})
        assert st == 200
        st, r = await request(port, "POST", f"/api/v1/clients/{bob_id}/notice", {"text": "nice guy", "admin": admin})
        assert st == 200
        m = h.mark()
        st, r = await request(port, "POST", f"/api/v1/clients/{charlie_id}/tempban",
                              {"duration": "2h", "reason": "camping", "admin": admin})
        assert st == 200 and r["minutes"] == 120
        await h.settle(0.5)
        assert any(c.startswith("kick 2") for c in h.sent(m))
        f.disconnect(2)
        await h.settle(0.5)
        st, r = await request(port, "GET", f"/api/v1/clients/{charlie_id}")
        pen = r["penalties"][0]
        assert pen["type"] == "TempBan" and pen["active"] and pen["admin_name"] == "Alice"
        assert pen["data"] == "web:chris"
        st, r = await request(port, "GET", "/api/v1/penalties?type=bans&active=1")
        assert r["total"] == 1
        st, r = await request(port, "POST", f"/api/v1/clients/{charlie_id}/unban", {"admin": admin})
        assert r["count"] == 1
        st, r = await request(port, "GET", "/api/v1/penalties?type=bans&active=1")
        assert r["total"] == 0
        st, r = await request(port, "POST", f"/api/v1/clients/{bob_id}/group", {"level": "mod", "admin": admin})
        assert st == 200 and r["group"] == "Moderator"
        assert bot.clients.by_cid("1").group_level == 20
        st, r = await request(port, "GET", "/api/v1/admins")
        assert {a["name"] for a in r["admins"]} == {"Alice", "Bob"}
        st, r = await request(port, "GET", f"/api/v1/clients/{bob_id}")
        assert {p["type"] for p in r["penalties"]} == {"Warning", "Notice"}
        assert r["aliases"][0]["alias"] == "Bob" and r["ip_aliases"][0]["ip"] == "10.0.0.2"

        # protected / reach checks
        st, r = await request(port, "POST", "/api/v1/clients/1/kick", {"reason": "x"})
        assert st == 403 and "protected" in r["error"]
        st, r = await request(port, "POST", "/api/v1/clients/1/ban", {"admin": {"id": bob_id, "name": "b"}})
        assert st == 403
        st, r = await request(port, "POST", f"/api/v1/clients/{charlie_id}/kick", {})
        assert st == 409   # not online any more
        st, r = await request(port, "POST", "/api/v1/map", {"map": "casa", "admin": admin})
        assert st == 200 and r["map"] == "ut4_casa"

        # --- errors and security
        st, r = await request(port, "GET", "/api/v1/nothing")
        assert st == 404
        st, r = await request(port, "DELETE", "/api/v1/status")
        assert st == 405
        st, r = await request(port, "GET", "/api/v1/status", ts=int(time.time()) - 3600)
        assert st == 401 and "timestamp" in r["error"]
        nonce = secrets.token_hex(16)
        st, _ = await request(port, "GET", "/api/v1/status", nonce=nonce)
        assert st == 200
        st, r = await request(port, "GET", "/api/v1/status", nonce=nonce)
        assert st == 401 and "nonce" in r["error"]
        # wrong key -> blocked after max_failures (3; the replay above counts as one)
        for _ in range(2):
            st, _ = await request(port, "GET", "/api/v1/status", key="wrong" * 10)
            assert st == 401
        st, r = await request(port, "GET", "/api/v1/status")
        assert st == 429
        bot.plugins["webapi"]._failures.clear()
        st, r = await request(port, "GET", "/api/v1/status")
        assert st == 200

    run_api(scenario)


def test_webapi_without_key(tmp_path, caplog):
    """Without a key the plugin loads but opens no port."""
    from b3.config import Config
    from b3.plugins.webapi import WebapiPlugin

    class FakeStorage:
        def executescript(self, s):
            pass

    class FakeBot:
        storage = FakeStorage()

        class events:
            @staticmethod
            def subscribe(*a, **k):
                pass

    p = WebapiPlugin(FakeBot(), Config(data={"settings": {"key": "short"}, "chatlog": {"enabled": False}}))
    p.on_load()
    with caplog.at_level(logging.ERROR):
        asyncio.run(p.on_startup())
    assert p._server is None and "NOT started" in caplog.text
