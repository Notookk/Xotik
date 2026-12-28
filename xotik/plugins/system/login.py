# PRIVACY: the login conversation happens entirely in the owner's private
# bot chat. The generated session string is stored ONLY in the local
# sessions/user_session.txt file. It is NEVER sent to any chat.
from core import XotikBot, handler

# Import API credentials (server-side) and the local session store
from clients import api_id, api_hash
from core.session_store import has_session, set_session, clear_session

# Import Telethon client and session utilities
from telethon import TelegramClient, events
from telethon.sessions import StringSession
from telethon.errors.rpcerrorlist import (
    SessionPasswordNeededError,
    PhoneCodeInvalidError,
    PhoneCodeExpiredError
)

# Import the owner's user ID
from core import owner

# In-progress login state (single owner, single flow)
login_state = {
    "step": None,   # None -> "phone" -> "code" -> ("password") -> done
    "client": None, # Telethon client used for the login handshake
    "phone": None
}


# Finish the login: store session locally, clean up, confirm
async def finish_login(event, client):
    # Save the session string ONLY to the local file
    set_session(client.session.save())

    # Disconnect the login client
    await client.disconnect()

    # Reset the login state
    login_state.update(step=None, client=None, phone=None)

    # Confirm without ever showing the session string
    await event.reply(
        "Login successful. The session was saved locally on this machine "
        "and was NOT sent to any chat. Restart the bot to activate it "
        "(run: uv run xotik)."
    )


# Bot command: /login — start the interactive login flow
@XotikBot(pattern=rf"^\{handler}login(?![A-Za-z])")
async def login_start(event):
    # Reject if a login is already in progress
    if login_state["step"] is not None:
        return await event.reply("A login is already in progress. Finish it or send /cancel.")

    # Reject if a session already exists
    if has_session():
        return await event.reply("A session already exists. Use /logout first to replace it.")

    # First step: collect the phone number
    login_state["step"] = "phone"
    await event.reply(
        "Send the phone number of the account to log in, with country code "
        "(e.g. +91XXXXXXXXXX).\n\n"
        "Warning: the generated session is a FULL account key. It will be "
        "stored only in sessions/user_session.txt on this machine, never "
        "sent to any chat. Anyone who obtains that file controls the account."
    )


# Bot command: /cancel — abort an in-progress login
@XotikBot(pattern=rf"^\{handler}cancel(?![A-Za-z])")
async def login_cancel(event):
    # Nothing to cancel
    if login_state["step"] is None:
        return await event.reply("No login in progress.")

    # Disconnect any login client
    client = login_state["client"]
    if client:
        await client.disconnect()

    # Reset the login state
    login_state.update(step=None, client=None, phone=None)
    await event.reply("Login cancelled.")


# Bot command: /logout — remove the locally stored session
@XotikBot(pattern=rf"^\{handler}logout(?![A-Za-z])")
async def logout(event):
    # Nothing stored
    if not has_session():
        return await event.reply("No session stored.")

    # Remove the local session file
    clear_session()
    await event.reply(
        "Local session removed. Restart the bot. For a full sign-out, also "
        "revoke the device in Telegram Settings > Devices."
    )


# Router for the multi-step login conversation (phone -> code -> password).
# Runs on the bot client, restricted to the owner.
@XotikBot(pattern=r"[\s\S]+")
async def login_router(event):
    # Ignore when no login flow is active
    step = login_state["step"]
    if step is None:
        return

    text = (event.raw_text or "").strip()

    # Let bot commands pass through to their own handlers
    if text.startswith(handler):
        return

    if step == "phone":
        # Store the phone number
        login_state["phone"] = text

        # Create a temporary client for the login handshake
        client = TelegramClient(StringSession(), api_id, api_hash)
        await client.connect()

        try:
            # Request the login code from Telegram
            await client.send_code_request(text)
        except Exception as e:
            # Bad phone number or flood: abort cleanly
            await client.disconnect()
            login_state.update(step=None, client=None, phone=None)
            return await event.reply(f"Could not send the code: {e}")

        # Remember the client and move to the code step
        login_state["client"] = client
        login_state["step"] = "code"
        await event.reply("Code sent by Telegram. Send the login code here.")

    elif step == "code":
        # Delete the owner's message containing the code (chat hygiene)
        await event.delete()
        try:
            # Try to sign in with the received code
            await login_state["client"].sign_in(login_state["phone"], text)
        except SessionPasswordNeededError:
            # Two-factor authentication is enabled: ask for the password
            login_state["step"] = "password"
            await event.reply("2FA password required. Send it (it will be deleted from this chat right after).")
            return
        except (PhoneCodeInvalidError, PhoneCodeExpiredError):
            # Wrong or expired code: ask again
            await event.reply("Invalid or expired code. Send the correct code.")
            return

        # Signed in successfully
        await finish_login(event, login_state["client"])

    elif step == "password":
        # Delete the owner's message containing the password (chat hygiene)
        await event.delete()
        try:
            # Try to sign in with the 2FA password
            await login_state["client"].sign_in(password=text)
        except Exception:
            # Wrong password: ask again
            await event.reply("Wrong password. Try again.")
            return

        # Signed in successfully
        await finish_login(event, login_state["client"])
