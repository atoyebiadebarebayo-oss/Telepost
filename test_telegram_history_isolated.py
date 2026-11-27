
import os
import sqlite3
import tempfile

import telegram_scheduling_service as service


# ==========================================
# CREATE A SEPARATE TEMPORARY DATABASE
# ==========================================

fd, test_database = tempfile.mkstemp(
    prefix="telepost_history_test_",
    suffix=".db"
)
os.close(fd)


def test_get_db_connection():
    connection = sqlite3.connect(test_database)
    connection.row_factory = sqlite3.Row
    return connection


try:

    # ==========================================
    # CREATE ISOLATED TEST TABLES
    # ==========================================

    connection = sqlite3.connect(test_database)

    connection.executescript("""
    CREATE TABLE telegram_accounts (
        id INTEGER PRIMARY KEY,
        account_name TEXT
    );

    CREATE TABLE scheduled_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        customer_id INTEGER,
        telegram_account_id INTEGER,
        destination TEXT,
        destination_name TEXT,
        message_text TEXT,
        scheduled_at TEXT,
        telegram_message_id INTEGER,
        status TEXT,
        error_message TEXT,
        created_at TEXT
    );
    """)

    # Create two sample Telegram accounts

    connection.execute(
        "INSERT INTO telegram_accounts VALUES (?, ?)",
        (501, "Customer One Account")
    )

    connection.execute(
        "INSERT INTO telegram_accounts VALUES (?, ?)",
        (502, "Customer Two Account")
    )

    # ==========================================
    # INSERT TWO SAMPLE SCHEDULED MESSAGES
    # ==========================================

    connection.execute("""
        INSERT INTO scheduled_messages (
            customer_id,
            telegram_account_id,
            destination,
            destination_name,
            message_text,
            scheduled_at,
            telegram_message_id,
            status,
            error_message,
            created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        401,
        501,
        "@sample_channel",
        "Sample Telegram Channel",
        "Message belonging to customer one",
        "2026-11-27T10:00:00+01:00",
        98765,
        "scheduled",
        None,
        "2026-11-26T18:00:00"
    ))

    connection.execute("""
        INSERT INTO scheduled_messages (
            customer_id,
            telegram_account_id,
            destination,
            destination_name,
            message_text,
            scheduled_at,
            telegram_message_id,
            status,
            error_message,
            created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        402,
        502,
        "@another_channel",
        "Another Telegram Channel",
        "Message belonging to customer two",
        "2026-11-27T11:00:00+01:00",
        98766,
        "scheduled",
        None,
        "2026-11-26T18:01:00"
    ))

    connection.commit()
    connection.close()

    # ==========================================
    # USE ONLY THE TEMPORARY TEST DATABASE
    # ==========================================

    service.get_db_connection = test_get_db_connection

    # Retrieve customer one's history

    history = service.list_customer_scheduled_messages(401)

    # ==========================================
    # CHECK THE RESULTS
    # ==========================================

    checks = {
        "Customer one has one history record":
            len(history) == 1,

        "Correct message is displayed":
            len(history) == 1
            and history[0]["message_text"]
            == "Message belonging to customer one",

        "Correct Telegram account is displayed":
            len(history) == 1
            and history[0]["account_name"]
            == "Customer One Account",

        "Correct destination is displayed":
            len(history) == 1
            and history[0]["destination"]
            == "@sample_channel",

        "Scheduled status is displayed":
            len(history) == 1
            and history[0]["status"] == "scheduled",

        "Other customer's message is excluded":
            all(
                row["message_text"]
                != "Message belonging to customer two"
                for row in history
            )
    }

    print("\nTELEPOST HISTORY TEST\n")

    for name, passed in checks.items():
        print(
            name + ":",
            "PASS" if passed else "FAIL"
        )

    if not all(checks.values()):
        raise RuntimeError(
            "One or more history tests failed."
        )

    print("\nORIGINAL TELEPOST DATABASE: UNTOUCHED")
    print("HISTORY TEST: PASSED")

except Exception as error:

    print("\nHISTORY TEST: FAILED")
    print("Error:", str(error))
    raise

finally:

    if os.path.exists(test_database):
        os.remove(test_database)

    print("\nTemporary test database cleaned up.")
