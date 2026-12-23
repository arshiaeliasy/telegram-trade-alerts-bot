import unittest

from exchanges import Candle, Ticker
from strategy import (
    analyze_wallex,
    capital_in_quote,
    ema,
    rsi,
    size_position,
)


class StrategyTests(unittest.TestCase):
    def test_ema_simple_series(self):
        self.assertAlmostEqual(ema([1, 2, 3, 4, 5], 3), 4.0)

    def test_rsi_rising_series_is_100(self):
        self.assertEqual(rsi(list(range(1, 20)), 14), 100.0)

    def test_capital_conversion_toman_to_rial(self):
        self.assertEqual(capital_in_quote("5000000", "TMN", "RLS"), 50_000_000)

    def test_size_respects_risk_budget_and_allocation_cap(self):
        result = size_position(
            capital="1000000",
            capital_currency="TMN",
            quote="TMN",
            entry=100,
            stop=90,
            risk_pct=1,
        )
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.quantity, 1000)  # Risk limit is tighter than the allocation cap.
        self.assertEqual(result.notional, 100000)
        self.assertEqual(result.risk_budget, 10000)

    def test_wallex_signal_requires_positive_trend(self):
        ticker = Ticker(
            exchange="wallex",
            base="BTC",
            quote="TMN",
            price=105.5,
            bid=105.4,
            ask=105.6,
            high_24h=110,
            low_24h=102,
            change_24h_pct=2.0,
            change_7d_pct=8.0,
            min_notional=50_000,
        )
        self.assertIsNotNone(analyze_wallex(ticker))
        falling = Ticker(**{**ticker.__dict__, "change_7d_pct": -1.0})
        self.assertIsNone(analyze_wallex(falling))


if __name__ == "__main__":
    unittest.main()
