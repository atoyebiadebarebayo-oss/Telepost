
from flask_mail import Mail, Message


# Create the email service
mail = Mail()


def send_verification_email(recipient, verification_code):
    """Send an email verification code to a customer."""

    message = Message(
        subject="Your TelePost Email Verification Code",
        recipients=[recipient]
    )

    message.body = f"""
Hello,

Thank you for registering with TelePost!

Your email verification code is:

{verification_code}

This code expires in 10 minutes.

Do not share this code with anyone.

If you did not request this code, please ignore this email.

Thank you,
The TelePost Team
"""

    try:
        mail.send(message)
        return True

    except Exception as error:
        print("Email sending failed:", error)
        return False
