# Import the bot command decorator and command prefix
from core import XotikBot, handler

# Import the current version
from __version__ import __version__

# Import the main menu buttons
from misc import categories_menu


# Bot command: /help — sends the help menu with navigation buttons
@XotikBot(pattern=rf"^\{handler}help(?![A-Za-z])")
async def help_menu(event):
    # Send the help menu via the bot itself
    await event.reply(
        f"Xotik\nVersion: {__version__}\n\n"
        "Commands: /login /logout /status /boost /loop /loopmute /relay "
        "/relayboost /relaystop /ip /pause /resume /leave /ping /alive "
        "/install /uninstall",
        buttons=categories_menu
    )
