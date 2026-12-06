import unittest
from app.odds_hunter_x import row_to_bets, analyze_buckets, wilson_lower

class OddsHunterTests(unittest.TestCase):
    def setUp(self):
        self.row = {
            "Date": "01/08/2024", "HomeTeam": "Alpha", "AwayTeam": "Beta",
            "FTHG": "2", "FTAG": "1",
            "B365H": "1.80", "B365D": "3.50", "B365A": "4.50",
            "B365>2.5": "1.90", "B365<2.5": "1.95",
        }

    def test_extracts_real_1x2_and_totals_prices(self):
        bets = row_to_bets(self.row, "England Premier League", "2425")
        self.assertEqual(len(bets), 5)
        self.assertEqual({x["market"] for x in bets}, {"1X2", "OU2.5"})
        self.assertEqual(next(x for x in bets if x["selection"] == "1")["won"], 1)
        self.assertEqual(next(x for x in bets if x["selection"] == "Over 2.5")["won"], 1)
        self.assertEqual(next(x for x in bets if x["selection"] == "Under 2.5")["won"], 0)

    def test_missing_market_prices_are_not_invented(self):
        row = dict(self.row)
        del row["B365>2.5"]
        bets = row_to_bets(row, "England Premier League", "2425")
        self.assertFalse(any(x["selection"] == "Over 2.5" for x in bets))

    def test_bucket_roi_flat_stake(self):
        bets = [
            {"market":"1X2","selection":"1","odds":2.0,"won":1,"bookmaker":"B365"},
            {"market":"1X2","selection":"1","odds":2.1,"won":0,"bookmaker":"B365"},
            {"market":"1X2","selection":"1","odds":2.05,"won":1,"bookmaker":"B365"},
        ]
        result = analyze_buckets(bets, width=0.2, min_samples=2)
        self.assertEqual(sum(x["samples"] for x in result), 3)
        self.assertTrue(any(x["eligible_min_sample"] for x in result))

    def test_wilson_bound_is_below_observed_rate(self):
        self.assertLess(wilson_lower(8, 10), 0.8)
        self.assertGreater(wilson_lower(8, 10), 0.2)

if __name__ == "__main__":
    unittest.main()
