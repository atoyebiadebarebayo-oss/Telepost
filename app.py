

import os
import sqlite3
import hmac

from datetime import datetime, timezone

from dotenv import load_dotenv

# Load private environment settings.
load_dotenv()

from flask import (
    Flask,
    render_template,
    redirect,
    url_for,
    session,
    flash,
    request
)

from flask_wtf.csrf import CSRFProtect

from flask_login import (
    LoginManager,
    login_user,
    logout_user,
    login_required,
    current_user
)

from markupsafe import escape

from werkzeug.security import (
    generate_password_hash,
    check_password_hash
)

from models.customer import Customer
from database.db import get_db_connection

from forms import (
    RegistrationForm,
    VerificationForm,
    LoginForm
)

from email_service import mail, send_verification_email

from verification_service import (
    create_verification_code,
    hash_verification_code
)

from admin_routes import admin_bp
from payment_routes import payment_bp
from telegram_routes import telegram_bp
from telegram_scheduling_routes import telegram_schedule_bp


# ==========================================
# CREATE TELEPOST APPLICATION
# ==========================================

app = Flask(__name__)


# ==========================================
# SECURITY SETTINGS
# ==========================================

app.config["SECRET_KEY"] = os.getenv("SECRET_KEY")

if not app.config["SECRET_KEY"]:
    raise RuntimeError(
        "SECRET_KEY is missing from your .env file."
    )

app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = False


# ==========================================
# GMAIL SETTINGS
# ==========================================

app.config["MAIL_SERVER"] = os.getenv("MAIL_SERVER")
app.config["MAIL_PORT"] = int(os.getenv("MAIL_PORT", "587"))

app.config["MAIL_USE_TLS"] = (
    os.getenv("MAIL_USE_TLS", "False").lower() == "true"
)

app.config["MAIL_USERNAME"] = os.getenv("MAIL_USERNAME")
app.config["MAIL_PASSWORD"] = os.getenv("MAIL_PASSWORD")

app.config["MAIL_DEFAULT_SENDER"] = os.getenv(
    "MAIL_DEFAULT_SENDER"
)

mail.init_app(app)


# ==========================================
# ENABLE CSRF PROTECTION
# ==========================================

csrf = CSRFProtect(app)


# ==========================================
# CUSTOMER LOGIN MANAGEMENT
# ==========================================

login_manager = LoginManager()
login_manager.init_app(app)

login_manager.login_view = "login"


@login_manager.user_loader
def load_user(customer_id):
    return Customer.get_by_id(customer_id)


# ==========================================
# CHECK CUSTOMER SUBSCRIPTION EXPIRY
# ==========================================

def customer_subscription_is_current(customer_id):

    connection = get_db_connection()

    try:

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

    finally:
        connection.close()

    if customer is None or not customer["subscription_expires_at"]:
        return False

    try:

        expiry = datetime.fromisoformat(
            customer["subscription_expires_at"].replace(
                "Z", "+00:00"
            )
        )

        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)

        expiry = expiry.astimezone(timezone.utc)

    except (ValueError, TypeError, AttributeError):
        return False

    return expiry > datetime.now(timezone.utc)


# ==========================================
# AUTOMATIC SUBSCRIPTION ACCESS PROTECTION
# ==========================================

@app.before_request
def enforce_customer_subscription():

    if not current_user.is_authenticated:
        return None

    if current_user.role != "customer":
        return None

    # These routes remain available to customers
    # even when their subscription has expired.

    if request.endpoint in (
        "payment.renewal_page",
        "logout",
        "static",
        "telegram_schedule.cancel"
    ):
        return None

    if not customer_subscription_is_current(current_user.id):

        return redirect(
            url_for("payment.renewal_page")
        )

    return None


# ==========================================
# REGISTER APPLICATION ROUTES
# ==========================================

app.register_blueprint(admin_bp)
app.register_blueprint(payment_bp)
app.register_blueprint(telegram_bp)
app.register_blueprint(telegram_schedule_bp)


# ==========================================
# HOMEPAGE
# ==========================================

@app.route("/")
def home():
    return render_template("index.html")


# ==========================================
# CUSTOMER REGISTRATION
# ==========================================

@app.route("/register", methods=["GET", "POST"])
def register():

    form = RegistrationForm()

    if form.validate_on_submit():

        email = form.email.data.strip().lower()

        password_hash = generate_password_hash(
            form.password.data
        )

        connection = get_db_connection()

        try:

            existing_customer = connection.execute(
                "SELECT id FROM customers WHERE email = ?",
                (email,)
            ).fetchone()

            if existing_customer:

                form.email.errors.append(
                    "This email address is already registered."
                )

                return render_template(
                    "register.html",
                    form=form
                )

            cursor = connection.execute(
                """
                INSERT INTO customers (
                    email,
                    password_hash,
                    role,
                    status
                )
                VALUES (?, ?, ?, ?)
                """,
                (
                    email,
                    password_hash,
                    "customer",
                    "pending"
                )
            )

            customer_id = cursor.lastrowid
            connection.commit()

        except sqlite3.IntegrityError:

            connection.rollback()

            form.email.errors.append(
                "This email address may already be registered."
            )

            return render_template(
                "register.html",
                form=form
            )

        finally:
            connection.close()

        try:

            code = create_verification_code(customer_id)

            email_sent = send_verification_email(
                email,
                code
            )

        except Exception as error:

            print("Registration email error:", error)
            email_sent = False

        if not email_sent:

            connection = get_db_connection()

            try:

                connection.execute(
                    "DELETE FROM customers WHERE id = ?",
                    (customer_id,)
                )

                connection.commit()

            finally:
                connection.close()

            return (
                "We could not send your verification email. "
                "Please try registering again."
            )

        session.clear()
        session["verification_customer_id"] = customer_id

        return redirect(url_for("verify_email"))

    return render_template(
        "register.html",
        form=form
    )


# ==========================================
# EMAIL VERIFICATION
# ==========================================

@app.route("/verify-email", methods=["GET", "POST"])
def verify_email():

    customer_id = session.get(
        "verification_customer_id"
    )

    if not customer_id:
        return redirect(url_for("register"))

    form = VerificationForm()
    message = None

    if form.validate_on_submit():

        connection = get_db_connection()

        try:

            verification_record = connection.execute(
                """
                SELECT *
                FROM email_verification_codes
                WHERE customer_id = ?
                  AND used_at IS NULL
                ORDER BY id DESC
                LIMIT 1
                """,
                (customer_id,)
            ).fetchone()

            if verification_record is None:

                message = (
                    "No active verification code was found. "
                    "Please register again."
                )

            else:

                now = datetime.now(timezone.utc)

                expiry = datetime.fromisoformat(
                    verification_record["expires_at"]
                )

                if expiry.tzinfo is None:
                    expiry = expiry.replace(tzinfo=timezone.utc)

                if expiry <= now:

                    connection.execute(
                        """
                        UPDATE email_verification_codes
                        SET used_at = ?
                        WHERE id = ?
                        """,
                        (
                            now.isoformat(),
                            verification_record["id"]
                        )
                    )

                    connection.commit()

                    message = (
                        "Your verification code has expired. "
                        "Please register again."
                    )

                elif verification_record["attempts"] >= 5:

                    message = (
                        "Too many incorrect attempts. "
                        "Please register again."
                    )

                else:

                    submitted_hash = hash_verification_code(
                        form.verification_code.data
                    )

                    code_matches = hmac.compare_digest(
                        submitted_hash,
                        verification_record["code_hash"]
                    )

                    if code_matches:

                        connection.execute(
                            """
                            UPDATE email_verification_codes
                            SET used_at = ?
                            WHERE id = ?
                            """,
                            (
                                now.isoformat(),
                                verification_record["id"]
                            )
                        )

                        connection.execute(
                            """
                            UPDATE customers
                            SET email_verified_at = ?
                            WHERE id = ?
                            """,
                            (
                                now.isoformat(),
                                customer_id
                            )
                        )

                        connection.commit()

                        session.pop(
                            "verification_customer_id",
                            None
                        )

                        session["payment_customer_id"] = customer_id

                        flash(
                            "Your email has been verified. "
                            "Please choose a subscription plan "
                            "and complete your payment.",
                            "success"
                        )

                        return redirect(
                            url_for("payment.payment_page")
                        )

                    else:

                        new_attempts = (
                            verification_record["attempts"] + 1
                        )

                        used_at = (
                            now.isoformat()
                            if new_attempts >= 5
                            else None
                        )

                        connection.execute(
                            """
                            UPDATE email_verification_codes
                            SET attempts = ?,
                                used_at = ?
                            WHERE id = ?
                            """,
                            (
                                new_attempts,
                                used_at,
                                verification_record["id"]
                            )
                        )

                        connection.commit()

                        remaining = 5 - new_attempts

                        if remaining > 0:

                            message = (
                                f"Incorrect code. "
                                f"You have {remaining} attempts remaining."
                            )

                        else:

                            message = (
                                "You have used all five attempts. "
                                "Please register again."
                            )

        finally:
            connection.close()

    return render_template(
        "verify_email.html",
        form=form,
        message=message
    )


# ==========================================
# CUSTOMER AND ADMINISTRATOR LOGIN
# ==========================================

@app.route("/login", methods=["GET", "POST"])
def login():

    if current_user.is_authenticated:

        if current_user.role == "admin":
            return redirect(url_for("admin.dashboard"))

        return redirect(url_for("dashboard"))

    form = LoginForm()
    message = None

    if form.validate_on_submit():

        email = form.email.data.strip().lower()

        connection = get_db_connection()

        try:

            customer = connection.execute(
                """
                SELECT *
                FROM customers
                WHERE email = ?
                """,
                (email,)
            ).fetchone()

        finally:
            connection.close()

        if customer is None:

            message = "Invalid email address or password."

        elif not check_password_hash(
            customer["password_hash"],
            form.password.data
        ):

            message = "Invalid email address or password."

        elif customer["email_verified_at"] is None:

            message = "Please verify your email before signing in."

        elif customer["status"] == "suspended":

            message = (
                "Your account has been suspended. "
                "Please contact TelePost support."
            )

        elif customer["status"] != "active":

            message = (
                "Your account is awaiting payment verification "
                "and administrator approval."
            )

        else:

            user = Customer.get_by_id(customer["id"])

            if login_user(user, remember=False):

                if user.role == "admin":
                    return redirect(url_for("admin.dashboard"))

                return redirect(url_for("dashboard"))

            message = "Unable to sign in. Please try again."

    return render_template(
        "login.html",
        form=form,
        message=message
    )


# ==========================================
# CUSTOMER DASHBOARD
# ==========================================

@app.route("/dashboard")
@login_required
def dashboard():

    if current_user.role == "admin":
        return redirect(url_for("admin.dashboard"))

    email = escape(current_user.email)

    return (
        f"<h1>Welcome to your TelePost dashboard, {email}!</h1>"
        f'<p><a href="{url_for("telegram.accounts")}">'
        f'Manage Telegram Accounts</a></p>'
        f'<p><a href="{url_for("telegram_schedule.schedule")}">'
        f'Schedule Telegram Messages</a></p>'
        f'<p><a href="{url_for("payment.renewal_page")}">'
        f'Renew Subscription</a></p>'
        f'<p><a href="{url_for("logout")}">Log Out</a></p>'
    )


# ==========================================
# CUSTOMER LOGOUT
# ==========================================

@app.route("/logout")
@login_required
def logout():

    logout_user()
    session.clear()

    return redirect(url_for("home"))


# ==========================================
# START DEVELOPMENT SERVER
# ==========================================

if __name__ == "__main__":
    app.run(debug=True)
