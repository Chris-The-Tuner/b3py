"""Firstkill: announces the first kill, team kill, kill by headshot and HE grenade kill of a map.

Port of the firstkill plugin of the original B3 (PtitBigorneau). Extras: output as bigtext, chat or
both (games without bigtext fall back to chat), optional reset every round, and the on/off switches
of !firstkill / !firsttk / !firsths are kept over restarts.
"""
from __future__ import annotations

from string import Template

from ..events import EventType as E
from ..plugin import Plugin

HEADSHOT_HITLOCS = {"head", "helmet"}
# Urban Terror: bleeding and HE grenades always report the head, so they never count as headshot
NO_HEADSHOT_WEAPONS = {"23", "25"}
# HE grenade per game (weapon id or name from the kill line)
NADE_WEAPONS = {"iourt43": ["25", "UT_MOD_HEGRENADE"]}

DEFAULTS = {
    "first_kill": "^2First Kill^3: $client^3 killed $target",
    "first_kill_by_headshot": "^2First Kill ^5by Headshot^3: $client^3 killed $target",
    "first_teamkill": "^1First TeamKill^3: $client^3 teamkilled $target",
    "first_nade": "^2First HE Grenade Kill^3: $client^3 blew up $target",
}
OUTPUTS = ("bigtext", "say", "both")


class FirstkillPlugin(Plugin):
    name = "firstkill"

    def on_load(self):
        c = self.config
        self.switch = {
            "firstkill": c.getbool("settings", "firstkill", True),
            "firsttk": c.getbool("settings", "firsttk", True),
            "firsths": c.getbool("settings", "firsths", True),
            "firstnade": c.getbool("settings", "firstnade", True),
        }
        default_nades = NADE_WEAPONS.get(self.bot.game.name, [])
        self.nade_weapons = {str(w).upper() for w in c.getlist("settings", "nade_weapons", default_nades)}
        self.output = c.getstr("settings", "output", "bigtext").strip().lower()
        if self.output not in OUTPUTS:
            self.log.warning("settings.output must be one of %s, not %r - using bigtext", ", ".join(OUTPUTS), self.output)
            self.output = "bigtext"
        self.every_round = c.getbool("settings", "reset_each_round", False)
        self.messages = dict(DEFAULTS)
        self.messages.update(c.section("messages"))
        self.register_event(E.CLIENT_KILL, self.on_kill)
        self.register_event(E.CLIENT_KILL_TEAM, self.on_teamkill)
        self.register_event(E.GAME_ROUND_START, self.on_round_start)
        self.register_commands_from_config()
        self.reset()

    def reset(self):
        self.kills = self.teamkills = self.nades = 0

    def on_round_start(self, event):
        if self.every_round or event.extra.get("new_map", True):
            self.reset()

    # ---------------------------------------------------------------- output
    async def announce(self, key: str, client, target):
        if not str(self.messages.get(key, DEFAULTS[key])).strip():
            return   # empty text = this announcement is off
        text = Template(self.messages.get(key, DEFAULTS[key])).safe_substitute(
            client=client.exact_name, target=target.exact_name if target else "")
        if self.output in ("bigtext", "both"):
            await self.bot.game.bigtext(text)
        if self.output in ("say", "both"):
            await self.bot.game.say(text)

    @staticmethod
    def is_headshot(data) -> bool:
        if not isinstance(data, dict):
            return False
        return str(data.get("hitloc", "")).lower() in HEADSHOT_HITLOCS and \
            str(data.get("weapon", "")) not in NO_HEADSHOT_WEAPONS

    def is_nade(self, data) -> bool:
        if not isinstance(data, dict):
            return False
        return bool({str(data.get("weapon", "")).upper(), str(data.get("weapon_name", "")).upper()} & self.nade_weapons)

    # ---------------------------------------------------------------- events
    async def on_kill(self, event):
        self.kills += 1
        nade = self.is_nade(event.data)
        if nade:
            self.nades += 1
            if self.nades == 1 and self.switch["firstnade"]:
                # the first grenade kill gets its own message (also when it is the first kill of the map)
                await self.announce("first_nade", event.client, event.target)
                return
        if self.kills != 1 or not self.switch["firstkill"]:
            return
        if self.switch["firsths"] and self.is_headshot(event.data):
            await self.announce("first_kill_by_headshot", event.client, event.target)
        else:
            await self.announce("first_kill", event.client, event.target)

    async def on_teamkill(self, event):
        self.teamkills += 1
        if self.teamkills == 1 and self.switch["firsttk"]:
            await self.announce("first_teamkill", event.client, event.target)

    # ---------------------------------------------------------------- commands
    async def _toggle(self, key: str, label: str, data: str, cmd):
        data = (data or "").strip().lower()
        if data in ("on", "off"):
            self.switch[key] = data == "on"
            settings = dict(self.config.section("settings"))
            settings[key] = self.switch[key]
            self.config.data["settings"] = settings
            self.config.save_keys(["settings"])
        elif data:
            await cmd.usage()
            return
        await cmd.reply(f"^7{label}: " + ("^2ON" if self.switch[key] else "^1OFF"))

    async def cmd_firstkill(self, data, client, cmd):
        """[on|off] - show or switch the first kill announcement"""
        await self._toggle("firstkill", "First Kill", data, cmd)

    async def cmd_firsttk(self, data, client, cmd):
        """[on|off] - show or switch the first team kill announcement"""
        await self._toggle("firsttk", "First TeamKill", data, cmd)

    async def cmd_firsths(self, data, client, cmd):
        """[on|off] - show or switch the first kill by headshot announcement"""
        await self._toggle("firsths", "First Kill by Headshot", data, cmd)

    async def cmd_firstnade(self, data, client, cmd):
        """[on|off] - show or switch the first HE grenade kill announcement"""
        await self._toggle("firstnade", "First HE Grenade Kill", data, cmd)


PLUGIN = FirstkillPlugin
