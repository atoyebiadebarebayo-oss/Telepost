
import os

from dotenv import load_dotenv
from cryptography.fernet import Fernet, InvalidToken
from telethon import TelegramClient
from telethon.sessions import StringSession


# ==========================================
# LOAD PRIVATE TELEGRAM SETTINGS
# ==========================================

load_dotenv()


# ==========================================
# CUSTOM TELEGRAM ERRORS
# ==========================================

class TelegramConfigurationError(Exception):
    """Raised when Telegram configuration is invalid."""


class TelegramSessionError(Exception):
    """Raised when Telegram session data cannot be processed."""


# ==========================================
# READ TELEGRAM CONFIGURATION
# ==========================================

def get_telegram_config():
    """Read and validate private Telegram API credentials."""

    api_id_value = os.getenv("TELEGRAM_API_ID", "").strip()
    api_hash = os.getenv("TELEGRAM_API_HASH", "").strip()

    if not api_id_value.isdigit() or int(api_id_value) <= 0:
        raise TelegramConfigurationError(
            "A valid Telegram API ID is required."
        )

    if (
        len(api_hash) != 32
        or not all(character in "0123456789abcdefABCDEF"
                   for character in api_hash)
    ):
        raise TelegramConfigurationError(
            "A valid Telegram API Hash is required."
        )

    return int(api_id_value), api_hash


# ==========================================
# LOAD SESSION ENCRYPTION
# ==========================================

def get_session_cipher():
    """Create a Fernet cipher using the private encryption key."""

    encryption_key = os.getenv(
        "TELEGRAM_SESSION_ENCRYPTION_KEY", ""
    ).strip()

    if not encryption_key:
        raise TelegramConfigurationError(
            "Telegram session encryption key is missing."
        )

    try:
        return Fernet(encryption_key.encode("ascii"))

    except (ValueError, UnicodeEncodeError) as error:
        raise TelegramConfigurationError(
            "Telegram session encryption key is invalid."
        ) from error


# ==========================================
# ENCRYPT TELEGRAM SESSION
# ==========================================

def encrypt_session_string(session_string):
    """Encrypt a Telegram StringSession before database storage."""

    if not isinstance(session_string, str) or not session_string:
        raise TelegramSessionError(
            "A valid Telegram session string is required."
        )

    try:
        cipher = get_session_cipher()

        return cipher.encrypt(
            session_string.encode("utf-8")
        )

    except TelegramConfigurationError:
        raise

    except Exception as error:
        raise TelegramSessionError(
            "Could not encrypt the Telegram session."
        ) from error


# ==========================================
# DECRYPT TELEGRAM SESSION
# ==========================================

def decrypt_session_string(encrypted_session):
    """Decrypt a stored Telegram session."""

    if not encrypted_session:
        raise TelegramSessionError(
            "No encrypted Telegram session was supplied."
        )

    try:
        cipher = get_session_cipher()

        decrypted = cipher.decrypt(
            bytes(encrypted_session)
        )

        return decrypted.decode("utf-8")

    except InvalidToken as error:
        raise TelegramSessionError(
            "Telegram session could not be decrypted. "
            "Check the encryption key."
        ) from error

    except TelegramConfigurationError:
        raise

    except Exception as error:
        raise TelegramSessionError(
            "Could not process the Telegram session."
        ) from error


# ==========================================
# CREATE TELEGRAM CLIENT
# ==========================================

def create_telegram_client(encrypted_session=None):
    """
    Create a Telethon client.

    Existing sessions are decrypted in memory.
    New accounts start with an empty StringSession.
    """

    api_id, api_hash = get_telegram_config()

    if encrypted_session is None:
        session = StringSession()

    else:
        session_string = decrypt_session_string(
            encrypted_session
        )

        session = StringSession(session_string)

    return TelegramClient(
        session,
        api_id,
        api_hash
    )


# ==========================================
# EXPORT ENCRYPTED CLIENT SESSION
# ==========================================

def export_encrypted_session(client):
    """Export and encrypt an existing Telethon client session."""

    try:
        session_string = client.session.save()

        if not session_string:
            raise TelegramSessionError(
                "The Telegram client has no saved session."
            )

        return encrypt_session_string(session_string)

    except TelegramSessionError:
        raise

    except Exception as error:
        raise TelegramSessionError(
            "Could not export the Telegram session."
        ) from error
