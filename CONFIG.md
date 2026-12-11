# Configuration (JSON)

All settings live in `conf/` as JSON. The loader also accepts `//` and `/* */` comments
and a trailing comma after the last element. The bundled files are plain JSON though, so any editor can validate them.

**Defaults and your settings:** the files in `conf/examples/` are the shipped defaults and get updated by `./update.sh`.
Your own settings go into `conf/` using the same file name – only the keys you change.
They are merged over the examples (objects key by key, the `"plugins"` list by `"name"`, other lists are replaced).
`!advsave` also writes to `conf/`. See [conf/README.md](conf/README.md).

The tables below use the file names; the defaults for every key are in the file of the same name in `conf/examples/`.

**General**

* **Groups/levels**: `"guest"`, `"user"`, `"reg"`, `"mod"`, `"admin"`, `"fulladmin"`, `"senioradmin"`, `"superadmin"` or a number (0–100)
* **Durations**: `"30s"`, `"15m"`, `"3h"`, `"14d"`, `"2w"`; a plain number means minutes
* **Texts**: Quake color codes `^0`–`^9`, placeholders written as `$name`
* **Regex** (censor): JSON needs doubled backslashes, so `"\\bword"` for `\bword`
* **Commands** (`"commands"` in every plugin):
  ```json
  "kick": "admin",
  "warn": {"level": "mod", "aliases": ["w"]},
  "spank": {"level": "fulladmin", "enabled": false}
  ```
* If a plugin file contains an error, the log shows line and column. `!reconfig` then keeps the old settings.

---

## b3.json

| Key | Meaning |
|---|---|
| `b3.bot_name` | Name in the startup message |
| `b3.parser` | Game parser: `iourt43` (Urban Terror 4.3), `smg11` (Smokin' Guns 1.1), `wop15` (World of Padman 1.5) |
| `b3.bot_prefix` | Prefix in front of every chat message of the bot |
| `b3.database` | SQLite file (relative to b3.json) |
| `b3.logfile` / `b3.log_level` | Log file (empty = console only), `DEBUG`/`INFO`/`WARNING`/`ERROR` |
| `b3.time_format` | Date format (strftime) |
| `b3.encoding` | Character set of log and RCON, default `latin-1` |
| `b3.ban_by_ip` | Also recognise banned players by their IP |
| `b3.announce_start` | Say "b3 online" in the chat on startup |
| `b3.external_plugins` | Folder for your own plugins |
| `server.public_ip` / `server.port` | Address of the UrT server |
| `server.rcon_ip` | Only needed if RCON runs on a different IP |
| `server.rcon_password` | RCON password |
| `server.game_log` | Path to `games.log` |
| `server.rcon_delay` / `server.rcon_timeout` | Pause between RCON commands / time to wait for a reply (seconds) |
| `server.line_length` | Characters per chat line; `0` = default of the game (Urban Terror 90, Smokin' Guns and World of Padman 65) |
| `server.use_auth_as_guid` | Use the FrozenSand login instead of `cl_guid` as player id |
| `server.read_log_from_start` | Testing only: read the log from the beginning |
| `plugins` | List in load order: `{"name": "...", "config": "file.json", "enabled": true}`; `admin` must come first. **Every entry needs `"enabled": true` or `false`**, otherwise the bot refuses to start and names the entry. Shipped: only `admin` and `publist` are on |
| `autodoc.enabled` | Generate the command reference (on startup and after `!reconfig`) |
| `autodoc.type` | `html` (page with search and filter), `htmltable` (just the `<table>` for embedding), `json`, `xml` |
| `autodoc.maxlevel` | Commands above this level are not listed, e.g. `"admin"` for a public page |
| `autodoc.destination` | File (relative to b3.json, e.g. straight into a web root), `ftp://user:pass@host/path/file.html` or `ftps://user:pass@host/path/file.html` (FTP with explicit TLS, recommended – e.g. Plesk often requires it). An existing file is overwritten, the folder must exist. Special characters in user/password must be URL-encoded (`@` → `%40`, `:` → `%3A`, `#` → `%23`, `/` → `%2F`). Port: `host:2121`. FTPS checks the server certificate; append `?verify=0` to accept a self-signed one |
| `autodoc.template` | Custom HTML template (placeholders `$title`, `$json_data`, `$table`, `$generated`); empty = bundled `b3/autodoc_template.html` |
| `autodoc.title` | Page title; empty = server name (`sv_hostname`) |
| `messages` | Texts for kick/ban/unban (`$clientname $adminname $reason $banduration`) |

## plugin_admin.json

| Key | Meaning |
|---|---|
| `settings.noreason_level` | From this level on no reason is required for penalties |
| `settings.hidecmd_level` | Hidden commands (via `/tell` to yourself) from this level on |
| `settings.long_tempban_level` / `long_tempban_max_duration` | Longer tempbans only from this level on |
| `settings.command_prefix` / `_loud` / `_big` | `!` private, `@` to everyone, `&` as bigtext |
| `settings.admins_level` | From this level on a player counts as admin |
| `settings.ban_duration` | Duration for `!ban` / `!banall` |
| `settings.announce_registration` | Announce `!register` in the chat |
| `settings.past_bans_check_rate` | Every X seconds check online players for new bans (0 = off) |
| `warn.broadcast` | Show warnings to everyone (true) or only to the player and the admin |
| `warn.alert_kick_num` | From this many active warnings: alert, tempban after 25 s |
| `warn.instant_kick_num` | From this many: immediate tempban |
| `warn.tempban_num` / `tempban_duration` | Above this number: tempban with a fixed duration |
| `warn.max_duration` / `duration_divider` | Otherwise: sum of warning durations ÷ divider, at most max_duration |
| `warn.warn_delay` | Seconds between two warnings for the same player |
| `warn.warn_command_abusers` | Warn players using unknown or forbidden commands |
| `rules` | List of rules for `!rules`; usable as `rule1`, `rule2`, … in `!spam` and `adv` |
| `spam_messages` | Short texts for `!spam <key>` |
| `warn_reasons` | Reasons for `!warn`/`!kick`/`!tb`: `{"duration": "1d", "text": "..."}`, `{"duration": "1d", "rule": 3}`, `{"duration": "1h", "spam": "key"}` or a reference `{"see": "other"}`. `generic` is used for unknown reasons |
| `messages` | Override any text of the plugin (keys: see `MESSAGES` in `b3/plugins/admin.py`) |

## plugin_adv.json

| Key | Meaning |
|---|---|
| `settings.rate` | Interval between two messages (at least `5s`) |
| `settings.min_players` | Only send with at least this many players |
| `settings.random` | Random order instead of a fixed one |
| `settings.ads_file` | Instead of `ads`: text file with one message per line (`#` = comment) |
| `newsfeed.url` / `items` / `pretext` / `refresh` | RSS/Atom feed for `@feed` |
| `ads` | List of messages |

Keywords (each as a whole message): `@nextmap`, `@time`, `@admins`, `@regulars`, `@topstats` (XLRstats),
`@feed` (round robin), `@feed 0` (newest entry), `/spam#key` or `/spam#rule1`. Empty results, e.g. no admins online, are skipped.
`!advadd`, `!advrem` and `!advrate` only change the running bot. `!advsave` writes the list to the file.

## plugin_deathmsg.json

| Key | Meaning |
|---|---|
| `settings.enabled` | Messages on/off (also with `!deathmsg on/off`) |
| `settings.chance` | Probability in percent that a message is shown |
| `settings.cooldown` | Minimum seconds between two messages |
| `settings.output` | `say` (chat) or `bigtext` |
| `messages` | Per means of death a list of texts, one is picked at random. Keys are the names from the Kill: log line, e.g. `MOD_WATER`, `MOD_FALLING`, `UT_MOD_GOOMBA`, `UT_MOD_KICKED`, `MOD_TELEFRAG`, `UT_MOD_SLAPPED`. Placeholders: `$victim`, `$killer` |

Causes without an entry stay silent, so normal weapon kills never trigger a message.

## plugin_publist.json

Reports the bot to the master list (`master.b3py.de`), like the original publist plugin. Only the
server address (`server.public_ip`/`server.port`; without a public IP the sender's IP is used), server name, b3py version and parser are sent.

| Key | Meaning |
|---|---|
| `settings.url` | Heartbeat URL of the master |
| `settings.interval` | Interval between reports (at least `1m`, default `5m`); the bot signs off on shutdown |

`!publist` shows the result of the last report, `!publist now` reports immediately.

## plugin_poweradminurt.json

| Section | Keys |
|---|---|
| `settings` | `default_gravity`, `moon_gravity`, `match_password` (for `!public off`, empty = random) |
| `namechecker` | `enabled`, `ninterval` (min), `checkchanges`, `checkallowedchanges` (per map), `checkdupes`, `checkunknown`, `unknown_names` |
| `teambalancer` | `enabled`, `tinterval` (s), `teamdifference`, `maxlevel`, `autobalance_gametypes`, `timedelay` (s of tolerance) |
| `speccheck` | `enabled`, `sinterval` (min), `maxspectime` (min), `maxplayers` (server counts as "full" from here), `maxlevel` |
| `botsupport` | `enabled`, `skill` (1–5, `g_spskill`), `minplayers` (the bot fills the teams with bots up to this many players and kicks bots again when players join), `maps` (list of bot maps, `["*"]` = all), `kick_bots_when_disabled`, `ping` (simulated bot ping, default 10), `check_interval` (s), `bot_types` (bot models, picked at random), `names` (bot names, picked at random – never a name that is in use; if a player takes the name of a bot, the bot is replaced). Bots are added with `addbot <type> <skill> <team> <ping> <name>`; the engine's own `bot_minplayers` stays 0 |

Bots only run on the maps listed in `maps` and never in match mode. `bot_minplayers` is set on every map change.
On other maps existing bots are removed with `kick allbots`. `bot_enable 1` only takes effect after the next map change.
Commands: `!bots [on|off]`, `!addbot <name> [skill] [red|blue]`, `!kickbots`, `!botskill [1-5]`, `!minbots [number]`.
UrT bot names are e.g. boa, cheetah, chicken, cobra, cockroach, cougar, goose, mantis, penguin, puma, python, raven, scarab, scorpion, tiger and widow.

## plugin_censor.json

`settings`: `max_level`, `ignore_length`, `badword_warning`/`badname_warning` (reason from `warn_reasons`), `badname_kick_after`.
`badwords` / `badnames`: `{"name": "regex"}`. Color codes are stripped first, simple leetspeak (0→o, 1→l, 3→e, …) is checked too.

## plugin_spamcontrol.json

`max_spamins` (limit), `falloff_rate` (seconds per point removed), `mod_level`, `repeat_points`, `count_radio`, `radio_points`, `warn_keyword`.

## plugin_tk.json

`max_level`, `kill_points`, `damage_multiplier`, `warn_points`, `ban_points`, `ban_duration`, `round_decay` (factor per round), `announce`, `gametypes`.

## plugin_welcome.json

`settings`: `welcome_first`, `welcome_newb`, `welcome_user`, `announce_first`, `announce_user`, `show_greeting`, `newb_connections`, `delay` (s), `min_gap`,
`announce_country` (with the geolocation plugin: use `announce_first_geo` / `announce_user_geo` when the country is known).
`messages`: `first`, `newb`, `user`, `announce_first`, `announce_user`, `announce_first_geo`, `announce_user_geo`, `greeting`
with `$name $id $group $connections $lastvisit $greeting $country $country_code`.

## plugin_geolocation.json

Country of each player and `!locate <player>`. Switch it on with `"enabled": true` for `geolocation` in your `b3.json`.
Uses the free **DB-IP IP to Country Lite** database ("IP Geolocation by [DB-IP](https://db-ip.com)", CC BY 4.0). It is
not part of the repository: the plugin downloads it on the first start (a few MB, takes a few seconds) and again after
`update_interval`, converts it into a small binary file and then needs no network for lookups.

| Key | Meaning |
|---|---|
| `settings.database` | Where the converted database is stored (relative to `b3.json`), default `../data/geoip/dbip-country.dat` |
| `settings.update_interval` | Download a new database after this time (DB-IP publishes one per month), default `30d` |
| `settings.url` | Download URL with `{year}` and `{month}`; if this month's file is not out yet, last month's is used |
| `messages` | `locate` (`$name`, `$country`, `$country_code`), `unknown` (`$name`) |

Players get `country` / `country_code` (used by the welcome plugin). Private/LAN addresses and bots have no country.

## plugin_afk.json

Port of the original afk plugin, which could only kick. Switch it on with `"enabled": true` for `afk` in your `b3.json`.

A player is checked after `consecutive_deaths` deaths in a row without any other activity, or when someone writes
"afk" in the chat. If nothing came from him (chat, hits, kills, items, radio, votes, team change, ...) for
`inactivity_threshold`, he is asked "Are you AFK?" and has `last_chance_delay` seconds to answer.

| Key | Meaning |
|---|---|
| `settings.action` | `spec` = move to spectator (default), `kick` = kick |
| `settings.consecutive_deaths` | Deaths in a row that trigger a check, `0` = only "afk" in chat |
| `settings.inactivity_threshold` | No activity for this long = suspected (min. `30s`) |
| `settings.last_chance_delay` | Seconds to answer (15–60) |
| `settings.min_ingame_humans` | Never leaves fewer humans than this in the playing teams |
| `settings.immunity_level` | From this level up nobody is touched |
| `messages` | `are_you_afk`, `suspicion_announcement` (`$name`, `$action`, `$delay`), `not_afk`, `moved` (`$name`), `moved_player`, `kick_reason` |

Bots and spectators are never checked. After a map or round change everyone starts with a clean slate.
`!afk <player>` (mod) asks a player right away – without an answer he is moved, however long he was inactive.

## plugin_firstkill.json

Port of the original firstkill plugin. Switch it on with `"enabled": true` for `firstkill` in your `b3.json`.

| Key | Meaning |
|---|---|
| `settings.firstkill` / `firsttk` / `firsths` / `firstnade` | Announce the first kill / team kill / kill by headshot / HE grenade kill. Switch in game with `!firstkill`, `!firsttk`, `!firsths`, `!firstnade` `on`/`off` (saved to `conf/plugin_firstkill.json`) |
| `settings.nade_weapons` | Optional: weapons that count as grenade (id or name from the kill line). Default for Urban Terror `["25", "UT_MOD_HEGRENADE"]`, other games none |
| `settings.output` | `bigtext` (default), `say` (chat) or `both`; games without bigtext (Smokin' Guns) use the chat |
| `settings.reset_each_round` | `false` = once per map (default), `true` = every round, e.g. in Team Survivor |
| `messages` | `first_kill`, `first_kill_by_headshot`, `first_teamkill`, `first_nade` with `$client` (killer) and `$target` (victim). An empty text switches that announcement off |

A headshot is a kill whose last hit went to the head or helmet (Urban Terror: not by bleeding or HE grenade).
The first grenade kill is announced on its own, also later in the map; if it is the first kill of the map, only the
grenade message is shown.

## plugin_headshotcounter.json

Port of the headshot counter of the original poweradminurt plugin. Switch it on with `"enabled": true` for
`headshotcounter` in your `b3.json`. Counts hits on head and helmet (Urban Terror needs `g_loghits 1`; team hits and
bots don't count).

| Key | Meaning |
|---|---|
| `settings.announce_each` | Show the count after every headshot |
| `settings.output` | `notice` (top left, like the original's "broadcast"), `say` (chat), `bigtext` or `private` (only the shooter) |
| `settings.show_percentage` / `percent_after` / `percent_min` | Add the share of headshots in all hits from `percent_after` headshots on, if it is at least `percent_min` % |
| `settings.round_summary` / `summary_output` / `summary_min` | At the end of the round name the player(s) with the most headshots (once, ties are all named); nobody below `summary_min` |
| `settings.reset` | `round` (default) or `map`. Game types without rounds (CTF, FFA, ...) count per map |
| `settings.ignore_bots` | Bots are not counted |
| `messages` | `headshot`, `headshot_one`, `headshot_percent` (`$name`, `$count`, `$percent`, `$hits`), `summary` (`$names`, `$count`), `summary_none`. An empty text is not shown |

`!hs [<player>]` (alias of `!headshots`) shows the headshots of this round.

## plugin_pingwatch.json

`interval` (s), `max_ping`, `max_strikes`, `ignore_level`, `kick_ci`.

## plugin_spree.json

`settings.reset_spree`. `killing_spree` / `losing_spree`: `{"5": {"start": "...", "end": "..."}}` with `$player`, `$victim`.

## plugin_stats.json

`startPoints`, `resetscore`, `show_awards`.

## plugin_xlrstats.json

`settings`: `minplayers`, `minlevel`, `defaultskill`, `Kfactor_high`, `Kfactor_low`, `Kswitch_confrontations`, `steepness`, `kill_bonus`, `assist_bonus`,
`suicide_penalty_percent`, `tk_penalty_percent`, `provisional_ranking`, `exclude_bots`, `announce`, `silent`.
`weapons`: skill multiplier per weapon (`"UT_MOD_KNIFE": 1.2`). `messages`: `cmd_xlrstats`, `cmd_xlrtopstats`.

## plugin_xlrsync.json

Pushes the XLRstats data to the public stats website **[b3pystats](https://github.com/Chris-The-Tuner/b3pystats)**
(separate project). The bot only sends, nothing connects to it – no port is opened. The website keeps its own copy and
serves every page from it, so visitors never cause load on the bot. Switch it on with `"enabled": true` for
`xlrsync` in your `b3.json` and fill in `conf/plugin_xlrsync.json`.

| Key | Meaning |
|---|---|
| `settings.url` | Full URL of `push.php` of your b3pystats installation, e.g. `https://stats.example.com/push.php` |
| `settings.server_id` | Id of this bot in the `servers` list of b3pystats' `config.php` (letters, digits, `-`, `_`) |
| `settings.key` | Shared secret, same value as `key` in b3pystats' `config.php`. Generate with `openssl rand -hex 32` |
| `settings.interval` | How often changes are pushed (minimum 15 s, default `1m`). Every push also sends map and players online |
| `settings.batch_size` / `max_batches_per_run` | Rows per request / requests per run (a full sync is spread over several runs) |
| `settings.gzip` | Compress larger requests (the website needs PHP's zlib, standard everywhere) |
| `settings.timeout` / `verify_tls` | HTTP timeout in seconds / check the website's certificate |
| `settings.max_queue` | If the website is unreachable for a long time and more rows than this are waiting, the plugin switches to a full resend |
| `settings.show_online_players` | Send the names of the players currently online (shown on the website) |
| `settings.extra_stats` | Collect opponents (who killed whom), kills/deaths per body part and actions (flag captures, bomb plants, ...) |

How it works: SQLite triggers write the key of each changed XLRstats row into the table `xlrsync_queue` (only while the
plugin is running). Each push sends the current content of those rows, deleted rows as deletions. On the first start
the plugin queues everything; the website can also ask for a full resend (e.g. after its database was deleted).
IPs and GUIDs are never sent.

Every request is signed with HMAC-SHA256, the key never travels over the network. Signed string, joined with `\n`:
`b3pystats`, server id, timestamp, nonce, `sha256(body)` as hex; headers `X-B3-Server`, `X-B3-Time`, `X-B3-Nonce`,
`X-B3-Signature`, `X-B3-Gzip`.

`!xlrsync` shows the result of the last push and the queue size, `!xlrsync now` pushes immediately,
`!xlrsync full` resends everything.

## plugin_webapi.json

JSON API for the web admin **[b3pyweb](https://github.com/Chris-The-Tuner/b3pyweb)** (Echelon-like front end, separate project). Switch it on with
`"enabled": true` for `webapi` in your `b3.json` and put a key into `conf/plugin_webapi.json`.
Without a key of at least 32 characters the plugin opens no port and logs a random key you can use.

| Key | Meaning |
|---|---|
| `settings.bind` / `port` | Address and port to listen on. `127.0.0.1` = only the same machine; `0.0.0.0` = all interfaces (then set `allow_ips`!) |
| `settings.key` | Shared secret (same value in the `config.php` of b3pyweb). Generate one with `openssl rand -hex 32` |
| `settings.allow_ips` | Only these addresses/networks may connect, e.g. `["203.0.113.5", "10.0.0.0/24"]`. Empty = any |
| `settings.max_clock_skew` | Seconds a request timestamp may differ from the bot's clock (both servers need NTP) |
| `settings.max_failures` / `block_duration` | After this many bad signatures an IP is blocked for this long |
| `settings.protect_level` | Players with this level or higher cannot be warned/kicked/banned through the API |
| `settings.say_format` | Text for messages sent from the web (`$name`, `$text`) |
| `settings.tls_cert` / `tls_key` | Certificate and key file (PEM) to serve HTTPS instead of HTTP |
| `chatlog.enabled` | Store chat in the database (table `chatlog`) for the chat log and the player profile |
| `chatlog.keep_days` | Delete chat lines older than this (0 = keep forever) |
| `chatlog.live_buffer` | Number of recent chat lines kept in memory for the live chat |

Every request is signed with HMAC-SHA256: the key never travels over the network, every request carries a
timestamp and a one-time nonce (no replay). Signed string, joined with `\n`:
`METHOD`, `path?query`, `timestamp`, `nonce`, `sha256(body)` as hex; headers `X-B3-Time`, `X-B3-Nonce`, `X-B3-Signature`.
Without TLS the content (player names, IPs, chat) is still plain text on the wire – use `tls_cert`/`tls_key`,
a VPN/WireGuard tunnel or keep both on the same network if that matters.

Endpoints (`/api/v1/...`): `GET status`, `meta`, `players`, `clients?q=&by=&limit=&offset=`, `clients/<id>`,
`clients/<id>/chat`, `penalties?type=&active=&client_id=&admin_id=`, `admins`, `chat?since=`, `chat/search?q=`,
`maps`, `stats/top`; `POST clients/<id>/kick|tempban|ban|unban|warn|notice|group`, `penalties/<id>/disable`, `say`, `map`.
Actions take `{"admin": {"id": <b3 client id or 0>, "name": "<web user>"}}`; penalties are stored with that admin
and marked `web:<name>` in the `data` column.
