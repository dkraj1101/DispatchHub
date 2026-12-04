"""A persistent SMS outbox with a conservative send boundary."""
import base64
import json
import os
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def configuration():
    parts = tuple(os.getenv(key, "").strip() for key in ("TWILIO_ACCOUNT_SID","TWILIO_AUTH_TOKEN","TWILIO_FROM_NUMBER"))
    return parts if all(parts) else None


def submit(config, recipient, body):
    account, secret, sender = config
    if not account.startswith("AC") or len(account) != 34 or not account[2:].isalnum():
        return "failed", None, "invalid_account_sid"
    authorization = base64.b64encode(f"{account}:{secret}".encode()).decode()
    request = Request(
        f"https://api.twilio.com/2010-04-01/Accounts/{account}/Messages.json",
        data=urlencode({"To": recipient, "From": sender, "Body": body}).encode(),
        headers={"Authorization": "Basic " + authorization, "Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=12) as response:
            identifier = json.load(response).get("sid")
        return ("submitted", identifier, None) if identifier else ("unknown", None, "missing_provider_id")
    except HTTPError as error:
        if error.code >= 500:
            return "unknown", None, f"http_{error.code}"
        return "failed", None, f"http_{error.code}"
    except (OSError, ValueError):
        return "unknown", None, "provider_result_unknown"



