
import os
import sqlite3
import tempfile

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import telegram_scheduling_service as service


# ==========================================
# CREATE A SEPARATE TEST DATABASE
# ==========================================

fd, test_database = tempfile.mkstemp(
    prefix="telepost_cancellation_test_",
    suffix=".db"
)
os.close(fd)


def test_get_db_connection():
    connection = sqlite3.connect(test_database)
    connection.row_factory = sqlite3.Row
    return connection


# ==========================================
# FAKE TELEGRAM CLIENT
# ==========================================

class FakeTelegramClient:

    def __init__(self):
        self.connected = False
        self.cancellation_called = False
        self.cancelled_message_ids = []

    async def connect(self):
        self.connected = True

    async def is_user_authorized(self):
        return True

    async def get_me(self):
        return SimpleNamespace(id=123456)

    async def get_entity(self, destination):
        return SimpleNamespace(
            title="Sample Telegram Channel",
            username="sample_channel"
        )

    async def __call__(self, request):
        self.cancellation_called = True
        self.cancelled_message_ids = request.id
        return SimpleNamespace()

    def is_connected(self):
        return self.connected

    async def disconnect(self):
        self.connected = False


fake_client = FakeTelegramClient()


try:

    # ==========================================
    # CREATE TEST DATABASE TABLES
    # ==========================================

    connection = sqlite3.connect(test_database)

    connection.executescript("""
    CREATE TABLE scheduled_messages (
        id INTEGER PRIMARY KEY,
        customer_id INTEGER,
        telegram_account_id INTEGER,
        destination TEXT,
        telegram_message_id INTEGER,
        scheduled_at TEXT,
        status TEXT,
        updated_at TEXT
    );
    """)

    future_time = (
        datetime.now(timezone.utc)
        + timedelta(hours=2)
    ).isoformat()

    # Customer one's scheduled message

    connection.execute("""
        INSERT INTO scheduled_messages (
            id,
            customer_id,
            telegram_account_id,
            destination,
            telegram_message_id,
            scheduled_at,
            status,
            updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        701,
        401,
        501,
        "@sample_channel",
        98765,
        future_time,
        "scheduled",
        None
    ))

    # Customer two's separate scheduled message

    connection.execute("""
        INSERT INTO scheduled_messages (
            id,
            customer_id,
            telegram_account_id,
            destination,
            telegram_message_id,
            scheduled_at,
            status,
            updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        702,
        402,
        502,
        "@another_channel",
        98766,
        future_time,
        "scheduled",
        None
    ))

    connection.commit()
    connection.close()

    # ==========================================
    # REPLACE REAL DATABASE AND TELEGRAM ACCESS
    # ==========================================

    service.get_db_connection = test_get_db_connection

    service.get_customer_telegram_account = (
        lambda customer_id, account_id,
        require_current_subscription=True: {
            "id": 501,
            "customer_id": 401,
            "telegram_user_id": "123456",
            "account_name": "Sample Telegram Account",
            "session_ciphertext": b"fake-test-session",
            "subscription_expires_at": future_time
        }
    )

    service.create_telegram_client = (
        lambda encrypted_session: fake_client
    )

    # ==========================================
    # TEST SUCCESSFUL CANCELLATION
    # ==========================================

    result = service.cancel_telegram_message(
        customer_id=401,
        scheduled_message_id=701
    )

    connection = test_get_db_connection()

    cancelled_message = connection.execute(
        """
        SELECT status, updated_at
        FROM scheduled_messages
        WHERE id = ?
        """,
        (701,)
    ).fetchone()

    connection.close()

    successful_cancellation = (
        result is True
        and cancelled_message is not None
        and cancelled_message["status"] == "cancelled"
    )

    # ==========================================
    # TEST CUSTOMER PRIVACY
    # ==========================================

    privacy_protected = False

    try:

        service.cancel_telegram_message(
            customer_id=401,
            scheduled_message_id=702
        )

    except service.ScheduledMessageNotFoundError:
        privacy_protected = True

    # ==========================================
    # DISPLAY TEST RESULTS
    # ==========================================

    checks = {
        "Fake Telegram cancellation request received":
            fake_client.cancellation_called,

        "Correct Telegram message ID supplied":
            fake_client.cancelled_message_ids == [98765],

        "Cancellation returned success":
            result is True,

        "Database status changed to cancelled":
            successful_cancellation,

        "Cancellation timestamp recorded":
            cancelled_message["updated_at"] is not None,

        "Other customer's message is protected":
            privacy_protected,

        "Telegram client disconnected after cancellation":
            not fake_client.connected
    }

    print("\nTELEPOST CANCELLATION TEST\n")

    for name, passed in checks.items():
        print(
            name + ":",
            "PASS" if passed else "FAIL"
        )

    if not all(checks.values()):
        raise RuntimeError(
            "One or more cancellation tests failed."
        )

    print("\nREAL TELEGRAM CONNECTION: NONE")
    print("ORIGINAL TELEPOST DATABASE: UNTOUCHED")
    print("CANCELLATION TEST: PASSED")

except Exception as error:

    print("\nCANCELLATION TEST: FAILED")
    print("Error:", str(error))
    raise

finally:

    if os.path.exists(test_database):
        os.remove(test_database)

    print("\nTemporary test database cleaned up.")
