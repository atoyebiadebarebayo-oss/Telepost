
from datetime import datetime, timedelta

from flask import (
    Blueprint,
    render_template,
    redirect,
    url_for,
    request,
    flash,
    abort
)

from flask_login import login_required, current_user

from database.db import get_db_connection

from telegram_storage import (
    list_customer_telegram_accounts
)

from telegram_scheduling_service import (
    schedule_telegram_message,
    list_customer_scheduled_messages,
    cancel_telegram_message,
    get_telepost_timezone,
    TelegramSchedulingError,
    InvalidScheduleError,
    TelegramPermissionError,
    ScheduledMessageNotFoundError
)


telegram_schedule_bp = Blueprint(
    "telegram_schedule",
    __name__,
    url_prefix="/telegram"
)


# ==========================================
# GET ACTIVE CUSTOMER TELEGRAM ACCOUNTS
# ==========================================

def get_active_customer_accounts(customer_id):

    connection = get_db_connection()

    try:

        return connection.execute(
            """
            SELECT
                id,
                account_name,
                telegram_user_id,
                status
            FROM telegram_accounts
            WHERE customer_id = ?
              AND status = 'active'
            ORDER BY created_at DESC, id DESC
            """,
            (customer_id,)
        ).fetchall()

    finally:
        connection.close()


# ==========================================
# CUSTOMER SCHEDULING PAGE
# ==========================================

@telegram_schedule_bp.route(
    "/schedule",
    methods=["GET", "POST"]
)
@login_required
def schedule():

    if current_user.role != "customer":
        abort(403)

    customer_id = current_user.id

    accounts = get_active_customer_accounts(
        customer_id
    )

    timezone = get_telepost_timezone()

    minimum_schedule_time = (
        datetime.now(timezone)
        + timedelta(minutes=2)
    ).strftime("%Y-%m-%dT%H:%M")

    # --------------------------------------
    # PROCESS NEW SCHEDULE
    # --------------------------------------

    if request.method == "POST":

        account_id_value = request.form.get(
            "telegram_account_id", ""
        ).strip()

        destination = request.form.get(
            "destination", ""
        ).strip()

        message_text = request.form.get(
            "message_text", ""
        )

        scheduled_at = request.form.get(
            "scheduled_at", ""
        ).strip()

        try:

            account_id = int(account_id_value)

        except (ValueError, TypeError):

            flash(
                "Please select a valid Telegram account.",
                "error"
            )

            return redirect(
                url_for("telegram_schedule.schedule")
            )

        try:

            message_id = schedule_telegram_message(
                customer_id=customer_id,
                account_id=account_id,
                destination=destination,
                message_text=message_text,
                scheduled_at_local=scheduled_at
            )

            flash(
                f"Your Telegram message has been scheduled successfully. "
                f"Reference: #{message_id}.",
                "success"
            )

            return redirect(
                url_for("telegram_schedule.schedule")
            )

        except InvalidScheduleError as error:

            flash(str(error), "error")

        except TelegramPermissionError as error:

            flash(str(error), "error")

        except TelegramSchedulingError as error:

            flash(str(error), "error")

        except Exception:

            flash(
                "We could not schedule your message. "
                "Please check your Telegram account and try again.",
                "error"
            )

    # --------------------------------------
    # LOAD SCHEDULED MESSAGE HISTORY
    # --------------------------------------

    scheduled_messages = list_customer_scheduled_messages(
        customer_id
    )

    return render_template(
        "schedule_messages.html",
        accounts=accounts,
        scheduled_messages=scheduled_messages,
        minimum_schedule_time=minimum_schedule_time,
        timezone_name=timezone.key
    )


# ==========================================
# CANCEL SCHEDULED MESSAGE
# ==========================================

@telegram_schedule_bp.route(
    "/scheduled/<int:message_id>/cancel",
    methods=["POST"]
)
@login_required
def cancel(message_id):

    if current_user.role != "customer":
        abort(403)

    try:

        cancel_telegram_message(
            customer_id=current_user.id,
            scheduled_message_id=message_id
        )

        flash(
            "Your scheduled Telegram message has been cancelled.",
            "success"
        )

    except ScheduledMessageNotFoundError as error:

        flash(str(error), "error")

    except TelegramSchedulingError as error:

        flash(str(error), "error")

    except Exception:

        flash(
            "We could not cancel this scheduled message. "
            "Please refresh and try again.",
            "error"
        )

    return redirect(
        url_for("telegram_schedule.schedule")
    )
