"""Welcome: greets new and returning players, custom greetings."""
from __future__ import annotations

from string import Template

from ..events import EventType as E
from ..functions import fmt_time, strip_colors
from ..plugin import Plugin

DEFAULTS = {
    "first": "^7Welcome $name^7, this must be your first visit, you are player ^3#$id^7. Type !help for help",
    "newb": "^7[^2Authed^7] Welcome back $name ^7[^3@$id^7], last visit ^3$lastvisit^7. "
            "Type !register in chat to register. Type !help for help",
    "user": "^7[^2Authed^7] Welcome back $group $name ^7[^3@$id^7], last visit ^3$lastvisit^7, "
            "you're a ^2$group^7, played $connections times",
    "announce_first": "^7Everyone welcome $name^7, player number ^3#$id^7, to the server",
    "announce_user": "^7Everyone welcome back $name^7, player number ^3#$id^7, to the server",
    "announce_first_geo": "^7Everyone welcome $name^7 from ^3$country^7, player number ^3#$id^7",
    "announce_user_geo": "^7Everyone welcome back $name^7 from ^3$country^7, player number ^3#$id^7, "
                         "played $connections times",
    "greeting": "^7$name^7 joined: $greeting",
    "greeting_empty": "^7You have no greeting set",
    "greeting_yours": "^7Your greeting is $greeting",
    "greeting_bad": "^7Greeting is not formatted properly: $error",
    "greeting_changed": "^7Greeting changed to: $greeting",
    "greeting_cleared": "^7Greeting cleared",
}


class WelcomePlugin(Plugin):
    name = "welcome"

    def on_load(self):
        c = self.config
        self.delay = c.getint("settings", "delay", 30)
        self.min_gap = c.getduration("settings", "min_gap", "1h") * 60
        self.newb_connections = c.getint("settings", "newb_connections", 15)
        self.flags = {
            "first": c.getbool("settings", "welcome_first", True),
            "newb": c.getbool("settings", "welcome_newb", True),
            "user": c.getbool("settings", "welcome_user", True),
            "announce_first": c.getbool("settings", "announce_first", True),
            "announce_user": c.getbool("settings", "announce_user", True),
            "greeting": c.getbool("settings", "show_greeting", True),
            # announce with the country if the geolocation plugin knows it
            "geo": c.getbool("settings", "announce_country", True),
        }
        self.messages = dict(DEFAULTS)
        self.messages.update(c.section("messages"))
        self.register_event(E.CLIENT_AUTH, self.on_auth)
        self.register_commands_from_config()

    def m(self, key, **kw):
        return Template(self.messages.get(key, key)).safe_substitute(**kw)

    def announce_key(self, key: str, info: dict) -> str:
        """announce_first/announce_user, or their _geo variant when the country is known."""
        if self.flags["geo"] and info.get("country") and f"{key}_geo" in self.messages:
            return f"{key}_geo"
        return key

    async def on_auth(self, event):
        client = event.client
        if client.is_bot:
            return
        self.later(self.delay, lambda: self.welcome(client))

    async def welcome(self, client):
        if not client.connected:
            return
        last = client.last_visit
        if client.connections > 1 and last and (client.time_connect - last) < self.min_gap:
            return  # was only gone briefly
        geo = self.bot.plugins.get("geolocation")
        if geo is not None and geo.enabled:
            geo.tag(client)
        info = dict(name=client.exact_name, id=client.id, group=client.masked_group_name,
                    connections=client.connections, greeting=client.greeting,
                    lastvisit=fmt_time(last, self.bot.time_format),
                    country=client.data.get("country", ""), country_code=client.data.get("country_code", ""))
        if client.connections <= 1:
            if self.flags["first"]:
                await client.message(self.m("first", **info))
            if self.flags["announce_first"]:
                await self.bot.game.say(self.m(self.announce_key("announce_first", info), **info))
        elif client.max_level < 1 or client.connections < self.newb_connections and client.max_level < 2:
            if self.flags["newb"]:
                await client.message(self.m("newb", **info))
            if self.flags["announce_user"]:
                await self.bot.game.say(self.m(self.announce_key("announce_user", info), **info))
        else:
            if self.flags["user"]:
                await client.message(self.m("user", **info))
            if self.flags["announce_user"]:
                await self.bot.game.say(self.m(self.announce_key("announce_user", info), **info))
        if self.flags["greeting"] and client.greeting:
            await self.bot.game.say(self.m("greeting", **info))

    async def cmd_greeting(self, data, client, cmd):
        """[<greeting>|none] - set your greeting (use $name and $maxLevel)"""
        if not data:
            if client.greeting:
                await client.message(self.m("greeting_yours", greeting=client.greeting))
            else:
                await client.message(self.m("greeting_empty"))
            return
        if data.lower() == "none":
            client.greeting = ""
            client.save()
            await client.message(self.m("greeting_cleared"))
            return
        greeting = strip_colors(data) if client.max_level < 20 else data
        greeting = greeting.replace("$maxLevel", str(client.max_level)).replace("$name", client.exact_name)
        if len(greeting) > 200:
            await client.message(self.m("greeting_bad", error="too long"))
            return
        client.greeting = greeting
        client.save()
        await client.message(self.m("greeting_changed", greeting=greeting))


PLUGIN = WelcomePlugin
