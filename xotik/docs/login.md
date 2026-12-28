**Plugin Name**: Login
Usage: `/login`

Creates the user session through the bot itself, so the bot can be hosted on a remote machine.

1. Send `/login` to the bot.
2. Send the phone number (with country code, e.g. `+91XXXXXXXXXX`).
3. Send the login code Telegram sends you.
4. If 2FA is enabled, send the password.

The generated session string is stored ONLY in `sessions/user_session.txt` on the hosting machine. It is never sent to any chat. After a successful login, restart the bot (`uv run xotik`) to activate the voice engine.

**Other commands**
- `/logout` - removes the local session file (also revoke the device in Telegram Settings > Devices for a full sign-out).
- `/cancel` - aborts an in-progress login.
- `/status` - shows whether the user session is active.

Security notes: your code and 2FA password messages are deleted from the chat immediately after use. Only the account owner (the `owner` ID in `.env`) can use the bot.
