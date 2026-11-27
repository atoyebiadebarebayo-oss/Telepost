
import sqlite3
from pathlib import Path


# ==========================================
# TELEPOST DATABASE CONFIGURATION
# ==========================================

BASE_DIR = Path(__file__).resolve().parent.parent
DATABASE_PATH = BASE_DIR / "database" / "telepost.db"


# ==========================================
# DATABASE CONNECTION
# ==========================================

def get_db_connection():
    """Connect to the TelePost database."""

    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")

    return connection


# ==========================================
# DATABASE MIGRATIONS
# ==========================================

def migrate_database(connection):
    """Safely add missing columns without deleting existing data."""

    customer_columns = {
        row["name"]
        for row in connection.execute(
            "PRAGMA table_info(customers)"
        ).fetchall()
    }

    customer_migrations = {
        "subscription_started_at": "TEXT",
        "subscription_expires_at": "TEXT"
    }

    for column_name, column_type in customer_migrations.items():
        if column_name not in customer_columns:
            connection.execute(
                f"ALTER TABLE customers ADD COLUMN "
                f"{column_name} {column_type}"
            )

    payment_columns = {
        row["name"]
        for row in connection.execute(
            "PRAGMA table_info(payments)"
        ).fetchall()
    }

    payment_migrations = {
        "plan_key": "TEXT",
        "duration_days": "INTEGER",
        "subscription_applied_at": "TEXT"
    }

    for column_name, column_type in payment_migrations.items():
        if column_name not in payment_columns:
            connection.execute(
                f"ALTER TABLE payments ADD COLUMN "
                f"{column_name} {column_type}"
            )

    # SCHEDULED MESSAGE MIGRATION

    scheduled_message_columns = {
        row["name"]
        for row in connection.execute(
            "PRAGMA table_info(scheduled_messages)"
        ).fetchall()
    }

    scheduled_message_migrations = {
        "published_message_id": "INTEGER"
    }

    for column_name, column_type in scheduled_message_migrations.items():
        if column_name not in scheduled_message_columns:
            connection.execute(
                f"ALTER TABLE scheduled_messages ADD COLUMN "
                f"{column_name} {column_type}"
            )


# ==========================================
# CREATE DATABASE TABLES
# ==========================================

def create_tables():
    """Create tables and safely update the database."""

    connection = get_db_connection()

    try:

        # ----------------------------------
        # CUSTOMERS TABLE
        # ----------------------------------

        connection.execute("""
            CREATE TABLE IF NOT EXISTS customers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                password_hash TEXT NOT NULL,

                role TEXT NOT NULL DEFAULT 'customer'
                    CHECK (role IN ('customer', 'admin')),

                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN (
                        'pending',
                        'active',
                        'suspended'
                    )),

                email_verified_at TEXT,
                subscription_started_at TEXT,
                subscription_expires_at TEXT,

                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # ----------------------------------
        # PAYMENTS TABLE
        # ----------------------------------

        connection.execute("""
            CREATE TABLE IF NOT EXISTS payments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                customer_id INTEGER NOT NULL,

                amount_kobo INTEGER NOT NULL
                    CHECK (amount_kobo > 0),

                currency TEXT NOT NULL DEFAULT 'NGN',

                payment_reference TEXT UNIQUE,

                payment_method TEXT NOT NULL
                    DEFAULT 'bank_transfer',

                plan_key TEXT,
                duration_days INTEGER,

                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN (
                        'pending',
                        'verified',
                        'rejected'
                    )),

                verified_at TEXT,
                subscription_applied_at TEXT,

                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (customer_id)
                    REFERENCES customers(id)
                    ON DELETE RESTRICT
            )
        """)

        # ----------------------------------
        # TELEGRAM ACCOUNTS TABLE
        # ----------------------------------

        connection.execute("""
            CREATE TABLE IF NOT EXISTS telegram_accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                customer_id INTEGER NOT NULL,
                account_name TEXT NOT NULL,
                telegram_user_id TEXT NOT NULL,
                session_ciphertext BLOB,

                status TEXT NOT NULL DEFAULT 'active'
                    CHECK (status IN (
                        'active',
                        'disconnected',
                        'suspended'
                    )),

                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                UNIQUE(customer_id, telegram_user_id),

                FOREIGN KEY (customer_id)
                    REFERENCES customers(id)
                    ON DELETE RESTRICT
            )
        """)

        # ----------------------------------
        # EMAIL VERIFICATION CODES TABLE
        # ----------------------------------

        connection.execute("""
            CREATE TABLE IF NOT EXISTS email_verification_codes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                customer_id INTEGER NOT NULL,
                code_hash TEXT NOT NULL,
                expires_at TEXT NOT NULL,

                attempts INTEGER NOT NULL DEFAULT 0
                    CHECK (attempts BETWEEN 0 AND 5),

                used_at TEXT,

                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (customer_id)
                    REFERENCES customers(id)
                    ON DELETE CASCADE
            )
        """)

        # ----------------------------------
        # TELEGRAM LOGIN CHALLENGES
        # ----------------------------------

        connection.execute("""
            CREATE TABLE IF NOT EXISTS telegram_login_challenges (
                id INTEGER PRIMARY KEY AUTOINCREMENT,

                customer_id INTEGER NOT NULL UNIQUE,

                challenge_ciphertext BLOB NOT NULL,

                status TEXT NOT NULL
                    CHECK (status IN (
                        'awaiting_code',
                        'awaiting_password'
                    )),

                attempts INTEGER NOT NULL DEFAULT 0
                    CHECK (attempts BETWEEN 0 AND 5),

                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,

                FOREIGN KEY (customer_id)
                    REFERENCES customers(id)
                    ON DELETE CASCADE
            )
        """)

        # ----------------------------------
        # SUBSCRIPTION REMINDERS
        # ----------------------------------

        connection.execute("""
            CREATE TABLE IF NOT EXISTS subscription_reminders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,

                customer_id INTEGER NOT NULL,

                subscription_expires_at TEXT NOT NULL,

                reminder_type TEXT NOT NULL DEFAULT 'one_day'
                    CHECK (reminder_type IN ('one_day')),

                sent_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                UNIQUE (
                    customer_id,
                    subscription_expires_at,
                    reminder_type
                ),

                FOREIGN KEY (customer_id)
                    REFERENCES customers(id)
                    ON DELETE RESTRICT
            )
        """)

        # ----------------------------------
        # SCHEDULED TELEGRAM MESSAGES
        # ----------------------------------

        connection.execute("""
            CREATE TABLE IF NOT EXISTS scheduled_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,

                customer_id INTEGER NOT NULL,

                telegram_account_id INTEGER NOT NULL,

                destination TEXT NOT NULL,

                destination_name TEXT,

                message_text TEXT NOT NULL
                    CHECK (
                        length(trim(message_text)) BETWEEN 1 AND 4096
                    ),

                scheduled_at TEXT NOT NULL,

                telegram_message_id INTEGER,

                status TEXT NOT NULL DEFAULT 'scheduled'
                    CHECK (status IN (
                        'scheduled',
                        'cancelled',
                        'sent',
                        'failed'
                    )),

                error_message TEXT,

                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                sent_at TEXT,

                FOREIGN KEY (customer_id)
                    REFERENCES customers(id)
                    ON DELETE RESTRICT,

                FOREIGN KEY (telegram_account_id)
                    REFERENCES telegram_accounts(id)
                    ON DELETE RESTRICT
            )
        """)

        # ----------------------------------
        # DATABASE MIGRATIONS
        # ----------------------------------

        migrate_database(connection)

        # ----------------------------------
        # DATABASE INDEXES
        # ----------------------------------

        connection.execute("""
            CREATE INDEX IF NOT EXISTS
            idx_email_verification_customer
            ON email_verification_codes(customer_id)
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS
            idx_payments_customer_status
            ON payments(customer_id, status)
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS
            idx_subscription_reminders_customer
            ON subscription_reminders(customer_id)
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS
            idx_telegram_challenges_expiry
            ON telegram_login_challenges(expires_at)
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS
            idx_scheduled_messages_customer
            ON scheduled_messages(customer_id, status)
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS
            idx_scheduled_messages_due
            ON scheduled_messages(scheduled_at, status)
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS
            idx_scheduled_messages_account
            ON scheduled_messages(telegram_account_id)
        """)

        # ----------------------------------
        # VERIFY SCHEDULED ACCOUNT OWNERSHIP
        # ----------------------------------

        connection.execute("""
            CREATE TRIGGER IF NOT EXISTS
            enforce_scheduled_account_owner

            BEFORE INSERT ON scheduled_messages

            WHEN NOT EXISTS (
                SELECT 1
                FROM telegram_accounts
                WHERE id = NEW.telegram_account_id
                  AND customer_id = NEW.customer_id
                  AND status = 'active'
            )

            BEGIN
                SELECT RAISE(
                    ABORT,
                    'The Telegram account does not belong to this customer or is not active.'
                );
            END;
        """)

        connection.execute("""
            CREATE TRIGGER IF NOT EXISTS
            enforce_scheduled_account_owner_update

            BEFORE UPDATE OF customer_id, telegram_account_id
            ON scheduled_messages

            WHEN NOT EXISTS (
                SELECT 1
                FROM telegram_accounts
                WHERE id = NEW.telegram_account_id
                  AND customer_id = NEW.customer_id
                  AND status = 'active'
            )

            BEGIN
                SELECT RAISE(
                    ABORT,
                    'The Telegram account does not belong to this customer or is not active.'
                );
            END;
        """)

        # ----------------------------------
        # LIMIT EACH CUSTOMER TO 3 ACCOUNTS
        # ----------------------------------

        connection.execute("""
            CREATE TRIGGER IF NOT EXISTS
            limit_telegram_accounts_per_customer

            BEFORE INSERT ON telegram_accounts

            WHEN (
                SELECT COUNT(*)
                FROM telegram_accounts
                WHERE customer_id = NEW.customer_id
            ) >= 3

            BEGIN
                SELECT RAISE(
                    ABORT,
                    'A customer can connect a maximum of 3 Telegram accounts.'
                );
            END;
        """)

        # ----------------------------------
        # ENFORCE ACCOUNT LIMIT ON UPDATE
        # ----------------------------------

        connection.execute("""
            CREATE TRIGGER IF NOT EXISTS
            limit_telegram_accounts_on_update

            BEFORE UPDATE OF customer_id ON telegram_accounts

            WHEN NEW.customer_id != OLD.customer_id
            AND (
                SELECT COUNT(*)
                FROM telegram_accounts
                WHERE customer_id = NEW.customer_id
            ) >= 3

            BEGIN
                SELECT RAISE(
                    ABORT,
                    'A customer can connect a maximum of 3 Telegram accounts.'
                );
            END;
        """)

        connection.commit()

        print("TelePost database tables created successfully!")
        print("Database migrations completed successfully!")

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()


# ==========================================
# RUN DATABASE SETUP
# ==========================================

if __name__ == "__main__":
    create_tables()
