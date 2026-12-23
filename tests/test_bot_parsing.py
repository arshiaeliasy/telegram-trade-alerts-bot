import unittest

from bot import fmt, normalize_symbol, parse_decimal


class BotParsingTests(unittest.TestCase):
    def test_parse_decimal_accepts_persian_digits_and_grouping(self):
        self.assertEqual(parse_decimal("۵٬۰۰۰٬۰۰۰٫۵"), 5_000_000.5)

    def test_normalize_symbol_accepts_pair_and_rejects_bad_input(self):
        self.assertEqual(normalize_symbol("btc/usdt"), "BTC")
        with self.assertRaises(ValueError):
            normalize_symbol("BTC!!")

    def test_format_removes_unneeded_zeroes(self):
        self.assertEqual(fmt(1234.5), "1,234.5")
        self.assertEqual(fmt(0.00001), "0.00001")


if __name__ == "__main__":
    unittest.main()
