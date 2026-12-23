import time
import unittest

from exchanges import MarketDataError, NobitexProvider, WallexProvider, quote_for_exchange


class FakeClient:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def get(self, url, params=None):
        self.calls.append((url, params))
        return self.payload


class ExchangeTests(unittest.TestCase):
    def test_nobitex_ticker_uses_public_stats_fields(self):
        client = FakeClient(
            {
                "status": "ok",
                "stats": {
                    "btc-rls": {
                        "isClosed": False,
                        "latest": "1000000",
                        "bestBuy": "999000",
                        "bestSell": "1001000",
                        "dayHigh": "1100000",
                        "dayLow": "900000",
                        "dayOpen": "950000",
                        "dayChange": "5.2",
                    }
                },
            }
        )
        ticker = NobitexProvider(client).get_ticker("BTC", "RLS")
        self.assertEqual(ticker.price, 1_000_000)
        self.assertEqual(ticker.quote, "RLS")
        self.assertAlmostEqual(ticker.spread_pct, 0.1998, places=3)

    def test_nobitex_closed_market_is_rejected(self):
        client = FakeClient({"status": "ok", "stats": {"btc-rls": {"isClosed": True, "latest": "0"}}})
        with self.assertRaises(MarketDataError):
            NobitexProvider(client).get_ticker("BTC", "RLS")

    def test_nobitex_candle_parser_omits_open_candle(self):
        now = int(time.time())
        timestamps = [now - (65 - index) * 3600 for index in range(65)]
        timestamps[-1] = now - 1800  # The newest candle has not closed yet.
        closes = [100 + index for index in range(65)]
        payload = {
            "s": "ok",
            "t": timestamps,
            "o": closes,
            "h": [value + 2 for value in closes],
            "l": [value - 2 for value in closes],
            "c": closes,
            "v": [1.0] * 65,
        }
        candles = NobitexProvider(FakeClient(payload)).get_candles("BTC", "RLS")
        self.assertEqual(len(candles), 64)
        self.assertEqual(candles[-1].timestamp, timestamps[-2])

    def test_wallex_ticker_parses_symbol_stats(self):
        client = FakeClient(
            {
                "result": {
                    "symbols": {
                        "ETHTMN": {
                            "minNotional": 50_000,
                            "stats": {
                                "lastPrice": "400000000",
                                "bidPrice": "399000000",
                                "askPrice": "401000000",
                                "24h_highPrice": "420000000",
                                "24h_lowPrice": "390000000",
                                "24h_ch": 2.5,
                                "7d_ch": 4.0,
                            },
                        }
                    }
                }
            }
        )
        ticker = WallexProvider(client).get_ticker("ETH", "TMN")
        self.assertEqual(ticker.price, 400_000_000)
        self.assertEqual(ticker.change_7d_pct, 4.0)
        self.assertEqual(ticker.min_notional, 50_000)

    def test_quote_selection_and_invalid_pair(self):
        self.assertEqual(quote_for_exchange("nobitex", "TMN"), "RLS")
        self.assertEqual(quote_for_exchange("wallex", "USDT"), "USDT")
        with self.assertRaises(MarketDataError):
            quote_for_exchange("unknown", "TMN")


if __name__ == "__main__":
    unittest.main()
