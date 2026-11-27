
import sqlite3

from flask import (
    Blueprint,
    render_template,
    redirect,
    url_for,
    session,
    flash,
    request,
    abort
)

from flask_login import login_required, current_user

from database.db import get_db_connection
from payment_config import SUBSCRIPTION_PLANS, BANK_DETAILS


payment_bp = Blueprint("payment", __name__)


# ==========================================
# CHECK FOR UNAPPLIED PAYMENTS
# ==========================================

def get_outstanding_payment(connection, customer_id):

    return connection.execute(
        """
        SELECT id, status
        FROM payments
        WHERE customer_id = ?
          AND status IN ('pending', 'verified')
          AND subscription_applied_at IS NULL
        ORDER BY created_at DESC, id DESC
        LIMIT 1
        """,
        (customer_id,)
    ).fetchone()


# ==========================================
# PROCESS PAYMENT SUBMISSION
# ==========================================

def submit_payment(connection, customer_id):

    plan_key = request.form.get("plan", "").strip()

    payment_reference = request.form.get(
        "payment_reference", ""
    ).strip()

    plan = SUBSCRIPTION_PLANS.get(plan_key)

    if plan is None:
        return False, "Please select a valid subscription plan."

    if not payment_reference or len(payment_reference) > 100:
        return False, "Enter a valid bank transaction reference."

    try:

        # Lock the database transaction while checking
        # and inserting to reduce duplicate submissions.

        connection.execute("BEGIN IMMEDIATE")

        existing_payment = get_outstanding_payment(
            connection,
            customer_id
        )

        if existing_payment:

            connection.rollback()

            if existing_payment["status"] == "pending":
                return False, (
                    "You already have a payment awaiting verification."
                )

            return False, (
                "Your payment has been verified and is awaiting "
                "administrator approval."
            )

        connection.execute(
            """
            INSERT INTO payments (
                customer_id,
                amount_kobo,
                currency,
                payment_reference,
                payment_method,
                plan_key,
                duration_days,
                status
            )
            VALUES (
                ?, ?, 'NGN', ?,
                'bank_transfer', ?, ?, 'pending'
            )
            """,
            (
                customer_id,
                plan["amount_kobo"],
                payment_reference,
                plan_key,
                plan["duration_days"]
            )
        )

        connection.commit()

        return True, (
            "Payment details submitted successfully. "
            "Your payment is awaiting manual verification "
            "and administrator approval."
        )

    except sqlite3.IntegrityError:

        connection.rollback()

        return False, (
            "This transaction reference may already have been "
            "submitted. Please check your reference."
        )

    except Exception:

        connection.rollback()
        raise


# ==========================================
# DISPLAY PAYMENT PAGE
# ==========================================

def render_customer_payment_page(
    customer,
    is_renewal,
    endpoint
):

    connection = get_db_connection()

    try:

        outstanding_payment = get_outstanding_payment(
            connection,
            customer["id"]
        )

        payment_locked = outstanding_payment is not None

        return render_template(
            "payment.html",
            customer=customer,
            plans=SUBSCRIPTION_PLANS,
            bank=BANK_DETAILS,
            is_renewal=is_renewal,
            payment_locked=payment_locked,
            outstanding_payment=outstanding_payment,
            payment_action=url_for(endpoint)
        )

    finally:
        connection.close()


# ==========================================
# FIRST-TIME CUSTOMER PAYMENT
# ==========================================

@payment_bp.route("/payment", methods=["GET", "POST"])
def payment_page():

    customer_id = session.get("payment_customer_id")

    if not customer_id:

        flash(
            "Please verify your email before making payment.",
            "error"
        )

        return redirect(url_for("login"))

    connection = get_db_connection()

    try:

        customer = connection.execute(
            """
            SELECT id, email, status, email_verified_at
            FROM customers
            WHERE id = ?
              AND role = 'customer'
            """,
            (customer_id,)
        ).fetchone()

        if (
            customer is None
            or customer["email_verified_at"] is None
            or customer["status"] != "pending"
        ):

            session.pop("payment_customer_id", None)

            flash(
                "Your payment session is no longer available.",
                "error"
            )

            return redirect(url_for("login"))

        if request.method == "POST":

            success, message = submit_payment(
                connection,
                customer_id
            )

            if success:

                session.pop("payment_customer_id", None)

                flash(message, "success")

                return redirect(url_for("login"))

            flash(message, "error")

            return redirect(
                url_for("payment.payment_page")
            )

        return render_customer_payment_page(
            customer,
            is_renewal=False,
            endpoint="payment.payment_page"
        )

    finally:
        connection.close()


# ==========================================
# EXISTING CUSTOMER SUBSCRIPTION RENEWAL
# ==========================================

@payment_bp.route("/renewal", methods=["GET", "POST"])
@login_required
def renewal_page():

    if current_user.role != "customer":
        abort(403)

    connection = get_db_connection()

    try:

        customer = connection.execute(
            """
            SELECT
                id,
                email,
                status,
                email_verified_at,
                subscription_expires_at
            FROM customers
            WHERE id = ?
              AND role = 'customer'
            """,
            (current_user.id,)
        ).fetchone()

        if (
            customer is None
            or customer["status"] != "active"
            or customer["email_verified_at"] is None
        ):

            flash(
                "Your account cannot currently submit a renewal payment.",
                "error"
            )

            return redirect(url_for("login"))

        if request.method == "POST":

            success, message = submit_payment(
                connection,
                current_user.id
            )

            flash(
                message,
                "success" if success else "error"
            )

            return redirect(
                url_for("payment.renewal_page")
            )

        return render_customer_payment_page(
            customer,
            is_renewal=True,
            endpoint="payment.renewal_page"
        )

    finally:
        connection.close()
