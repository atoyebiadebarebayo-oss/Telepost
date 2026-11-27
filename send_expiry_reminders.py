
import sys
from datetime import datetime, timedelta, timezone

from flask_mail import Message

from app import app
from email_service import mail
from database.db import get_db_connection


def send_expiry_reminders(dry_run=True):
    """Find customers whose subscriptions expire tomorrow."""

    tomorrow = (
        datetime.now(timezone.utc) + timedelta(days=1)
    ).date()

    connection = get_db_connection()

    checked = 0
    due = 0
    sent = 0
    skipped = 0

    try:
        customers = connection.execute(
            """
            SELECT id, email, subscription_expires_at
            FROM customers
            WHERE status = 'active'
              AND role = 'customer'
              AND subscription_expires_at IS NOT NULL
            """
        ).fetchall()

        checked = len(customers)

        for customer in customers:
            email = customer["email"]
            customer_id = customer["id"]
            expiry_text = customer["subscription_expires_at"]

            try:
                expiry = datetime.fromisoformat(
                    expiry_text.replace("Z", "+00:00")
                )

                if expiry.tzinfo is None:
                    print(f"Skipped {email}: expiry has no timezone.")
                    skipped += 1
                    continue

                expiry_date = expiry.astimezone(
                    timezone.utc
                ).date()

            except (ValueError, AttributeError):
                print(f"Skipped {email}: invalid expiry date.")
                skipped += 1
                continue

            if expiry_date != tomorrow:
                continue

            due += 1

            already_sent = connection.execute(
                """
                SELECT id
                FROM subscription_reminders
                WHERE customer_id = ?
                  AND subscription_expires_at = ?
                  AND reminder_type = 'one_day'
                """,
                (customer_id, expiry_text)
            ).fetchone()

            if already_sent:
                print(f"Already reminded: {email}")
                skipped += 1
                continue

            if dry_run:
                print(f"TEST MODE: Reminder would be sent to {email}")
                continue

            message = Message(
                subject="Reminder: Your TelePost Subscription Expires Tomorrow",
                recipients=[email]
            )

            message.body = """
Hello,

This is a friendly reminder that your TelePost subscription
expires tomorrow.

To avoid interruption to your service, please renew your
subscription before the expiration date.

Our available subscription plans are:

- Monthly Plan: NGN 10,000 for 30 days.
- Three-Month Plan: NGN 27,000 for 90 days.

Thank you for choosing TelePost. We appreciate your
continued support.

Best regards,
The TelePost Team
"""

            try:
                mail.send(message)

                connection.execute(
                    """
                    INSERT INTO subscription_reminders (
                        customer_id,
                        subscription_expires_at,
                        reminder_type
                    )
                    VALUES (?, ?, 'one_day')
                    """,
                    (customer_id, expiry_text)
                )

                connection.commit()
                sent += 1

                print(f"Reminder successfully sent to {email}")

            except Exception as error:
                connection.rollback()
                print(f"Could not send reminder to {email}: {error}")

    finally:
        connection.close()

    print("\nSubscription reminder check completed.")
    print(f"Customers checked: {checked}")
    print(f"Subscriptions expiring tomorrow: {due}")
    print(f"Emails sent: {sent}")
    print(f"Skipped: {skipped}")

    if dry_run:
        print("\nTEST MODE: No emails were sent.")


if __name__ == "__main__":
    with app.app_context():
        send_expiry_reminders(
            dry_run="--send" not in sys.argv
        )
