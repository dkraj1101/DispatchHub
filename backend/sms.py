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


def process_sms(connect):
    config = configuration()
    if config is None:
        return
    with connect() as db:
        db.execute("""UPDATE driver_sms_outbox SET status='unknown',error_code='send_interrupted',updated_at=now()
                      WHERE status='sending' AND updated_at < now() - interval '5 minutes'""")
        item = db.execute("""SELECT s.id,s.recipient,s.body,s.driver_id FROM driver_sms_outbox s
                             WHERE s.status='queued' ORDER BY s.id LIMIT 1 FOR UPDATE SKIP LOCKED""").fetchone()
        if not item:
            return
        driver = db.execute("SELECT active,sms_opt_in,phone FROM drivers WHERE id=%s", (item["driver_id"],)).fetchone()
        if not driver["active"] or not driver["sms_opt_in"] or driver["phone"] != item["recipient"]:
            db.execute("""UPDATE driver_sms_outbox SET status='failed',error_code='recipient_or_consent_changed',updated_at=now()
                          WHERE id=%s""", (item["id"],))
            return
        db.execute("UPDATE driver_sms_outbox SET status='sending',updated_at=now() WHERE id=%s", (item["id"],))
    # A crash or timeout can leave the provider outcome unknown. Avoid automatic duplicate texts.
    state, identifier, error = submit(config,item["recipient"],item["body"])
    with connect() as db:
        db.execute("""UPDATE driver_sms_outbox SET status=%s,provider_id=%s,error_code=%s,updated_at=now()
                      WHERE id=%s AND status='sending'""", (state,identifier,error,item["id"]))

