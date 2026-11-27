
from datetime import datetime, timedelta, timezone
from functools import wraps

from flask import (
    Blueprint,
    render_template,
    redirect,
    url_for,
    flash,
    abort
)

from flask_login import login_required, current_user

from database.db import get_db_connection
from payment_config import SUBSCRIPTION_PLANS


admin_bp = Blueprint("admin", __name__)


# ==========================================
# ADMIN ACCESS PROTECTION
# ==========================================

def admin_required(route_function):

    @wraps(route_function)
    @login_required
    def decorated_function(*args, **kwargs):

        if current_user.role != "admin":
            abort(403)

        if current_user.status != "active":
            abort(403)

        return route_function(*args, **kwargs)

    return decorated_function


# ==========================================
# CHECK PAYMENT PLAN
# ==========================================

def payment_plan_is_valid(payment):

    plan = SUBSCRIPTION_PLANS.get(payment["plan_key"])

    if plan is None:
        return False

    return (
        payment["amount_kobo"] == plan["amount_kobo"]
        and payment["duration_days"] == plan["duration_days"]
        and payment["currency"] == "NGN"
        and payment["payment_method"] == "bank_transfer"
    )


# ==========================================
# CONVERT DATABASE DATE TO UTC
# ==========================================

def parse_utc_datetime(value):

    if not value:
        return None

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
# ADMIN DASHBOARD
# ==========================================

@admin_bp.route("/admin")
@admin_required
def dashboard():

    connection = get_db_connection()

    try:

        customers = connection.execute(
            """
            SELECT
                c.id,
                c.email,
                c.status,
                c.email_verified_at,
                c.created_at,
                c.subscription_started_at,
                c.subscription_expires_at,

                p.id AS outstanding_payment_id,
                p.status AS outstanding_payment_status,
                p.amount_kobo AS outstanding_payment_amount,
                p.payment_reference AS outstanding_payment_reference,
                p.plan_key AS outstanding_payment_plan,
                p.duration_days AS outstanding_payment_duration

            FROM customers c

            LEFT JOIN payments p
                ON p.id = (
                    SELECT id
                    FROM payments
                    WHERE customer_id = c.id
                      AND status IN ('pending', 'verified')
                      AND subscription_applied_at IS NULL
                    ORDER BY created_at DESC, id DESC
                    LIMIT 1
                )

            WHERE c.role = 'customer'

            ORDER BY c.created_at DESC
            """
        ).fetchall()

        total_customers = connection.execute(
            """
            SELECT COUNT(*) AS total
            FROM customers
            WHERE role = 'customer'
            """
        ).fetchone()["total"]

        pending_customers = connection.execute(
            """
            SELECT COUNT(*) AS total
            FROM customers
            WHERE role = 'customer'
              AND status = 'pending'
            """
        ).fetchone()["total"]

        active_customers = connection.execute(
            """
            SELECT COUNT(*) AS total
            FROM customers
            WHERE role = 'customer'
              AND status = 'active'
            """
        ).fetchone()["total"]

        pending_payments = connection.execute(
            """
            SELECT COUNT(*) AS total
            FROM payments
            WHERE status = 'pending'
            """
        ).fetchone()["total"]

        verified_unapplied_payments = connection.execute(
            """
            SELECT COUNT(*) AS total
            FROM payments
            WHERE status = 'verified'
              AND subscription_applied_at IS NULL
            """
        ).fetchone()["total"]

        return render_template(
            "admin_dashboard.html",
            customers=customers,
            total_customers=total_customers,
            pending_customers=pending_customers,
            active_customers=active_customers,
            pending_payments=pending_payments,
            verified_unapplied_payments=verified_unapplied_payments
        )

    finally:
        connection.close()


# ==========================================
# VERIFY CUSTOMER PAYMENT
# ==========================================

@admin_bp.route(
    "/admin/payment/<int:payment_id>/verify",
    methods=["POST"]
)
@admin_required
def verify_payment(payment_id):

    connection = get_db_connection()

    try:

        payment = connection.execute(
            """
            SELECT
                id,
                amount_kobo,
                currency,
                payment_method,
                plan_key,
                duration_days,
                status,
                subscription_applied_at
            FROM payments
            WHERE id = ?
            """,
            (payment_id,)
        ).fetchone()

        if payment is None:
            abort(404)

        if payment["status"] != "pending":

            flash(
                "Only pending payments can be verified.",
                "error"
            )

            return redirect(url_for("admin.dashboard"))

        if payment["subscription_applied_at"] is not None:

            flash(
                "This payment has already been applied.",
                "error"
            )

            return redirect(url_for("admin.dashboard"))

        if not payment_plan_is_valid(payment):

            flash(
                "Payment details do not match a valid TelePost plan.",
                "error"
            )

            return redirect(url_for("admin.dashboard"))

        # IMPORTANT:
        # Only verify after independently confirming
        # that the money has arrived in the bank account.

        verified_at = datetime.now(timezone.utc).isoformat()

        cursor = connection.execute(
            """
            UPDATE payments
            SET status = 'verified',
                verified_at = ?
            WHERE id = ?
              AND status = 'pending'
              AND subscription_applied_at IS NULL
            """,
            (verified_at, payment_id)
        )

        if cursor.rowcount != 1:

            connection.rollback()

            flash(
                "This payment could not be verified. Please refresh the dashboard.",
                "error"
            )

            return redirect(url_for("admin.dashboard"))

        connection.commit()

        flash(
            "Payment verified. The subscription is ready for approval.",
            "success"
        )

        return redirect(url_for("admin.dashboard"))

    except Exception:

        connection.rollback()
        raise

    finally:
        connection.close()


# ==========================================
# REJECT CUSTOMER PAYMENT
# ==========================================

@admin_bp.route(
    "/admin/payment/<int:payment_id>/reject",
    methods=["POST"]
)
@admin_required
def reject_payment(payment_id):

    connection = get_db_connection()

    try:

        payment = connection.execute(
            """
            SELECT id, status, subscription_applied_at
            FROM payments
            WHERE id = ?
            """,
            (payment_id,)
        ).fetchone()

        if payment is None:
            abort(404)

        if (
            payment["status"] != "pending"
            or payment["subscription_applied_at"] is not None
        ):

            flash(
                "This payment cannot be rejected.",
                "error"
            )

            return redirect(url_for("admin.dashboard"))

        connection.execute(
            """
            UPDATE payments
            SET status = 'rejected'
            WHERE id = ?
              AND status = 'pending'
              AND subscription_applied_at IS NULL
            """,
            (payment_id,)
        )

        connection.commit()

        flash(
            "Payment rejected. No subscription was activated or extended.",
            "success"
        )

        return redirect(url_for("admin.dashboard"))

    except Exception:

        connection.rollback()
        raise

    finally:
        connection.close()


# ==========================================
# APPROVE FIRST SUBSCRIPTION OR RENEWAL
# ==========================================

@admin_bp.route(
    "/admin/payment/<int:payment_id>/apply",
    methods=["POST"]
)
@admin_required
def apply_verified_payment(payment_id):

    connection = get_db_connection()

    try:

        # Start an immediate transaction to prevent
        # two administrators from applying the same payment.

        connection.execute("BEGIN IMMEDIATE")

        payment = connection.execute(
            """
            SELECT
                p.id AS payment_id,
                p.customer_id,
                p.amount_kobo,
                p.currency,
                p.payment_method,
                p.plan_key,
                p.duration_days,
                p.status AS payment_status,
                p.subscription_applied_at,

                c.status AS customer_status,
                c.email_verified_at,
                c.subscription_started_at,
                c.subscription_expires_at

            FROM payments p

            INNER JOIN customers c
                ON c.id = p.customer_id

            WHERE p.id = ?
              AND c.role = 'customer'
            """,
            (payment_id,)
        ).fetchone()

        if payment is None:

            connection.rollback()
            abort(404)

        if payment["payment_status"] != "verified":

            connection.rollback()

            flash(
                "This payment must be verified before approval.",
                "error"
            )

            return redirect(url_for("admin.dashboard"))

        if payment["subscription_applied_at"] is not None:

            connection.rollback()

            flash(
                "This payment has already been applied to a subscription.",
                "error"
            )

            return redirect(url_for("admin.dashboard"))

        if payment["customer_status"] == "suspended":

            connection.rollback()

            flash(
                "This customer is suspended. Review the account before approval.",
                "error"
            )

            return redirect(url_for("admin.dashboard"))

        if payment["customer_status"] not in ("pending", "active"):

            connection.rollback()

            flash(
                "This customer's account status does not allow approval.",
                "error"
            )

            return redirect(url_for("admin.dashboard"))

        if payment["email_verified_at"] is None:

            connection.rollback()

            flash(
                "The customer's email must be verified first.",
                "error"
            )

            return redirect(url_for("admin.dashboard"))

        if not payment_plan_is_valid(payment):

            connection.rollback()

            flash(
                "The payment does not match a valid subscription plan.",
                "error"
            )

            return redirect(url_for("admin.dashboard"))

        # ----------------------------------
        # CALCULATE SUBSCRIPTION PERIOD
        # ----------------------------------

        now = datetime.now(timezone.utc)

        existing_expiry = parse_utc_datetime(
            payment["subscription_expires_at"]
        )

        if payment["subscription_expires_at"] and existing_expiry is None:

            connection.rollback()

            flash(
                "The existing subscription date is invalid. "
                "Please review this customer before applying payment.",
                "error"
            )

            return redirect(url_for("admin.dashboard"))

        # Extend from the existing expiry if the subscription
        # is still valid. Otherwise start from the current time.

        subscription_start = now

        if existing_expiry and existing_expiry > now:
            subscription_start = existing_expiry

        new_expiry = subscription_start + timedelta(
            days=payment["duration_days"]
        )

        # ----------------------------------
        # UPDATE CUSTOMER SUBSCRIPTION
        # ----------------------------------

        customer_update = connection.execute(
            """
            UPDATE customers

            SET status = 'active',
                subscription_started_at = ?,
                subscription_expires_at = ?

            WHERE id = ?
              AND role = 'customer'
              AND status IN ('pending', 'active')
            """,
            (
                subscription_start.isoformat(),
                new_expiry.isoformat(),
                payment["customer_id"]
            )
        )

        if customer_update.rowcount != 1:

            connection.rollback()

            flash(
                "The customer's subscription could not be updated.",
                "error"
            )

            return redirect(url_for("admin.dashboard"))

        # ----------------------------------
        # MARK PAYMENT AS APPLIED
        # ----------------------------------

        payment_update = connection.execute(
            """
            UPDATE payments

            SET subscription_applied_at = ?

            WHERE id = ?
              AND status = 'verified'
              AND subscription_applied_at IS NULL
            """,
            (
                now.isoformat(),
                payment_id
            )
        )

        if payment_update.rowcount != 1:

            connection.rollback()

            flash(
                "The payment was not applied. Please refresh and try again.",
                "error"
            )

            return redirect(url_for("admin.dashboard"))

        connection.commit()

        flash(
            f"Subscription successfully approved. "
            f"{payment['duration_days']} days have been added. "
            f"New expiry: {new_expiry.strftime('%d %B %Y at %H:%M UTC')}.",
            "success"
        )

        return redirect(url_for("admin.dashboard"))

    except Exception:

        connection.rollback()
        raise

    finally:
        connection.close()
