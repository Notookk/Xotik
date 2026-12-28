# Used to interact with Telegram synchronously
from telethon.sync import TelegramClient

# The old interactive string-session generator was removed.
# PRIVACY: it sent the session string (a full account key) into Telegram
# Saved Messages, which is an unnecessary exposure.
#
# Session generation now happens through the hosted bot itself:
#   1. Fill .env with api_id, api_hash, bot_token, handler, owner
#   2. Start the bot:  uv run xotik
#   3. Open the bot in Telegram and send /login
#   4. Follow the prompts (phone -> code -> 2FA password if set)
# The session string is stored ONLY in sessions/user_session.txt on this
# machine and is never sent to any Telegram chat.
print(
    "string_session.py is no longer used.\n"
    "Start the bot (uv run xotik) and send /login to the bot in Telegram."
)
