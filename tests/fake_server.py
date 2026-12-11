"""Simulated Urban Terror 4.3 server: RCON over UDP plus a writable games.log."""
from __future__ import annotations

import asyncio
from pathlib import Path

HEADER = b"\xff\xff\xff\xff"


class FakeUrT(asyncio.DatagramProtocol):
    def __init__(self, password: str, log_path: Path):
        self.password = password
        self.log_path = log_path
        self.received: list[str] = []
        self.bots_added: list[list[str]] = []
        self.players: dict[str, dict] = {}     # cid -> {name, guid, ip, team, ping, auth}
        self.cvars = {"sv_hostname": "^1Test ^7Server", "g_gametype": "7", "mapname": "ut4_turnpike",
                      "g_nextmap": "ut4_casa", "g_gear": "0", "g_matchmode": "0"}
        # how the server writes some names (cvars are case-insensitive)
        self.display = {"g_nextcyclemap": "g_nextCycleMap"}
        self.maps = ["ut4_turnpike", "ut4_casa", "ut4_abbey", "ut4_algiers", "ut4_uptown"]
        self.transport = None

    def connection_made(self, transport):
        self.transport = transport

    # ------------------------------------------------------------ Log
    def log(self, *lines: str):
        with open(self.log_path, "a", encoding="latin-1") as f:
            for line in lines:
                f.write(f"  0:00 {line}\n")

    def connect(self, cid, name, guid, ip="10.0.0.5", team="RED", auth="---"):
        self.players[str(cid)] = dict(name=name, guid=guid, ip=ip, team=team, ping=50, auth=auth)
        t = {"RED": "1", "BLUE": "2", "SPECTATOR": "3", "FREE": "0"}[team]
        self.log(f"ClientConnect: {cid}",
                 f"ClientUserinfo: {cid} \\ip\\{ip}:27960\\name\\{name}\\racered\\0\\cl_guid\\{guid}"
                 f"\\authl\\{auth}\\gear\\GLAORWA",
                 f"ClientUserinfoChanged: {cid} n\\{name}\\t\\{t}\\r\\0\\tl\\0",
                 f"ClientBegin: {cid}")

    def connect_bot(self, cid, name, team="BLUE", skill="4.000000"):
        """Bots have no cl_guid but 'skill' in their userinfo."""
        self.players[str(cid)] = dict(name=name, guid="", ip="bot", team=team, ping=0, auth="---", bot=skill)
        t = {"RED": "1", "BLUE": "2"}[team]
        self.log(f"ClientConnect: {cid}",
                 f"ClientUserinfo: {cid} \\name\\{name}\\racered\\0\\skill\\{skill}\\characterfile\\bots/{name.lower()}_c.c",
                 f"ClientUserinfoChanged: {cid} n\\{name}\\t\\{t}\\r\\0",
                 f"ClientBegin: {cid}")

    def disconnect(self, cid):
        self.players.pop(str(cid), None)
        self.log(f"ClientDisconnect: {cid}")

    def say(self, cid, text):
        self.log(f"say: {cid} {self.players[str(cid)]['name']}: {text}")

    # ------------------------------------------------------------ RCON
    def datagram_received(self, data, addr):
        assert data.startswith(HEADER)
        text = data[4:].decode("latin-1").rstrip("\n")
        if text.startswith("getstatus"):
            self.transport.sendto(self.getstatus(), addr)
            return
        assert text.startswith("rcon ")
        rest = text[5:]
        if rest.startswith('"'):
            pw, _, cmd = rest[1:].partition('" ')
        else:
            pw, _, cmd = rest.partition(" ")
        if pw != self.password:
            self._reply(addr, "Bad rconpassword.\n")
            return
        self.received.append(cmd)
        self._reply(addr, self.handle(cmd))

    def getstatus(self) -> bytes:
        info = {"sv_hostname": self.cvars["sv_hostname"], "mapname": self.cvars["mapname"],
                "g_gametype": self.cvars["g_gametype"], "sv_maxclients": "16", "gamename": "q3urt43"}
        line = "\\" + "\\".join(f"{k}\\{v}" for k, v in info.items())
        players = "".join(f'{i * 3} {p["ping"]} "{p["name"]}"\n' for i, p in enumerate(self.players.values()))
        return HEADER + f"statusResponse\n{line}\n{players}".encode("latin-1")

    def _reply(self, addr, text: str):
        payload = HEADER + b"print\n" + text.encode("latin-1", "replace")
        # split on purpose to test multi-packet replies
        for i in range(0, len(payload), 700):
            chunk = payload[i:i + 700]
            if i:
                chunk = HEADER + b"print\n" + chunk
            self.transport.sendto(chunk, addr)

    def handle(self, cmd: str) -> str:
        parts = cmd.split()
        name = parts[0] if parts else ""
        if name == "players":
            out = [f"Map: {self.cvars['mapname']}", f"Players: {len(self.players)}", "GameType: CTF",
                   "Scores: R:0 B:0", "MatchMode: OFF", "WarmupPhase: NO", "GameTime: 00:01:00"]
            for cid, p in self.players.items():
                out.append(f"{cid}:{p['name']} TEAM:{p['team']} KILLS:0 DEATHS:0 ASSISTS:0 PING:{p['ping']} "
                           f"AUTH:{p['auth']} IP:{p['ip']}:27960")
            return "\n".join(out) + "\n"
        if name == "status":
            out = ["map: " + self.cvars["mapname"], "num score ping name            lastmsg address               qport rate",
                   "--- ----- ---- --------------- ------- --------------------- ----- -----"]
            for cid, p in self.players.items():
                out.append(f"{int(cid):3d}     0 {p['ping']:4d} {p['name']:<15}^7      0 {p['ip']}:27960  1234 25000")
            return "\n".join(out) + "\n"
        if name == "dumpuser":
            p = self.players.get(parts[1])
            if not p:
                return f"Player {parts[1]} is not on the server\n"
            if p.get("bot"):
                return f"userinfo\n--------\n{'name':<20}{p['name']}\n{'skill':<20}{p['bot']}\n"
            return ("userinfo\n--------\n"
                    f"{'ip':<20}{p['ip']}:27960\n{'name':<20}{p['name']}\n{'cl_guid':<20}{p['guid']}\n"
                    f"{'authl':<20}{p['auth']}\n{'gear':<20}GLAORWA\n")
        if name == "fdir":
            return "---------------\n" + "\n".join(f"maps/{m}.bsp" for m in self.maps) + f"\n{len(self.maps)} files listed\n"
        if name == "set" and len(parts) >= 3:
            self.cvars[parts[1].lower()] = cmd.split(None, 2)[2].strip('"')
            return ""
        if name == "forceteam" and len(parts) >= 3 and parts[1] in self.players:
            team = {"s": "SPECTATOR", "spectator": "SPECTATOR", "red": "RED", "r": "RED", "blue": "BLUE",
                    "b": "BLUE", "free": "FREE"}.get(parts[2].lower())
            if team:
                p = self.players[parts[1]]
                p["team"] = team
                t = {"RED": "1", "BLUE": "2", "SPECTATOR": "3", "FREE": "0"}[team]
                self.log(f"ClientUserinfoChanged: {parts[1]} n\\{p['name']}\\t\\{t}\\r\\0")
            return ""
        if name in ("addbot", "say", "tell", "bigtext", "kick", "slap", "nuke", "forceteam", "map", "cyclemap", "mute",
                    "smite", "veto", "restart", "reload", "shuffleteams", "swapteams"):
            if name == "addbot" and len(parts) >= 2:
                # addbot <type> [skill] [team] [ping] [name]
                cid = next(str(i) for i in range(64) if str(i) not in self.players)
                team = {"red": "RED", "blue": "BLUE"}.get(parts[3].lower() if len(parts) > 3 else "", "BLUE")
                self.connect_bot(cid, parts[5] if len(parts) > 5 else parts[1].capitalize(), team=team)
                self.bots_added.append(parts[1:])
            elif name == "kick" and parts[1] == "allbots":
                for k in [k for k, p in self.players.items() if p.get("bot")]:
                    self.players.pop(k)
                    self.log(f"ClientDisconnect: {k}")
            elif name == "kick":
                if self.players.pop(parts[1], None) is not None:
                    self.log(f"ClientDisconnect: {parts[1]}")
            return ""
        if name == "cvarlist":
            prefix = parts[1].lower() if len(parts) > 1 else ""
            lines = [f'S     A  {self.display.get(k, k)} "{v}"' for k, v in self.cvars.items()
                     if k.lower().startswith(prefix)]
            return "\n".join(lines) + f"\n\n{len(lines)} total cvars\n"
        if len(parts) == 1 and name.lower() in self.cvars:
            key = name.lower()
            return f'"{self.display.get(key, key)}" is:"{self.cvars[key]}^7", the default is:"^7"\n'
        return f"Unknown command \"{name}\"\n"


async def start_fake(password: str, log_path: Path, port: int = 0):
    loop = asyncio.get_running_loop()
    transport, proto = await loop.create_datagram_endpoint(
        lambda: FakeUrT(password, log_path), local_addr=("127.0.0.1", port))
    return transport, proto, transport.get_extra_info("sockname")[1]
