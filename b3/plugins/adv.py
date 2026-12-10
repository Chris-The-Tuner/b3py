"""Adv: advertisement/info messages at a fixed interval.

A message is either plain text or one of these keywords:
  @nextmap    next map                @time      server time
  @admins     admins online           @regulars  regulars online
  @topstats   top 3 from XLRstats     @feed      next entry of the RSS feed
  @feed 0     newest feed entry       /spam#key  text from spam_messages, or ruleN from the rules
"""
from __future__ import annotations

import asyncio
import random
import time
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from ..functions import minutes_str, parse_duration, strip_colors
from ..plugin import Plugin


def parse_feed(data: bytes) -> list[str]:
    """Titles from RSS 2.0 or Atom."""
    root = ET.fromstring(data)
    titles = []
    for item in root.iter("item"):
        t = item.findtext("title")
        if t:
            titles.append(t)
    if not titles:
        ns = "{http://www.w3.org/2005/Atom}"
        titles = [(e.findtext(f"{ns}title") or "") for e in root.iter(f"{ns}entry")]
    return [" ".join(t.split()) for t in titles if t and t.strip()]


class AdvPlugin(Plugin):
    name = "adv"

    def on_load(self):
        c = self.config
        self.rate = max(5 / 60, c.getduration("settings", "rate", "2m"))   # minutes
        self.min_players = c.getint("settings", "min_players", 0)
        self.shuffle = c.getbool("settings", "random", False)
        self.ads_file = c.getstr("settings", "ads_file", "").strip()
        self.feed_url = c.getstr("newsfeed", "url", "").strip()
        self.feed_items = c.getint("newsfeed", "items", 5)
        self.feed_pretext = c.getstr("newsfeed", "pretext", "News: ")
        self.feed_refresh = c.getduration("newsfeed", "refresh", "30m") * 60
        self.feed: list[str] = []
        self._feed_time = 0.0
        self._feed_index = 0
        self._index = 0
        self.ads: list[str] = []
        self.load_ads()
        self.register_commands_from_config()
        if getattr(self, "_timer", None):   # !reconfig: apply the new interval
            self._restart_timer()

    async def on_startup(self):
        self._restart_timer()

    def _restart_timer(self):
        t = getattr(self, "_timer", None)
        if t:
            t.cancel()
        self._timer = self.every(self.rate * 60, self.tick)

    # ------------------------------------------------------------------ load/save
    def _ads_path(self) -> Path | None:
        return self.bot.path(self.ads_file) if self.ads_file else None

    def load_ads(self):
        path = self._ads_path()
        if path:
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
                self.ads = [l.strip() for l in lines if l.strip() and not l.lstrip().startswith("#")]
            except OSError as e:
                self.log.error("Ads file %s not readable: %s", path, e)
                self.ads = []
        else:
            raw = self.config.raw_section("ads") or []
            self.ads = [str(a) for a in raw if str(a).strip()] if isinstance(raw, list) else []
        self._index = 0
        self.log.info("%d messages, every %s", len(self.ads), minutes_str(self.rate))

    def save_ads(self):
        path = self._ads_path()
        if path:
            path.write_text("\n".join(self.ads) + "\n", encoding="utf-8")
        else:
            self.config.data["ads"] = list(self.ads)
            self.config.save_keys(["ads"])   # goes to conf/plugin_adv.json (your settings)

    # ------------------------------------------------------------------ output
    async def tick(self):
        if not self.ads:
            return
        players = [c for c in self.bot.clients if not c.is_bot]
        if len(players) < self.min_players:
            return
        for _ in range(len(self.ads)):
            if self.shuffle:
                ad = random.choice(self.ads)
            else:
                ad = self.ads[self._index % len(self.ads)]
                self._index = (self._index + 1) % len(self.ads)
            text = await self.render(ad)
            if text:
                await self.bot.game.say(text)
                return

    async def render(self, ad: str) -> str | None:
        ad = ad.strip()
        low = ad.lower()
        if low == "@nextmap":
            nm = await self.bot.game.get_next_map()
            return f"^2Next map: ^7{nm}" if nm else None
        if low == "@time":
            return f"^2Time: ^7{time.strftime('%H:%M %Z')}"
        if low == "@admins":
            admin = self.plugin("admin")
            lvl = admin.admins_level if admin else 20
            lst = [c for c in self.bot.clients if c.masked_level >= lvl]
            return ("^7Admins online: " + "^7, ".join(c.exact_name for c in lst)) if lst else None
        if low == "@regulars":
            lst = [c for c in self.bot.clients if c.masked_level == 2]
            return ("^7Regulars online: " + "^7, ".join(c.exact_name for c in lst)) if lst else None
        if low == "@topstats":
            return self.topstats()
        if low.startswith("@feed"):
            return await self.feed_item(ad[5:].strip())
        if low.startswith("/spam#"):
            admin = self.plugin("admin")
            return admin.spam_text(ad[6:]) if admin else None
        return ad

    def topstats(self) -> str | None:
        if "xlrstats" not in self.bot.plugins:
            return None
        rows = self.bot.storage.query(
            "SELECT s.skill, s.fixed_name, c.name FROM xlr_playerstats s JOIN clients c ON c.id = s.client_id "
            "WHERE s.hide = 0 AND (s.kills + s.deaths) >= 50 ORDER BY s.skill DESC LIMIT 3")
        if not rows:
            return None
        return "^2Top stats: " + "^7, ".join(
            f"^3#{i}^7 {r['fixed_name'] or r['name']} ^7({r['skill']:.0f})" for i, r in enumerate(rows, 1))

    async def refresh_feed(self, force: bool = False):
        if not self.feed_url:
            return
        if not force and self.feed and time.time() - self._feed_time < self.feed_refresh:
            return

        def fetch():
            req = urllib.request.Request(self.feed_url, headers={"User-Agent": "b3py-adv"})
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.read()
        try:
            data = await asyncio.to_thread(fetch)
            self.feed = parse_feed(data)[: self.feed_items]
            self._feed_time = time.time()
        except Exception as e:  # network/XML errors must not disturb the bot
            self.log.warning("Feed %s not readable: %s", self.feed_url, e)
            self._feed_time = time.time()

    async def feed_item(self, arg: str) -> str | None:
        await self.refresh_feed()
        if not self.feed:
            return None
        if arg.isdigit():
            idx = int(arg)
            if idx >= len(self.feed):
                return None
        else:
            idx = self._feed_index % len(self.feed)
            self._feed_index += 1
        return f"{self.feed_pretext}{strip_colors(self.feed[idx])}"

    # ------------------------------------------------------------------ commands
    async def cmd_advlist(self, data, client, cmd):
        """- list the advertisement messages"""
        if not self.ads:
            await client.message("^7No ads loaded")
            return
        for i, ad in enumerate(self.ads, 1):
            await client.message(f"^2{i}^7: {ad}")

    async def cmd_advadd(self, data, client, cmd):
        """<text> - add a message to the rotation"""
        if not data.strip():
            await cmd.usage()
            return
        self.ads.append(data.strip())
        await client.message(f"^7Ad added as ^2#{len(self.ads)}^7 (use !advsave to keep it)")

    async def cmd_advrem(self, data, client, cmd):
        """<number> - remove a message from the rotation"""
        if not data.strip().isdigit() or not 1 <= int(data) <= len(self.ads):
            await cmd.usage()
            return
        removed = self.ads.pop(int(data) - 1)
        self._index = 0
        await client.message(f"^7Removed ad: {removed} (use !advsave to keep it)")

    async def cmd_advrate(self, data, client, cmd):
        """[<rate>] - show or set the interval (e.g. 2m, 45s)"""
        if not data.strip():
            await client.message(f"^7Ads every ^2{minutes_str(self.rate)}")
            return
        try:
            rate = parse_duration(data.strip())
        except ValueError:
            await cmd.usage()
            return
        if rate < 5 / 60:
            await client.message("^7Minimum is 5s")
            return
        self.rate = rate
        self._restart_timer()
        await client.message(f"^7Ads every ^2{minutes_str(self.rate)}")

    async def cmd_advsave(self, data, client, cmd):
        """- save the current messages to the config"""
        try:
            self.save_ads()
            await client.message(f"^7{len(self.ads)} ads saved")
        except OSError as e:
            self.log.error("advsave: %s", e)
            await client.message("^1Could not save ads ^7(see log)")

    async def cmd_advload(self, data, client, cmd):
        """- reload the messages from the config"""
        try:
            if not self.ads_file:
                self.config.reload()
        except (OSError, ValueError) as e:
            await client.message(f"^1Config error: ^7{e}")
            return
        self.load_ads()
        await client.message(f"^7{len(self.ads)} ads loaded")


PLUGIN = AdvPlugin
