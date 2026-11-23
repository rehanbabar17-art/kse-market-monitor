import copy
import datetime
import unittest
from unittest.mock import patch

from main import (
    MARKET_TIMEZONE,
    _decide_auto,
    _interval_signature,
    _interval_was_sent,
    _mark_interval_sent,
)
import pytz


SAMPLE_DATA = {
    "kse100": {
        "price": 169969.32,
        "change": 368.92,
        "change_pct": 0.22,
        "volume": 123456,
        "high": 171492.52,
        "low": 169872.13,
    },
    "stocks": [
        {
            "symbol": "HTL",
            "name": "HTL",
            "price": 37.43,
            "change": 0.04,
            "change_pct": 0.11,
        },
        {
            "symbol": "YOUW",
            "name": "YOUW",
            "price": 5.30,
            "change": 0.38,
            "change_pct": 7.72,
        },
    ],
}


class IntervalDeduplicationTests(unittest.TestCase):
    def test_same_snapshot_has_same_signature_even_without_timestamp(self):
        first = _interval_signature(SAMPLE_DATA, "2026-09-30")
        second = _interval_signature(copy.deepcopy(SAMPLE_DATA), "2026-09-30")
        self.assertEqual(first, second)

    def test_price_change_has_new_signature(self):
        changed = copy.deepcopy(SAMPLE_DATA)
        changed["stocks"][0]["price"] = 37.44
        self.assertNotEqual(
            _interval_signature(SAMPLE_DATA, "2026-09-30"),
            _interval_signature(changed, "2026-09-30"),
        )

    def test_daily_metadata_change_does_not_trigger_alert(self):
        changed = copy.deepcopy(SAMPLE_DATA)
        changed["kse100"].update({
            "change": 0,
            "change_pct": 0,
            "volume": 999999,
            "high": 171500,
            "low": 169800,
        })
        changed["stocks"][0].update({"name": "HTL Limited", "change": 0})
        self.assertEqual(
            _interval_signature(SAMPLE_DATA, "2026-09-30"),
            _interval_signature(changed, "2026-09-30"),
        )

    def test_symbol_change_has_new_signature(self):
        changed = copy.deepcopy(SAMPLE_DATA)
        changed["stocks"][0]["symbol"] = "OGDC"
        self.assertNotEqual(
            _interval_signature(SAMPLE_DATA, "2026-09-30"),
            _interval_signature(changed, "2026-09-30"),
        )

    def test_same_snapshot_is_allowed_again_on_a_new_day(self):
        state = {}
        signature = _interval_signature(SAMPLE_DATA, "2026-09-30")
        _mark_interval_sent(state, "2026-09-30", signature)
        self.assertTrue(_interval_was_sent(state, "2026-09-30", signature))
        self.assertFalse(_interval_was_sent(state, "2026-10-01", signature))


class AutoScheduleTests(unittest.TestCase):
    def test_auto_skips_after_market_close(self):
        tz = pytz.timezone(MARKET_TIMEZONE)
        after_close = tz.localize(datetime.datetime(2026, 10, 1, 17, 1))
        with patch("main.datetime.datetime") as datetime_class:
            datetime_class.now.return_value = after_close
            with self.assertRaisesRegex(StopIteration, "outside market hours"):
                _decide_auto({})



class NotifierFormatTests(unittest.TestCase):
    def test_interval_update_includes_day_high_and_low_per_stock(self):
        from notifier import format_interval_update

        data = copy.deepcopy(SAMPLE_DATA)
        data["stocks"][0].update({"high": 38.45, "low": 37.10})
        data["stocks"][1].update({"high": 5.70, "low": 5.25})
        _title, body = format_interval_update(data, "19 Nov 2026, 03:35 PM PKT")
        self.assertIn("High: 38.45", body)
        self.assertIn("Low: 37.10", body)
        self.assertIn("High: 5.70", body)
        self.assertIn("Low: 5.25", body)

    def test_eod_summary_handles_missing_high_low_safely(self):
        from notifier import format_eod_summary

        data = copy.deepcopy(SAMPLE_DATA)
        data["stocks"][0].update({"high": 38.45, "low": None, "volume": 5000})
        _title, body = format_eod_summary(data, "19 Nov 2026")
        self.assertIn("High: 38.45", body)
        self.assertIn("Low: N/A", body)


class SendNtfyTests(unittest.TestCase):
    def test_retries_on_429_respecting_retry_after_and_sends_bearer_token(self):
        import os
        import notifier

        class FakeResp:
            def __init__(self, status_code, headers=None):
                self.status_code = status_code
                self.headers = headers or {}

            def raise_for_status(self):
                if self.status_code >= 400:
                    err = RuntimeError(f"HTTP {self.status_code}")
                    err.response = self
                    raise err

        responses = [FakeResp(429, {"Retry-After": "12"}), FakeResp(200)]
        captured_headers = []

        def fake_post(url, data=None, headers=None, timeout=None):
            captured_headers.append(dict(headers or {}))
            return responses.pop(0)

        with patch.object(notifier.requests, "post", side_effect=fake_post), \
             patch.object(notifier.time, "sleep") as sleep_mock, \
             patch.dict(os.environ, {"NTFY_TOKEN": "tk_test_secret"}, clear=False):
            ok = notifier.send_ntfy("https://ntfy.sh", "my-topic", "Title", "Body")

        self.assertTrue(ok)
        self.assertEqual(len(captured_headers), 2)
        self.assertEqual(captured_headers[0].get("Authorization"), "Bearer tk_test_secret")
        sleep_mock.assert_called_once_with(12.0)

    def test_does_not_retry_on_403_and_omits_auth_without_token(self):
        import os
        import notifier

        class FakeResp:
            status_code = 403
            headers = {}

            def raise_for_status(self):
                err = RuntimeError("HTTP 403")
                err.response = self
                raise err

        calls = []

        def fake_post(url, data=None, headers=None, timeout=None):
            calls.append(dict(headers or {}))
            return FakeResp()

        with patch.object(notifier.requests, "post", side_effect=fake_post), \
             patch.object(notifier.time, "sleep") as sleep_mock, \
             patch.dict(os.environ, {"NTFY_TOKEN": ""}, clear=False):
            ok = notifier.send_ntfy("https://ntfy.sh", "my-topic", "Title", "Body")

        self.assertFalse(ok)
        self.assertEqual(len(calls), 1)
        self.assertNotIn("Authorization", calls[0])
        sleep_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
