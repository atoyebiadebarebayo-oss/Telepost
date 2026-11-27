
from flask_wtf import FlaskForm

from wtforms import (
    StringField,
    PasswordField,
    SubmitField
)

from wtforms.validators import (
    DataRequired,
    Email,
    Length,
    EqualTo,
    Regexp
)


# ==========================================
# CUSTOMER REGISTRATION FORM
# ==========================================

class RegistrationForm(FlaskForm):
    """Customer registration form."""

    email = StringField(
        "Email Address",
        validators=[
            DataRequired(
                message="Please enter your email address."
            ),
            Email(
                message="Please enter a valid email address."
            )
        ]
    )

    password = PasswordField(
        "Password",
        validators=[
            DataRequired(
                message="Please create a password."
            ),
            Length(
                min=8,
                message="Your password must contain at least 8 characters."
            )
        ]
    )

    confirm_password = PasswordField(
        "Confirm Password",
        validators=[
            DataRequired(
                message="Please confirm your password."
            ),
            EqualTo(
                "password",
                message="Your passwords do not match."
            )
        ]
    )

    submit = SubmitField("Create Account")


# ==========================================
# EMAIL VERIFICATION FORM
# ==========================================

class VerificationForm(FlaskForm):
    """Form for entering a six-digit email code."""

    verification_code = StringField(
        "Email Verification Code",
        validators=[
            DataRequired(
                message="Please enter your verification code."
            ),
            Length(
                min=6,
                max=6,
                message="Your code must contain exactly 6 digits."
            ),
            Regexp(
                r"^[0-9]{6}$",
                message="Your code must contain numbers only."
            )
        ]
    )

    submit = SubmitField("Verify Email")


# ==========================================
# CUSTOMER LOGIN FORM
# ==========================================

class LoginForm(FlaskForm):
    """Customer login form."""

    email = StringField(
        "Email Address",
        validators=[
            DataRequired(
                message="Please enter your email address."
            ),
            Email(
                message="Please enter a valid email address."
            )
        ]
    )

    password = PasswordField(
        "Password",
        validators=[
            DataRequired(
                message="Please enter your password."
            )
        ]
    )

    submit = SubmitField("Sign In")
