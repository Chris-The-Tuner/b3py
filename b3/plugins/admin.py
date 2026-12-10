"""Admin plugin: command handling, groups, warnings, kicks and bans."""
from __future__ import annotations

import asyncio
import re
import time
from string import Template

from ..clients import Client
from ..config import GROUPS, group_by_keyword, group_by_level, parse_level
from ..events import EventType as E
from ..functions import fmt_time, minutes_str, parse_duration, strip_colors
from ..plugin import CommandCall, Plugin

MESSAGES = {
    "invalid_parameters": "^7Invalid parameters",
    "error_no_reason": "^1ERROR: ^7You must supply a reason",
    "action_denied_masked": "^7$name ^7is a masked higher level player, action cancelled",
    "unknown_command": "^7Unrecognized command $command",
    "not_enough_access": "^7You need to be in group ^1$group ^7to use ^3$prefix$command",
    "no_players": "^7No players found matching $handle",
    "players_matched": "^7Players matching $handle: $list",
    "help_available": "^7Available commands: $commands",
    "help_command": "^2$prefix$command ^7$help",
    "help_none": "^7You have no available commands",
    "help_no_command": "^7Command not found $command",
    "kick_self": "^7$name ^7Can't kick yourself newb!",
    "kick_denied": "^7$name^7 gets 1 point, $admin^7 gets none, $name^7 wins, can't kick",
    "ban_self": "^7$name ^7Can't ban yourself newb!",
    "ban_denied": "^7Hey $admin^7, you're no Elvis, can't ban $name",
    "temp_ban_denied": "^7Hey $admin^7, you're no ^1Red ^7Elvis, can't temp ban $name",
    "warn_self": "^7$name ^7Can't warn yourself newb!",
    "warn_denied": "$admin^7, $name^7 owns you, can't warn",
    "warn_too_fast": "^7Only one warning per $seconds seconds can be issued",
    "cleared_warnings": "$admin^7 has cleared $name^7 of all tk-points and warnings",
    "cleared_warnings_for_all": "$admin^7 has cleared everyone's tk-points and warnings",
    "groups_welcome": "^7You are now a $group",
    "groups_put": "^7$name ^7put in group $group",
    "groups_already_in": "^7$name^7 is already in group $group",
    "groups_none": "^7$name^7 is not in any groups",
    "group_unknown": "^7Group $group does not exist",
    "group_beyond_reach": "^7Group $group is beyond your reach",
    "regme_confirmation": "^7Thanks for your registration. You are now a member of the group $group",
    "regme_announce": "^7$name ^7put in group $group",
    "regme_regged": "^7You are already a $group",
    "leveltest": "^7$name ^7[^3@$id^7] is a ^3$group ^7[^2$level^7] since $since",
    "leveltest_nogroups": "^7$name ^7[^3@$id^7] is not in any groups",
    "seen": "^7$name ^7was last seen on $time",
    "lookup_found": "^7[^2@$id^7] $name^7 [^3$time^7]",
    "aliases": "^7$name^7 aliases: $aliases",
    "no_aliases": "^7$name^7 has no aliases",
    "admins": "^7Admins online: $list",
    "no_admin": "^7There are no admins online",
    "regulars": "^7Regular players online: $list",
    "no_regulars": "^7There are no regular players online",
    "time": "^7At the sound of the beep it will be ^3$time^7...(beeeep)",
    "baninfo": "^7$name ^7has $num active bans",
    "baninfo_no_bans": "^7$name ^7has no active bans",
    "spanked": "$name ^7was ^1SPANKED^7 by $admin",
    "spanked_reason": "$name ^7was ^1SPANKED^7 by $admin ^7for $reason",
    "say": "^7$name^7: $text",
    "warn_message": "^1WARNING^7 [^3$warnings^7]: $reason",
    "warn_alert": "^1ALERT^7: $name^7 auto-kick from warnings if not cleared [^3$warnings^7] $reason",
    "warn_reason": "^7too many warnings: $reason",
    "iamgod": "^7You are now a $group. Use it wisely!",
    "iamgod_denied": "^7There is already a superadmin. Command disabled.",
}


class AdminPlugin(Plugin):
    name = "admin"

    def on_load(self):
        c = self.config
        self.prefix = c.get("settings", "command_prefix", "!") or "!"
        self.prefix_loud = c.get("settings", "command_prefix_loud", "@") or "@"
        self.prefix_big = c.get("settings", "command_prefix_big", "&") or "&"
        self.noreason_level = c.getlevel("settings", "noreason_level", 100)
        self.hidecmd_level = c.getlevel("settings", "hidecmd_level", 80)
        self.long_tempban_level = c.getlevel("settings", "long_tempban_level", 80)
        self.long_tempban_max = c.getduration("settings", "long_tempban_max_duration", "3h")
        self.admins_level = c.getlevel("settings", "admins_level", 20)
        self.ban_duration = c.getduration("settings", "ban_duration", "14d")
        self.announce_registration = c.getbool("settings", "announce_registration", True)
        self.past_bans_check_rate = c.getint("settings", "past_bans_check_rate", 10)
        self.warn_broadcast = c.getbool("warn", "broadcast", True)
        self.warn_alert_kick_num = c.getint("warn", "alert_kick_num", 3)
        self.warn_instant_kick_num = c.getint("warn", "instant_kick_num", 5)
        self.warn_tempban_num = c.getint("warn", "tempban_num", 6)
        self.warn_tempban_duration = c.getduration("warn", "tempban_duration", "1d")
        self.warn_max_duration = c.getduration("warn", "max_duration", "1d")
        self.warn_duration_divider = max(1, c.getint("warn", "duration_divider", 30))
        self.warn_delay = c.getint("warn", "warn_delay", 15)
        self.warn_command_abusers = c.getbool("warn", "warn_command_abusers", False)
        self.messages = dict(MESSAGES)
        self.messages.update(c.section("messages"))
        self.spammages = {str(k).lower(): str(v) for k, v in c.section("spam_messages").items()}
        rules = c.raw_section("rules") or []
        self.rules = [str(r) for r in rules] if isinstance(rules, list) else []
        self.warn_reasons = {str(k).lower(): v for k, v in c.section("warn_reasons").items()}

        self.register_commands_from_config()
        for ev in (E.CLIENT_SAY, E.CLIENT_TEAM_SAY, E.CLIENT_PRIVATE_SAY):
            self.register_event(ev, self.on_say)

    async def on_startup(self):
        if self.past_bans_check_rate > 0:
            self.every(self.past_bans_check_rate, self.check_past_bans)

    # ================================================================== helpers
    def m(self, key: str, **kw) -> str:
        return Template(self.messages.get(key, key)).safe_substitute(**kw)

    def is_prefix(self, ch: str) -> bool:
        return ch in (self.prefix, self.prefix_loud, self.prefix_big)

    async def find_target(self, admin: Client, handle: str, reply=None) -> Client | None:
        reply = reply or admin.message
        hits = self.bot.clients.find(handle)
        if not hits:
            await reply(self.m("no_players", handle=handle))
            return None
        if len(hits) > 1:
            names = ", ".join(f"{c.exact_name}^7 [^2{c.cid}^7]" for c in hits[:8])
            await reply(self.m("players_matched", handle=handle, list=names))
            return None
        return hits[0]

    async def find_target_db(self, admin: Client, handle: str, reply=None) -> Client | None:
        """Online player or database player (@id or name)."""
        reply = reply or admin.message
        hits = self.bot.clients.find(handle)
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            names = ", ".join(f"{c.exact_name}^7 [^2{c.cid}^7]" for c in hits[:8])
            await reply(self.m("players_matched", handle=handle, list=names))
            return None
        if handle.startswith("@") and handle[1:].isdigit():
            row = self.bot.storage.get_client(int(handle[1:]))
            if row:
                return self.bot.client_from_row(row)
        else:
            rows = self.bot.storage.find_clients(handle, limit=6)
            if len(rows) == 1:
                return self.bot.client_from_row(rows[0])
            if len(rows) > 1:
                names = ", ".join(f"{r['name']}^7 [^2@{r['id']}^7]" for r in rows)
                await reply(self.m("players_matched", handle=handle, list=names))
                return None
        await reply(self.m("no_players", handle=handle))
        return None

    @staticmethod
    def split(data: str, n: int = 2) -> list[str]:
        parts = (data or "").strip().split(None, n - 1)
        return parts + [""] * (n - len(parts))

    def spam_text(self, key: str) -> str | None:
        """Text from "spam_messages" or "ruleN" from the rules list."""
        key = key.strip().lower()
        m = re.fullmatch(r"rule(\d+)", key)
        if m and 1 <= int(m.group(1)) <= len(self.rules):
            return self.rules[int(m.group(1)) - 1]
        return self.spammages.get(key)

    @staticmethod
    def _norm_reason(entry) -> dict | None:
        """Normalize a warn reason. Accepted forms:
        {"duration": "1d", "text": "..."}, {"duration": "1d", "rule": 3}, {"duration": "1h", "spam": "stack"},
        {"see": "rule8"} and the old strings "1d, text", "1d, /spam#x" and "/other_reason"."""
        if entry is None:
            return None
        if isinstance(entry, dict):
            return {str(k).lower(): v for k, v in entry.items()}
        text = str(entry).strip()
        if text.startswith("/") and not text.startswith("/spam#"):
            return {"see": text[1:].strip()}
        dur, sep, msg = text.partition(",")
        if not sep:
            return {"text": text}
        msg = msg.strip()
        if msg.startswith("/spam#"):
            return {"duration": dur.strip(), "spam": msg[6:].strip()}
        return {"duration": dur.strip(), "text": msg}

    def resolve_reason(self, keyword: str) -> tuple[float, str, str]:
        """Resolve a warn reason: (duration in minutes, text, keyword)."""
        kw = keyword.strip().lower()
        seen = set()
        entry = self._norm_reason(self.warn_reasons.get(kw))
        while entry is not None and "see" in entry and kw not in seen:
            seen.add(kw)
            kw = str(entry["see"]).strip().lower()
            entry = self._norm_reason(self.warn_reasons.get(kw))
        generic = False
        if entry is None or "see" in entry:
            entry = self._norm_reason(self.warn_reasons.get("generic")) or {"duration": "1h", "text": "^7"}
            generic = True
        if "rule" in entry:
            msg = self.spam_text(f"rule{entry['rule']}") or ""
        elif "spam" in entry:
            msg = self.spam_text(str(entry["spam"])) or ""
        else:
            msg = str(entry.get("text", ""))
        try:
            minutes = parse_duration(entry.get("duration", "1h"))
        except ValueError:
            minutes = 60
        if generic:
            return minutes, f"{msg} {keyword}".strip(), ""
        return minutes, msg, kw

    def reason_text(self, reason: str) -> tuple[str, str]:
        """Turn a keyword from "warn_reasons" into text (for kick/ban)."""
        if not reason:
            return "", ""
        first = reason.split()[0].lower()
        if first in self.warn_reasons:
            _, text, kw = self.resolve_reason(first)
            return text, kw
        return reason, ""

    def can_act(self, admin: Client | None, target: Client) -> bool:
        if admin is None:
            return True
        return admin.max_level > target.max_level

    async def denied_masked(self, cmd: CommandCall, target: Client) -> bool:
        if target.mask_level and target.masked_level < target.max_level:
            await cmd.client.message(self.m("action_denied_masked", name=target.exact_name))
            return True
        return False

    # ================================================================== Chat
    async def on_say(self, event):
        text: str = (event.data or "").strip()
        client: Client = event.client
        if len(text) < 2 or not self.is_prefix(text[0]):
            return
        # ignore things like "!!" or "@ "
        if not re.match(r"^[a-z0-9]", text[1:2], re.I):
            return
        prefix = text[0]
        name, _, args = text[1:].partition(" ")
        cmd_obj = self.bot.commands.get(name)
        if not client.authed:
            await client.message("^7You are not authenticated yet, please wait")
            return
        if cmd_obj is None:
            await client.message(self.m("unknown_command", command=f"{prefix}{name}"))
            if self.warn_command_abusers and client.max_level < self.admins_level:
                await self.warn(client, "fakecmd", None)
            return
        if client.max_level < cmd_obj.level:
            await client.message(self.m("not_enough_access", group=group_by_level(cmd_obj.level)[2],
                                        prefix=prefix, command=cmd_obj.name))
            if self.warn_command_abusers and client.max_level < self.admins_level:
                await self.warn(client, "nocmd", None)
            return
        if not cmd_obj.plugin.enabled:
            await client.message("^7Cannot execute command. Plugin disabled")
            return
        hidden = event.type == E.CLIENT_PRIVATE_SAY and event.target is client
        loud = prefix == self.prefix_loud and not hidden
        big = prefix == self.prefix_big and not hidden
        if (loud or big) and client.max_level < self.admins_level:
            loud = big = False  # loud replies only for admins
        if hidden and client.max_level < self.hidecmd_level:
            hidden = False
        call = CommandCall(self.bot, cmd_obj, client, prefix, loud, big)
        self.log.info("%s [%s] %s%s %s", client.name, client.max_level, prefix, cmd_obj.name, args)
        try:
            await cmd_obj.handler(args.strip(), client, call)
        except Exception:
            self.log.exception("Error in command %s", cmd_obj.name)
            await client.message(f"^1Error ^7while executing {prefix}{cmd_obj.name}")

    # ================================================================== warnings
    def active_warnings(self, client: Client):
        return self.bot.storage.get_penalties(client.id, ("Warning",))

    async def warn(self, target: Client, keyword: str, admin: Client | None, *, timer: bool = True,
                   duration: float | None = None, data: str = ""):
        minutes, text, kw = self.resolve_reason(keyword)
        if duration is not None:
            minutes = duration
        self.bot.storage.add_penalty("Warning", target.id, admin_id=admin.id if admin else 0,
                                     duration=minutes, keyword=kw, reason=text, data=data)
        if timer:
            target.set_var("admin", "warn_time", time.time())
        warnings = len(self.active_warnings(target))
        msg = self.m("warn_message", warnings=warnings, reason=f"{target.exact_name}^7, {text}")
        if self.warn_broadcast:
            await self.bot.game.say(msg)
        else:
            await target.message(msg)
            if admin and admin is not target:
                await admin.message(msg)
        self.bot.events.queue(self._event(E.CLIENT_WARN, target, admin, {"reason": text, "keyword": kw}))
        if warnings >= self.warn_instant_kick_num:
            await self.warn_kick(target, admin)
        elif warnings >= self.warn_alert_kick_num:
            await self.bot.game.say(self.m("warn_alert", name=target.exact_name, warnings=warnings,
                                           duration=minutes_str(self.warn_kick_duration(target)), reason=text))
            target.set_var("admin", "check_warn", True)
            self.later(25, lambda: self.check_warn_kick(target, admin))

    @staticmethod
    def _event(etype, client, target, data):
        from ..events import Event
        return Event(etype, client=client, target=target, data=data)

    def warn_kick_duration(self, client: Client) -> float:
        warns = self.active_warnings(client)
        if len(warns) > self.warn_tempban_num:
            return self.warn_tempban_duration
        total = sum(max(w.duration, 0) for w in warns)
        return min(total / self.warn_duration_divider, self.warn_max_duration)

    async def check_warn_kick(self, client: Client, admin: Client | None):
        if client.var("admin", "check_warn") and client.connected:
            client.set_var("admin", "check_warn", False)
            if len(self.active_warnings(client)) >= self.warn_alert_kick_num:
                await self.warn_kick(client, admin)

    async def warn_kick(self, client: Client, admin: Client | None):
        warns = self.active_warnings(client)
        last = warns[0] if warns else None
        reason = last.reason if last else "too many warnings"
        minutes = self.warn_kick_duration(client)
        if minutes > 0:
            await self.bot.tempban(client, self.m("warn_reason", reason=reason), minutes, admin,
                                   keyword=last.keyword if last else "")

    async def check_past_bans(self):
        """Kick players that got banned in the database (e.g. from outside)."""
        for c in self.bot.clients.list():
            if c.authed and c.id and c.max_level < 100:
                if self.bot.storage.get_penalties(c.id, ("Ban", "TempBan")):
                    self.log.info("%s has an active ban - kick", c)
                    await self.bot.game.kick(c.cid, "banned")

    # ================================================================== commands: info
    async def cmd_help(self, data, client, cmd):
        """[<command>|<level>] - list available commands or show help for a command"""
        data = data.strip().lstrip(self.prefix)
        if data and not data.isdigit() and not group_by_keyword(data):
            c = self.bot.commands.get(data)
            if c and client.max_level >= c.level:
                await cmd.reply(self.m("help_command", prefix=self.prefix, command=c.name, help=c.usage))
            else:
                await cmd.reply(self.m("help_no_command", command=data))
            return
        lvl = client.max_level
        exact = None
        if data:
            try:
                exact = min(parse_level(data), lvl)
            except ValueError:
                exact = None
        names = [c.name for c in self.bot.commands.all()
                 if c.plugin.enabled and c.level <= lvl and (exact is None or c.level == exact)]
        if not names:
            await cmd.reply(self.m("help_none"))
        else:
            await cmd.reply(self.m("help_available", commands=", ".join(names)))

    async def cmd_register(self, data, client, cmd):
        """- register yourself as a basic user"""
        if client.max_level >= 1:
            await client.message(self.m("regme_regged", group=client.group_name))
            return
        client.group_level = 1
        client.save()
        await client.message(self.m("regme_confirmation", group=client.group_name))
        if self.announce_registration:
            await self.bot.game.say(self.m("regme_announce", name=client.exact_name, group=client.group_name))

    async def cmd_regtest(self, data, client, cmd):
        """- display your current user status"""
        if client.max_level >= 1:
            await cmd.reply(f"^7{client.exact_name} ^7[^3@{client.id}^7] is a ^2{client.group_name}"
                            f" ^7since {fmt_time(client.time_add, self.bot.time_format)}")
        else:
            await cmd.reply(f"^7You are not registered! Type ^3{self.prefix}register")

    async def cmd_rules(self, data, client, cmd):
        """[<player>] - display the server rules"""
        rules = self.rules
        if not rules:
            await client.message("^7No rules defined")
            return
        target = client
        if data and client.max_level >= self.admins_level:
            target = await self.find_target(client, data)
            if not target:
                return
            if target.max_level >= client.max_level and target is not client:
                await client.message(f"^7{target.exact_name}^7 already knows the rules")
                return
            await client.message(f"^7Sending rules to {target.exact_name}")
        for r in rules:
            if cmd.big:
                await self.bot.game.bigtext(r)
            elif cmd.loud:
                await self.bot.game.say(r)
            else:
                await target.message(r)
            await asyncio.sleep(1)

    async def cmd_time(self, data, client, cmd):
        """- display the server's time"""
        await cmd.reply(self.m("time", time=time.strftime("%H:%M:%S %Z")))

    async def cmd_nextmap(self, data, client, cmd):
        """- display the next map in rotation"""
        nm = await self.bot.game.get_next_map()
        await cmd.reply(f"^7Next Map: ^2{nm}" if nm else "^1Error: ^7could not get next map")

    async def cmd_maps(self, data, client, cmd):
        """- list the server's map rotation"""
        cycle = await self.bot.game.get_cvar("g_mapcycle")
        maps = await self.bot.game.get_maps()
        if maps:
            await cmd.reply(f"^7Maps ({len(maps)}): ^2" + "^7, ^2".join(maps[:60]))
        else:
            await cmd.reply(f"^7Map cycle file: {cycle or 'unknown'}")

    async def cmd_regulars(self, data, client, cmd):
        """- list regular players online"""
        regs = [c for c in self.bot.clients if c.masked_level == 2]
        if regs:
            await cmd.reply(self.m("regulars", list="^7, ".join(c.exact_name for c in regs)))
        else:
            await cmd.reply(self.m("no_regulars"))

    async def cmd_admins(self, data, client, cmd):
        """- list admins online"""
        admins = [c for c in self.bot.clients if c.masked_level >= self.admins_level]
        if admins:
            await cmd.reply(self.m("admins", list="^7, ".join(
                f"{c.exact_name}^7 [^3{c.masked_level}^7]" for c in admins)))
        else:
            await cmd.reply(self.m("no_admin"))

    async def cmd_seen(self, data, client, cmd):
        """<name> - when was this player last seen?"""
        if not data:
            await cmd.usage()
            return
        online = self.bot.clients.find(data)
        if online:
            for c in online[:3]:
                await cmd.reply(f"^7{c.exact_name}^7 is on the server right now")
            return
        rows = self.bot.storage.find_clients(data, limit=4)
        if not rows:
            await cmd.reply(self.m("no_players", handle=data))
        for r in rows:
            await cmd.reply(self.m("seen", name=r["name"], time=fmt_time(r["time_edit"], self.bot.time_format)))

    async def cmd_list(self, data, client, cmd):
        """- list all connected players"""
        players = sorted(self.bot.clients, key=lambda c: int(c.cid))
        text = ", ".join(f"[^2{c.cid}^7] {c.name}" for c in players)
        await cmd.reply(f"^7{text}" if text else "^7No players")

    async def cmd_longlist(self, data, client, cmd):
        """- list all connected players (one per line)"""
        for c in sorted(self.bot.clients, key=lambda c: int(c.cid)):
            await client.message(f"^7[^2{c.cid}^7] {c.exact_name}^7 [^3@{c.id}^7] {c.team.label}")

    async def cmd_status(self, data, client, cmd):
        """- report status of all players"""
        for c in sorted(self.bot.clients, key=lambda c: int(c.cid)):
            await client.message(f"^7[^2{c.cid}^7] {c.exact_name}^7 @{c.id} lvl:{c.masked_level} "
                                 f"{c.team.label} {c.ip if client.max_level >= 80 else ''}")

    async def cmd_find(self, data, client, cmd):
        """<player> - test to find a connected player"""
        if not data:
            await cmd.usage()
            return
        hits = self.bot.clients.find(data)
        if not hits:
            await cmd.reply(self.m("no_players", handle=data))
        for c in hits[:8]:
            await cmd.reply(f"^7{c.exact_name} ^7[^2{c.cid}^7] @{c.id}")

    async def cmd_lookup(self, data, client, cmd):
        """<name|@id> - look up a player in the database"""
        if not data:
            await cmd.usage()
            return
        if data.startswith("@") and data[1:].isdigit():
            r = self.bot.storage.get_client(int(data[1:]))
            rows = [r] if r else []
        else:
            rows = self.bot.storage.find_clients(data, limit=10)
        if not rows:
            await cmd.reply(self.m("no_players", handle=data))
        for r in rows:
            await cmd.reply(self.m("lookup_found", id=r["id"], name=r["name"],
                                   time=fmt_time(r["time_edit"], self.bot.time_format)))

    async def cmd_aliases(self, data, client, cmd):
        """<player> - list a player's aliases"""
        if not data:
            await cmd.usage()
            return
        t = await self.find_target_db(client, data, cmd.reply)
        if not t:
            return
        if await self.denied_masked(cmd, t):
            return
        aliases = [a["alias"] for a in self.bot.storage.get_aliases(t.id) if a["alias"] != t.name]
        if not aliases:
            await cmd.reply(self.m("no_aliases", name=t.exact_name))
            return
        more = " ^7[^2and more^7]" if len(aliases) > 10 else ""
        await cmd.reply(self.m("aliases", name=t.exact_name, aliases="^7, ".join(aliases[:10])) + more)

    async def cmd_leveltest(self, data, client, cmd):
        """[<player>] - display a user's status"""
        t = client if not data else await self.find_target_db(client, data, cmd.reply)
        if not t:
            return
        if t.masked_level <= 0:
            await cmd.reply(self.m("leveltest_nogroups", name=t.exact_name, id=t.id))
        else:
            await cmd.reply(self.m("leveltest", name=t.exact_name, id=t.id, group=t.masked_group_name,
                                   level=t.masked_level, since=fmt_time(t.time_add, self.bot.time_format)))

    async def cmd_clientinfo(self, data, client, cmd):
        """<player> <field> - get info about a player (guid, ip, auth, id, connections, level)"""
        handle, field = self.split(data)
        if not handle or not field:
            await cmd.usage()
            return
        t = await self.find_target_db(client, handle, cmd.reply)
        if not t:
            return
        values = {"guid": t.guid, "ip": t.ip, "auth": t.auth, "id": t.id, "connections": t.connections,
                  "level": t.max_level, "name": t.exact_name, "greeting": t.greeting,
                  "first": fmt_time(t.time_add, self.bot.time_format)}
        await cmd.reply(f"^7{t.exact_name}^7 {field}: {values.get(field.lower(), 'unknown field')}")

    async def cmd_b3(self, data, client, cmd):
        """- say b3's version info"""
        from .. import __version__
        up = minutes_str((time.time() - self.bot.started) / 60)
        await cmd.reply(f"^7b3py ^2{__version__} ^7(Python 3) - up {up}")

    async def cmd_admintest(self, data, client, cmd):
        """- display your current group"""
        await cmd.reply(f"^7{client.exact_name}^7, you are a ^3{client.group_name} ^7[^2{client.max_level}^7]")

    # ================================================================== commands: communication
    async def cmd_say(self, data, client, cmd):
        """<message> - say a message to all players"""
        if data:
            await self.bot.game.say(self.m("say", name=client.exact_name, text=data))

    async def cmd_scream(self, data, client, cmd):
        """<message> - yell a message to all players"""
        if data:
            for color in ("^1", "^2", "^3", "^4", "^5"):
                await self.bot.game.say(f"{color}{strip_colors(data)}")

    async def cmd_poke(self, data, client, cmd):
        """<player> - notify a player that he needs to move"""
        t = await self.find_target(client, data, cmd.reply) if data else None
        if t:
            await t.message(f"^7{client.exact_name}^7 says: ^1Wake up^7, ^3{t.exact_name}^7!")
            await client.message(f"^7Poked {t.exact_name}")

    async def cmd_spam(self, data, client, cmd):
        """<message key> [<player>] - spam a predefined message"""
        key, handle = self.split(data)
        text = self.spam_text(key)
        if not text:
            await client.message(f"^7Unknown spam message. Use {self.prefix}spams")
            return
        if handle:
            t = await self.find_target(client, handle, cmd.reply)
            if t:
                await t.message(text)
        elif cmd.big:
            await self.bot.game.bigtext(text)
        else:
            await self.bot.game.say(text)

    async def cmd_spams(self, data, client, cmd):
        """- list spam messages"""
        keys = sorted(self.spammages) + [f"rule{i}" for i in range(1, len(self.rules) + 1)]
        await client.message("^7Spam messages: " + ", ".join(keys))

    async def cmd_notice(self, data, client, cmd):
        """<player> <text> - add a good/bad behavior note about a player"""
        handle, text = self.split(data)
        if not text:
            await cmd.usage()
            return
        t = await self.find_target_db(client, handle, cmd.reply)
        if t:
            self.bot.storage.add_penalty("Notice", t.id, admin_id=client.id, reason=text)
            await client.message(f"^7Notice added to {t.exact_name}")

    # ================================================================== commands: groups
    async def cmd_iamgod(self, data, client, cmd):
        """- make yourself superadmin (only works while no superadmin exists)"""
        if self.bot.storage.count_level(100) > 0:
            await client.message(self.m("iamgod_denied"))
            return
        client.group_level = 100
        client.save()
        await client.message(self.m("iamgod", group=client.group_name))
        self.log.warning("%s (@%s) is now superadmin", client.name, client.id)

    async def cmd_putgroup(self, data, client, cmd):
        """<player> <group> - add a player to a group"""
        handle, gname = self.split(data)
        if not gname:
            await cmd.usage()
            return
        g = group_by_keyword(gname)
        if not g:
            await cmd.reply(self.m("group_unknown", group=gname))
            return
        if g[1] >= client.max_level and client.max_level < 100:
            await cmd.reply(self.m("group_beyond_reach", group=g[2]))
            return
        t = await self.find_target_db(client, handle, cmd.reply)
        if not t:
            return
        if t.max_level >= client.max_level and client.max_level < 100 and t is not client:
            await cmd.reply(self.m("group_beyond_reach", group=t.group_name))
            return
        if t.group_level == g[1]:
            await cmd.reply(self.m("groups_already_in", name=t.exact_name, group=g[2]))
            return
        t.group_level = g[1]
        t.mask_level = 0
        t.save()
        await cmd.reply(self.m("groups_put", name=t.exact_name, group=g[2]))
        if t.connected:
            await t.message(self.m("groups_welcome", group=g[2]))

    async def cmd_ungroup(self, data, client, cmd):
        """<player> - remove a player from all groups"""
        if not data:
            await cmd.usage()
            return
        t = await self.find_target_db(client, data.split()[0], cmd.reply)
        if not t:
            return
        if t.max_level >= client.max_level and client.max_level < 100:
            await cmd.reply(self.m("group_beyond_reach", group=t.group_name))
            return
        if t.group_level <= 1:
            await cmd.reply(self.m("groups_none", name=t.exact_name))
            return
        t.group_level = 1
        t.mask_level = 0
        t.save()
        await cmd.reply(f"^7{t.exact_name}^7 removed from groups (now User)")

    async def cmd_makereg(self, data, client, cmd):
        """<player> - make a player a regular"""
        await self.cmd_putgroup(f"{data.split()[0] if data else ''} reg", client, cmd)

    async def cmd_unreg(self, data, client, cmd):
        """<player> - remove a player from the regular group"""
        t = await self.find_target_db(client, data, cmd.reply) if data else None
        if t and t.group_level == 2:
            t.group_level = 1
            t.save()
            await cmd.reply(f"^7{t.exact_name}^7 is no longer a regular")
        elif t:
            await cmd.reply(f"^7{t.exact_name}^7 is not a regular")

    async def cmd_mask(self, data, client, cmd):
        """<group> [<player>] - hide your (or a player's) level behind a lower group"""
        gname, handle = self.split(data)
        g = group_by_keyword(gname) if gname else None
        if not g:
            await cmd.reply(self.m("group_unknown", group=gname))
            return
        t = client if not handle else await self.find_target_db(client, handle, cmd.reply)
        if not t:
            return
        t.mask_level = g[1]
        t.save()
        await client.message(f"^7{t.exact_name}^7 masked as {g[2]}")

    async def cmd_unmask(self, data, client, cmd):
        """[<player>] - remove level mask"""
        t = client if not data else await self.find_target_db(client, data, cmd.reply)
        if t:
            t.mask_level = 0
            t.save()
            await client.message(f"^7{t.exact_name}^7 unmasked")

    # ================================================================== commands: penalties
    async def cmd_warn(self, data, client, cmd):
        """<player> [<reason>] - warn a player"""
        handle, keyword = self.split(data)
        if not handle:
            await cmd.usage()
            return
        t = await self.find_target(client, handle, cmd.reply)
        if not t:
            return
        if t is client:
            await client.message(self.m("warn_self", name=client.exact_name))
            return
        if not self.can_act(client, t):
            if not await self.denied_masked(cmd, t):
                await client.message(self.m("warn_denied", admin=client.exact_name, name=t.exact_name))
            return
        last = t.var("admin", "warn_time", 0) or 0
        if time.time() - last < self.warn_delay:
            await client.message(self.m("warn_too_fast", seconds=self.warn_delay))
            return
        if not keyword:
            keyword = "default"
        await self.warn(t, keyword, client)

    async def cmd_warntest(self, data, client, cmd):
        """<reason> - test a warning keyword"""
        minutes, text, kw = self.resolve_reason(data or "default")
        await client.message(f"^2TEST: ^7[{kw or 'generic'}] {minutes_str(minutes)}: {text}")

    async def cmd_warns(self, data, client, cmd):
        """- list warning keywords"""
        await client.message("^7Warnings: " + ", ".join(sorted(self.warn_reasons)))

    async def cmd_warninfo(self, data, client, cmd):
        """<player> - display how many warnings a player has"""
        t = await self.find_target_db(client, data, cmd.reply) if data else None
        if not t:
            return
        ws = self.active_warnings(t)
        if not ws:
            await cmd.reply(f"^7{t.exact_name}^7 has no active warnings")
            return
        await cmd.reply(f"^7{t.exact_name}^7 has {len(ws)} active warnings: " +
                        ", ".join(f"{strip_colors(w.reason)[:30]}" for w in ws[:5]))

    async def cmd_warnremove(self, data, client, cmd):
        """<player> - remove a player's last warning"""
        t = await self.find_target_db(client, data, cmd.reply) if data else None
        if not t:
            return
        ws = self.active_warnings(t)
        if not ws:
            await cmd.reply(f"^7{t.exact_name}^7 has no active warnings")
            return
        self.bot.storage.deactivate_penalty(ws[0].id)
        await cmd.reply(f"^7Last warning removed for {t.exact_name}")

    async def cmd_warnclear(self, data, client, cmd):
        """<player> - clear all of a player's warnings"""
        t = await self.find_target_db(client, data, cmd.reply) if data else None
        if not t:
            return
        self.bot.storage.deactivate_penalties(t.id, ("Warning",))
        t.set_var("admin", "check_warn", False)
        await cmd.reply(f"^7All warnings cleared for {t.exact_name}")

    async def cmd_clear(self, data, client, cmd):
        """[<player>] - clear all tk points and warnings"""
        targets = [await self.find_target(client, data, cmd.reply)] if data else list(self.bot.clients)
        targets = [t for t in targets if t]
        if data and not targets:
            return
        tk = self.plugin("tk")
        for t in targets:
            self.bot.storage.deactivate_penalties(t.id, ("Warning",))
            t.set_var("admin", "check_warn", False)
            if tk:
                tk.forgive_all(t)
        if data:
            await self.bot.game.say(self.m("cleared_warnings", admin=client.exact_name, name=targets[0].exact_name))
        else:
            await self.bot.game.say(self.m("cleared_warnings_for_all", admin=client.exact_name))

    async def _need_reason(self, client: Client, reason: str) -> bool:
        if not reason and client.max_level < self.noreason_level:
            await client.message(self.m("error_no_reason"))
            return True
        return False

    async def cmd_kick(self, data, client, cmd):
        """<player> <reason> - kick a player"""
        handle, reason = self.split(data)
        if not handle:
            await cmd.usage()
            return
        if await self._need_reason(client, reason):
            return
        t = await self.find_target(client, handle, cmd.reply)
        if not t:
            return
        if t is client:
            await client.message(self.m("kick_self", name=client.exact_name))
            return
        if not self.can_act(client, t):
            if not await self.denied_masked(cmd, t):
                await self.bot.game.say(self.m("kick_denied", name=t.exact_name, admin=client.exact_name))
            return
        text, kw = self.reason_text(reason)
        await self.bot.kick(t, text, client, keyword=kw)

    async def cmd_kickall(self, data, client, cmd):
        """<pattern> [<reason>] - kick all players matching a pattern"""
        pattern, reason = self.split(data)
        if len(pattern) < 2:
            await cmd.usage()
            return
        text, kw = self.reason_text(reason)
        for t in self.bot.clients.find(pattern):
            if t is not client and self.can_act(client, t):
                await self.bot.kick(t, text, client, keyword=kw)

    async def cmd_tempban(self, data, client, cmd):
        """<player> <duration> <reason> - temporarily ban a player (e.g. 30m, 2h, 3d)"""
        parts = (data or "").split(None, 2)
        if len(parts) < 2:
            await cmd.usage()
            return
        handle, dur = parts[0], parts[1]
        reason = parts[2] if len(parts) > 2 else ""
        try:
            minutes = parse_duration(dur)
        except ValueError:
            await cmd.usage()
            return
        if await self._need_reason(client, reason):
            return
        if minutes > self.long_tempban_max and client.max_level < self.long_tempban_level:
            minutes = self.long_tempban_max
        t = await self.find_target_db(client, handle, cmd.reply)
        if not t:
            return
        if t is client or t.id == client.id:
            await client.message(self.m("ban_self", name=client.exact_name))
            return
        if not self.can_act(client, t):
            if not await self.denied_masked(cmd, t):
                await self.bot.game.say(self.m("temp_ban_denied", admin=client.exact_name, name=t.exact_name))
            return
        text, kw = self.reason_text(reason)
        await self.bot.tempban(t, text, minutes, client, keyword=kw)

    async def cmd_ban(self, data, client, cmd):
        """<player> <reason> - ban a player (for the configured ban_duration)"""
        handle, reason = self.split(data)
        if not handle:
            await cmd.usage()
            return
        await self.cmd_tempban(f"{handle} {self.ban_duration}m {reason}".strip(), client, cmd)

    async def cmd_banall(self, data, client, cmd):
        """<pattern> [<reason>] - ban all players matching a pattern"""
        pattern, reason = self.split(data)
        if len(pattern) < 2:
            await cmd.usage()
            return
        text, kw = self.reason_text(reason)
        for t in self.bot.clients.find(pattern):
            if t is not client and self.can_act(client, t):
                await self.bot.tempban(t, text, self.ban_duration, client, keyword=kw)

    async def cmd_permban(self, data, client, cmd):
        """<player> <reason> - ban a player permanently"""
        handle, reason = self.split(data)
        if not handle:
            await cmd.usage()
            return
        if await self._need_reason(client, reason):
            return
        t = await self.find_target_db(client, handle, cmd.reply)
        if not t:
            return
        if t.id == client.id:
            await client.message(self.m("ban_self", name=client.exact_name))
            return
        if not self.can_act(client, t):
            if not await self.denied_masked(cmd, t):
                await self.bot.game.say(self.m("ban_denied", admin=client.exact_name, name=t.exact_name))
            return
        text, kw = self.reason_text(reason)
        await self.bot.ban(t, text, client, keyword=kw)

    async def cmd_unban(self, data, client, cmd):
        """<@id|name> [<reason>] - unban a player"""
        handle, reason = self.split(data)
        if not handle:
            await cmd.usage()
            return
        t = await self.find_target_db(client, handle, cmd.reply)
        if not t:
            return
        n = await self.bot.unban(t, reason, client)
        if not n:
            await client.message(f"^7{t.exact_name}^7 has no active bans")

    async def cmd_baninfo(self, data, client, cmd):
        """<player> - display how many bans a player has"""
        t = await self.find_target_db(client, data, cmd.reply) if data else None
        if not t:
            return
        bans = self.bot.storage.get_penalties(t.id, ("Ban", "TempBan"))
        if not bans:
            await cmd.reply(self.m("baninfo_no_bans", name=t.exact_name))
        else:
            await cmd.reply(self.m("baninfo", name=t.exact_name, num=len(bans)))

    async def cmd_lastbans(self, data, client, cmd):
        """- list the 5 most recent active bans"""
        bans = self.bot.storage.last_bans(5)
        if not bans:
            await cmd.reply("^7No active bans")
        for b in bans:
            row = self.bot.storage.get_client(b.client_id)
            name = row["name"] if row else "?"
            dur = "permanent" if b.time_expire == -1 else f"until {fmt_time(b.time_expire, self.bot.time_format)}"
            await cmd.reply(f"^2@{b.client_id}^7 {name}^7 ({dur}) {strip_colors(b.reason)[:40]}")

    async def cmd_spank(self, data, client, cmd):
        """<player> [<reason>] - spank a player (kick with style)"""
        handle, reason = self.split(data)
        t = await self.find_target(client, handle, cmd.reply) if handle else None
        if not t:
            return
        if t is client or not self.can_act(client, t):
            await client.message(self.m("kick_denied", name=t.exact_name, admin=client.exact_name))
            return
        text, kw = self.reason_text(reason)
        if text:
            await self.bot.game.say(self.m("spanked_reason", name=t.exact_name, admin=client.exact_name, reason=text))
        else:
            await self.bot.game.say(self.m("spanked", name=t.exact_name, admin=client.exact_name))
        await self.bot.kick(t, text, client, silent=True, keyword=kw)

    async def cmd_spankall(self, data, client, cmd):
        """<pattern> [<reason>] - spank all players matching a pattern"""
        pattern, reason = self.split(data)
        if len(pattern) < 2:
            await cmd.usage()
            return
        for t in self.bot.clients.find(pattern):
            if t is not client and self.can_act(client, t):
                await self.cmd_spank(f"{t.cid} {reason}", client, cmd)

    # ================================================================== commands: server
    async def cmd_map(self, data, client, cmd):
        """<map> - switch the current map"""
        if not data:
            await cmd.usage()
            return
        hits = await self.bot.game.find_map(data.strip())
        if len(hits) != 1:
            await cmd.reply("^7Maps matching: " + (", ".join(hits[:10]) if hits else "none"))
            return
        await self.bot.game.say(f"^7Changing map to ^2{hits[0]}")
        await asyncio.sleep(1)
        await self.bot.game.change_map(hits[0])

    async def cmd_maprotate(self, data, client, cmd):
        """- cycle to the next map"""
        await self.bot.game.say("^7Changing to next map")
        await asyncio.sleep(1)
        await self.bot.game.cycle_map()

    async def cmd_reconfig(self, data, client, cmd):
        """- reload all plugin configs"""
        errors = []
        for p in list(self.bot.plugins.values()):
            try:
                p.config.reload()
            except (OSError, ValueError) as e:
                self.log.error("reconfig %s: %s", p.name, e)
                errors.append(p.name)
                continue  # keep the old settings
            self.bot.commands.remove_plugin(p.name)
            self.bot.events.unsubscribe_owner(p.name)
            try:
                p.on_load()
            except Exception:
                self.log.exception("reconfig %s", p.name)
        await self.bot.autodoc.save()   # refresh the command reference
        if errors:
            await client.message("^1Config error in: ^7" + ", ".join(errors) + " ^7(old settings kept, see log)")
        else:
            await client.message("^7Configuration reloaded")

    async def cmd_die(self, data, client, cmd):
        """- shutdown b3"""
        await cmd.reply("^7Shutting down")
        self.bot.stop(0)

    async def cmd_restart(self, data, client, cmd):
        """- restart b3 (exit code 3 for your service manager)"""
        await cmd.reply("^7Restarting ...")
        self.bot.stop(3)


PLUGIN = AdminPlugin
