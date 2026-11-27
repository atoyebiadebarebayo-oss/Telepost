
from flask_login import UserMixin


class Customer(UserMixin):
    """Represents a TelePost customer."""

    def __init__(
        self,
        customer_id,
        email,
        password_hash,
        role,
        status
    ):
        self.id = customer_id
        self.email = email
        self.password_hash = password_hash
        self.role = role
        self.status = status

    @property
    def is_active(self):
        """Only active customers can log in."""
        return self.status == "active"

    @staticmethod
    def get_by_id(customer_id):
        """Find a customer using their database ID."""

        from database.db import get_db_connection

        connection = get_db_connection()

        try:
            row = connection.execute(
                """
                SELECT id, email, password_hash, role, status
                FROM customers
                WHERE id = ?
                """,
                (customer_id,)
            ).fetchone()

            if row is None:
                return None

            return Customer(
                customer_id=row["id"],
                email=row["email"],
                password_hash=row["password_hash"],
                role=row["role"],
                status=row["status"]
            )

        finally:
            connection.close()
