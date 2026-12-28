# Import the bot command decorator and command prefix
from core import XotikBot, handler

# Import datetime for latency calculation
from datetime import datetime


# Bot command: /ping — measures bot response latency
@XotikBot(pattern=rf"^\{handler}ping(?![A-Za-z])")
async def ping(event):
    # Mark the start time
    start = datetime.now()

    # Send the response message
    message = await event.reply("Pinging...")

    # Mark the end time and compute round-trip latency in milliseconds
    ms = (datetime.now() - start).total_seconds() * 1000

    # Edit the message with the measured latency
    await message.edit(f"Pinged!\nLatency: {ms:.2f} ms")
