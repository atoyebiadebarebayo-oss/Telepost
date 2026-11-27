
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from flask import current_app

from database.db import get_db_connection


# ==========================================
# VERIFICATION SETTINGS
# ==========================================

CODE_EXPIRY_MINUTES = 10
MAX_VERIFICATION_ATTEMPTS = 5


# ==========================================
# GENERATE A SIX-DIGIT CODE
# ==========================================

def generate_verification_code():
    """Generate a secure random six-digit code."""

    return f"{secrets.randbelow(1_000_000):06d}"


# ==========================================
# SECURELY HASH THE CODE
# ==========================================

def hash_verification_code(code):
    """Create a keyed hash of the verification code."""

    secret_key = current_app.config["SECRET_KEY"]

    return hmac.new(
        secret_key.encode("utf-8"),
        code.encode("utf-8"),
        hashlib.sha256
    ).hexdigest()


# ==========================================
# SAVE A NEW VERIFICATION CODE
# ==========================================

def create_verification_code(customer_id):
    """Create and securely save a customer's verification code."""

    code = generate_verification_code()
    code_hash = hash_verification_code(code)

    expires_at = (
        datetime.now(timezone.utc)
        + timedelta(minutes=CODE_EXPIRY_MINUTES)
    ).isoformat()

    connection = get_db_connection()

    try:
        connection.execute(
            """
            UPDATE email_verification_codes
            SET used_at = ?
            WHERE customer_id = ?
            AND used_at IS NULL
            """,
            (
                datetime.now(timezone.utc).isoformat(),
                customer_id
            )
        )

        connection.execute(
            """
            INSERT INTO email_verification_codes (
                customer_id,
                code_hash,
                expires_at
            )
            VALUES (?, ?, ?)
            """,
            (
                customer_id,
                code_hash,
                expires_at
            )
        )

        connection.commit()

        return code

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()
