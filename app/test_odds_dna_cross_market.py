import unittest

from app.odds_dna_cross_market import analyze_cross_market


class OddsDNATests(unittest.TestCase):
    def _synthetic_rows(self):
        rows = []
        for day in range(1, 31):
            date = f"2024-01-{day:02d}"
            for match in range(10):
                idx = day * 10 + match
                is_predictor_band = match < 5
                # Predictor band: 90% Over 2.5. Other prices: 30% Over 2.5.
                over = (is_predictor_band and not (match == 0 and day % 2 == 0)) or (not is_predictor_band and match == 5)
                source_odds = 1.70 if is_predictor_band else 2.20
                rows.extend([
                    {"date": date, "league": "L", "home_team": f"H{idx}", "away_team": f"A{idx}",
                     "bookmaker": "B365", "market": "1X2", "selection": "1", "odds": source_odds, "won": 1},
                    {"date": date, "league": "L", "home_team": f"H{idx}", "away_team": f"A{idx}",
                     "bookmaker": "B365", "market": "OU2.5", "selection": "Over 2.5", "odds": 1.80, "won": int(over)},
                    {"date": date, "league": "L", "home_team": f"H{idx}", "away_team": f"A{idx}",
                     "bookmaker": "B365", "market": "OU2.5", "selection": "Under 2.5", "odds": 1.90, "won": int(not over)},
                ])
        return rows

    def test_cross_market_rule_detects_home_price_to_over_25(self):
        report = analyze_cross_market(
            self._synthetic_rows(), bucket_width=0.05,
            min_train=100, min_test=30, min_lift_pp=5,
        )
        self.assertEqual(report["status"], "ok")
        rule = next(
            row for row in report["rules"]
            if row["predictor_market"] == "1X2"
            and row["predictor_selection"] == "1"
            and row["odds_low"] == 1.70
            and row["target_market"] == "OU2.5"
            and row["target_selection"] == "Over 2.5"
        )
        self.assertEqual(rule["test_hit_rate_pct"], 90.0)
        self.assertGreater(rule["test_lift_vs_train_baseline_pp"], 5)
        self.assertTrue(rule["passes_evidence_gate"])

    def test_excludes_same_market_and_aggregate_quotes_by_default(self):
        rows = self._synthetic_rows()
        rows.append(dict(rows[0], bookmaker="MAX"))
        report = analyze_cross_market(rows, min_train=100, min_test=30)
        self.assertFalse(any(x["bookmaker"] == "MAX" for x in report.get("rules", [])))
        self.assertFalse(any(x["predictor_market"] == x["target_market"] for x in report.get("rules", [])))

    def test_deduplicates_repeated_market_rows(self):
        rows = self._synthetic_rows()
        rows.append(dict(rows[0]))
        report = analyze_cross_market(rows, min_train=100, min_test=30)
        self.assertEqual(report["match_book_observations"], 300)

    def test_exact_score_is_a_target_from_real_settled_scores(self):
        rows = []
        for day in range(1, 13):
            rows.append({
                "date": f"2024-02-{day:02d}", "league": "L",
                "home_team": f"H{day}", "away_team": f"A{day}",
                "bookmaker": "B365", "market": "1X2", "selection": "1",
                "odds": 1.70, "won": 1, "home_goals": 2, "away_goals": 1,
            })
        report = analyze_cross_market(rows, min_train=8, min_test=2)
        score_rule = next(x for x in report["rules"] if x["target_market"] == "SCORE")
        self.assertEqual(score_rule["target_selection"], "2-1")
        self.assertEqual(score_rule["test_hit_rate_pct"], 100.0)

    def test_no_data_is_safe(self):
        self.assertEqual(analyze_cross_market([])["status"], "no_data")


if __name__ == "__main__":
    unittest.main()
