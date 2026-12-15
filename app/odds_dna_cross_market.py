"""ODDS DNA: discover cross-market relationships from real historical prices.

A predictor is an actual bookmaker market/selection/price band (for example,
1X2 home-win odds 1.70-1.74). The target is a different market's settled
selection (for example, Over 2.5). Rules are discovered on earlier dates and
evaluated only on later dates. This is conditional-frequency research, not a
guarantee and not an automatic betting system.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

from app.odds_hunter_x import load_archive, wilson_lower

ROOT = Path(__file__).resolve().parents[1]
REPORT_DIR = ROOT / "reports"


def _valid_odds(value: Any) -> float | None:
    try:
        odds = float(value)
    except (TypeError, ValueError):
        return None
    return odds if math.isfinite(odds) and odds > 1.0 else None


def _fixture_key(row: dict[str, Any]) -> tuple[str, str, str, str, str]:
    return (
        str(row.get("date", "")),
        str(row.get("league", "")),
        str(row.get("home_team", "")),
        str(row.get("away_team", "")),
        str(row.get("bookmaker", "")),
    )


def _wilson(wins: int, n: int) -> float:
    return wilson_lower(wins, n) if n else 0.0


def _prepare_matches(observations: list[dict[str, Any]]) -> dict[tuple[str, str, str, str, str], dict[tuple[str, str], dict[str, Any]]]:
    """Deduplicate each fixture/book/market/selection; keep only real priced outcomes."""
    matches: dict[tuple[str, str, str, str, str], dict[tuple[str, str], dict[str, Any]]] = defaultdict(dict)
    for row in observations:
        odds = _valid_odds(row.get("odds"))
        market = str(row.get("market", "")).strip()
        selection = str(row.get("selection", "")).strip()
        won = row.get("won")
        if odds is None or not market or not selection or won not in (0, 1, False, True):
            continue
        key = _fixture_key(row)
        if not all(key[:4]) or not key[4]:
            continue
        market_key = (market, selection)
        # First valid observation wins; duplicate exports cannot inflate sample size.
        matches[key].setdefault(market_key, {**row, "odds": odds, "won": int(won)})
        # Full-time scores are valid target outcomes even when no correct-score
        # bookmaker price exists. They are never treated as priced bets.
        try:
            home_goals = int(row.get("home_goals"))
            away_goals = int(row.get("away_goals"))
            if home_goals >= 0 and away_goals >= 0:
                score = f"{home_goals}-{away_goals}"
                matches[key].setdefault(("SCORE", score), {"odds": None, "won": 1})
        except (TypeError, ValueError):
            pass
    return dict(matches)


def _split_dates(dates: list[str], train_fraction: float) -> tuple[set[str], set[str]]:
    ordered = sorted(set(dates))
    if len(ordered) < 2:
        return set(ordered), set()
    cut = max(1, min(len(ordered) - 1, int(len(ordered) * train_fraction)))
    return set(ordered[:cut]), set(ordered[cut:])


def analyze_cross_market(
    observations: list[dict[str, Any]],
    bucket_width: float = 0.05,
    train_fraction: float = 0.80,
    min_train: int = 100,
    min_test: int = 30,
    min_lift_pp: float = 5.0,
    include_aggregates: bool = False,
) -> dict[str, Any]:
    """Find predictor price bands whose target-market hit rates persist out of sample.

    A sample is one unique fixture/bookmaker. Predictor and target must be from
    the same bookmaker and fixture, and must be different markets. MAX/AVG
    aggregate quotes are excluded by default because they are not executable
    bookmaker prices.
    """
    if bucket_width <= 0 or not 0.01 <= train_fraction <= 0.99:
        raise ValueError("bucket_width must be positive and train_fraction must be between 0.01 and 0.99")

    matches = _prepare_matches(observations)
    if not matches:
        return {"status": "no_data", "match_book_observations": 0, "rules": []}

    dates = [key[0] for key in matches]
    train_dates, test_dates = _split_dates(dates, train_fraction)
    if not test_dates:
        return {"status": "insufficient_dates", "match_book_observations": len(matches), "rules": []}

    train_rows: dict[tuple[Any, ...], list[int]] = defaultdict(list)
    test_rows: dict[tuple[Any, ...], list[int]] = defaultdict(list)
    train_baselines: dict[tuple[str, str, str], list[int]] = defaultdict(list)
    test_baselines: dict[tuple[str, str, str], list[int]] = defaultdict(list)

    for fixture, market_rows in matches.items():
        date = fixture[0]
        is_train = date in train_dates
        # A target's unconditional baseline is measured on the same bookmaker.
        for (target_market, target_selection), target in market_rows.items():
            baseline_key = (fixture[4], target_market, target_selection)
            (train_baselines if is_train else test_baselines)[baseline_key].append(int(target["won"]))

        for (source_market, source_selection), source in market_rows.items():
            bookmaker = fixture[4]
            if not include_aggregates and bookmaker.upper() in {"MAX", "AVG"}:
                continue
            source_odds = _valid_odds(source.get("odds"))
            if source_odds is None:
                continue
            odds = source_odds
            odds_low = math.floor((odds + 1e-10) / bucket_width) * bucket_width
            odds_low = round(odds_low, 4)
            for (target_market, target_selection), target in market_rows.items():
                if target_market == source_market:
                    continue
                rule_key = (
                    bookmaker, source_market, source_selection, odds_low,
                    target_market, target_selection,
                )
                (train_rows if is_train else test_rows)[rule_key].append(int(target["won"]))

    rules = []
    for key, train_values in train_rows.items():
        if len(train_values) < min_train:
            continue
        bookmaker, source_market, source_selection, odds_low, target_market, target_selection = key
        test_values = test_rows.get(key, [])
        if len(test_values) < min_test:
            continue
        baseline_key = (bookmaker, target_market, target_selection)
        baseline_values = train_baselines.get(baseline_key, [])
        if not baseline_values:
            continue
        train_wins = sum(train_values)
        test_wins = sum(test_values)
        baseline_rate = sum(baseline_values) / len(baseline_values)
        train_rate = train_wins / len(train_values)
        test_rate = test_wins / len(test_values)
        train_lift = (train_rate - baseline_rate) * 100.0
        test_lift = (test_rate - baseline_rate) * 100.0
        test_lower = _wilson(test_wins, len(test_values))
        rules.append({
            "bookmaker": bookmaker,
            "predictor_market": source_market,
            "predictor_selection": source_selection,
            "odds_low": odds_low,
            "odds_high": round(odds_low + bucket_width, 4),
            "target_market": target_market,
            "target_selection": target_selection,
            "train_samples": len(train_values),
            "train_hit_rate_pct": round(train_rate * 100, 3),
            "train_target_baseline_pct": round(baseline_rate * 100, 3),
            "train_lift_pp": round(train_lift, 3),
            "test_samples": len(test_values),
            "test_hits": test_wins,
            "test_hit_rate_pct": round(test_rate * 100, 3),
            "test_wilson95_lower_pct": round(test_lower * 100, 3),
            "test_lift_vs_train_baseline_pp": round(test_lift, 3),
            "passes_evidence_gate": bool(
                train_lift >= min_lift_pp
                and test_lift >= min_lift_pp
                and test_lower > baseline_rate
            ),
        })

    rules.sort(
        key=lambda x: (
            x["passes_evidence_gate"],
            x["test_lift_vs_train_baseline_pp"],
            x["test_wilson95_lower_pct"],
            x["test_samples"],
        ),
        reverse=True,
    )
    return {
        "status": "ok",
        "system": "ODDS DNA CROSS-MARKET",
        "version": "0.1.0",
        "method": "same-bookmaker same-fixture cross-market conditional frequency",
        "sample_unit": "unique fixture + bookmaker + predictor/target event",
        "bucket_width": bucket_width,
        "train_fraction": train_fraction,
        "min_train_samples": min_train,
        "min_test_samples": min_test,
        "minimum_lift_percentage_points": min_lift_pp,
        "aggregate_quotes_included": include_aggregates,
        "match_book_observations": len(matches),
        "train_date_start": min(train_dates),
        "train_date_end": max(train_dates),
        "test_date_start": min(test_dates),
        "test_date_end": max(test_dates),
        "rules_tested": len(rules),
        "evidence_gate_passes": sum(bool(x["passes_evidence_gate"]) for x in rules),
        "rules": rules,
        "interpretation": (
            "Conditional hit rates are descriptive, not guaranteed forecasts. "
            "A rule passes only when its training lift persists in the later holdout "
            "and the holdout Wilson 95% lower bound exceeds the training baseline. "
            "This gate does not establish positive betting ROI; price, margin, "
            "execution and a separate prospective paper test are still required."
        ),
    }


def write_reports(report: dict[str, Any]) -> None:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    (REPORT_DIR / "odds_dna_cross_market.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    rules = report.get("rules", [])
    if rules:
        with (REPORT_DIR / "odds_dna_cross_market.csv").open(
            "w", encoding="utf-8-sig", newline=""
        ) as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rules[0]))
            writer.writeheader()
            writer.writerows(rules)


def main() -> None:
    parser = argparse.ArgumentParser(description="ODDS DNA cross-market historical research")
    parser.add_argument("--bucket-width", type=float, default=0.05)
    parser.add_argument("--train-fraction", type=float, default=0.80)
    parser.add_argument("--min-train", type=int, default=100)
    parser.add_argument("--min-test", type=int, default=30)
    parser.add_argument("--min-lift-pp", type=float, default=5.0)
    parser.add_argument("--include-aggregates", action="store_true")
    args = parser.parse_args()

    observations, coverage = load_archive()
    if not observations:
        raise SystemExit(
            "No historical odds found. First run: python -m app.odds_hunter_x --download --start-year 2000"
        )
    report = analyze_cross_market(
        observations,
        bucket_width=args.bucket_width,
        train_fraction=args.train_fraction,
        min_train=args.min_train,
        min_test=args.min_test,
        min_lift_pp=args.min_lift_pp,
        include_aggregates=args.include_aggregates,
    )
    report["source_coverage"] = coverage
    write_reports(report)
    print(json.dumps({
        "status": report["status"],
        "match_book_observations": report.get("match_book_observations", 0),
        "rules_tested": report.get("rules_tested", 0),
        "evidence_gate_passes": report.get("evidence_gate_passes", 0),
        "report": "reports/odds_dna_cross_market.json",
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
