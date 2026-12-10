"""Censor: warns for bad words in chat and offensive names."""
from __future__ import annotations

import re

from ..events import EventType as E
from ..functions import strip_colors
from ..plugin import Plugin


class CensorPlugin(Plugin):
    name = "censor"
    requires = ("admin",)

    def on_load(self):
        c = self.config
        self.max_level = c.getlevel("settings", "max_level", 40)
        self.ignore_length = c.getint("settings", "ignore_length", 3)
        self.word_keyword = c.get("settings", "badword_warning", "cuss") or "cuss"
        self.name_keyword = c.get("settings", "badname_warning", "badname") or "badname"
        self.name_kick_after = c.getint("settings", "badname_kick_after", 3)
        self.badwords = self._compile(c.section("badwords"))
        self.badnames = self._compile(c.section("badnames"))
        for ev in (E.CLIENT_SAY, E.CLIENT_TEAM_SAY, E.CLIENT_PRIVATE_SAY):
            self.register_event(ev, self.on_say)
        self.register_event(E.CLIENT_AUTH, self.on_name)
        self.register_event(E.CLIENT_NAME_CHANGE, self.on_name)
        self.log.info("%d word patterns, %d name patterns", len(self.badwords), len(self.badnames))

    def _compile(self, section: dict[str, str]) -> list[tuple[str, re.Pattern]]:
        out = []
        for key, pattern in section.items():
            try:
                out.append((key, re.compile(pattern, re.I)))
            except re.error as e:
                self.log.error("Invalid pattern %s = %r: %s", key, pattern, e)
        return out

    @staticmethod
    def _normalize(text: str) -> str:
        t = strip_colors(text).lower()
        # simple leetspeak mapping
        return t.translate(str.maketrans("013457@$", "oleastas"))

    def _match(self, patterns, text: str) -> str | None:
        raw = strip_colors(text)
        norm = self._normalize(text)
        for key, rx in patterns:
            if rx.search(raw) or rx.search(norm):
                return key
        return None

    async def on_say(self, event):
        client = event.client
        text = event.data or ""
        if client.max_level >= self.max_level or len(text) <= self.ignore_length:
            return
        admin = self.plugin("admin")
        if admin and text[:1] and admin.is_prefix(text[0]):
            return
        if self._match(self.badwords, text):
            self.log.info("%s: bad word in '%s'", client.name, text)
            await admin.warn(client, self.word_keyword, None, data=text)

    async def on_name(self, event):
        client = event.client
        if not client.connected or client.max_level >= self.max_level or client.is_bot:
            return
        if self._match(self.badnames, client.name):
            n = client.var("censor", "badname_count", 0) + 1
            client.set_var("censor", "badname_count", n)
            self.log.info("%s: offensive name (%d)", client.name, n)
            if n >= self.name_kick_after:
                await self.bot.kick(client, "^7offensive name", None, keyword="badname")
            else:
                await self.plugin("admin").warn(client, self.name_keyword, None, timer=False)


PLUGIN = CensorPlugin
