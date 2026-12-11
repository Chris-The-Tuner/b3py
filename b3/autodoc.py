"""Autodoc: command reference as HTML, HTML table, JSON or XML (like [autodoc] in the original B3).

Configuration in b3.json:
    "autodoc": {
      "enabled": true,
      "type": "html",                 // html | htmltable | json | xml
      "maxlevel": "superadmin",       // higher commands are not listed
      "destination": "../www/b3_commands.html",   // file, ftp://user:pass@host/path/file.html
                                                  // or ftps://... (FTP over TLS; add ?verify=0 to
                                                  // accept a self-signed certificate)
      "template": "templates/autodoc.html",       // only for type html (optional)
      "title": "Commands"             // optional, defaults to the server name
    }
"""
from __future__ import annotations

import asyncio
import ftplib
import html
import io
import json
import logging
import ssl
import time
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import TYPE_CHECKING

from .config import group_by_level
from .functions import strip_colors

if TYPE_CHECKING:
    from .bot import Bot

log = logging.getLogger("b3.autodoc")

TYPES = ("html", "htmltable", "json", "xml")
TEMPLATE_FILE = Path(__file__).with_name("autodoc_template.html")


class AutoDoc:
    def __init__(self, bot: "Bot"):
        self.bot = bot
        c = bot.config
        self.enabled = c.has("autodoc") and c.getbool("autodoc", "enabled", True)
        self.type = c.getstr("autodoc", "type", "html").strip().lower()
        self.maxlevel = c.getlevel("autodoc", "maxlevel", 100)
        self.destination = c.getstr("autodoc", "destination", "b3_doc.html").strip() or "b3_doc.html"
        self.template = c.getstr("autodoc", "template", "").strip()
        self.title = c.getstr("autodoc", "title", "").strip()

    # ------------------------------------------------------------------ data
    def commands(self) -> list[dict]:
        admin = self.bot.plugins.get("admin")
        prefix = admin.prefix if admin else "!"
        out = []
        for cmd in self.bot.commands.all():
            if cmd.level > self.maxlevel or not cmd.plugin.enabled:
                continue
            desc = strip_colors(cmd.help or "").strip()
            usage = ""
            # help texts look like "<parameters> - description"
            if " - " in desc:
                usage, _, desc = desc.partition(" - ")
            elif desc.startswith("-"):
                desc = desc[1:].strip()
            g = group_by_level(cmd.level)
            out.append({
                "name": prefix + cmd.name,
                "aliases": [prefix + a for a in cmd.aliases],
                "usage": usage.strip(),
                "description": desc.strip(),
                "plugin": cmd.plugin.name,
                "level": cmd.level,
                "group": g[2],
                "group_key": g[0],
            })
        out.sort(key=lambda c: (c["level"], c["plugin"], c["name"]))
        return out

    def data(self) -> dict:
        st = self.bot.state
        name = strip_colors(st.cvars.get("sv_hostname", "") or getattr(self.bot.game, "hostname", "") or "")
        ip = self.bot.config.getstr("server", "public_ip", "")
        port = self.bot.config.getint("server", "port", 27960)
        from . import __version__
        return {
            "title": self.title or name or "B3 Commands",
            "server": {"name": name, "address": f"{ip}:{port}" if ip else ""},
            "generated": time.strftime("%Y-%m-%d %H:%M"),
            "b3_version": __version__,
            "commands": self.commands(),
        }

    # ------------------------------------------------------------------ formats
    def render(self) -> str:
        d = self.data()
        if self.type == "json":
            return json.dumps(d, indent=2, ensure_ascii=False)
        if self.type == "xml":
            root = ET.Element("b3doc", generated=d["generated"], server=d["server"]["name"])
            cmds = ET.SubElement(root, "commands")
            for c in d["commands"]:
                e = ET.SubElement(cmds, "command", name=c["name"], plugin=c["plugin"],
                                  minlevel=str(c["level"]), group=c["group"])
                ET.SubElement(e, "aliases").text = ", ".join(c["aliases"])
                ET.SubElement(e, "usage").text = c["usage"]
                ET.SubElement(e, "description").text = c["description"]
            ET.indent(root)
            return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode")
        if self.type == "htmltable":
            return self.html_table(d["commands"])
        return self.html_page(d)

    @staticmethod
    def html_table(commands: list[dict]) -> str:
        e = html.escape
        rows = "\n".join(
            f'  <tr class="lvl-{e(c["group_key"])}"><td class="b3cmd">{e(c["name"])}</td>'
            f'<td class="b3alias">{e(", ".join(c["aliases"]))}</td>'
            f'<td class="b3usage">{e(c["usage"])}</td><td class="b3desc">{e(c["description"])}</td>'
            f'<td class="b3plugin">{e(c["plugin"])}</td><td class="b3level">{e(c["group"])} ({c["level"]})</td></tr>'
            for c in commands)
        return ('<table class="b3doc">\n  <thead><tr><th>Command</th><th>Alias</th><th>Parameters</th>'
                '<th>Description</th><th>Plugin</th><th>Level</th></tr></thead>\n<tbody>\n'
                f"{rows}\n</tbody>\n</table>\n")

    def html_page(self, d: dict) -> str:
        tpl_path = self.bot.path(self.template) if self.template else TEMPLATE_FILE
        try:
            tpl = tpl_path.read_text(encoding="utf-8")
        except OSError as e:
            log.warning("Autodoc template %s not readable (%s), using the default", tpl_path, e)
            tpl = TEMPLATE_FILE.read_text(encoding="utf-8")
        # embed JSON safely inside <script>
        data_js = json.dumps(d, ensure_ascii=False).replace("</", "<\\/")
        # deliberately no string.Template: the template contains JavaScript with ${...}
        out = tpl.replace("$title", html.escape(d["title"]))
        out = out.replace("$table", self.html_table(d["commands"]))
        out = out.replace("$generated", d["generated"])
        return out.replace("$json_data", data_js)

    # ------------------------------------------------------------------ writing
    def _write(self, text: str):
        dest = self.destination
        scheme = dest.split(":", 1)[0].lower()
        if scheme in ("ftp", "ftps"):
            upload_ftp(dest, text.encode("utf-8"))
            return
        if dest.lower().startswith("file://"):
            dest = urllib.parse.unquote(urllib.parse.urlsplit(dest).path)
        p = self.bot.path(dest)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(p)
        log.info("Autodoc written: %s", p)

    async def save(self):
        if not self.enabled:
            return
        if self.type not in TYPES:
            log.error("Autodoc: unknown type %r (allowed: %s)", self.type, ", ".join(TYPES))
            return
        try:
            text = self.render()
            await asyncio.to_thread(self._write, text)
        except Exception as e:
            log.error("Autodoc could not be created: %s", e)


# ---------------------------------------------------------------------- FTP / FTPS
class _FTP_TLS(ftplib.FTP_TLS):
    """FTP_TLS that reuses the TLS session of the control connection for data connections.

    Many servers (ProFTPD as used by Plesk, vsftpd, FileZilla Server) require this and otherwise
    refuse the upload with "522 ... session reuse required".
    """

    def ntransfercmd(self, cmd, rest=None):
        conn, size = ftplib.FTP.ntransfercmd(self, cmd, rest)
        if self._prot_p:
            conn = self.context.wrap_socket(conn, server_hostname=self.host,
                                            session=self.sock.session)
        return conn, size


def upload_ftp(url: str, data: bytes, timeout: float = 20):
    """Upload ``data`` to ``ftp://user:pass@host[:port]/path/file`` or ``ftps://...`` (explicit TLS).

    An existing file is overwritten. ``?verify=0`` (ftps only) skips the certificate check.
    """
    u = urllib.parse.urlsplit(url)
    secure = u.scheme.lower() == "ftps"
    query = urllib.parse.parse_qs(u.query)
    path = urllib.parse.unquote(u.path)
    folder, _, filename = path.rpartition("/")
    if not u.hostname or not filename:
        raise ValueError(f"invalid FTP destination (need {u.scheme}://user:pass@host/path/file)")
    if secure:
        ctx = ssl.create_default_context()
        if query.get("verify", ["1"])[0].strip().lower() in ("0", "no", "false", "off"):
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        ftp: ftplib.FTP = _FTP_TLS(context=ctx, timeout=timeout)
    else:
        ftp = ftplib.FTP(timeout=timeout)
    with ftp:
        ftp.connect(u.hostname, u.port or 21)
        ftp.login(urllib.parse.unquote(u.username or "anonymous"), urllib.parse.unquote(u.password or ""))
        if secure:
            ftp.prot_p()            # encrypt the data connection too
        if folder:
            ftp.cwd(folder)
        ftp.storbinary(f"STOR {filename}", io.BytesIO(data))
    log.info("Autodoc uploaded via %s: %s%s", "FTPS" if secure else "FTP", u.hostname, path)
