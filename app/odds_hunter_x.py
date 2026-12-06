"""ODDS HUNTER X: historical odds-band research and backtesting.

Primary free source: football-data.co.uk CSV archive (attribution required).
Only bookmaker prices actually present in source files are used. Missing markets
are reported as unavailable; they are never inferred from match results.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "odds_hunter" / "raw"
REPORT_DIR = ROOT / "reports"
IMPORT_DIR = ROOT / "data" / "odds_hunter" / "import"
OPTIONAL_MARKETS = ["BTTS", "HT/FT", "Corners", "Cards", "Correct Score", "Double Chance", "Team Goals", "Asian Handicap", "First Half", "OU1.5", "OU3.5", "OU4.5"]
BASE_URL = "https://www.football-data.co.uk/mmz4281/{season}/{league}.csv"
LEAGUES = {
    "E0": "England Premier League", "E1": "England Championship",
    "E2": "England League One", "E3": "England League Two",
    "SC0": "Scotland Premiership", "SC1": "Scotland Championship",
    "D1": "Germany Bundesliga", "D2": "Germany 2 Bundesliga",
    "I1": "Italy Serie A", "I2": "Italy Serie B",
    "SP1": "Spain La Liga", "SP2": "Spain Segunda",
    "F1": "France Ligue 1", "F2": "France Ligue 2",
    "N1": "Netherlands Eredivisie", "B1": "Belgium First Division",
    "P1": "Portugal Primeira Liga", "T1": "Turkey Super Lig",
    "G1": "Greece Super League",
}
BOOKMAKERS = {
    "B365": ("B365H", "B365D", "B365A", "B365>2.5", "B365<2.5"),
    "BW": ("BWH", "BWD", "BWA", None, None),
    "IW": ("IWH", "IWD", "IWA", None, None),
    "PS": ("PSH", "PSD", "PSA", "P>2.5", "P<2.5"),
    "MAX": (None, None, None, None, None),
    "AVG": (None, None, None, None, None),
    "WH": ("WHH", "WHD", "WHA", None, None),
    "VC": ("VCH", "VCD", "VCA", None, None),
}
MIN_ODDS, MAX_ODDS = 1.01, 1000.0


def _num(value: Any) -> float | None:
    try:
        x = float(str(value).strip().replace(",", "."))
        return x if math.isfinite(x) and MIN_ODDS <= x <= MAX_ODDS else None
    except (TypeError, ValueError):
        return None


def _score(value: Any) -> float | None:
    """Parse a non-negative match statistic; odds minimums do not apply to scores."""
    try:
        x = float(str(value).strip().replace(",", "."))
        return x if math.isfinite(x) and x >= 0 else None
    except (TypeError, ValueError):
        return None


def _date(value: str) -> str:
    for fmt in ("%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value.strip(), fmt).date().isoformat()
        except (ValueError, AttributeError):
            pass
    return ""


def _result(home: int, away: int, selection: str) -> bool:
    if selection == "1":
        return home > away
    if selection == "X":
        return home == away
    if selection == "2":
        return home < away
    if selection == "Over 2.5":
        return home + away >= 3
    if selection == "Under 2.5":
        return home + away <= 2
    raise ValueError(f"Unsupported selection: {selection}")


def row_to_bets(row: dict[str, Any], league: str, season: str) -> list[dict[str, Any]]:
    """Create one observation per bookmaker/market/selection with a real price."""
    date = _date(str(row.get("Date", "")))
    home, away = str(row.get("HomeTeam", "")).strip(), str(row.get("AwayTeam", "")).strip()
    hg, ag = _score(row.get("FTHG")), _score(row.get("FTAG"))
    if not date or not home or not away or hg is None or ag is None:
        return []
    hg, ag = int(hg), int(ag)
    output: list[dict[str, Any]] = []
    for book, cols in BOOKMAKERS.items():
        h, d, a, over, under = cols
        for market, selection, col in (
            ("1X2", "1", h), ("1X2", "X", d), ("1X2", "2", a),
            ("OU2.5", "Over 2.5", over), ("OU2.5", "Under 2.5", under),
        ):
            if not col:
                continue
            odds = _num(row.get(col))
            if odds is None:
                continue
            output.append({
                "date": date, "league": league, "season": season,
                "home_team": home, "away_team": away, "bookmaker": book,
                "market": market, "selection": selection, "odds": odds,
                "won": int(_result(hg, ag, selection)),
                "source": "football-data.co.uk",
            })
    # Aggregate maximum/average price columns are not bookmakers. Keep them
    # explicitly labeled as market aggregates to avoid false bookmaker comparisons.
    for source, aliases in (
        ("MAX", {"Over 2.5": ("Max>2.5", "BbMx>2.5"), "Under 2.5": ("Max<2.5", "BbMx<2.5")}),
        ("AVG", {"Over 2.5": ("Avg>2.5", "BbAv>2.5"), "Under 2.5": ("Avg<2.5", "BbAv<2.5")}),
    ):
        for selection, columns in aliases.items():
            odds = next((_num(row.get(col)) for col in columns if _num(row.get(col)) is not None), None)
            if odds is not None:
                output.append({
                    "date": date, "league": league, "season": season,
                    "home_team": home, "away_team": away, "bookmaker": source,
                    "market": "OU2.5", "selection": selection, "odds": odds,
                    "won": int(_result(hg, ag, selection)),
                    "source": "football-data.co.uk",
                })
    return output


def download_archive(start_year: int = 2000, end_year: int | None = None,
                     leagues: list[str] | None = None, delay: float = 0.15) -> dict[str, int]:
    """Download missing league-season CSVs; 404s are normal for absent seasons."""
    end_year = end_year or datetime.utcnow().year
    leagues = leagues or list(LEAGUES)
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    stats = {"downloaded": 0, "cached": 0, "missing": 0, "errors": 0}
    session = requests.Session()
    session.headers.update({"User-Agent": "ODDS-HUNTER-X/1.0 (historical research; football-data.co.uk attribution)"})
    for year in range(start_year, end_year + 1):
        season = f"{year % 100:02d}{(year + 1) % 100:02d}"
        for league in leagues:
            if league not in LEAGUES:
                continue
            path = RAW_DIR / f"{league}_{season}.csv"
            if path.exists() and path.stat().st_size > 100:
                stats["cached"] += 1
                continue
            try:
                response = session.get(BASE_URL.format(season=season, league=league), timeout=25)
                if response.status_code == 404:
                    stats["missing"] += 1
                else:
                    response.raise_for_status()
                    if len(response.content) > 30:
                        path.write_bytes(response.content)
                        stats["downloaded"] += 1
                    else:
                        stats["missing"] += 1
            except requests.RequestException:
                stats["errors"] += 1
            time.sleep(delay)
    return stats



def load_normalized_import(path: Path) -> list[dict[str, Any]]:
    """Load supplementary historical market prices in the documented neutral schema.

    Required CSV columns: date, league, home_team, away_team, bookmaker,
    market, selection, odds, won. The 'won' field must be a settled 1/0 outcome.
    """
    required = {"date", "league", "home_team", "away_team", "bookmaker", "market", "selection", "odds", "won"}
    output: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
                return []
            for row in reader:
                odds = _num(row.get("odds"))
                won_raw = str(row.get("won", "")).strip()
                if odds is None or won_raw not in {"0", "1"}:
                    continue
                date = _date(str(row.get("date", ""))) or str(row.get("date", "")).strip()
                if not date or not row.get("market") or not row.get("selection"):
                    continue
                output.append({
                    "date": date, "league": row["league"].strip(),
                    "home_team": row["home_team"].strip(), "away_team": row["away_team"].strip(),
                    "bookmaker": row["bookmaker"].strip(), "market": row["market"].strip(),
                    "selection": row["selection"].strip(), "odds": odds,
                    "won": int(won_raw), "source": (row.get("source") or path.stem).strip(),
                })
    except (OSError, UnicodeError, csv.Error):
        return []
    return output


def load_supplementary_imports() -> list[dict[str, Any]]:
    """Load optional BTTS/HTFT/corners/cards/etc. odds files without inventing prices."""
    if not IMPORT_DIR.exists():
        return []
    rows: list[dict[str, Any]] = []
    for path in sorted(IMPORT_DIR.glob("*.csv")):
        rows.extend(load_normalized_import(path))
    return rows



def load_normalized_import(path: Path) -> list[dict[str, Any]]:
    """Load supplementary historical market prices in the documented neutral schema.

    Required CSV columns: date, league, home_team, away_team, bookmaker,
    market, selection, odds, won. The 'won' field must be a settled 1/0 outcome.
    """
    required = {"date", "league", "home_team", "away_team", "bookmaker", "market", "selection", "odds", "won"}
    output: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
                return []
            for row in reader:
                odds = _num(row.get("odds"))
                won_raw = str(row.get("won", "")).strip()
                if odds is None or won_raw not in {"0", "1"}:
                    continue
                date = _date(str(row.get("date", ""))) or str(row.get("date", "")).strip()
                if not date or not row.get("market") or not row.get("selection"):
                    continue
                output.append({
                    "date": date, "league": row["league"].strip(),
                    "home_team": row["home_team"].strip(), "away_team": row["away_team"].strip(),
                    "bookmaker": row["bookmaker"].strip(), "market": row["market"].strip(),
                    "selection": row["selection"].strip(), "odds": odds,
                    "won": int(won_raw), "source": (row.get("source") or path.stem).strip(),
                })
    except (OSError, UnicodeError, csv.Error):
        return []
    return output


def load_supplementary_imports() -> list[dict[str, Any]]:
    """Load optional BTTS/HTFT/corners/cards/etc. odds files without inventing prices."""
    if not IMPORT_DIR.exists():
        return []
    rows: list[dict[str, Any]] = []
    for path in sorted(IMPORT_DIR.glob("*.csv")):
        rows.extend(load_normalized_import(path))
    return rows


def load_archive() -> tuple[list[dict[str, Any]], dict[str, int]]:
    bets: list[dict[str, Any]] = []
    match_keys: set[tuple[str, str, str, str]] = set()
    coverage: dict[str, int] = defaultdict(int)
    for path in sorted(RAW_DIR.glob("*.csv")):
        parts = path.stem.split("_")
        league, season = parts[0], parts[-1]
        try:
            with path.open("r", encoding="cp1252", newline="") as handle:
                for row in csv.DictReader(handle):
                    made = row_to_bets(row, LEAGUES.get(league, league), season)
                    if made:
                        key = (made[0]["date"], made[0]["home_team"], made[0]["away_team"], league)
                        if key in match_keys:
                            continue
                        match_keys.add(key)
                        bets.extend(made)
                        coverage[league] += 1
        except (OSError, UnicodeError, csv.Error):
            continue
    supplementary = load_supplementary_imports()
    bets.extend(supplementary)
    if supplementary:
        coverage["supplementary_imports"] = len({(x["date"], x["home_team"], x["away_team"], x["league"]) for x in supplementary})
    return bets, dict(coverage)


def wilson_lower(wins: int, n: int, z: float = 1.96) -> float:
    if n == 0:
        return 0.0
    p = wins / n
    den = 1 + z * z / n
    center = p + z * z / (2 * n)
    spread = z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n)
    return max(0.0, (center - spread) / den)


def analyze_buckets(bets: list[dict[str, Any]], width: float = 0.10,
                    min_samples: int = 100) -> list[dict[str, Any]]:
    """Evaluate flat 1-unit bets by market, selection and decimal-odds bucket."""
    groups: dict[tuple[str, str, float], list[dict[str, Any]]] = defaultdict(list)
    for bet in bets:
        odds = _num(bet.get("odds"))
        if odds is None:
            continue
        low = math.floor((odds + 1e-10) / width) * width
        groups[(str(bet["market"]), str(bet["selection"]), round(low, 4))].append(bet)
    rows = []
    for (market, selection, low), sample in groups.items():
        n = len(sample)
        wins = sum(int(x["won"]) for x in sample)
        stake = float(n)
        profit = sum((float(x["odds"]) - 1.0) if int(x["won"]) else -1.0 for x in sample)
        hit = wins / n
        avg_odds = sum(float(x["odds"]) for x in sample) / n
        rows.append({
            "market": market, "selection": selection,
            "odds_low": round(low, 2), "odds_high": round(low + width, 2),
            "samples": n, "wins": wins, "losses": n - wins,
            "hit_rate": round(hit, 6), "wilson95_lower": round(wilson_lower(wins, n), 6),
            "avg_odds": round(avg_odds, 4), "roi_pct": round(100 * profit / stake, 4),
            "profit_units": round(profit, 3),
            "source_count": len({x.get("source", "") for x in sample}),
            "bookmakers": sorted({x.get("bookmaker", "") for x in sample}),
            "eligible_min_sample": n >= min_samples,
        })
    return sorted(rows, key=lambda x: (x["market"], x["selection"], x["odds_low"]))



def compare_prices(bets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Compare quoted prices for the same settled fixture/market/selection."""
    groups: dict[tuple[str, str, str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for bet in bets:
        book = str(bet.get("bookmaker", ""))
        if book in {"MAX", "AVG"}:
            continue
        key = (str(bet["date"]), str(bet["home_team"]), str(bet["away_team"]),
               str(bet["market"]), str(bet["selection"]))
        groups[key].append(bet)
    rows = []
    for key, quotes in groups.items():
        if len(quotes) < 2:
            continue
        ordered = sorted(quotes, key=lambda x: float(x["odds"]), reverse=True)
        best, worst = ordered[0], ordered[-1]
        rows.append({
            "date": key[0], "home_team": key[1], "away_team": key[2],
            "market": key[3], "selection": key[4], "quote_count": len(quotes),
            "best_bookmaker": best.get("bookmaker"), "best_odds": float(best["odds"]),
            "lowest_bookmaker": worst.get("bookmaker"), "lowest_odds": float(worst["odds"]),
            "price_spread": round(float(best["odds"]) - float(worst["odds"]), 4),
            "price_spread_pct": round(100 * (float(best["odds"]) / float(worst["odds"]) - 1), 3),
        })
    return sorted(rows, key=lambda x: (x["price_spread_pct"], x["quote_count"]), reverse=True)


def summarize(bets: list[dict[str, Any]], coverage: dict[str, int],
              width: float = 0.10, min_samples: int = 100) -> dict[str, Any]:
    buckets = analyze_buckets(bets, width, min_samples)
    price_comparisons = compare_prices(bets)
    eligible = [x for x in buckets if x["eligible_min_sample"]]
    # Rank by observed ROI only after a minimum sample gate; hit-rate ranking alone
    # is deliberately not presented as a profitable strategy.
    best_roi = sorted(eligible, key=lambda x: x["roi_pct"], reverse=True)[:30]
    best_hit = sorted(eligible, key=lambda x: (x["hit_rate"], x["wilson95_lower"]), reverse=True)[:30]
    return {
        "system": "ODDS HUNTER X", "version": "1.0.0",
        "source": "football-data.co.uk (free historical CSV archive; attribution required)",
        "generated_at_utc": datetime.utcnow().isoformat(timespec="seconds") + "Z",
        "matches_with_odds": len({(x["date"], x["home_team"], x["away_team"], x["league"]) for x in bets}),
        "bet_observations": len(bets), "league_match_coverage": coverage,
        "markets_available_from_primary_source": sorted({x["market"] for x in bets}),
        "markets_not_claimed_as_available": [m for m in OPTIONAL_MARKETS if m.casefold() not in {x.casefold() for x in {b["market"] for b in bets}}],
        "methodology": {
            "stake": "flat 1 unit per observation",
            "odds_bucket_width": width, "minimum_sample": min_samples,
            "confidence_interval": "Wilson 95% lower bound for hit rate",
            "roi": "sum(net return) / total stake; excludes account-specific promotions and taxes",
            "limitations": "No bucket is a guarantee. Historical ROI is not a future forecast. Primary archive coverage varies by league, season and bookmaker.",
        },
        "price_comparison_count": len(price_comparisons),
        "best_price_comparisons": price_comparisons[:100],
        "top_hit_rate_buckets": best_hit,
        "top_roi_buckets": best_roi,
        "all_buckets": buckets,
    }


def write_reports(report: dict[str, Any], bets: list[dict[str, Any]]) -> None:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    (REPORT_DIR / "odds_hunter_x.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if report["all_buckets"]:
        with (REPORT_DIR / "odds_hunter_x_buckets.csv").open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(report["all_buckets"][0]))
            writer.writeheader()
            writer.writerows(report["all_buckets"])
    if bets:
        with (REPORT_DIR / "odds_hunter_x_observations.csv").open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(bets[0]))
            writer.writeheader()
            writer.writerows(bets)


def main() -> None:
    parser = argparse.ArgumentParser(description="ODDS HUNTER X historical odds analysis")
    parser.add_argument("--start-year", type=int, default=2000)
    parser.add_argument("--end-year", type=int, default=None)
    parser.add_argument("--download", action="store_true", help="download missing free archive CSVs")
    parser.add_argument("--bucket-width", type=float, default=0.10)
    parser.add_argument("--min-samples", type=int, default=100)
    args = parser.parse_args()
    if args.download:
        print("DOWNLOAD", json.dumps(download_archive(args.start_year, args.end_year), ensure_ascii=False))
    bets, coverage = load_archive()
    if not bets:
        raise SystemExit("No historical odds found. Run with --download or place source CSVs in data/odds_hunter/raw/.")
    report = summarize(bets, coverage, args.bucket_width, args.min_samples)
    write_reports(report, bets)
    print(json.dumps({
        "matches_with_odds": report["matches_with_odds"],
        "bet_observations": report["bet_observations"],
        "markets": report["markets_available_from_primary_source"],
        "eligible_buckets": sum(x["eligible_min_sample"] for x in report["all_buckets"]),
        "report": "reports/odds_hunter_x.json",
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
