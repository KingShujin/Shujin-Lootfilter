"""Checks for economy deduplication and provider-specific cooldowns."""

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import json

import evi_market_http as transport


class MarketTransportTests(TestCase):
    def test_bulk_reuses_original_sample_time_and_precision(self):
        reply = CompletedProcess([], 0, b'{"primaryValue":0.000012340005}' + transport.RESPONSE_BOUNDARY
                                 + b'200\n{"content-type": ["application/json"],\n"cache-control": ["public"]}')
        url = "https://poe.ninja/poe2/api/economy/exchange/current/overview?type=Currency"
        with TemporaryDirectory() as temp, patch("evi_market_http.subprocess.run", return_value=reply) as run, \
                patch("evi_market_http.time.time", return_value=1000) as clock:
            with transport.bulk_samples() as dates:
                first = transport.request_json(url, folder=Path(temp))
            self.assertEqual(dates, [1000])
            clock.return_value += 300
            with transport.bulk_samples() as reused:
                self.assertEqual(first, transport.request_json(url, folder=Path(temp)))
            self.assertEqual(reused, [1000])
            self.assertEqual(first["primaryValue"], Decimal("0.000012340005"))
            self.assertEqual(transport.received_at(reused, datetime.now(timezone.utc)).timestamp(), 1000)
            self.assertEqual(run.call_count, 1)
            clock.return_value = 1601
            transport.request_json(url, folder=Path(temp))
            self.assertEqual(run.call_count, 2)

    def test_trade_window_does_not_stop_bulk_pricing(self):
        trade = "https://www.pathofexile.com/api/trade2/search/poe2/Test"
        exchange = "https://poe.ninja/poe1/api/economy/leagues"
        headers = {"x-rate-limit-rules": ["IP"], "x-rate-limit-ip": ["3:10:30"],
                   "x-rate-limit-ip-state": ["3:10:0"]}
        with TemporaryDirectory() as temp, patch("evi_market_http.time.time", return_value=100) as clock, \
                patch("evi_market_http.subprocess.run", side_effect=[
                    CompletedProcess([], 0, b'{}' + transport.RESPONSE_BOUNDARY + b'200\n' + json.dumps(headers).encode()),
                    CompletedProcess([], 0, b'[]' + transport.RESPONSE_BOUNDARY + b'200\n{}'),
                ]) as run:
            path = Path(temp)
            self.assertEqual(transport.request_json(trade, {"a": 1}, folder=path), {})
            clock.return_value = 101
            with self.assertRaises(transport.MarketRateLimited) as error:
                transport.request_json(trade, {"a": 2}, folder=path)
            self.assertEqual(error.exception.seconds, 9)
            self.assertEqual(transport.request_json(exchange, folder=path), [])
            self.assertEqual(transport.request_json(trade, {"a": 1}, folder=path), {})
            self.assertEqual(run.call_count, 2)
