# Import the bot command decorator, command prefix and PluginManager
from core import XotikBot, handler, PluginManager


# Bot command: /uninstall (reply to the installed plugin file message)
@XotikBot(pattern=rf"^\{handler}uninstall(?![A-Za-z])")
async def plugin_uninstaller(event):
    # Create an instance of PluginManager
    plugin = PluginManager()

    # Call the uninstall_plugin method to handle plugin uninstallation
    await plugin.uninstall_plugin(event)
