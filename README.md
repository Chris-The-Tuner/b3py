<p align="center"><img src=".github/logo.svg" width="96" height="96" alt="b3py logo"></p>

# b3py – Big Brother Bot for Urban Terror 4.3 (Python 3)

A lean rewrite of [Big Brother Bot (B3)](https://github.com/BigBrotherBot/big-brother-bot) for **Python 3.10+**.
Same idea, same commands, same groups, but new code and a JSON configuration:
`asyncio` instead of threads, SQLite instead of MySQL and **no external dependencies** (standard library only).

Supported games: **Urban Terror 4.3** (ioUrT, same log format as 4.2), **Smokin' Guns 1.1** and
**World of Padman 1.5** (see [Other games](#other-games)).

> Unofficial project, not affiliated with the original BigBrotherBot team. License: GPL-2.0 (see below).

Website: **https://b3py.de** · Active b3py bots: **https://master.b3py.de**

## Features

Out of the box only `admin` and `publist` are switched on – every other plugin is listed in `conf/examples/b3.json`
with `"enabled": false` and you switch on what you want in your `conf/b3.json`.

| Part | What it does |
|---|---|
| Core | RCON (UDP, rate-limited, multi-packet replies), `games.log` tail (survives rotation), event bus, player management, SQLite |
| Parser | Connect/userinfo/begin/disconnect, kill, hit (damage), assist, say/sayteam/saytell, InitGame/InitRound/shutdown, flag/bomb/item, radio, callvote/vote, freeze/thaw, jump runs, survivor winner |
| admin | Commands, groups, `!iamgod`, warning system with automatic tempban, kick/tempban/ban/unban, aliases, lookup, rules, spam messages, hidden commands |
| poweradminurt | Slap/nuke/mute/kill, force/swap/teams, game types, cvars, next map, match/public, moon mode, name checker, team balancer, spectator check, bot support |
| censor | Bad words in chat and offensive names (regex, leetspeak aware) |
| spamcontrol | Chat flood detection with decaying points |
| tk | Team kill/team damage points, `!forgive`, `!grudge`, warning or tempban |
| welcome | Greets new and returning players, custom greetings (`!greeting`), with the player's country if geolocation is on |
| geolocation | Country of each player (free DB-IP database, downloaded automatically), `!locate` |
| afk | Inactive players are asked "Are you AFK?" and moved to spectator (or kicked) without an answer, `!afk` |
| firstkill | Announces the first kill, first team kill, first kill by headshot and first HE grenade kill of a map – as bigtext, in the chat or both |
| headshotcounter | Counts headshots per player and round, shows the count after every headshot (top left) and names the best headshooter at the end of the round, `!hs` |
| pingwatch | High ping / connection interrupted (999) → warning or kick, `!ci`, `!ping` |
| spree | Killing/losing spree messages |
| stats | Per-map statistics, awards at the end of a map |
| xlrstats | Persistent statistics with ELO skill (same formula as the original), weapon and map stats |
| autodoc | Command reference as an HTML page (search, group filter, dark/light), HTML table, JSON or XML – written to a file or uploaded via FTP/FTPS |
| publist | Reports the bot to the master list `master.b3py.de` (address, server name, version, parser) |
| deathmsg | Funny chat messages for unusual deaths (drowning, falling, goomba stomps, boot kills, telefrags, admin slaps, ...) |
| webapi | Signed JSON API (HMAC, IP allow list, optional TLS) for the web admin **[b3pyweb](https://github.com/Chris-The-Tuner/b3pyweb)**, plus chat log |
| xlrsync | Pushes XLRstats (plus opponents, hit zones, flag/bomb actions) to the public stats website **[b3pystats](https://github.com/Chris-The-Tuner/b3pystats)**. Push only, no open port |
| adv | Info/advertisement messages at a fixed interval, with `@nextmap`, `@admins`, `@topstats`, RSS feed (`@feed`) and rules |

## Installation

Requirements: Python 3.10 or newer, nothing else.

```bash
git clone https://github.com/Chris-The-Tuner/b3py.git && cd b3py
./run.sh                          # first start: creates conf/b3.json and stops
nano conf/b3.json                 # set IP, port, rcon_password, game_log
./run.sh                          # or: python3 -m b3 -c conf/b3.json
```

`conf/examples/` holds the shipped defaults – don't edit them, put your settings into `conf/` instead (see below).

On the Urban Terror server (server.cfg):

```
set g_log "games.log"
set g_logsync "1"
set g_loghits "1"      // hit lines for damage/assist stats and team damage
set rconpassword "..."
```

`game_log` in `b3.json` must point to exactly this file. The bot needs to read it, so it has to run on the same machine
(or see the file via a network share).

## Updating

```bash
./update.sh --check  # is there a new version?
./update.sh          # download and install it
```

What changed in each version: [CHANGELOG.md](CHANGELOG.md).

`run.sh` checks for a new version on every start and shows a notice if there is one – the bot starts anyway, nothing
is installed automatically. The check gives up after 10 seconds if GitHub is not reachable; turn it off with
`B3PY_NO_UPDATE_CHECK=1 ./run.sh`.

`update.sh` shows what changed (including new default settings) and refuses to run if you edited files that belong
to b3py. Then restart the bot. An update never touches your own files, they are ignored by git:

| Path | Content |
|---|---|
| `conf/*.json` | your settings (merged over the defaults in `conf/examples/`) |
| `data/` | database |
| `logs/` | log files |
| `extplugins/` | your own plugins (except the shipped `example.py`) |

New default settings from an update apply automatically, unless you have overridden them in `conf/`.

## First steps

1. Start the bot and join your server.
2. Type `!iamgod` in the chat. This only works as long as there is no superadmin yet.
3. `!help` lists all commands for your level, `!help <command>` shows help for a single command.

Prefixes: `!command` replies only to you, `@command` replies to everyone (admins only), `&command` as bigtext.
A command sent via `/tell <your slot number> !command` to yourself is invisible to others (from `hidecmd_level` on).

Targeting players: slot number (`3`), database id (`@12`) or part of the name.

## Groups

| Keyword | Level | Name |
|---|---|---|
| guest | 0 | Guest |
| user | 1 | User (`!register`) |
| reg | 2 | Regular |
| mod | 20 | Moderator |
| admin | 40 | Admin |
| fulladmin | 60 | Full Admin |
| senioradmin | 80 | Senior Admin |
| superadmin | 100 | Super Admin |

Which group may use which command is set under `"commands"` in each plugin file, e.g. `"warn": {"level": "mod", "aliases": ["w"]}`.

## Configuration

Everything lives in `conf/` as JSON. **Every setting is explained in [CONFIG.md](CONFIG.md).**

* **`conf/examples/`** holds the shipped defaults, **`conf/`** your settings. A file in `conf/` is merged over the
  example with the same name and only needs the keys you change, e.g. `conf/plugin_deathmsg.json` with
  `{"settings": {"chance": 50}}`. Details: [conf/README.md](conf/README.md).
* `b3.json`: server, database, logging and the plugin list (`"plugins"`, order = load order, `admin` first). Every
  entry needs `"enabled": true` or `"enabled": false` – the bot does not start otherwise
* `plugin_*.json`: one file per plugin
* Durations: `"30s"`, `"15m"`, `"3h"`, `"14d"`, `"2w"` (a plain number = minutes)
* Rules are a list under `"rules"` in `plugin_admin.json`; warn reasons live under `"warn_reasons"`, e.g. `!warn player tk` or `!kick player rule1`
* `//` comments and a trailing comma are tolerated. On a typo the log names the file, line and column.

`!reconfig` reloads all plugin files. If one of them is broken, its old settings stay active. `!die` stops the bot,
`!restart` restarts it (`run.sh` starts it again – handy after `./update.sh`).

## Other games

Supported: **Urban Terror 4.3** (`"parser": "iourt43"`, default), **Smokin' Guns 1.1** (`"smg11"`) and
**World of Padman 1.5** (`"wop15"`). The Smokin' Guns and World of Padman parsers are ports of the original B3
parsers; the Urban Terror plugins `poweradminurt` and `deathmsg` are skipped for them. On a classic map rotation
(`set nextmap "vstr m2"`) `!nextmap` follows the vstr chain.

All game specific code lives in `b3/games/`. The rest of the bot (admin system, bans, warnings, stats, ...)
only talks to the interface in `b3/games/base.py`, so adding a game means writing one parser:

| File | Purpose |
|---|---|
| `b3/games/base.py` | `Game` – the interface every parser implements (`say`, `tell`, `kick`, `get_players`, `startup`, `parse_line`, optional `bigtext`, cvars, maps, `force_team`, ...) |
| `b3/games/q3a.py` | `Quake3Game` – shared code for Quake 3 engine games: RCON text protocol, `status`, `dumpuser`, cvars, map list, `Action: data` log lines |
| `b3/games/urt43.py` | `UrT43` – Urban Terror 4.3, built on `Quake3Game` |
| `b3/games/smg11.py` | `SmokinGuns11` – Smokin' Guns 1.1 (parser `smg11`) |
| `b3/games/wop15.py` | `WorldOfPadman15` – World of Padman 1.5 (parser `wop15`) |
| `b3/games/__init__.py` | `PARSERS` – maps the `"parser"` value in `b3.json` to a class |

Steps for a new game:

1. Subclass `Quake3Game` (Quake 3 engine games such as OpenArena or Wolfenstein: ET) or `Game` (anything else).
2. Set `name`, `label`, `gametypes`/`team_game_types` and map log actions to handlers in `self._handlers`.
   Handlers turn log lines into events (`self._q(EventType.CLIENT_KILL, client=..., target=..., data=...)`).
3. Register the class in `PARSERS` and select it with `"parser"` in `b3.json`.
4. Plugins that only make sense for one game declare it: `games = ("iourt43",)` (as `poweradminurt` does). They are skipped for other parsers.

Contributions for further games are welcome – ideally with sample log lines and a test in `tests/`.

## Web admin (b3pyweb)

[b3pyweb](https://github.com/Chris-The-Tuner/b3pyweb) is an Echelon-like web admin for b3py: live status and chat,
player search and profiles, warn/kick/ban, penalties, admins, chat log, audit log and its own web users with roles.
It runs on any PHP web space and manages several bots. On the bot side enable the `webapi` plugin
(see [CONFIG.md](CONFIG.md#plugin_webapijson)); the installation of the web part is described in the
b3pyweb README.

## Public stats website (b3pystats)

[b3pystats](https://github.com/Chris-The-Tuner/b3pystats) shows the XLRstats of one or more bots on a public web page,
like the old XLRstats web front end: ranking, player profiles with skill history, weapons, maps, hit zones,
favourite victims and nemesis, awards and the players online now. The bot pushes its changes with the `xlrsync`
plugin (see [CONFIG.md](CONFIG.md#plugin_xlrsyncjson)) – nothing connects to the bot and no port is
opened. The website keeps its own copy, so visitors never cause load on the bot.

## Custom plugins

Put a file into `extplugins/` (see `extplugins/example.py`) and add it to `"plugins"` in `b3.json`:

```json
{"name": "example", "config": "plugin_example.json"}
```

A plugin inherits from `b3.plugin.Plugin` and registers events (`self.register_event`) and commands
(`self.register_command`, or automatically from `"commands"` → method `cmd_<name>`) in `on_load()`.
Recurring tasks use `self.every(seconds, coro)`.

## Differences to the original B3

This is a rewrite, not a 1:1 port. These parts are intentionally missing:

* Games other than Urban Terror 4.3 and all other plugins (afk, countryfilter, ...); a chat log is part of `webapi`
* MySQL/PostgreSQL: SQLite only, with its own simplified schema. Echelon and the old XLRstats web front end do not work with it –
  use the `webapi` plugin with the web admin **[b3pyweb](https://github.com/Chris-The-Tuner/b3pyweb)** instead (one web admin for several bots).
* Reading the log via FTP/HTTP (ftpytail/httpytail): `games.log` must be readable locally.
* FrozenSand `auth-ban`: bans are handled by the bot's database. Banned players are kicked on connect and recognised by GUID and IP.
  With `"use_auth_as_guid": true` the FrozenSand login is used as the player id.
* XLRstats: opponents table, history and actions are missing. Assists come straight from the UrT 4.3 `Assist:` lines and are not deducted from the killer.
* PowerAdminUrT: the skill balancer (`!skuffle` by skill) is replaced by `shuffleteams` and balancing by player count.
* JSON configuration instead of INI/XML. Texts use `$name` instead of the mixed `%s`/`%(name)s` placeholders.

## Tests

```bash
python3 -m pytest -q tests
```

The end-to-end tests start a simulated UrT server (RCON over UDP plus `games.log`) and play through typical scenarios:
connect, `!iamgod`, censor, kills and XLRstats, team kill and `!fp`, tempban with recognition by GUID and IP, unban, aliases,
groups, hidden commands, map change, PowerAdmin commands, adv, autodoc and bot support.
The master test (`test_master_server`) only runs if PHP is installed and the master website sits next to the repository (`../b3master`);
otherwise it is skipped.

## Project layout

```
b3/              core (bot, RCON, log, database, events, config, autodoc)
b3/games/        game parsers (base interface, Quake 3 base, Urban Terror 4.3)
b3/plugins/      bundled plugins
conf/            your settings (not in git), see conf/README.md
conf/examples/   shipped defaults (b3.json + plugin_*.json), see CONFIG.md
extplugins/      your own plugins (example: example.py)
tests/           tests with a simulated UrT server
```

## License and credits

b3py is a rewrite of [Big Brother Bot](https://github.com/BigBrotherBot/big-brother-bot) (© the BigBrotherBot team, GPL v2 or later).
Some data and texts come from the original: the damage table of the UrT parser, the XLRstats skill formula,
warn reasons, rules and spree messages.
b3py is licensed under the **GNU General Public License, version 2** (GPL-2.0) – see [LICENSE](LICENSE).
The geolocation plugin downloads [IP Geolocation by DB-IP](https://db-ip.com) (IP to Country Lite, CC BY 4.0);
the database is not part of this repository.
