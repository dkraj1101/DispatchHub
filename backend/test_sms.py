import json
import unittest
from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs

from sms import submit


class SmsTest(unittest.TestCase):
    config = ("AC" + "a" * 32, "fake-token", "+14165550101")

    def test_provider_submission_is_not_delivery_confirmation(self):
        with patch("sms.urlopen", return_value=BytesIO(json.dumps({"sid": "SMdemo"}).encode())) as send:
            self.assertEqual(submit(self.config, "+14165550102", "Portal reminder"), ("submitted", "SMdemo", None))
        request = send.call_args.args[0]
        self.assertEqual(parse_qs(request.data.decode())["To"], ["+14165550102"])
        self.assertIn("/Messages.json", request.full_url)

    def test_timeout_is_unknown_and_not_retried(self):
        with patch("sms.urlopen", side_effect=TimeoutError) as send:
            self.assertEqual(submit(self.config, "+14165550102", "Reminder"), ("unknown", None, "provider_result_unknown"))
        send.assert_called_once()

    def test_provider_rejection_is_failed(self):
        with patch("sms.urlopen", side_effect=HTTPError("https://api.twilio.com", 400, "bad request", None, None)):
            self.assertEqual(submit(self.config, "+14165550102", "Reminder"), ("failed", None, "http_400"))

