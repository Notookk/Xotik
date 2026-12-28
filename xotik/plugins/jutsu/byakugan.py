# Import the bot command decorator and command prefix
from core import XotikBot, handler

# Import Voice Chat manager for handling VC operations
from managers import VCManager

# Import Telegram user client instance (may be None without a session)
from clients import xotik

# Import time module for execution timing
from time import time

# Initialize VCManager with the Telegram user client
vc = VCManager(xotik)


# Bot command: /ip <group_id or @username>
# Shows the group's voice-chat server IP and port.
@XotikBot(pattern=rf"^\{handler}ip(?![A-Za-z])")
async def get_voice_call_ip(event):
    # The user account client is required to query the group call
    if xotik is None:
        return await event.reply("User session is not active. Use /login, then restart the bot.")

    # Split command arguments
    args = event.raw_text.split()

    # Check if chat username or ID is provided
    if len(args) < 2:
        return await event.reply("Usage: /ip <group_id or @username>")

    # Notify user that extraction has started
    notice = await event.reply("Analyzing the network flow...")

    # Start execution timer
    start = time()

    # Get user input (username or chat ID)
    chat_input = args[1]

    try:
        # Resolve entity from username
        if chat_input.startswith("@"):
            entity = await xotik.get_entity(chat_input)
        else:
            # Resolve entity from numeric chat ID
            entity = await xotik.get_input_entity(int(chat_input))

    # Handle invalid input
    except Exception:
        return await notice.edit("The provided chat ID or username is invalid")

    # Get active voice call from the chat
    call = await vc.get_call(entity)

    # Check if voice chat exists
    if not call:
        return await notice.edit("No active voice chat")

    # Try extracting IP without joining VC
    data = await vc.extract_ip_no_join(call)

    # Fallback: extract IP by joining VC
    if not data:
        data = await vc.extract_ip_join(call)

    # Calculate execution time in milliseconds
    duration = round((time() - start) * 1000, 2)

    # If IP information is available
    if "ip" in data:
        await notice.edit(
            f"Server IP: `{data['ip']}`\n"
            f"Port: `{data['port']}`\n\n"
            f"Scan Time: `{duration} ms`"
        )
    else:
        # Send VC server details
        await notice.edit(
            f"**VC Server**\n\n"
            f"Data: `{data['server']}`\n\n"
            f"Scan Time: `{duration} ms`"
        )
