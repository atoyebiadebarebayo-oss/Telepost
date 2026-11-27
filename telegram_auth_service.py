
import asyncio
import json
import re

from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.errors import (
    FloodWaitError,
    PhoneCodeInvalidError,
    PhoneCodeExpiredError,
    PhoneNumberInvalidError,
    PhoneNumberUnoccupiedError,
    SessionPasswordNeededError,
    PasswordHashInvalidError
)
from telethon.utils import get_display_name

from telegram_service import (
    get_telegram_config,
    get_session_cipher,
    encrypt_session_string
)


# ==========================================
# TELEGRAM AUTHENTICATION ERRORS
# ==========================================

class TelegramLoginError(Exception):
    """Base error for Telegram login."""


class InvalidPhoneNumberError(TelegramLoginError):
    pass


class InvalidLoginCodeError(TelegramLoginError):
    pass


class ExpiredLoginCodeError(TelegramLoginError):
    pass


class TwoStepVerificationRequired(TelegramLoginError):
    pass


class InvalidTwoStepPasswordError(TelegramLoginError):
    pass


class TelegramRateLimitError(TelegramLoginError):

    def __init__(self, retry_after):
        self.retry_after = int(retry_after)

        super().__init__(
            "Telegram has temporarily limited login requests."
        )


# ==========================================
# VALIDATE PHONE NUMBER
# ==========================================

def validate_phone_number(phone):

    phone = str(phone).strip()

    # International E.164 format.
    if not re.fullmatch(r"\+[1-9]\d{7,14}", phone):
        raise InvalidPhoneNumberError(
            "Enter your phone number in international format, "
            "including its country code."
        )

    return phone


# ==========================================
# ENCRYPT LOGIN CHALLENGE
# ==========================================

def encrypt_login_challenge(challenge_data):
    """Encrypt temporary Telegram authentication information."""

    serialized = json.dumps(
        challenge_data,
        separators=(",", ":")
    ).encode("utf-8")

    return get_session_cipher().encrypt(serialized)


# ==========================================
# DECRYPT LOGIN CHALLENGE
# ==========================================

def decrypt_login_challenge(encrypted_challenge):
    """Decrypt a temporary Telegram login challenge."""

    try:

        decrypted = get_session_cipher().decrypt(
            bytes(encrypted_challenge)
        )

        data = json.loads(decrypted.decode("utf-8"))

        if not isinstance(data, dict):
            raise ValueError("Invalid challenge format.")

        required_fields = (
            "phone",
            "phone_code_hash",
            "session",
            "status"
        )

        if not all(field in data for field in required_fields):
            raise ValueError("Incomplete challenge information.")

        return data

    except Exception as error:

        raise TelegramLoginError(
            "The Telegram login session could not be recovered. "
            "Please restart the login process."
        ) from error


# ==========================================
# RUN ASYNC TELEGRAM OPERATIONS
# ==========================================

def run_telegram_operation(coroutine):
    """
    Run one Telegram operation in its own event loop.

    Telegram clients are created, used and disconnected
    inside that same event loop.
    """

    try:
        asyncio.get_running_loop()

    except RuntimeError:
        return asyncio.run(coroutine)

    raise TelegramLoginError(
        "Telegram authentication cannot run inside "
        "an already active event loop."
    )


# ==========================================
# REQUEST TELEGRAM LOGIN CODE
# ==========================================

async def _request_login_code(phone):

    api_id, api_hash = get_telegram_config()

    client = TelegramClient(
        StringSession(),
        api_id,
        api_hash,
        request_retries=2,
        connection_retries=2,
        retry_delay=1,
        auto_reconnect=False
    )

    try:

        await client.connect()

        if await client.is_user_authorized():
            raise TelegramLoginError(
                "This Telegram session is already authorised."
            )

        sent = await client.send_code_request(phone)

        if not sent.phone_code_hash:
            raise TelegramLoginError(
                "Telegram did not provide a valid login challenge. "
                "Please try again."
            )

        challenge_data = {
            "phone": phone,
            "phone_code_hash": sent.phone_code_hash,
            "session": client.session.save(),
            "status": "awaiting_code"
        }

        encrypted_challenge = encrypt_login_challenge(
            challenge_data
        )

        return encrypted_challenge

    except FloodWaitError as error:

        raise TelegramRateLimitError(
            error.seconds
        ) from error

    except PhoneNumberInvalidError as error:

        raise InvalidPhoneNumberError(
            "Telegram rejected this phone number."
        ) from error

    finally:

        if client.is_connected():
            await client.disconnect()


def request_telegram_login_code(phone):
    """Request a Telegram login code and return encrypted challenge."""

    phone = validate_phone_number(phone)

    return run_telegram_operation(
        _request_login_code(phone)
    )


# ==========================================
# COMPLETE LOGIN RESULT
# ==========================================

async def _build_login_result(client):

    user = await client.get_me()

    if user is None:
        raise TelegramLoginError(
            "Telegram did not return an authorised user."
        )

    session_string = client.session.save()

    encrypted_session = encrypt_session_string(
        session_string
    )

    return {
        "status": "authenticated",
        "telegram_user_id": str(user.id),
        "account_name": get_display_name(user),
        "encrypted_session": encrypted_session
    }


# ==========================================
# VERIFY TELEGRAM LOGIN CODE
# ==========================================

async def _verify_login_code(encrypted_challenge, code):

    challenge = decrypt_login_challenge(
        encrypted_challenge
    )

    if challenge["status"] != "awaiting_code":
        raise TelegramLoginError(
            "This login challenge is not waiting for a code."
        )

    api_id, api_hash = get_telegram_config()

    client = TelegramClient(
        StringSession(challenge["session"]),
        api_id,
        api_hash,
        request_retries=2,
        connection_retries=2,
        retry_delay=1,
        auto_reconnect=False
    )

    try:

        await client.connect()

        if await client.is_user_authorized():
            return await _build_login_result(client)

        try:

            await client.sign_in(
                phone=challenge["phone"],
                code=code,
                phone_code_hash=challenge["phone_code_hash"]
            )

        except SessionPasswordNeededError:

            # Preserve the temporary challenge for 2FA.
            challenge["session"] = client.session.save()
            challenge["status"] = "awaiting_password"

            return {
                "status": "awaiting_password",
                "challenge_ciphertext": encrypt_login_challenge(
                    challenge
                )
            }

        except PhoneCodeInvalidError as error:

            raise InvalidLoginCodeError(
                "The Telegram verification code is incorrect."
            ) from error

        except PhoneCodeExpiredError as error:

            raise ExpiredLoginCodeError(
                "The Telegram verification code has expired. "
                "Please request a new one."
            ) from error

        except PhoneNumberUnoccupiedError as error:

            raise TelegramLoginError(
                "This phone number is not registered as an existing "
                "Telegram account. TelePost does not create Telegram "
                "accounts."
            ) from error

        return await _build_login_result(client)

    except FloodWaitError as error:

        raise TelegramRateLimitError(
            error.seconds
        ) from error

    finally:

        if client.is_connected():
            await client.disconnect()


def verify_telegram_login_code(encrypted_challenge, code):
    """Verify the Telegram code without exposing session data."""

    code = str(code).strip()

    if not code.isdigit() or not 3 <= len(code) <= 10:
        raise InvalidLoginCodeError(
            "Enter a valid Telegram verification code."
        )

    return run_telegram_operation(
        _verify_login_code(encrypted_challenge, code)
    )


# ==========================================
# VERIFY TELEGRAM TWO-STEP PASSWORD
# ==========================================

async def _verify_two_step_password(
    encrypted_challenge,
    password
):

    challenge = decrypt_login_challenge(
        encrypted_challenge
    )

    if challenge["status"] != "awaiting_password":
        raise TelegramLoginError(
            "This login challenge is not waiting for a password."
        )

    api_id, api_hash = get_telegram_config()

    client = TelegramClient(
        StringSession(challenge["session"]),
        api_id,
        api_hash,
        request_retries=2,
        connection_retries=2,
        retry_delay=1,
        auto_reconnect=False
    )

    try:

        await client.connect()

        if await client.is_user_authorized():
            return await _build_login_result(client)

        try:

            await client.sign_in(
                password=password
            )

        except PasswordHashInvalidError as error:

            raise InvalidTwoStepPasswordError(
                "The Telegram two-step verification password is incorrect."
            ) from error

        return await _build_login_result(client)

    except FloodWaitError as error:

        raise TelegramRateLimitError(
            error.seconds
        ) from error

    finally:

        if client.is_connected():
            await client.disconnect()


def verify_telegram_two_step_password(
    encrypted_challenge,
    password
):
    """Complete Telegram login when two-step verification is enabled."""

    if not isinstance(password, str) or not password:
        raise InvalidTwoStepPasswordError(
            "Enter your Telegram two-step verification password."
        )

    return run_telegram_operation(
        _verify_two_step_password(
            encrypted_challenge,
            password
        )
    )
