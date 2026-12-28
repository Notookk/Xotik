# Import the bot command decorator and command prefix
from core import XotikBot, handler

# Import function that returns the alive status message
from misc import get_alive_text


# Bot command: /alive — shows operational status and versions
@XotikBot(pattern=rf"^\{handler}alive(?![A-Za-z])")
async def alive(event):
    # Generate the alive status message
    message = get_alive_text("Owner")

    # Reply via the bot
    await event.reply(message)
