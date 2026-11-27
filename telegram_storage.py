
from database.db import get_db_connection


# ==========================================
# TELEGRAM ACCOUNT ERRORS
# ==========================================

class TelegramAccountError(Exception):
    """Base exception for Telegram account storage."""


class TelegramAccountLimitError(TelegramAccountError):
    """Raised when a customer reaches three accounts."""


class TelegramAccountAlreadyConnectedError(TelegramAccountError):
    """Raised when another customer owns the Telegram account."""


class TelegramAccountNotFoundError(TelegramAccountError):
    """Raised when an account cannot be found."""


# ==========================================
# LIST CUSTOMER TELEGRAM ACCOUNTS
# ==========================================

def list_customer_telegram_accounts(customer_id):
    """Return Telegram account information without session secrets."""

    connection = get_db_connection()

    try:
        return connection.execute(
            """
            SELECT
                id,
                account_name,
                telegram_user_id,
                status,
                created_at
            FROM telegram_accounts
            WHERE customer_id = ?
            ORDER BY created_at DESC, id DESC
            """,
            (customer_id,)
        ).fetchall()

    finally:
        connection.close()


# ==========================================
# COUNT CUSTOMER TELEGRAM ACCOUNTS
# ==========================================

def count_customer_telegram_accounts(customer_id):
    """Count all accounts belonging to a customer."""

    connection = get_db_connection()

    try:
        return connection.execute(
            """
            SELECT COUNT(*) AS total
            FROM telegram_accounts
            WHERE customer_id = ?
            """,
            (customer_id,)
        ).fetchone()["total"]

    finally:
        connection.close()


# ==========================================
# SAVE TELEGRAM ACCOUNT
# ==========================================

def save_telegram_account(
    customer_id,
    account_name,
    telegram_user_id,
    encrypted_session
):
    """Save an encrypted Telegram session securely."""

    account_name = str(account_name).strip()
    telegram_user_id = str(telegram_user_id).strip()

    if not account_name or len(account_name) > 100:
        raise TelegramAccountError(
            "A valid Telegram account name is required."
        )

    if not telegram_user_id or not telegram_user_id.isdigit():
        raise TelegramAccountError(
            "A valid Telegram user ID is required."
        )

    if not isinstance(encrypted_session, bytes):
        raise TelegramAccountError(
            "An encrypted Telegram session is required."
        )

    if not encrypted_session:
        raise TelegramAccountError(
            "The encrypted Telegram session is empty."
        )

    connection = get_db_connection()

    try:

        # Lock the database while checking account ownership
        # and enforcing the three-account limit.

        connection.execute("BEGIN IMMEDIATE")

        customer = connection.execute(
            """
            SELECT id
            FROM customers
            WHERE id = ?
              AND role = 'customer'
              AND status = 'active'
            """,
            (customer_id,)
        ).fetchone()

        if customer is None:
            raise TelegramAccountError(
                "The customer account is not active."
            )

        existing = connection.execute(
            """
            SELECT id, customer_id
            FROM telegram_accounts
            WHERE telegram_user_id = ?
            """,
            (telegram_user_id,)
        ).fetchone()

        if existing is not None:

            if existing["customer_id"] != customer_id:
                raise TelegramAccountAlreadyConnectedError(
                    "This Telegram account is already connected "
                    "to another TelePost customer."
                )

            # Update an account already owned by this customer.

            connection.execute(
                """
                UPDATE telegram_accounts

                SET account_name = ?,
                    session_ciphertext = ?,
                    status = 'active'

                WHERE id = ?
                  AND customer_id = ?
                """,
                (
                    account_name,
                    encrypted_session,
                    existing["id"],
                    customer_id
                )
            )

            connection.commit()

            return existing["id"]

        # Count all existing accounts.
        # Disconnected accounts also occupy a slot.

        account_count = connection.execute(
            """
            SELECT COUNT(*) AS total
            FROM telegram_accounts
            WHERE customer_id = ?
            """,
            (customer_id,)
        ).fetchone()["total"]

        if account_count >= 3:
            raise TelegramAccountLimitError(
                "You can connect a maximum of three Telegram accounts."
            )

        cursor = connection.execute(
            """
            INSERT INTO telegram_accounts (
                customer_id,
                account_name,
                telegram_user_id,
                session_ciphertext,
                status
            )
            VALUES (?, ?, ?, ?, 'active')
            """,
            (
                customer_id,
                account_name,
                telegram_user_id,
                encrypted_session
            )
        )

        connection.commit()

        return cursor.lastrowid

    except Exception:

        connection.rollback()
        raise

    finally:
        connection.close()


# ==========================================
# RETRIEVE ENCRYPTED CUSTOMER SESSION
# ==========================================

def get_encrypted_telegram_session(
    customer_id,
    account_id
):
    """Retrieve a session belonging to the specified customer."""

    connection = get_db_connection()

    try:

        account = connection.execute(
            """
            SELECT
                id,
                session_ciphertext,
                status
            FROM telegram_accounts
            WHERE id = ?
              AND customer_id = ?
              AND status IN ('active', 'disconnected')
            """,
            (
                account_id,
                customer_id
            )
        ).fetchone()

        if account is None:
            raise TelegramAccountNotFoundError(
                "Telegram account was not found."
            )

        if not account["session_ciphertext"]:
            raise TelegramAccountError(
                "This Telegram account has no saved session."
            )

        return bytes(account["session_ciphertext"])

    finally:
        connection.close()


# ==========================================
# DISCONNECT TELEGRAM ACCOUNT
# ==========================================

def disconnect_telegram_account(
    customer_id,
    account_id
):
    """Mark a customer's Telegram account as disconnected."""

    connection = get_db_connection()

    try:

        cursor = connection.execute(
            """
            UPDATE telegram_accounts

            SET status = 'disconnected'

            WHERE id = ?
              AND customer_id = ?
              AND status = 'active'
            """,
            (
                account_id,
                customer_id
            )
        )

        connection.commit()

        if cursor.rowcount != 1:
            raise TelegramAccountNotFoundError(
                "Active Telegram account was not found."
            )

        return True

    except Exception:

        connection.rollback()
        raise

    finally:
        connection.close()


# ==========================================
# REMOVE TELEGRAM ACCOUNT
# ==========================================

def remove_telegram_account(
    customer_id,
    account_id
):
    """Permanently remove a customer's stored Telegram session."""

    connection = get_db_connection()

    try:

        cursor = connection.execute(
            """
            DELETE FROM telegram_accounts
            WHERE id = ?
              AND customer_id = ?
            """,
            (
                account_id,
                customer_id
            )
        )

        connection.commit()

        if cursor.rowcount != 1:
            raise TelegramAccountNotFoundError(
                "Telegram account was not found."
            )

        return True

    except Exception:

        connection.rollback()
        raise

    finally:
        connection.close()
