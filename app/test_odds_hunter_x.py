import unittest
import tempfile
from pathlib import Path
from app.odds_hunter_x import row_to_bets, analyze_buckets, wilson_lower, load_normalized_import, compare_prices, chronological_holdout, load_footiqo_import, closing_line_value_report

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

    def test_extracts_aggregate_1x2_prices_without_mislabelling_as_books(self):
        row = dict(self.row, BbMxH="1.95", BbMxD="3.70", BbMxA="4.80",
                   BbAvH="1.82", BbAvD="3.55", BbAvA="4.60")
        bets = row_to_bets(row, "England Premier League", "2425")
        aggregate = [x for x in bets if x["bookmaker"] in {"MAX", "AVG"} and x["market"] == "1X2"]
        self.assertEqual(len(aggregate), 6)
        self.assertEqual({x["bookmaker"] for x in aggregate}, {"MAX", "AVG"})
        self.assertEqual(len(compare_prices(bets)), 0)

    def test_missing_market_prices_are_not_invented(self):
        row = dict(self.row)
        del row["B365>2.5"]
        bets = row_to_bets(row, "England Premier League", "2425")
        self.assertFalse(any(x["selection"] == "Over 2.5" for x in bets))

    def test_bucket_roi_flat_stake(self):
        bets = [
            {"date":"2024-01-01","league":"L","home_team":"A","away_team":"B","market":"1X2","selection":"1","odds":2.0,"won":1,"bookmaker":"B365"},
            {"date":"2024-01-02","league":"L","home_team":"C","away_team":"D","market":"1X2","selection":"1","odds":2.1,"won":0,"bookmaker":"B365"},
            {"date":"2024-01-03","league":"L","home_team":"E","away_team":"F","market":"1X2","selection":"1","odds":2.05,"won":1,"bookmaker":"B365"},
        ]
        result = analyze_buckets(bets, width=0.2, min_samples=2)
        self.assertEqual(sum(x["samples"] for x in result), 3)
        self.assertTrue(any(x["eligible_min_sample"] for x in result))

    def test_footiqo_export_imports_btts_and_multiple_goal_lines(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "footiqo_export.csv"
            path.write_text(
                "matchDate,Country,League,Season,homeTeam,awayTeam,FTHG,FTAG,FTR,H,D,A,O25,U25,BTTSY,BTTSN\n"
                "08-08-15 13:45,England,Premier League,2015/2016,Manchester Utd,Tottenham,1,0,H,1.80,3.50,4.50,1.90,1.95,1.85,1.95\n",
                encoding="utf-8",
            )
            rows = load_footiqo_import(path)
            self.assertEqual(len(rows), 7)
            self.assertEqual({x["source"] for x in rows}, {"Footiqo public CSV export"})
            self.assertEqual(next(x for x in rows if x["selection"] == "1")["won"], 1)
            self.assertEqual(next(x for x in rows if x["selection"] == "Under 2.5")["won"], 1)
            self.assertEqual(next(x for x in rows if x["selection"] == "No" and x["market"] == "BTTS")["won"], 1)

    def test_bookmaker_buckets_are_separate_and_duplicate_fixtures_do_not_inflate_n(self):
        base = {"date":"2024-01-01","league":"L","home_team":"A","away_team":"B",
                "market":"1X2","selection":"1","odds":2.05,"won":1}
        rows = [
            dict(base, bookmaker="B365"),
            dict(base, bookmaker="B365"),
            dict(base, bookmaker="Pinnacle", won=0),
        ]
        result = analyze_buckets(rows, width=0.10, min_samples=1)
        self.assertEqual(len(result), 2)
        self.assertEqual({x["bookmaker"] for x in result}, {"B365", "Pinnacle"})
        self.assertEqual([x["samples"] for x in result], [1, 1])

    def test_normalized_import_accepts_other_real_markets(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "extra_markets.csv"
            path.write_text(
                "date,league,home_team,away_team,bookmaker,market,selection,odds,won,source\n"
                "2024-08-01,Test League,Alpha,Beta,BookA,BTTS,Yes,1.85,1,source-a\n"
                "2024-08-01,Test League,Alpha,Beta,BookA,HT/FT,1/X,18.0,0,source-a\n",
                encoding="utf-8",
            )
            rows = load_normalized_import(path)
            self.assertEqual(len(rows), 2)
            self.assertEqual({x["market"] for x in rows}, {"BTTS", "HT/FT"})

    def test_compares_prices_for_same_market_outcome(self):
        common = {"date":"2024-08-01","home_team":"Alpha","away_team":"Beta",
                  "market":"1X2","selection":"1","won":1}
        rows = [
            dict(common, bookmaker="B365", odds=1.85),
            dict(common, bookmaker="Pinnacle", odds=1.92),
            dict(common, bookmaker="William Hill", odds=1.80),
        ]
        comparison = compare_prices(rows)
        self.assertEqual(len(comparison), 1)
        self.assertEqual(comparison[0]["best_bookmaker"], "Pinnacle")
        self.assertAlmostEqual(comparison[0]["best_odds"], 1.92)

    def test_chronological_holdout_uses_later_dates_only(self):
        bets = []
        for day in range(20):
            for match in range(10):
                idx = day * 10 + match
                bets.append({
                    "date": f"2024-01-{day + 1:02d}", "league": "L",
                    "home_team": f"Home{idx}", "away_team": f"Away{idx}",
                    "market": "1X2", "selection": "1", "bookmaker": "B365",
                    "odds": 2.05, "won": 0 if idx % 5 == 0 else 1,
                })
                bets.append({
                    "date": f"2024-01-{day + 1:02d}", "league": "L",
                    "home_team": f"Home{idx}", "away_team": f"Away{idx}",
                    "market": "1X2", "selection": "1", "bookmaker": "Pinnacle",
                    "odds": 2.15, "won": 0 if idx % 5 == 0 else 1,
                })
        report = chronological_holdout(bets, width=0.10, min_train=100, min_test=30)
        self.assertEqual(report["status"], "ok")
        self.assertLess(report["train_end"], report["test_start"])
        self.assertEqual(report["train_positive_roi_candidates"], 2)
        self.assertEqual(report["top_holdout_roi"][0]["train_samples"], 160)
        self.assertEqual(report["top_holdout_roi"][0]["test_bucket_samples"], 40)
        self.assertGreater(report["holdout_aggregate"]["weighted_roi_pct"], 0)
        self.assertEqual(report["holdout_aggregate"]["decision"], "HOLDOUT_POSITIVE_REQUIRES_CONFIRMATION")
        self.assertEqual(report["holdout_aggregate"]["unique_test_matches"], 40)
        self.assertEqual(len(report["portfolio_picks"]), 40)
        self.assertEqual({x["bookmaker"] for x in report["portfolio_picks"]}, {"Pinnacle"})
        self.assertIsNotNone(report["by_market_selection"][0]["bootstrap_95pct_ci"]["roi_ci95_low_pct"])

    def test_clv_uses_same_book_complete_closing_market(self):
        row = dict(self.row, B365CH="1.70", B365CD="3.80", B365CA="5.20")
        bets = row_to_bets(row, "England Premier League", "2425")
        report = closing_line_value_report(bets)
        self.assertEqual(report["clv_observations"], 3)
        self.assertEqual(report["complete_match_book_sets"], 1)
        home = next(x for x in report["bookmaker_selection_summary"]
                    if x["bookmaker"] == "B365" and x["selection"] == "1")
        self.assertGreater(home["mean_clv_pct"], 0)

    def test_holdout_excludes_max_avg_market_aggregates_from_bet_signals(self):
        bets = []
        for day in range(20):
            for match in range(10):
                idx = day * 10 + match
                common = {
                    "date": f"2024-01-{day + 1:02d}", "league": "L",
                    "home_team": f"Home{idx}", "away_team": f"Away{idx}",
                    "market": "1X2", "selection": "1", "odds": 2.05,
                }
                bets.append(dict(common, bookmaker="B365", won=0 if idx % 5 == 0 else 1))
                bets.append(dict(common, bookmaker="MAX", won=1))
                bets.append(dict(common, bookmaker="AVG", won=1))
        report = chronological_holdout(bets, width=0.10, min_train=100, min_test=30)
        self.assertEqual(report["excluded_non_executable_price_sources"], ["MAX", "AVG"])
        self.assertTrue(all(x["bookmaker"] not in {"MAX", "AVG"} for x in report["candidates"]))
        self.assertEqual({x["bookmaker"] for x in report["candidates"]}, {"B365"})

    def test_negative_holdout_forces_no_bet_even_when_training_roi_is_positive(self):
        bets = []
        for day in range(20):
            for match in range(10):
                idx = day * 10 + match
                bets.append({
                    "date": f"2024-01-{day + 1:02d}", "league": "L",
                    "home_team": f"Home{idx}", "away_team": f"Away{idx}",
                    "market": "1X2", "selection": "1", "bookmaker": "B365",
                    "odds": 2.05, "won": 1 if day < 16 else 0,
                })
        report = chronological_holdout(bets, width=0.10, min_train=100, min_test=30)
        self.assertGreater(report["candidates"][0]["train_roi_pct"], 0)
        self.assertEqual(report["holdout_aggregate"]["weighted_roi_pct"], -100.0)
        self.assertEqual(report["holdout_aggregate"]["decision"], "NO_BET")

    def test_wilson_bound_is_below_observed_rate(self):
        self.assertLess(wilson_lower(8, 10), 0.8)
        self.assertGreater(wilson_lower(8, 10), 0.2)

if __name__ == "__main__":
    unittest.main()
