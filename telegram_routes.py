
from datetime import datetime, timedelta, timezone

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

from telegram_auth_service import (
    request_telegram_login_code,
    verify_telegram_login_code,
    verify_telegram_two_step_password,
    TelegramLoginError,
    InvalidLoginCodeError,
    ExpiredLoginCodeError,
    InvalidTwoStepPasswordError,
    TelegramRateLimitError
)

from telegram_storage import (
    save_telegram_account,
    list_customer_telegram_accounts,
    count_customer_telegram_accounts,
    disconnect_telegram_account,
    remove_telegram_account,
    TelegramAccountError,
    TelegramAccountLimitError,
    TelegramAccountAlreadyConnectedError,
    TelegramAccountNotFoundError
)


telegram_bp = Blueprint(
    "telegram",
    __name__,
    url_prefix="/telegram"
)

CHALLENGE_MINUTES = 10
MAX_LOGIN_ATTEMPTS = 5


# ==========================================
# CUSTOMER ACCESS PROTECTION
# ==========================================

def require_active_customer():

    if current_user.role != "customer":
        abort(403)

    connection = get_db_connection()

    try:

        customer = connection.execute(
            """
            SELECT id, status
            FROM customers
            WHERE id = ?
              AND role = 'customer'
            """,
            (current_user.id,)
        ).fetchone()

        if customer is None or customer["status"] != "active":
            abort(403)

    finally:
        connection.close()


# ==========================================
# DATE HELPERS
# ==========================================

def utc_now():
    return datetime.now(timezone.utc)


def parse_utc_datetime(value):

    try:
        result = datetime.fromisoformat(
            value.replace("Z", "+00:00")
        )

        if result.tzinfo is None:
            result = result.replace(tzinfo=timezone.utc)

        return result.astimezone(timezone.utc)

    except (ValueError, TypeError, AttributeError):
        return None


# ==========================================
# LOGIN CHALLENGE STORAGE
# ==========================================

def get_login_challenge(customer_id):

    connection = get_db_connection()

    try:
        return connection.execute(
            """
            SELECT
                id,
                challenge_ciphertext,
                status,
                attempts,
                created_at,
                expires_at
            FROM telegram_login_challenges
            WHERE customer_id = ?
            """,
            (customer_id,)
        ).fetchone()

    finally:
        connection.close()


def delete_login_challenge(customer_id):

    connection = get_db_connection()

    try:
        connection.execute(
            """
            DELETE FROM telegram_login_challenges
            WHERE customer_id = ?
            """,
            (customer_id,)
        )

        connection.commit()

    finally:
        connection.close()


def save_login_challenge(
    customer_id,
    encrypted_challenge,
    status
):

    now = utc_now()
    expires_at = now + timedelta(minutes=CHALLENGE_MINUTES)

    connection = get_db_connection()

    try:

        connection.execute("BEGIN IMMEDIATE")

        connection.execute(
            """
            INSERT INTO telegram_login_challenges (
                customer_id,
                challenge_ciphertext,
                status,
                attempts,
                created_at,
                expires_at
            )
            VALUES (?, ?, ?, 0, ?, ?)

            ON CONFLICT(customer_id)
            DO UPDATE SET
                challenge_ciphertext = excluded.challenge_ciphertext,
                status = excluded.status,
                attempts = 0,
                created_at = excluded.created_at,
                expires_at = excluded.expires_at
            """,
            (
                customer_id,
                encrypted_challenge,
                status,
                now.isoformat(),
                expires_at.isoformat()
            )
        )

        connection.commit()

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()


def count_failed_attempt(customer_id):

    connection = get_db_connection()

    try:

        connection.execute("BEGIN IMMEDIATE")

        challenge = connection.execute(
            """
            SELECT attempts
            FROM telegram_login_challenges
            WHERE customer_id = ?
            """,
            (customer_id,)
        ).fetchone()

        if challenge is None:
            connection.rollback()
            return MAX_LOGIN_ATTEMPTS

        attempts = challenge["attempts"] + 1

        if attempts >= MAX_LOGIN_ATTEMPTS:

            connection.execute(
                """
                DELETE FROM telegram_login_challenges
                WHERE customer_id = ?
                """,
                (customer_id,)
            )

        else:

            connection.execute(
                """
                UPDATE telegram_login_challenges
                SET attempts = ?
                WHERE customer_id = ?
                """,
                (attempts, customer_id)
            )

        connection.commit()

        return attempts

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()


# ==========================================
# CHECK CHALLENGE EXPIRY
# ==========================================

def challenge_is_expired(challenge):

    expiry = parse_utc_datetime(
        challenge["expires_at"]
    )

    return expiry is None or expiry <= utc_now()


# ==========================================
# TELEGRAM ACCOUNT DASHBOARD
# ==========================================

@telegram_bp.route("/accounts")
@login_required
def accounts():

    require_active_customer()

    customer_id = current_user.id

    accounts_list = list_customer_telegram_accounts(
        customer_id
    )

    account_count = count_customer_telegram_accounts(
        customer_id
    )

    challenge = get_login_challenge(customer_id)

    challenge_status = None
    challenge_attempts = 0

    if challenge:

        if challenge_is_expired(challenge):
            delete_login_challenge(customer_id)

        else:
            challenge_status = challenge["status"]
            challenge_attempts = challenge["attempts"]

    return render_template(
        "telegram_accounts.html",
        accounts=accounts_list,
        challenge_status=challenge_status,
        challenge_attempts=challenge_attempts,
        account_count=account_count,
        maximum_accounts=3
    )


# ==========================================
# START TELEGRAM ACCOUNT CONNECTION
# ==========================================

@telegram_bp.route("/connect", methods=["POST"])
@login_required
def connect():

    require_active_customer()

    customer_id = current_user.id

    challenge = get_login_challenge(customer_id)

    if challenge and not challenge_is_expired(challenge):

        flash(
            "You already have an active Telegram login request. "
            "Complete it or wait for it to expire.",
            "warning"
        )

        return redirect(url_for("telegram.accounts"))

    if challenge:
        delete_login_challenge(customer_id)

    if count_customer_telegram_accounts(customer_id) >= 3:

        flash(
            "You have reached your maximum of three Telegram accounts.",
            "error"
        )

        return redirect(url_for("telegram.accounts"))

    phone = request.form.get("phone", "").strip()

    try:

        encrypted_challenge = request_telegram_login_code(phone)

        save_login_challenge(
            customer_id,
            encrypted_challenge,
            "awaiting_code"
        )

        flash(
            "Telegram has processed your login-code request. "
            "Check the delivery location specified by Telegram.",
            "success"
        )

    except TelegramRateLimitError as error:

        flash(
            "Telegram has temporarily limited this request. "
            f"Please wait approximately {error.retry_after} seconds.",
            "error"
        )

    except TelegramLoginError as error:
        flash(str(error), "error")

    except Exception:
        app_error = (
            "We could not start Telegram login. "
            "Please check your configuration and try again."
        )

        flash(app_error, "error")

    return redirect(url_for("telegram.accounts"))


# ==========================================
# VERIFY TELEGRAM LOGIN CODE
# ==========================================

@telegram_bp.route("/verify-code", methods=["POST"])
@login_required
def verify_code():

    require_active_customer()

    customer_id = current_user.id
    challenge = get_login_challenge(customer_id)

    if challenge is None:

        flash(
            "No active Telegram login request was found.",
            "error"
        )

        return redirect(url_for("telegram.accounts"))

    if challenge_is_expired(challenge):

        delete_login_challenge(customer_id)

        flash(
            "Your Telegram login request has expired. "
            "Please request a new code.",
            "error"
        )

        return redirect(url_for("telegram.accounts"))

    if challenge["status"] != "awaiting_code":

        flash(
            "This login request is waiting for your two-step password.",
            "error"
        )

        return redirect(url_for("telegram.accounts"))

    code = request.form.get(
        "verification_code", ""
    ).strip()

    if not code or not code.isdigit() or len(code) > 10:

        attempts = count_failed_attempt(customer_id)

        if attempts >= MAX_LOGIN_ATTEMPTS:

            flash(
                "Too many invalid attempts. Restart Telegram login.",
                "error"
            )

        else:

            flash(
                f"Enter a valid Telegram code. "
                f"{MAX_LOGIN_ATTEMPTS - attempts} attempts remain.",
                "error"
            )

        return redirect(url_for("telegram.accounts"))

    try:

        result = verify_telegram_login_code(
            challenge["challenge_ciphertext"],
            code
        )

        if result["status"] == "awaiting_password":

            save_login_challenge(
                customer_id,
                result["challenge_ciphertext"],
                "awaiting_password"
            )

            flash(
                "Your Telegram account requires two-step verification. "
                "Enter its password to continue.",
                "warning"
            )

            return redirect(url_for("telegram.accounts"))

        if result["status"] == "authenticated":

            save_telegram_account(
                customer_id=customer_id,
                account_name=result["account_name"],
                telegram_user_id=result["telegram_user_id"],
                encrypted_session=result["encrypted_session"]
            )

            delete_login_challenge(customer_id)

            flash(
                "Telegram account connected successfully.",
                "success"
            )

            return redirect(url_for("telegram.accounts"))

        raise TelegramLoginError(
            "Telegram returned an unexpected login result."
        )

    except InvalidLoginCodeError as error:

        attempts = count_failed_attempt(customer_id)

        if attempts >= MAX_LOGIN_ATTEMPTS:

            flash(
                "You have used all five attempts. Restart Telegram login.",
                "error"
            )

        else:

            flash(
                f"{error} "
                f"{MAX_LOGIN_ATTEMPTS - attempts} attempts remain.",
                "error"
            )

    except ExpiredLoginCodeError:

        delete_login_challenge(customer_id)

        flash(
            "Your Telegram code has expired. Request a new code.",
            "error"
        )

    except TelegramRateLimitError as error:

        flash(
            "Telegram has temporarily limited this request. "
            f"Please wait approximately {error.retry_after} seconds.",
            "error"
        )

    except TelegramAccountLimitError as error:
        flash(str(error), "error")

    except TelegramAccountAlreadyConnectedError as error:
        flash(str(error), "error")

    except TelegramAccountError as error:
        flash(str(error), "error")

    except TelegramLoginError as error:
        flash(str(error), "error")

    except Exception:
        flash(
            "Telegram login could not be completed. "
            "Please try again or restart the connection process.",
            "error"
        )

    return redirect(url_for("telegram.accounts"))


# ==========================================
# VERIFY TELEGRAM TWO-STEP PASSWORD
# ==========================================

@telegram_bp.route("/verify-password", methods=["POST"])
@login_required
def verify_password():

    require_active_customer()

    customer_id = current_user.id
    challenge = get_login_challenge(customer_id)

    if challenge is None:

        flash(
            "No active Telegram login request was found.",
            "error"
        )

        return redirect(url_for("telegram.accounts"))

    if challenge_is_expired(challenge):

        delete_login_challenge(customer_id)

        flash(
            "Your Telegram login request has expired. Start again.",
            "error"
        )

        return redirect(url_for("telegram.accounts"))

    if challenge["status"] != "awaiting_password":

        flash(
            "Your Telegram login has not reached the password stage.",
            "error"
        )

        return redirect(url_for("telegram.accounts"))

    password = request.form.get("telegram_password", "")

    if not password:

        flash(
            "Enter your Telegram two-step verification password.",
            "error"
        )

        return redirect(url_for("telegram.accounts"))

    try:

        result = verify_telegram_two_step_password(
            challenge["challenge_ciphertext"],
            password
        )

        if result["status"] != "authenticated":
            raise TelegramLoginError(
                "Telegram authentication was not completed."
            )

        save_telegram_account(
            customer_id=customer_id,
            account_name=result["account_name"],
            telegram_user_id=result["telegram_user_id"],
            encrypted_session=result["encrypted_session"]
        )

        delete_login_challenge(customer_id)

        flash(
            "Telegram account connected successfully.",
            "success"
        )

        return redirect(url_for("telegram.accounts"))

    except InvalidTwoStepPasswordError as error:

        attempts = count_failed_attempt(customer_id)

        if attempts >= MAX_LOGIN_ATTEMPTS:

            flash(
                "You have used all five attempts. Restart Telegram login.",
                "error"
            )

        else:

            flash(
                f"{error} "
                f"{MAX_LOGIN_ATTEMPTS - attempts} attempts remain.",
                "error"
            )

    except TelegramRateLimitError as error:

        flash(
            "Telegram has temporarily limited this request. "
            f"Please wait approximately {error.retry_after} seconds.",
            "error"
        )

    except TelegramAccountLimitError as error:
        flash(str(error), "error")

    except TelegramAccountAlreadyConnectedError as error:
        flash(str(error), "error")

    except TelegramAccountError as error:
        flash(str(error), "error")

    except TelegramLoginError as error:
        flash(str(error), "error")

    except Exception:
        flash(
            "Two-step verification could not be completed. "
            "Please try again.",
            "error"
        )

    return redirect(url_for("telegram.accounts"))


# ==========================================
# DISCONNECT TELEGRAM ACCOUNT
# ==========================================

@telegram_bp.route(
    "/accounts/<int:account_id>/disconnect",
    methods=["POST"]
)
@login_required
def disconnect(account_id):

    require_active_customer()

    try:

        disconnect_telegram_account(
            current_user.id,
            account_id
        )

        flash(
            "Telegram account disconnected from TelePost.",
            "success"
        )

    except TelegramAccountError as error:
        flash(str(error), "error")

    return redirect(url_for("telegram.accounts"))


# ==========================================
# REMOVE TELEGRAM ACCOUNT
# ==========================================

@telegram_bp.route(
    "/accounts/<int:account_id>/remove",
    methods=["POST"]
)
@login_required
def remove(account_id):

    require_active_customer()

    try:

        remove_telegram_account(
            current_user.id,
            account_id
        )

        flash(
            "Telegram account and its locally stored session were removed.",
            "success"
        )

    except TelegramAccountError as error:
        flash(str(error), "error")

    return redirect(url_for("telegram.accounts"))
