# Import the bot command decorator, command prefix and PluginManager
from core import XotikBot, handler, PluginManager


# Bot command: /install (reply to a .py plugin file sent to the bot)
@XotikBot(pattern=rf"^\{handler}install(?![A-Za-z])")
async def plugin_installer(event):
    # Create an instance of PluginManager
    plugin = PluginManager()

    # Call the install_plugin method to handle plugin installation
    await plugin.install_plugin(event)
