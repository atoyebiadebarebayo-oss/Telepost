
import os
import sqlite3
import tempfile

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import telegram_scheduling_service as service


# --------------------------------------------------
# CREATE A SEPARATE TEMPORARY DATABASE
# --------------------------------------------------

fd, test_database = tempfile.mkstemp(
    prefix="telepost_scheduling_test_",
    suffix=".db"
)
os.close(fd)


def test_get_db_connection():
    connection = sqlite3.connect(test_database)
    connection.row_factory = sqlite3.Row
    return connection


# --------------------------------------------------
# CREATE THE MINIMUM REQUIRED TEST TABLES
# --------------------------------------------------

connection = sqlite3.connect(test_database)

connection.executescript("""
CREATE TABLE customers (
    id INTEGER PRIMARY KEY,
    role TEXT,
    status TEXT,
    subscription_expires_at TEXT
);

CREATE TABLE telegram_accounts (
    id INTEGER PRIMARY KEY,
    customer_id INTEGER,
    status TEXT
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
    status TEXT
);
""")

expiry = datetime.now(timezone.utc) + timedelta(days=30)

connection.execute(
    """
    INSERT INTO customers
    (id, role, status, subscription_expires_at)
    VALUES (?, ?, ?, ?)
    """,
    (401, "customer", "active", expiry.isoformat())
)

connection.execute(
    """
    INSERT INTO telegram_accounts
    (id, customer_id, status)
    VALUES (?, ?, ?)
    """,
    (501, 401, "active")
)

connection.commit()
connection.close()


# --------------------------------------------------
# CREATE A FAKE TELEGRAM CLIENT
# --------------------------------------------------

class FakeTelegramClient:

    def __init__(self):
        self.connected = False
        self.send_was_called = False
        self.scheduled_time = None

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

    async def send_message(
        self,
        entity,
        message_text,
        schedule=None
    ):
        self.send_was_called = True
        self.scheduled_time = schedule

        return SimpleNamespace(id=98765)

    def is_connected(self):
        return self.connected

    async def disconnect(self):
        self.connected = False


fake_client = FakeTelegramClient()


# --------------------------------------------------
# REPLACE REAL DATABASE AND TELEGRAM FUNCTIONS
# --------------------------------------------------

service.get_db_connection = test_get_db_connection

service.get_customer_telegram_account = (
    lambda customer_id, account_id,
    require_current_subscription=True: {
        "id": 501,
        "customer_id": 401,
        "telegram_user_id": "123456",
        "account_name": "Sample Telegram Account",
        "session_ciphertext": b"fake-test-session",
        "subscription_expires_at": expiry.isoformat()
    }
)

service.create_telegram_client = (
    lambda encrypted_session: fake_client
)


# --------------------------------------------------
# RUN THE SCHEDULING TEST
# --------------------------------------------------

try:

    lagos = ZoneInfo("Africa/Lagos")

    scheduled_time = (
        datetime.now(lagos) + timedelta(minutes=10)
    )

    scheduled_time_text = scheduled_time.strftime(
        "%Y-%m-%dT%H:%M"
    )

    sample_message = (
        "This is a temporary TelePost scheduling test."
    )

    result_id = service.schedule_telegram_message(
        customer_id=401,
        account_id=501,
        destination="@sample_channel",
        message_text=sample_message,
        scheduled_at_local=scheduled_time_text
    )

    connection = test_get_db_connection()

    saved_message = connection.execute(
        """
        SELECT *
        FROM scheduled_messages
        WHERE id = ?
        """,
        (result_id,)
    ).fetchone()

    connection.close()

    checks = {
        "Fake Telegram client used":
            fake_client.send_was_called,

        "Scheduled message returned an ID":
            result_id == 1,

        "Message saved in isolated database":
            saved_message is not None,

        "Correct Telegram destination saved":
            saved_message["destination"] == "@sample_channel",

        "Correct message text saved":
            saved_message["message_text"] == sample_message,

        "Telegram message ID saved":
            saved_message["telegram_message_id"] == 98765,

        "Message status saved as scheduled":
            saved_message["status"] == "scheduled",

        "Scheduled time supplied to fake Telegram":
            fake_client.scheduled_time is not None
    }

    print("\nTELEPOST ISOLATED SCHEDULING TEST\n")

    for name, passed in checks.items():
        print(
            name + ":",
            "PASS" if passed else "FAIL"
        )

    if not all(checks.values()):
        raise RuntimeError("One or more tests failed.")

    print("\nREAL TELEGRAM CONNECTION: NONE")
    print("ORIGINAL TELEPOST DATABASE: UNTOUCHED")
    print("ISOLATED SCHEDULING TEST: PASSED")

except Exception as error:

    print("\nISOLATED SCHEDULING TEST: FAILED")
    print("Error:", str(error))
    raise

finally:

    if os.path.exists(test_database):
        os.remove(test_database)

    print("\nTemporary test database cleaned up.")
