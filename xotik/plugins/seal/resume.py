# Import the bot command decorator and command prefix
from core import XotikBot, handler

# Import the main module to access global variables
import __main__


# Bot command: /resume <group_id> — resume the stream in that group's VC
@XotikBot(pattern=rf"^\{handler}resume(?![A-Za-z])")
async def resume_jutsu(event):
    # Get the ghost PyTgCalls instance from the main module
    ghost = getattr(__main__, "ghost", None)

    # The voice engine needs an active user session
    if ghost is None:
        return await event.reply("User session is not active. Use /login, then restart the bot.")

    # Parse command arguments
    args = event.raw_text.split()

    # Ensure target group is provided
    if len(args) < 2:
        return await event.reply("Usage: /resume <group_id>")

    # Get target group ID or username
    get_target_group = args[1]

    # Resume the voice chat stream for the target group
    await ghost.resume(get_target_group)

    # Confirm
    await event.reply(f"Stream resumed in `{get_target_group}`")
