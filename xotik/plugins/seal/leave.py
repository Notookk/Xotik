# Import the bot command decorator and command prefix
from core import XotikBot, handler

# Import the main module to access global variables
import __main__


# Bot command: /leave <group_id> — leave the target group's voice chat
@XotikBot(pattern=rf"^\{handler}leave(?![A-Za-z])")
async def leave_jutsu(event):
    # Get the ghost PyTgCalls instance from the main module
    ghost = getattr(__main__, "ghost", None)

    # The voice engine needs an active user session
    if ghost is None:
        return await event.reply("User session is not active. Use /login, then restart the bot.")

    # Parse command arguments
    args = event.raw_text.split()

    # Ensure target group is provided
    if len(args) < 2:
        return await event.reply("Usage: /leave <group_id>")

    # Get target group ID or username
    get_target_group = args[1]

    # Leave the voice chat for the target group
    await ghost.leave_call(get_target_group)

    # Confirm
    await event.reply(f"Left the voice chat in `{get_target_group}`")
