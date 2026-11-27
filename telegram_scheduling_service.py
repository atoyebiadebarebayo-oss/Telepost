
import asyncio
import os
import re

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from telethon.errors import FloodWaitError, RPCError
from telethon.tl.functions.messages import DeleteScheduledMessagesRequest

from database.db import get_db_connection
from telegram_service import create_telegram_client


# ==========================================
# SCHEDULING ERRORS
# ==========================================

class TelegramSchedulingError(Exception):
    """Base scheduling error."""


class InvalidScheduleError(TelegramSchedulingError):
    pass


class TelegramPermissionError(TelegramSchedulingError):
    pass


class ScheduledMessageNotFoundError(TelegramSchedulingError):
    pass


# ==========================================
# TIMEZONE CONFIGURATION
# ==========================================

def get_telepost_timezone():

    timezone_name = os.getenv(
        "TELEPOST_TIMEZONE",
        "Africa/Lagos"
    ).strip()

    try:
        return ZoneInfo(timezone_name)

    except (ZoneInfoNotFoundError, ValueError) as error:

        raise TelegramSchedulingError(
            "TelePost timezone configuration is invalid."
        ) from error


# ==========================================
# VALIDATE DESTINATION
# ==========================================

def validate_destination(destination):

    destination = str(destination).strip()

    if destination.startswith("@"):
        destination = destination[1:]

    if not re.fullmatch(
        r"[A-Za-z0-9_]{5,32}",
        destination
    ):
        raise InvalidScheduleError(
            "Enter a valid public Telegram username."
        )

    return "@" + destination


# ==========================================
# VALIDATE MESSAGE
# ==========================================

def validate_message(message):

    if not isinstance(message, str):
        raise InvalidScheduleError(
            "Message content must be text."
        )

    message = message.strip()

    if not message:
        raise InvalidScheduleError(
            "Your Telegram message cannot be empty."
        )

    if len(message) > 4096:
        raise InvalidScheduleError(
            "Telegram text messages cannot exceed 4096 characters."
        )

    return message


# ==========================================
# DATETIME HELPERS
# ==========================================

def parse_utc_datetime(value):

    if not value:
        return None

    try:

        result = datetime.fromisoformat(
            value.replace("Z", "+00:00")
        )

        if result.tzinfo is None:
            result = result.replace(
                tzinfo=timezone.utc
            )

        return result.astimezone(timezone.utc)

    except (ValueError, TypeError, AttributeError):
        return None


def parse_schedule_datetime(value):

    try:

        local_datetime = datetime.strptime(
            value.strip(),
            "%Y-%m-%dT%H:%M"
        )

        local_datetime = local_datetime.replace(
            tzinfo=get_telepost_timezone()
        )

        scheduled_utc = local_datetime.astimezone(
            timezone.utc
        )

    except (
        ValueError,
        TypeError,
        AttributeError
    ) as error:

        raise InvalidScheduleError(
            "Enter a valid future publication date and time."
        ) from error

    minimum_time = (
        datetime.now(timezone.utc)
        + timedelta(minutes=1)
    )

    if scheduled_utc < minimum_time:

        raise InvalidScheduleError(
            "Choose a publication time at least one minute ahead."
        )

    return scheduled_utc


# ==========================================
# VERIFY CUSTOMER AND TELEGRAM ACCOUNT
# ==========================================

def get_customer_telegram_account(
    customer_id,
    account_id,
    require_current_subscription=True
):

    connection = get_db_connection()

    try:

        account = connection.execute(
            """
            SELECT
                t.id,
                t.customer_id,
                t.telegram_user_id,
                t.account_name,
                t.session_ciphertext,
                t.status AS telegram_status,

                c.status AS customer_status,
                c.subscription_expires_at

            FROM telegram_accounts t

            INNER JOIN customers c
                ON c.id = t.customer_id

            WHERE t.id = ?
              AND t.customer_id = ?
              AND t.status IN ('active', 'disconnected')
              AND c.role = 'customer'
              AND c.status = 'active'
            """,
            (account_id, customer_id)
        ).fetchone()

        if account is None:

            raise TelegramSchedulingError(
                "The selected Telegram account is unavailable."
            )

        if not account["session_ciphertext"]:

            raise TelegramSchedulingError(
                "The Telegram account has no saved session."
            )

        expiry = parse_utc_datetime(
            account["subscription_expires_at"]
        )

        if require_current_subscription:

            if expiry is None:

                raise TelegramSchedulingError(
                    "Your subscription has no valid expiry date."
                )

            if expiry <= datetime.now(timezone.utc):

                raise TelegramSchedulingError(
                    "Your subscription has expired. "
                    "Please renew your TelePost plan."
                )

            if account["telegram_status"] != "active":

                raise TelegramSchedulingError(
                    "Reconnect your Telegram account before scheduling."
                )

        return account

    finally:
        connection.close()


# ==========================================
# RUN TELEGRAM OPERATION
# ==========================================

def run_telegram_operation(coroutine):

    try:

        asyncio.get_running_loop()

    except RuntimeError:

        return asyncio.run(coroutine)

    raise TelegramSchedulingError(
        "Telegram scheduling cannot run inside an active event loop."
    )


# ==========================================
# SCHEDULE MESSAGE ON TELEGRAM SERVERS
# ==========================================

async def _schedule_message(
    customer_id,
    account_id,
    destination,
    message_text,
    scheduled_at
):

    account = get_customer_telegram_account(
        customer_id,
        account_id,
        require_current_subscription=True
    )

    expiry = parse_utc_datetime(
        account["subscription_expires_at"]
    )

    if expiry is None or scheduled_at >= expiry:

        raise InvalidScheduleError(
            "Your scheduled publication must be before "
            "your subscription expiry date."
        )

    client = create_telegram_client(
        account["session_ciphertext"]
    )

    scheduled_message = None
    entity = None

    try:

        await client.connect()

        if not await client.is_user_authorized():

            raise TelegramSchedulingError(
                "This Telegram account is no longer authorised. "
                "Reconnect it before scheduling."
            )

        me = await client.get_me()

        if str(me.id) != str(account["telegram_user_id"]):

            raise TelegramSchedulingError(
                "Telegram account identity verification failed."
            )

        entity = await client.get_entity(destination)

        scheduled_message = await client.send_message(
            entity,
            message_text,
            schedule=scheduled_at
        )

        if not scheduled_message or not scheduled_message.id:

            raise TelegramSchedulingError(
                "Telegram did not confirm the scheduled message."
            )

        connection = get_db_connection()

        try:

            connection.execute("BEGIN IMMEDIATE")

            current_account = connection.execute(
                """
                SELECT id
                FROM telegram_accounts
                WHERE id = ?
                  AND customer_id = ?
                  AND status = 'active'
                """,
                (account_id, customer_id)
            ).fetchone()

            if current_account is None:

                raise TelegramSchedulingError(
                    "The Telegram account is no longer active."
                )

            customer = connection.execute(
                """
                SELECT subscription_expires_at
                FROM customers
                WHERE id = ?
                  AND role = 'customer'
                  AND status = 'active'
                """,
                (customer_id,)
            ).fetchone()

            current_expiry = (
                parse_utc_datetime(
                    customer["subscription_expires_at"]
                )
                if customer else None
            )

            now = datetime.now(timezone.utc)

            if current_expiry is None or current_expiry <= now:

                raise TelegramSchedulingError(
                    "Your subscription has expired."
                )

            if scheduled_at >= current_expiry:

                raise TelegramSchedulingError(
                    "The scheduled time is beyond your subscription expiry."
                )

            cursor = connection.execute(
                """
                INSERT INTO scheduled_messages (
                    customer_id,
                    telegram_account_id,
                    destination,
                    destination_name,
                    message_text,
                    scheduled_at,
                    telegram_message_id,
                    status
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 'scheduled')
                """,
                (
                    customer_id,
                    account_id,
                    destination,
                    getattr(entity, "title", None)
                    or getattr(entity, "username", None)
                    or destination,
                    message_text,
                    scheduled_at.isoformat(),
                    scheduled_message.id
                )
            )

            connection.commit()

            return cursor.lastrowid

        except Exception as error:

            connection.rollback()

            # Cancel Telegram's server-side schedule if
            # the corresponding local record could not be saved.

            try:

                await client(
                    DeleteScheduledMessagesRequest(
                        peer=entity,
                        id=[scheduled_message.id]
                    )
                )

            except Exception as cancel_error:

                raise TelegramSchedulingError(
                    "The local record failed and cancellation could "
                    "not be confirmed. Check Telegram's scheduled "
                    "messages before attempting another submission."
                ) from cancel_error

            raise error

        finally:
            connection.close()

    except FloodWaitError as error:

        raise TelegramSchedulingError(
            f"Telegram requests a waiting period of "
            f"approximately {error.seconds} seconds."
        ) from error

    except RPCError as error:

        raise TelegramPermissionError(
            "Telegram could not schedule this message. "
            "Check the destination and your publishing permissions."
        ) from error

    finally:

        if client.is_connected():
            await client.disconnect()


# ==========================================
# PUBLIC SCHEDULING FUNCTION
# ==========================================

def schedule_telegram_message(
    customer_id,
    account_id,
    destination,
    message_text,
    scheduled_at_local
):

    destination = validate_destination(destination)

    message_text = validate_message(
        message_text
    )

    scheduled_at = parse_schedule_datetime(
        scheduled_at_local
    )

    return run_telegram_operation(
        _schedule_message(
            customer_id,
            account_id,
            destination,
            message_text,
            scheduled_at
        )
    )


# ==========================================
# LIST CUSTOMER SCHEDULED MESSAGES
# ==========================================

def list_customer_scheduled_messages(customer_id):

    connection = get_db_connection()

    try:

        return connection.execute(
            """
            SELECT
                s.id,
                s.telegram_account_id,
                s.destination,
                s.destination_name,
                s.message_text,
                s.scheduled_at,
                s.telegram_message_id,
                s.status,
                s.error_message,
                s.created_at,

                t.account_name

            FROM scheduled_messages s

            INNER JOIN telegram_accounts t
                ON t.id = s.telegram_account_id

            WHERE s.customer_id = ?

            ORDER BY s.scheduled_at DESC, s.id DESC
            """,
            (customer_id,)
        ).fetchall()

    finally:
        connection.close()


# ==========================================
# CANCEL TELEGRAM SERVER-SIDE SCHEDULE
# ==========================================

async def _cancel_telegram_message(
    customer_id,
    scheduled_message_id
):

    connection = get_db_connection()

    try:

        message = connection.execute(
            """
            SELECT
                id,
                telegram_account_id,
                destination,
                telegram_message_id,
                scheduled_at,
                status

            FROM scheduled_messages

            WHERE id = ?
              AND customer_id = ?
            """,
            (
                scheduled_message_id,
                customer_id
            )
        ).fetchone()

    finally:
        connection.close()

    if message is None or message["status"] != "scheduled":

        raise ScheduledMessageNotFoundError(
            "Scheduled message not found or already processed."
        )

    scheduled_at = parse_utc_datetime(
        message["scheduled_at"]
    )

    if scheduled_at is None or scheduled_at <= datetime.now(timezone.utc):

        raise ScheduledMessageNotFoundError(
            "The scheduled publication time has arrived. "
            "This message can no longer be cancelled through TelePost."
        )

    # Cancellation remains available after subscription expiry,
    # so customers can remove future posts from Telegram's queue.

    account = get_customer_telegram_account(
        customer_id,
        message["telegram_account_id"],
        require_current_subscription=False
    )

    client = create_telegram_client(
        account["session_ciphertext"]
    )

    try:

        await client.connect()

        if not await client.is_user_authorized():

            raise TelegramSchedulingError(
                "Reconnect the Telegram account before cancelling."
            )

        me = await client.get_me()

        if str(me.id) != str(account["telegram_user_id"]):

            raise TelegramSchedulingError(
                "Telegram account identity verification failed."
            )

        entity = await client.get_entity(
            message["destination"]
        )

        await client(
            DeleteScheduledMessagesRequest(
                peer=entity,
                id=[message["telegram_message_id"]]
            )
        )

        connection = get_db_connection()

        try:

            cursor = connection.execute(
                """
                UPDATE scheduled_messages
                SET status = 'cancelled',
                    updated_at = ?
                WHERE id = ?
                  AND customer_id = ?
                  AND status = 'scheduled'
                """,
                (
                    datetime.now(timezone.utc).isoformat(),
                    scheduled_message_id,
                    customer_id
                )
            )

            connection.commit()

            if cursor.rowcount != 1:

                raise ScheduledMessageNotFoundError(
                    "The cancellation could not be recorded locally."
                )

            return True

        finally:
            connection.close()

    except FloodWaitError as error:

        raise TelegramSchedulingError(
            f"Telegram requires a waiting period of "
            f"approximately {error.seconds} seconds."
        ) from error

    except RPCError as error:

        raise TelegramSchedulingError(
            "Telegram could not cancel this scheduled message. "
            "It may already have been sent or removed."
        ) from error

    finally:

        if client.is_connected():
            await client.disconnect()


# ==========================================
# PUBLIC CANCELLATION FUNCTION
# ==========================================

def cancel_telegram_message(
    customer_id,
    scheduled_message_id
):

    if not isinstance(scheduled_message_id, int):

        raise ScheduledMessageNotFoundError(
            "Invalid scheduled-message ID."
        )

    return run_telegram_operation(
        _cancel_telegram_message(
            customer_id,
            scheduled_message_id
        )
    )
