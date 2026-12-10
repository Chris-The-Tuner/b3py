"""Example of a custom plugin.

Enable it in conf/b3.json under "plugins":
    {"name": "example"}                                  (without a config file)
    {"name": "example", "config": "plugin_example.json"} (with its own JSON file)
"""
from b3.events import EventType as E
from b3.plugin import Plugin


class ExamplePlugin(Plugin):
    name = "example"
    requires = ("admin",)

    def on_load(self):
        # register a command directly (no config file): name, method, minimum group, aliases
        self.register_command("hello", self.cmd_hello, "guest", aliases=["hi"])
        self.register_event(E.CLIENT_KILL, self.on_kill)

    async def cmd_hello(self, data, client, cmd):
        """- say hello"""
        await cmd.reply(f"^7Hello {client.exact_name}^7!")

    async def on_kill(self, event):
        if event.data.get("hitloc") == "head" and event.data.get("weapon_name") == "UT_MOD_SR8":
            await self.bot.game.say(f"^7{event.client.exact_name}^7: ^1SR8 headshot!")


PLUGIN = ExamplePlugin
