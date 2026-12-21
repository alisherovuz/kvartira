"""Logs in to Telegram on a server without a terminal, using environment variables.

1. API_ID, API_HASH, TG_PHONE are set  -> Telegram sends a login code to the account
2. TG_CODE is set                      -> the server logs in (TG_PASSWORD too, if two-step verification is on)
3. The login is kept on the server's disk, so TG_CODE and TG_PASSWORD can be deleted afterwards.

Every variable change restarts the service, so progress is kept on the disk between restarts.
Codes, passwords and phone numbers are never printed.
"""
import json
import os

from telethon import TelegramClient, errors
from telethon.sessions import StringSession


def private_write(path, text):
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as fh:
        fh.write(text)


def new_client(session):
    return TelegramClient(StringSession(session), int(os.environ["API_ID"]), os.environ["API_HASH"].strip(),
                          device_model="Kvartira server", flood_sleep_threshold=120)


async def server_client(data, make=new_client):
    """Returns (connected client, None) when logged in, or (None, what the person must do next)."""
    done, progress = data / "session.txt", data / "login.json"
    missing = [k for k in ("API_ID", "API_HASH") if not os.getenv(k)]
    saved = os.getenv("TG_SESSION") or (done.read_text(encoding="utf-8") if done.exists() else "")
    if not saved and not os.getenv("TG_PHONE"):
        missing.append("TG_PHONE")
    if missing:
        return None, "Add these secret variables: " + ", ".join(missing)
    if not os.environ["API_ID"].strip().isdigit():
        return None, "API_ID must be only digits. Check that API_ID and API_HASH are not swapped."

    if saved:
        client = make(saved.strip())
        await client.connect()
        if await client.is_user_authorized():
            return client, None
        await client.disconnect()
        if os.getenv("TG_SESSION"):
            return None, "TG_SESSION no longer works. Delete it and add TG_PHONE to log in again."
        done.unlink()
        if not os.getenv("TG_PHONE"):
            return None, "The login was cancelled in Telegram. Add TG_PHONE to log in again."

    phone = os.environ["TG_PHONE"].strip()
    code = "".join(ch for ch in os.getenv("TG_CODE", "") if ch.isdigit())
    state = json.loads(progress.read_text(encoding="utf-8")) if progress.exists() else {}
    if state.get("phone") != phone:
        state = {"phone": phone, "used": code}            # a code that was there before we asked is an old one
    client = make(state.get("session", ""))

    def keep(**changes):
        state.update(changes, session=client.session.save())
        private_write(progress, json.dumps(state))

    async def ask_for_code():
        sent = await client.send_code_request(phone)
        keep(hash=sent.phone_code_hash, stage="code", used=code)
        return "Telegram sent a login code to this account (look in the Telegram app). Put it in the variable TG_CODE."

    async def finish():
        private_write(done, client.session.save())
        progress.unlink(missing_ok=True)
        print("Logged in. You can now delete TG_CODE and TG_PASSWORD.", flush=True)
        return client, None

    try:
        await client.connect()
        if state.get("stage") != "password":
            if not state.get("hash"):
                return None, await ask_for_code()
            if not code or code == state.get("used"):
                return None, "Waiting for the login code. Put the newest code from Telegram in the variable TG_CODE."
            try:
                await client.sign_in(phone, code, phone_code_hash=state["hash"])
                return await finish()
            except errors.SessionPasswordNeededError:
                keep(stage="password")
            except errors.PhoneCodeInvalidError:
                keep(used=code)
                return None, "That code was wrong. Put the right code in TG_CODE."
            except errors.PhoneCodeExpiredError:
                return None, "That code was too old. " + await ask_for_code()
        if not os.getenv("TG_PASSWORD"):
            return None, "This account has two-step verification. Add its password as the secret variable TG_PASSWORD."
        try:
            await client.sign_in(password=os.environ["TG_PASSWORD"])
            return await finish()
        except errors.PasswordHashInvalidError:
            return None, "TG_PASSWORD was wrong. Correct it."
    except errors.ApiIdInvalidError:
        return None, "Telegram does not accept API_ID and API_HASH. Copy both again from my.telegram.org."
    except errors.PhoneNumberInvalidError:
        return None, "TG_PHONE is not right. Write it like +998901234567."
    except errors.FloodWaitError as e:
        return None, f"Telegram asks to wait {e.seconds // 60 + 1} minutes. Restart the project after that."
