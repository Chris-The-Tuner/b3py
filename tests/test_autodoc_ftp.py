"""Autodoc upload via FTP and FTPS against a minimal in-process FTP server."""
from __future__ import annotations

import shutil
import socket
import socketserver
import ssl
import subprocess
import threading
from pathlib import Path

import pytest

from b3.autodoc import upload_ftp

USER, PASS = "bot", "p@ss:w#rd"


class _Handler(socketserver.StreamRequestHandler):
    """Just enough FTP for ftplib: USER/PASS, AUTH TLS, PBSZ/PROT, CWD, TYPE, PASV/EPSV, STOR, QUIT."""

    def setup(self):
        super().setup()
        self.cwd = "/"
        self.prot_p = False
        self.pasv: socket.socket | None = None

    def send(self, line: str):
        self.wfile.write((line + "\r\n").encode())
        self.wfile.flush()

    def handle(self):
        srv: FakeFTP = self.server  # type: ignore[assignment]
        self.send("220 fake ftp")
        user = ""
        while True:
            raw = self.rfile.readline()
            if not raw:
                return
            cmd, _, arg = raw.decode().strip().partition(" ")
            cmd = cmd.upper()
            if cmd == "AUTH" and srv.tls:
                self.send("234 AUTH TLS ok")
                self.request = srv.tls.wrap_socket(self.request, server_side=True)
                self.rfile = self.request.makefile("rb")
                self.wfile = self.request.makefile("wb")
            elif cmd == "USER":
                user = arg
                self.send("331 password please")
            elif cmd == "PASS":
                if srv.tls and not isinstance(self.request, ssl.SSLSocket):
                    self.send("530 TLS required")
                elif user == USER and arg == PASS:
                    self.send("230 logged in")
                else:
                    self.send("530 bad login")
            elif cmd == "PBSZ":
                self.send("200 PBSZ=0")
            elif cmd == "PROT":
                self.prot_p = arg.upper() == "P"
                self.send("200 PROT ok")
            elif cmd == "CWD":
                self.cwd = arg if arg.startswith("/") else self.cwd.rstrip("/") + "/" + arg
                self.send("250 ok")
            elif cmd == "TYPE":
                self.send("200 type ok")
            elif cmd in ("PASV", "EPSV"):
                self.pasv = socket.socket()
                self.pasv.bind(("127.0.0.1", 0))
                self.pasv.listen(1)
                port = self.pasv.getsockname()[1]
                if cmd == "EPSV":
                    self.send(f"229 Entering Extended Passive Mode (|||{port}|)")
                else:
                    self.send(f"227 Entering Passive Mode (127,0,0,1,{port >> 8},{port & 255})")
            elif cmd == "STOR":
                self.send("150 send it")
                conn, _ = self.pasv.accept()
                if self.prot_p:
                    conn = srv.tls.wrap_socket(conn, server_side=True)
                chunks = []
                while data := conn.recv(65536):
                    chunks.append(data)
                if isinstance(conn, ssl.SSLSocket):
                    try:
                        conn = conn.unwrap()     # answer the client's TLS close_notify
                    except (ssl.SSLError, OSError):
                        pass
                conn.close()
                self.pasv.close()
                srv.files[self.cwd.rstrip("/") + "/" + arg] = b"".join(chunks)
                srv.encrypted_data = self.prot_p
                self.send("226 stored")
            elif cmd == "QUIT":
                self.send("221 bye")
                return
            else:
                self.send("502 not implemented")


class FakeFTP(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, tls: ssl.SSLContext | None = None):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.tls = tls
        self.files: dict[str, bytes] = {}
        self.encrypted_data = False
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def handle_error(self, request, client_address):
        pass                                  # e.g. the refused self-signed handshake

    @property
    def port(self) -> int:
        return self.server_address[1]


def test_upload_ftp_plain():
    srv = FakeFTP()
    try:
        url = f"ftp://{USER}:p%40ss%3Aw%23rd@127.0.0.1:{srv.port}/httpdocs/b3/commands.html"
        upload_ftp(url, b"<html>1</html>")
        upload_ftp(url, b"<html>2</html>")          # overwrite
        assert srv.files == {"/httpdocs/b3/commands.html": b"<html>2</html>"}
    finally:
        srv.shutdown()


@pytest.mark.skipif(not shutil.which("openssl"), reason="openssl not installed")
def test_upload_ftps(tmp_path: Path):
    key, crt = tmp_path / "key.pem", tmp_path / "crt.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=localhost", "-keyout", str(key), "-out", str(crt)],
                   check=True, capture_output=True)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(crt, key)
    srv = FakeFTP(tls=ctx)
    try:
        base = f"ftps://{USER}:p%40ss%3Aw%23rd@127.0.0.1:{srv.port}/www/commands.html"
        # self-signed certificate: refused by default ...
        with pytest.raises(ssl.SSLError):
            upload_ftp(base, b"x", timeout=5)
        # ... accepted with ?verify=0, control and data connection encrypted
        upload_ftp(base + "?verify=0", b"<html>tls</html>", timeout=5)
        assert srv.files == {"/www/commands.html": b"<html>tls</html>"}
        assert srv.encrypted_data
    finally:
        srv.shutdown()


def test_upload_ftp_bad_url():
    with pytest.raises(ValueError):
        upload_ftp("ftp://user:pw@host.example/", b"x")
