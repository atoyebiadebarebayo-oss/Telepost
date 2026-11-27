
import os


# ==========================================
# TELEPOST SUBSCRIPTION PLANS
# ==========================================

SUBSCRIPTION_PLANS = {
    "monthly": {
        "name": "Monthly Plan",
        "amount_kobo": 1_000_000,
        "duration_days": 30
    },

    "three_months": {
        "name": "Three-Month Plan",
        "amount_kobo": 2_700_000,
        "duration_days": 90
    }
}


# ==========================================
# TELEPOST BANK TRANSFER DETAILS
# Loaded securely from the .env file
# ==========================================

BANK_DETAILS = {
    "bank_name": os.getenv("TELEPOST_BANK_NAME", "").strip(),
    "account_name": os.getenv("TELEPOST_ACCOUNT_NAME", "").strip(),
    "account_number": os.getenv("TELEPOST_ACCOUNT_NUMBER", "").strip()
}
