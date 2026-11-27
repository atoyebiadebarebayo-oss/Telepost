
from getpass import getpass
from datetime import datetime, timezone

from werkzeug.security import generate_password_hash

from database.db import get_db_connection


def create_admin():
    print("\n========== TELEPOST ADMIN SETUP ==========\n")

    email = input("Enter your administrator email: ").strip().lower()

    if not email or "@" not in email:
        print("Please enter a valid email address.")
        return

    password = getpass("Create your administrator password: ")

    if len(password) < 12:
        print("Password must contain at least 12 characters.")
        return

    confirm_password = getpass("Confirm your password: ")

    if password != confirm_password:
        print("Passwords do not match.")
        return

    connection = get_db_connection()

    try:
        existing_admin = connection.execute(
            "SELECT id FROM customers WHERE role = 'admin'"
        ).fetchone()

        if existing_admin:
            print("An administrator account already exists.")
            return

        existing_user = connection.execute(
            "SELECT id FROM customers WHERE email = ?",
            (email,)
        ).fetchone()

        if existing_user:
            print("This email already belongs to an account.")
            print("Use a separate email for the administrator.")
            return

        password_hash = generate_password_hash(password)

        verified_at = datetime.now(timezone.utc).isoformat()

        connection.execute(
            """
            INSERT INTO customers (
                email,
                password_hash,
                role,
                status,
                email_verified_at
            )
            VALUES (?, ?, 'admin', 'active', ?)
            """,
            (email, password_hash, verified_at)
        )

        connection.commit()

        print("\nAdministrator account created successfully!")
        print("You can now use this account to access the admin area.")

    except Exception as error:
        connection.rollback()
        print("Admin setup failed:", error)

    finally:
        connection.close()


if __name__ == "__main__":
    create_admin()
