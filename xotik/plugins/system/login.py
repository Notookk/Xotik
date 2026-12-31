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
from telethon.tl.functions.auth import ResendCodeRequest
from telethon.errors.rpcerrorlist import (
    ApiIdInvalidError,
    FloodWaitError,
    SessionPasswordNeededError,
    PhoneCodeInvalidError,
    PhoneCodeExpiredError,
    PhoneNumberFloodError,
    PhoneNumberInvalidError
)

# QR-code login: no SMS needed at all (scanned by an already-logged-in app)
import qrcode
from io import BytesIO
from asyncio import create_task, wait_for
from asyncio import CancelledError

# Import the owner's user ID
from core import owner

# In-progress login state (single owner, single flow)
login_state = {
    "step": None,   # None -> "phone" -> "code" -> ("password") -> done
    "client": None, # Telethon client used for the login handshake
    "phone": None,
    "phone_code_hash": None,  # needed to resend the code
    "task": None,   # background QR-login wait loop
}


# Finish the login: store session locally, clean up, confirm
async def finish_login(event, client):
    # Stop a running QR wait loop, if any
    task = login_state.get("task")
    if task:
        task.cancel()

    # Save the session string ONLY to the local file
    set_session(client.session.save())

    # Disconnect the login client
    await client.disconnect()

    # Reset the login state
    login_state.update(
        step=None, client=None, phone=None, phone_code_hash=None, task=None
    )

    # Confirm without ever showing the session string
    await event.reply(
        "Login successful. The session was saved locally on this machine "
        "and was NOT sent to any chat. Restart the bot to activate it "
        "(run: uv run xotik)."
    )


# Human-readable description of where Telegram delivered the code
def _code_destination(sent_code):
    kind = type(sent_code.type).__name__
    if kind == "SentCodeTypeApp":
        return (
            "inside the Telegram APP of the account you are logging in "
            "(no SMS is sent when Telegram is already installed anywhere)"
        )
    if kind == "SentCodeTypeSms":
        return "by SMS to the phone number"
    if kind == "SentCodeTypeFragmentSms":
        return "by SMS (fragment.com number)"
    if kind == "SentCodeTypeCall":
        return "by an automated phone CALL"
    if kind == "SentCodeTypeFlashCall":
        return (
            "by a flash call (missed call; the code is the caller's "
            "last digits)"
        )
    if kind == "SentCodeTypeMissedCall":
        return (
            "by a MISSED CALL from the number shown; the code is its "
            "last digits"
        )
    if kind in ("SentCodeTypeEmailCode", "SentCodeTypeSetUpEmailRequired"):
        return "by EMAIL (this account requires an email code)"
    if kind in ("SentCodeTypeSmsPhrase", "SentCodeTypeSmsWord"):
        return (
            "as a WORD/PHRASE code shown IN THE TELEGRAM APP of the "
            "account (only a hint was sent by SMS)"
        )
    return f"as {kind}"


# Ask Telegram to deliver the code again (SMS fallback)
async def _resend_by_sms(event):
    client = login_state["client"]
    try:
        sent = await client(
            ResendCodeRequest(
                phone_number=login_state["phone"],
                phone_code_hash=login_state["phone_code_hash"],
                reason="RESEND_CODE_FALLBACK",
            )
        )
    except Exception as e:
        return await event.reply(f"Resend failed: {e}")
    login_state["phone_code_hash"] = sent.phone_code_hash
    await event.reply(
        "Code sent again - " + _code_destination(sent) + ".\n"
        "Send the code here (digits only is fine)."
    )


# Bot command: /login — start the interactive login flow
@XotikBot(pattern=rf"^\{handler}login(?![A-Za-z])")
async def login_start(event):
    # Reject if a login is already in progress
    if login_state["step"] is not None:
        return await event.reply(
            "A login is already in progress. Finish it or send /cancel."
        )

    # Reject if a session already exists
    if has_session():
        return await event.reply(
            "A session already exists. Use /logout first to replace it."
        )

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
    task = login_state.get("task")
    if task:
        task.cancel()
    if client:
        await client.disconnect()

    # Reset the login state
    login_state.update(
        step=None, client=None, phone=None, phone_code_hash=None, task=None
    )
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
            sent = await client.send_code_request(text)
        except PhoneNumberInvalidError:
            await client.disconnect()
            login_state.update(
                step=None, client=None, phone=None, phone_code_hash=None
            )
            return await event.reply(
                "That phone number is not valid. Check the country code "
                "and start again with /login."
            )
        except ApiIdInvalidError:
            await client.disconnect()
            login_state.update(
                step=None, client=None, phone=None, phone_code_hash=None
            )
            return await event.reply(
                "Telegram rejected api_id/api_hash. Fix the values in "
                ".env and restart the bot."
            )
        except PhoneNumberFloodError:
            await client.disconnect()
            login_state.update(
                step=None, client=None, phone=None, phone_code_hash=None
            )
            return await event.reply(
                "Telegram has blocked code requests for this number for "
                "24 hours (too many requests). Wait a day, then try again."
            )
        except FloodWaitError as e:
            await client.disconnect()
            login_state.update(
                step=None, client=None, phone=None, phone_code_hash=None
            )
            return await event.reply(
                f"Flood limit: wait {e.seconds} seconds and start again "
                "with /login."
            )
        except Exception as e:
            # Anything else: abort cleanly
            await client.disconnect()
            login_state.update(
                step=None, client=None, phone=None, phone_code_hash=None
            )
            return await event.reply(f"Could not send the code: {e}")

        # Remember the client and move to the code step
        login_state["client"] = client
        login_state["phone_code_hash"] = sent.phone_code_hash
        login_state["step"] = "code"
        await event.reply(
            "Code sent - " + _code_destination(sent) + ".\n\n"
            "If it says APP and you never see a code, reply with the "
            "single word: sms\n"
            "That forces Telegram to resend it as an SMS instead.\n\n"
            "Send the code here (digits only is fine)."
        )

    elif step == "code" and text.lower() == "sms":
        # Force a resend through SMS: codes often go silently to the
        # Telegram app when the account is logged in elsewhere
        await _resend_by_sms(event)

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


# Export a login QR as a PNG (Telegram's requirement: up to 500px, dark on
# light, quiet zone 4 modules). Returns (png_bytes, token) or None.
def _make_qr_png(url):
    qr = qrcode.QRCode(error_correction=0, border=4, box_size=10)
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buf = BytesIO()
    img.save(buf, format="PNG")
    buf.name = "login_qr.png"
    return buf.getvalue()


# /loginqr: QR-code login. Works even when Telegram refuses to send an
# SMS: the code is not needed, an already-logged-in Telegram app scans
# the QR and approves this new session directly.
@XotikBot(pattern=rf"^\{handler}loginqr(?![A-Za-z])")
async def login_qr(event):
    # Reject if a login is already in progress
    if login_state["step"] is not None:
        return await event.reply(
            "A login is already in progress. Finish it or send /cancel."
        )

    # Reject if a session already exists
    if has_session():
        return await event.reply(
            "A session already exists. Use /logout first to replace it."
        )

    login_state["step"] = "qr"
    msg = await event.reply(
        "Generating the QR... Open Telegram on your phone "
        "(the account to log in), go to Settings > Devices > "
        "Link Desktop Device, and scan the code I send next.\n\n"
        "This needs NO SMS and NO code. It works even while Telegram "
        "is refusing code requests for this number."
    )

    # Fresh client for the QR handshake
    try:
        client = TelegramClient(StringSession(), api_id, api_hash)
        await client.connect()
        login_state["client"] = client

        exported = await client.qr_login()

        # Send the QR image
        png = _make_qr_png(exported.url)
        await event.client.send_file(
            event.chat_id, png, caption="Scan with Telegram: Settings > "
            "Devices > Link Desktop Device.\nI'll confirm here when it "
            "connects. The QR expires in ~30 seconds and I will send a "
            "fresh one automatically for up to 3 minutes."
        )
    except Exception as e:
        client = login_state.get("client")
        if client:
            await client.disconnect()
        login_state.update(
            step=None, client=None, phone=None,
            phone_code_hash=None, task=None,
        )
        return await event.reply(f"Could not start QR login: {e}")

    async def wait_loop():
        # Telegram QR tokens live ~30 s; refresh and re-send the QR
        # until the deadline or a scan completes.
        try:
            for _ in range(6):
                try:
                    user = await wait_for(
                        exported.wait(), timeout=30
                    )
                except AsyncTimeoutError:
                    # Token expired: new QR, same handshake
                    await exported.recreate()
                    png = _make_qr_png(exported.url)
                    await event.client.send_file(
                        event.chat_id, png,
                        caption="Refreshed QR - scan this one."
                    )
                    continue

                # Authorized: store the session the same way /login does
                set_session(client.session.save())
                await client.disconnect()
                login_state.update(
                    step=None, client=None, phone=None,
                    phone_code_hash=None, task=None,
                )
                await event.reply(
                    "QR login successful. The session was saved "
                    "locally on this machine and was NOT sent to "
                    "any chat. Restart the bot to activate it "
                    "(run: uv run xotik)."
                )
                return

            # Deadline reached
            login_state.update(
                step=None, client=None, phone=None,
                phone_code_hash=None, task=None,
            )
            await client.disconnect()
            await event.reply(
                "No scan within 3 minutes. Send /loginqr to try again."
            )
        except CancelledError:
            raise
        except SessionPasswordNeededError:
            # 2FA account: hand over to the existing password step
            login_state["step"] = "password"
            login_state["task"] = None
            await event.reply(
                "Scan accepted - this account has 2FA. Send the "
                "password here (it will be deleted from this chat "
                "right after)."
            )
        except Exception as e:
            login_state.update(
                step=None, client=None, phone=None,
                phone_code_hash=None, task=None,
            )
            await client.disconnect()
            await event.reply(
                f"QR login failed: {e}\nTry /login again, or /loginqr "
                "once more."
            )

    login_state["task"] = create_task(wait_loop())
