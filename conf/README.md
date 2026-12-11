# conf/

| Path | What it is |
|---|---|
| `conf/examples/` | Shipped defaults for every setting. Updated by `./update.sh` – **do not edit**. |
| `conf/*.json` | **Your settings.** Not part of git, never touched by updates. |

Each file in `conf/` is merged over the file with the same name in `conf/examples/`.
It only needs the keys you want to change; everything else comes from the examples:

```json
// conf/b3.json
{
  "server": {
    "public_ip": "203.0.113.10",
    "port": 27960,
    "rcon_password": "your-rcon-password",
    "game_log": "/home/urt/.q3a/q3ut4/games.log"
  }
}
```

```json
// conf/plugin_deathmsg.json
{"settings": {"chance": 50}}
```

Rules for merging:

* Objects are merged key by key.
* The `"plugins"` list in `b3.json` is merged by `"name"` – switch shipped plugins on/off or add your own.
  Only `admin` and `publist` are on in the example. **Every entry needs `"enabled": true` or `false`**, also in
  your file – otherwise the bot does not start and tells you which entry is missing it:
  ```json
  "plugins": [
    {"name": "welcome", "enabled": true},
    {"name": "deathmsg", "enabled": false},
    {"name": "myplugin", "config": "plugin_myplugin.json", "enabled": true}
  ]
  ```
* Other lists (`"rules"`, `"ads"`, ...) replace the example list completely.
* Configs of your own plugins simply live in `conf/` – they need no example file.

On the first start without `conf/b3.json` the bot creates a minimal one for you.
All settings are explained in [CONFIG.md](../CONFIG.md).
