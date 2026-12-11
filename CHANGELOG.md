# Changelog

All notable changes to b3py. Newest first. Update with `./update.sh`.

> Note: after 1.5.0 the version number was accidentally set back to 1.3.x by an update package.
> 1.3.1–1.3.7 and the first 1.4.0 (Smokin' Guns / World of Padman) came after 1.5.0; numbering continues with 1.6.0.

## 1.12.1
- Tests: AFK test also waits for the chat announcements (still failed now and then on GitHub)

## 1.12.0
- poweradminurt bot support: the bot fills the server itself with
  `addbot <type> <skill> <team> <ping> <name>` – ping (default 10) and names from the config
  (`botsupport.ping`, `names`, `bot_types`), random and never a name that is in use; if a player takes the name
  of a bot, the bot is replaced. New bots go to the smaller team; when players join, bots leave
- The engine's `bot_minplayers` is no longer used (stays 0)
- `!addbot [<type>] [<skill>] [<team>] [<name>]`, `!kickbots` pauses the bots until the next map or `!bots on`

## 1.11.1
- Tests: the AFK test waits for the timers instead of fixed pauses (failed on the slower GitHub machines)

## 1.11.0
- **Every plugin entry in `b3.json` needs `"enabled": true` or `"enabled": false`** – also in your `conf/b3.json`.
  Without it the bot does not start and names the entry (before, a missing key silently took over the value from
  the example file)
- Shipped `conf/examples/b3.json`: only `admin` and `publist` are on, all other plugins are off and have to be
  switched on in your `conf/b3.json`. **Check your plugin list after this update!**
- Log shows which plugins are on and off at startup
- First start: the new `conf/b3.json` contains all plugins with their on/off switch

## 1.10.0
- New `headshotcounter` plugin (off by default): headshots per player and round, count after every headshot
  (top left, chat, bigtext or private), the best headshooter at the end of the round, `!hs`
- Game interface: `notice()` for short messages in the notification area (top left)

## 1.9.0
- New `firstkill` plugin (off by default): first kill, first team kill, first kill by headshot and first HE grenade
  kill of a map, as bigtext, in the chat or both; each one can be switched off and has its own text in
  `plugin_firstkill.json`; `!firstkill`, `!firsttk`, `!firsths`, `!firstnade`

## 1.8.0
- New `geolocation` plugin (off by default): country of each player from the free DB-IP database, which the bot
  downloads itself (first start, then every 30 days); `!locate <player>`
- Welcome plugin: `$country` / `$country_code`, announcements with the country (`announce_first_geo`,
  `announce_user_geo`, switch `announce_country`)
- Changelog without dates

## 1.7.0
- New `afk` plugin (off by default): inactive players are asked "Are you AFK?" and moved to spectator
  (`"action": "spec"`) or kicked (`"action": "kick"`), `!afk <player>` for admins
- Smokin' Guns and World of Padman can move players to another team (`forceteam`)

## 1.6.0
- Smokin' Guns 1.1 (`"parser": "smg11"`) and World of Padman 1.5 (`"parser": "wop15"`), ports of the original
  B3 parsers (released as 1.4.0 by mistake)
- `!nextmap` follows classic Quake 3 map rotations (`set nextmap "vstr m2"`) for these games
- `server.line_length` `0` = default of the game (Urban Terror 90, Smokin' Guns / World of Padman 65)
- CHANGELOG.md added

## 1.3.7
- Master list moved to `master.b3py.de`
- License GPL-2.0

## 1.3.6
- systemd unit removed
- `run.sh` restarts the bot after `!restart` (exit code 3)

## 1.3.5
- `run.sh` checks GitHub on start and shows a notice if an update is available; the bot starts anyway

## 1.3.4
- Autodoc upload via FTPS (`ftps://…`, `?verify=0` for self-signed certificates)

## 1.3.3
- `webapi` and `xlrsync` listed in `conf/examples/b3.json` (disabled by default)

## 1.3.2
- Default `rcon_delay` 0.3 s – fixes replies that went missing right after a cvar query (e.g. `!nextmap`)

## 1.3.1
- Next map read with `cvarlist g_next` (`g_nextmap` before `g_nextcyclemap`)

## 1.5.0
- `xlrsync` plugin: pushes XLRstats to the public stats website b3pystats

## 1.4.0
- `webapi` plugin for the web admin b3pyweb

## 1.3.0
- Settings in `conf/`, shipped defaults in `conf/examples/`
- Install and update via git, `update.sh`

## 1.2.0
- Parser base classes (`b3/games/`) for further games

## 1.1.0
- First public version: Urban Terror 4.3, SQLite, JSON configuration, core plugins, XLRstats, adv,
  autodoc, bot support, master list, deathmsg
