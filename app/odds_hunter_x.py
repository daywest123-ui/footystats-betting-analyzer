"""ODDS HUNTER X: historical odds-band research and backtesting.

Primary free source: football-data.co.uk CSV archive (attribution required).
Only bookmaker prices actually present in source files are used. Missing markets
are reported as unavailable; they are never inferred from match results.
Individual bookmaker quotes and Max/Avg market aggregates remain distinct. Bookmaker-level samples are deduplicated and time-split holdout results are reported separately.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "odds_hunter" / "raw"
REPORT_DIR = ROOT / "reports"
IMPORT_DIR = ROOT / "data" / "odds_hunter" / "import"
OPTIONAL_MARKETS = ["BTTS", "HT/FT", "Corners", "Cards", "Correct Score", "Double Chance", "Team Goals", "Asian Handicap", "First Half", "OU0.5", "OU1.5", "OU3.5", "OU4.5"]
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
CLOSING_1X2 = {
    "B365": ("B365CH", "B365CD", "B365CA"),
    "BW": ("BWCH", "BWCD", "BWCA"),
    "IW": ("IWCH", "IWCD", "IWCA"),
    "PS": ("PSCH", "PSCD", "PSCA"),
    "WH": ("WHCH", "WHCD", "WHCA"),
    "VC": ("VCCH", "VCCD", "VCCA"),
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
    for fmt in ("%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d", "%d-%m-%Y %H:%M", "%d-%m-%y %H:%M", "%d-%m-%Y", "%d-%m-%y"):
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
    """Create opening-price observations and attach same-book closing 1X2 odds."""
    date = _date(str(row.get("Date", "")))
    home, away = str(row.get("HomeTeam", "")).strip(), str(row.get("AwayTeam", "")).strip()
    hg, ag = _score(row.get("FTHG")), _score(row.get("FTAG"))
    if not date or not home or not away or hg is None or ag is None:
        return []
    hg, ag = int(hg), int(ag)
    output: list[dict[str, Any]] = []
    for book, cols in BOOKMAKERS.items():
        h, d, a, over, under = cols
        closing_cols = CLOSING_1X2.get(book, (None, None, None))
        for market, selection, col, close_col in (
            ("1X2", "1", h, closing_cols[0]),
            ("1X2", "X", d, closing_cols[1]),
            ("1X2", "2", a, closing_cols[2]),
            ("OU2.5", "Over 2.5", over, None),
            ("OU2.5", "Under 2.5", under, None),
        ):
            if not col:
                continue
            odds = _num(row.get(col))
            if odds is None:
                continue
            closing_odds = _num(row.get(close_col)) if close_col else None
            output.append({
                "date": date, "league": league, "season": season,
                "home_team": home, "away_team": away, "bookmaker": book,
                "market": market, "selection": selection, "odds": odds,
                "closing_odds": closing_odds,
                "won": int(_result(hg, ag, selection)),
                "home_goals": hg, "away_goals": ag,
                "source": "football-data.co.uk",
            })
    # Max/average columns are market aggregates, never individual bookmakers.
    aggregate_columns = {
        "MAX": {
            ("1X2", "1"): ("MaxH", "BbMxH"),
            ("1X2", "X"): ("MaxD", "BbMxD"),
            ("1X2", "2"): ("MaxA", "BbMxA"),
            ("OU2.5", "Over 2.5"): ("Max>2.5", "BbMx>2.5"),
            ("OU2.5", "Under 2.5"): ("Max<2.5", "BbMx<2.5"),
        },
        "AVG": {
            ("1X2", "1"): ("AvgH", "BbAvH"),
            ("1X2", "X"): ("AvgD", "BbAvD"),
            ("1X2", "2"): ("AvgA", "BbAvA"),
            ("OU2.5", "Over 2.5"): ("Avg>2.5", "BbAv>2.5"),
            ("OU2.5", "Under 2.5"): ("Avg<2.5", "BbAv<2.5"),
        },
    }
    for source, markets in aggregate_columns.items():
        for (market, selection), columns in markets.items():
            odds = next((_num(row.get(col)) for col in columns if _num(row.get(col)) is not None), None)
            if odds is not None:
                output.append({
                    "date": date, "league": league, "season": season,
                    "home_team": home, "away_team": away, "bookmaker": source,
                    "market": market, "selection": selection, "odds": odds,
                    "closing_odds": None,
                    "won": int(_result(hg, ag, selection)),
                    "home_goals": hg, "away_goals": ag,
                    "source": "football-data.co.uk",
                })
    return output

def download_archive(start_year: int = 2000, end_year: int | None = None,
                     leagues: list[str] | None = None, workers: int = 6) -> dict[str, int]:
    """Download missing league-season CSVs concurrently; 404s are normal."""
    end_year = end_year or datetime.utcnow().year
    leagues = leagues or list(LEAGUES)
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    stats = {"downloaded": 0, "cached": 0, "missing": 0, "errors": 0}
    tasks = []
    for year in range(start_year, end_year + 1):
        season = f"{year % 100:02d}{(year + 1) % 100:02d}"
        for league in leagues:
            if league in LEAGUES:
                tasks.append((league, season, RAW_DIR / f"{league}_{season}.csv"))

    def fetch_one(item: tuple[str, str, Path]) -> tuple[str, str]:
        league, season, path = item
        if path.exists() and path.stat().st_size > 100:
            return ("cached", f"{league}_{season}")
        url = BASE_URL.format(season=season, league=league)
        headers = {"User-Agent": "ODDS-HUNTER-X/1.3 (historical research; football-data.co.uk attribution)"}
        for attempt in range(2):
            try:
                response = requests.get(url, headers=headers, timeout=(5, 18))
                if response.status_code == 404:
                    return ("missing", f"{league}_{season}")
                if response.status_code == 429 or response.status_code >= 500:
                    if attempt == 0:
                        time.sleep(0.8)
                        continue
                response.raise_for_status()
                if len(response.content) > 30:
                    path.write_bytes(response.content)
                    return ("downloaded", f"{league}_{season}")
                return ("missing", f"{league}_{season}")
            except requests.RequestException:
                if attempt == 0:
                    time.sleep(0.8)
                    continue
                return ("errors", f"{league}_{season}")
        return ("errors", f"{league}_{season}")

    with ThreadPoolExecutor(max_workers=max(1, min(workers, 10))) as pool:
        futures = [pool.submit(fetch_one, item) for item in tasks]
        for future in as_completed(futures):
            key, _ = future.result()
            stats[key] += 1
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


def load_footiqo_import(path: Path) -> list[dict[str, Any]]:
    """Convert a manually exported Footiqo league CSV into real priced bets.

    Footiqo's public league pages expose 1xBet closing odds for 1X2,
    goal totals 0.5-4.5 and BTTS. No prices are generated when a column is absent.
    """
    output: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            fields = set(reader.fieldnames or [])
            required = {"matchDate", "homeTeam", "awayTeam", "FTHG", "FTAG", "H", "D", "A"}
            if not required.issubset(fields):
                return []
            for row in reader:
                date = _date(str(row.get("matchDate", "")))
                home = str(row.get("homeTeam", "")).strip()
                away = str(row.get("awayTeam", "")).strip()
                hg, ag = _score(row.get("FTHG")), _score(row.get("FTAG"))
                if not date or not home or not away or hg is None or ag is None:
                    continue
                hg, ag = int(hg), int(ag)
                country = str(row.get("Country", "")).strip()
                league_name = str(row.get("League", "")).strip()
                league = " ".join(x for x in (country, league_name) if x) or "Footiqo league"
                season = str(row.get("Season", "")).strip()
                markets = [
                    ("1X2", "1", "H", hg > ag),
                    ("1X2", "X", "D", hg == ag),
                    ("1X2", "2", "A", hg < ag),
                ]
                for line, suffix in ((0.5, "05"), (1.5, "15"), (2.5, "25"), (3.5, "35"), (4.5, "45")):
                    total = hg + ag
                    markets.extend([
                        (f"OU{line}", f"Over {line}", f"O{suffix}", total > line),
                        (f"OU{line}", f"Under {line}", f"U{suffix}", total < line),
                    ])
                btts = hg > 0 and ag > 0
                markets.extend([
                    ("BTTS", "Yes", "BTTSY", btts),
                    ("BTTS", "No", "BTTSN", not btts),
                ])
                for market, selection, column, won in markets:
                    odds = _num(row.get(column))
                    if odds is None:
                        continue
                    output.append({
                        "date": date, "league": league, "season": season,
                        "home_team": home, "away_team": away, "bookmaker": "1xBet",
                        "market": market, "selection": selection, "odds": odds,
                        "won": int(won), "home_goals": hg, "away_goals": ag,
                        "source": "Footiqo public CSV export",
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
        imported = load_normalized_import(path)
        if not imported:
            imported = load_footiqo_import(path)
        rows.extend(imported)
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


def closing_line_value_report(bets: list[dict[str, Any]]) -> dict[str, Any]:
    """Compare the recorded pre-closing snapshot with same-book 1X2 closing prices.

    Closing implied probabilities are de-vigged proportionally within the same
    bookmaker and fixture. This is a market-efficiency diagnostic, not a future
    betting signal because the closing price is not known at bet time.
    """
    grouped: dict[tuple[str, str, str, str, str], dict[str, dict[str, Any]]] = defaultdict(dict)
    for item in bets:
        if item.get("market") != "1X2" or item.get("bookmaker") in {"MAX", "AVG"}:
            continue
        if _num(item.get("closing_odds")) is None:
            continue
        key = (str(item["date"]), str(item["league"]), str(item["home_team"]),
               str(item["away_team"]), str(item["bookmaker"]))
        grouped[key][str(item["selection"])] = item
    observations = []
    incomplete = 0
    for key, outcomes in grouped.items():
        if not all(x in outcomes for x in ("1", "X", "2")):
            incomplete += 1
            continue
        inv = {sel: 1.0 / float(outcomes[sel]["closing_odds"]) for sel in ("1", "X", "2")}
        total = sum(inv.values())
        if total <= 0:
            continue
        for selection in ("1", "X", "2"):
            item = outcomes[selection]
            fair_close_probability = inv[selection] / total
            clv_ratio = float(item["odds"]) * fair_close_probability
            observations.append({
                "date": key[0], "league": key[1], "home_team": key[2],
                "away_team": key[3], "bookmaker": key[4], "selection": selection,
                "opening_odds": float(item["odds"]),
                "closing_odds": float(item["closing_odds"]),
                "closing_fair_probability": fair_close_probability,
                "clv_pct": (clv_ratio - 1.0) * 100.0,
                "clv_log": math.log(clv_ratio),
                "won": int(item["won"]),
                "profit_units": float(item["odds"]) - 1.0 if int(item["won"]) else -1.0,
            })
    by_book_selection: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    by_clv_band: dict[tuple[str, str, int], list[dict[str, Any]]] = defaultdict(list)
    for item in observations:
        key = (item["bookmaker"], item["selection"])
        by_book_selection[key].append(item)
        band = math.floor((item["clv_pct"] + 1e-10) / 2.0)
        by_clv_band[(item["bookmaker"], item["selection"], band)].append(item)
    summaries = []
    for (book, selection), rows in sorted(by_book_selection.items()):
        n = len(rows)
        profit = sum(x["profit_units"] for x in rows)
        clv_values = sorted(x["clv_pct"] for x in rows)
        summaries.append({
            "bookmaker": book, "selection": selection, "samples": n,
            "mean_clv_pct": round(sum(clv_values) / n, 4),
            "median_clv_pct": round(clv_values[n // 2], 4),
            "positive_clv_pct": round(100 * sum(x > 0 for x in clv_values) / n, 2),
            "roi_pct": round(100 * profit / n, 4),
            "profit_units": round(profit, 3),
        })
    bands = []
    for (book, selection, band), rows in sorted(by_clv_band.items()):
        n = len(rows)
        profit = sum(x["profit_units"] for x in rows)
        bands.append({
            "bookmaker": book, "selection": selection,
            "clv_low_pct": band * 2.0, "clv_high_pct": (band + 1) * 2.0,
            "samples": n, "mean_clv_pct": round(sum(x["clv_pct"] for x in rows) / n, 4),
            "roi_pct": round(100 * profit / n, 4), "profit_units": round(profit, 3),
        })
    return {
        "method": "same-book closing 1X2 odds; proportional de-vig",
        "interpretation": "Positive CLV means the recorded early price was better than the same bookmaker's de-vigged closing fair price. It is a diagnostic, not a pre-match signal.",
        "complete_match_book_sets": len(observations) // 3,
        "clv_observations": len(observations),
        "incomplete_match_book_sets": incomplete,
        "bookmaker_selection_summary": summaries,
        "clv_bands": bands,
    }


def analyze_buckets(bets: list[dict[str, Any]], width: float = 0.10,
                    min_samples: int = 100) -> list[dict[str, Any]]:
    """Evaluate each bookmaker independently; one fixture counts once per bucket."""
    groups: dict[tuple[str, str, str, float], list[dict[str, Any]]] = defaultdict(list)
    for bet in bets:
        odds = _num(bet.get("odds"))
        if odds is None:
            continue
        low = math.floor((odds + 1e-10) / width) * width
        groups[(str(bet["market"]), str(bet["selection"]),
                str(bet.get("bookmaker", "UNKNOWN")), round(low, 4))].append(bet)
    rows = []
    for (market, selection, bookmaker, low), raw_sample in groups.items():
        # Repeated imports of the same fixture/book/market must not inflate n.
        sample, seen = [], set()
        for item in raw_sample:
            match_key = (str(item.get("date", "")), str(item.get("league", "")),
                         str(item.get("home_team", "")), str(item.get("away_team", "")))
            if match_key in seen:
                continue
            seen.add(match_key)
            sample.append(item)
        n = len(sample)
        if not n:
            continue
        wins = sum(int(x["won"]) for x in sample)
        profit = sum((float(x["odds"]) - 1.0) if int(x["won"]) else -1.0 for x in sample)
        hit = wins / n
        avg_odds = sum(float(x["odds"]) for x in sample) / n
        rows.append({
            "market": market, "selection": selection, "bookmaker": bookmaker,
            "odds_low": round(low, 2), "odds_high": round(low + width, 2),
            "samples": n, "unique_matches": n, "wins": wins, "losses": n - wins,
            "hit_rate": round(hit, 6), "wilson95_lower": round(wilson_lower(wins, n), 6),
            "avg_odds": round(avg_odds, 4), "roi_pct": round(100 * profit / n, 4),
            "profit_units": round(profit, 3),
            "source_count": len({x.get("source", "") for x in sample}),
            "eligible_min_sample": n >= min_samples,
        })
    return sorted(rows, key=lambda x: (x["market"], x["selection"], x["bookmaker"], x["odds_low"]))

def compare_prices(bets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Compare quoted prices for the same settled fixture/market/selection."""
    groups: dict[tuple[str, str, str, str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for bet in bets:
        book = str(bet.get("bookmaker", ""))
        if book in {"MAX", "AVG"}:
            continue
        key = (str(bet.get("date", "")), str(bet.get("league", "")),
               str(bet["home_team"]), str(bet["away_team"]),
               str(bet["market"]), str(bet["selection"]))
        groups[key].append(bet)
    rows = []
    for key, quotes in groups.items():
        # Keep one quote per bookmaker if source imports accidentally repeat a row.
        unique = {}
        for quote in quotes:
            unique.setdefault(str(quote.get("bookmaker", "")), quote)
        quotes = list(unique.values())
        if len(quotes) < 2:
            continue
        ordered = sorted(quotes, key=lambda x: float(x["odds"]), reverse=True)
        best, worst = ordered[0], ordered[-1]
        rows.append({
            "date": key[0], "league": key[1], "home_team": key[2], "away_team": key[3],
            "market": key[4], "selection": key[5], "quote_count": len(quotes),
            "best_bookmaker": best.get("bookmaker"), "best_odds": float(best["odds"]),
            "lowest_bookmaker": worst.get("bookmaker"), "lowest_odds": float(worst["odds"]),
            "price_spread": round(float(best["odds"]) - float(worst["odds"]), 4),
            "price_spread_pct": round(100 * (float(best["odds"]) / float(worst["odds"]) - 1), 3),
        })
    return sorted(rows, key=lambda x: (x["price_spread_pct"], x["quote_count"]), reverse=True)

def _bootstrap_roi_by_date(picks: list[dict[str, Any]], iterations: int = 1000,
                          seed: int = 20261206) -> dict[str, Any]:
    """Cluster bootstrap by match date to preserve same-day result dependence."""
    daily: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for item in picks:
        day = str(item["date"])
        daily[day][0] += float(item["profit_units"])
        daily[day][1] += 1.0
    days = list(daily.values())
    if len(days) < 2:
        return {"method": "date-cluster bootstrap", "iterations": 0,
                "roi_ci95_low_pct": None, "roi_ci95_high_pct": None}
    rng = random.Random(seed)
    estimates = []
    for _ in range(iterations):
        profit = stake = 0.0
        for _ in range(len(days)):
            p, n = days[rng.randrange(len(days))]
            profit += p
            stake += n
        if stake:
            estimates.append(100.0 * profit / stake)
    estimates.sort()
    lo = estimates[int(0.025 * (len(estimates) - 1))]
    hi = estimates[int(0.975 * (len(estimates) - 1))]
    return {"method": "date-cluster bootstrap", "iterations": iterations,
            "roi_ci95_low_pct": round(lo, 4), "roi_ci95_high_pct": round(hi, 4)}


def chronological_holdout(bets: list[dict[str, Any]], width: float = 0.10,
                         min_train: int = 100, min_test: int = 30,
                         train_fraction: float = 0.80) -> dict[str, Any]:
    """Select rules on earlier dates; evaluate one executable bet per fixture later."""
    executable_bets = [x for x in bets if str(x.get("bookmaker", "")) not in {"MAX", "AVG"}]
    dates = sorted({str(x.get("date", "")) for x in executable_bets if str(x.get("date", ""))})
    if len(dates) < 5:
        return {"status": "insufficient_dates", "dates": len(dates), "candidates": [],
                "portfolio_picks": []}
    split_at = max(1, min(len(dates) - 1, int(len(dates) * train_fraction)))
    train_dates, test_dates = set(dates[:split_at]), set(dates[split_at:])
    train = [x for x in executable_bets if str(x.get("date", "")) in train_dates]
    test = [x for x in executable_bets if str(x.get("date", "")) in test_dates]
    train_buckets = analyze_buckets(train, width, min_train)
    test_buckets = analyze_buckets(test, width, min_test)
    test_map = {(x["market"], x["selection"], x["bookmaker"], x["odds_low"]): x
                for x in test_buckets}
    candidates = []
    for item in train_buckets:
        if not item["eligible_min_sample"] or item["roi_pct"] <= 0:
            continue
        key = (item["market"], item["selection"], item["bookmaker"], item["odds_low"])
        held = test_map.get(key)
        candidates.append({
            "market": item["market"], "selection": item["selection"],
            "bookmaker": item["bookmaker"], "odds_low": item["odds_low"],
            "odds_high": item["odds_high"], "train_samples": item["samples"],
            "train_roi_pct": item["roi_pct"],
            "test_bucket_samples": held["samples"] if held else 0,
            "test_bucket_roi_pct": held["roi_pct"] if held else None,
            "test_bucket_profit_units": held["profit_units"] if held else None,
            "eligible_test_sample": bool(held and held["eligible_min_sample"]),
        })
    eligible_rules = {
        (x["market"], x["selection"], x["bookmaker"], x["odds_low"]): x
        for x in candidates if x["eligible_test_sample"]
    }
    fixture_signals: dict[tuple[str, str, str, str], dict[tuple[str, str], list[tuple[dict[str, Any], dict[str, Any]]]]] = defaultdict(lambda: defaultdict(list))
    for bet in test:
        odds = _num(bet.get("odds"))
        if odds is None:
            continue
        low = round(math.floor((odds + 1e-10) / width) * width, 4)
        rule_key = (str(bet["market"]), str(bet["selection"]),
                    str(bet["bookmaker"]), low)
        rule = eligible_rules.get(rule_key)
        if not rule:
            continue
        fixture = (str(bet["date"]), str(bet["league"]),
                   str(bet["home_team"]), str(bet["away_team"]))
        signal = (str(bet["market"]), str(bet["selection"]))
        fixture_signals[fixture][signal].append((bet, rule))
    portfolio_picks = []
    for fixture, signals in fixture_signals.items():
        # Choose the signal with the strongest training-period ROI; then take
        # the best actual quote among eligible bookmakers for that same signal.
        ranked = []
        for signal, quotes in signals.items():
            score = max(rule["train_roi_pct"] for _, rule in quotes)
            best_quote = max(quotes, key=lambda pair: (float(pair[0]["odds"]), pair[1]["train_roi_pct"]))
            ranked.append((score, signal, best_quote))
        _, signal, (bet, rule) = max(ranked, key=lambda x: (x[0], float(x[2][0]["odds"])))
        won = int(bet["won"])
        odds = float(bet["odds"])
        portfolio_picks.append({
            "date": fixture[0], "league": fixture[1],
            "home_team": fixture[2], "away_team": fixture[3],
            "market": signal[0], "selection": signal[1],
            "bookmaker": bet["bookmaker"], "odds": odds, "won": won,
            "train_roi_pct": rule["train_roi_pct"],
            "profit_units": round(odds - 1.0, 4) if won else -1.0,
        })
    portfolio_picks.sort(key=lambda x: (x["date"], x["league"], x["home_team"], x["away_team"]))
    n = len(portfolio_picks)
    wins = sum(x["won"] for x in portfolio_picks)
    profit = sum(x["profit_units"] for x in portfolio_picks)
    roi = 100.0 * profit / n if n else 0.0
    ci = _bootstrap_roi_by_date(portfolio_picks)
    eligible_bucket_tests = [x for x in candidates if x["eligible_test_sample"]]
    by_market: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for item in portfolio_picks:
        by_market[(item["market"], item["selection"])].append(item)
    market_summary = []
    for (market, selection), items in sorted(by_market.items()):
        market_profit = sum(x["profit_units"] for x in items)
        market_summary.append({
            "market": market, "selection": selection, "unique_matches": len(items),
            "profit_units": round(market_profit, 3),
            "roi_pct": round(100 * market_profit / len(items), 4),
            "bootstrap_95pct_ci": _bootstrap_roi_by_date(
                items, iterations=1000,
                seed=20261206 + sum(ord(ch) for ch in (market + selection))),
        })
    decision = ("HOLDOUT_POSITIVE_REQUIRES_CONFIRMATION"
                if n >= min_test and roi > 0 and ci["roi_ci95_low_pct"] is not None
                and ci["roi_ci95_low_pct"] > 0 else "NO_BET")
    return {
        "status": "ok", "split_method": "chronological by match date",
        "portfolio_rule": "one bet per fixture; training-positive bookmaker/market/selection/odds buckets only; choose signal by training ROI and best eligible listed quote; archived early snapshot is not a guaranteed fill",
        "excluded_non_executable_price_sources": ["MAX", "AVG"],
        "train_fraction": train_fraction, "train_matches_dates": len(train_dates),
        "test_matches_dates": len(test_dates), "train_start": min(train_dates),
        "train_end": max(train_dates), "test_start": min(test_dates),
        "test_end": max(test_dates), "train_min_samples": min_train,
        "test_min_bucket_samples": min_test,
        "train_positive_roi_candidates": len(candidates),
        "test_eligible_candidates": len(eligible_bucket_tests),
        "eligible_bucket_test_observations": sum(x["test_bucket_samples"] for x in eligible_bucket_tests),
        "holdout_aggregate": {
            "decision": decision, "unique_test_matches": n,
            "wins": wins, "losses": n - wins,
            "hit_rate_pct": round(100 * wins / n, 3) if n else 0.0,
            "test_profit_units": round(profit, 3),
            "weighted_roi_pct": round(roi, 4),
            "bootstrap_95pct_ci": ci,
        },
        "by_market_selection": market_summary,
        "top_holdout_roi": sorted(eligible_bucket_tests,
                                  key=lambda x: x["test_bucket_roi_pct"], reverse=True)[:30],
        "candidates": candidates,
        "portfolio_picks": portfolio_picks,
        "warning": "The portfolio takes at most one bet per fixture and is selected only from training-period rules. NO_BET applies unless unique-match holdout ROI is positive and its date-cluster bootstrap 95% lower bound is above zero. This is still historical evidence, not a future guarantee.",
    }

def summarize(bets: list[dict[str, Any]], coverage: dict[str, int],
              width: float = 0.10, min_samples: int = 100) -> dict[str, Any]:
    buckets = analyze_buckets(bets, width, min_samples)
    price_comparisons = compare_prices(bets)
    executable_buckets = [x for x in buckets if x["bookmaker"] not in {"MAX", "AVG"}]
    market_aggregate_buckets = [x for x in buckets if x["bookmaker"] in {"MAX", "AVG"}]
    eligible = [x for x in executable_buckets if x["eligible_min_sample"]]
    best_roi = sorted(eligible, key=lambda x: x["roi_pct"], reverse=True)[:30]
    best_hit = sorted(eligible, key=lambda x: (x["hit_rate"], x["wilson95_lower"]), reverse=True)[:30]
    clv = closing_line_value_report(bets)
    holdout = chronological_holdout(bets, width, min_samples, max(30, min_samples // 2))
    portfolio_picks = holdout.pop("portfolio_picks", [])
    return {
        "system": "ODDS HUNTER X", "version": "1.3.2",
        "source": "football-data.co.uk (free historical CSV archive; attribution required)",
        "odds_timing_note": "Unsuffixed bookmaker odds are archived pre-closing snapshots; C-suffixed 1X2 odds are closing prices. Snapshot prices are not guaranteed execution fills.",
        "portfolio_confidence_method": "1000-iteration deterministic date-cluster bootstrap; overall and per-market 95% ROI intervals",
        "generated_at_utc": datetime.utcnow().isoformat(timespec="seconds") + "Z",
        "matches_with_odds": len({(x["date"], x["home_team"], x["away_team"], x["league"]) for x in bets}),
        "bet_observations": len(bets), "league_match_coverage": coverage,
        "markets_available_from_primary_source": sorted({x["market"] for x in bets if x.get("source") == "football-data.co.uk"}),
        "markets_available_from_supplementary_imports": sorted({x["market"] for x in bets if x.get("source") != "football-data.co.uk"}),
        "markets_available_in_all_loaded_data": sorted({x["market"] for x in bets}),
        "markets_not_claimed_as_available": [m for m in OPTIONAL_MARKETS if m.casefold() not in {x.casefold() for x in {b["market"] for b in bets}}],
        "methodology": {
            "stake": "flat 1 unit per unique fixture in the holdout portfolio; exploratory buckets are descriptive observations",
            "odds_bucket_width": width, "minimum_sample_per_bookmaker": min_samples,
            "confidence_interval": "Wilson 95% lower bound; each bookmaker bucket counts a fixture once",
            "roi": "sum(net return) / total stake; holdout portfolio counts one bet per fixture; excludes account-specific promotions, taxes, price movement and execution failures",
            "limitations": "Unsuffixed odds are archived pre-closing snapshots, not guaranteed executable fills. Closing odds are available only in later seasons/selected books. No bucket is a guarantee; historical ROI is not a future forecast.",
        },
        "price_comparison_count": len(price_comparisons),
        "best_price_comparisons": price_comparisons[:100],
        "executable_bookmaker_bucket_count": len(executable_buckets),
        "market_aggregate_bucket_count": len(market_aggregate_buckets),
        "top_hit_rate_buckets": best_hit,
        "top_roi_buckets": best_roi,
        "market_aggregate_buckets": market_aggregate_buckets,
        "closing_line_value": clv,
        "chronological_holdout": holdout,
        "portfolio_picks": portfolio_picks,
        "all_buckets": buckets,
    }

def write_reports(report: dict[str, Any], bets: list[dict[str, Any]]) -> None:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    (REPORT_DIR / "odds_hunter_x.json").write_text(json.dumps({k: v for k, v in report.items() if k != "portfolio_picks"}, ensure_ascii=False, indent=2), encoding="utf-8")
    portfolio_fields = ["date", "league", "home_team", "away_team", "market", "selection",
                        "bookmaker", "odds", "won", "train_roi_pct", "profit_units"]
    with (REPORT_DIR / "odds_hunter_x_portfolio.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=portfolio_fields)
        writer.writeheader()
        writer.writerows(report.get("portfolio_picks", []))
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
        "eligible_buckets": sum(x["eligible_min_sample"] and x["bookmaker"] not in {"MAX", "AVG"} for x in report["all_buckets"]),
        "holdout_portfolio": report["chronological_holdout"].get("holdout_aggregate"),
        "closing_line_value_observations": report["closing_line_value"].get("clv_observations"),
        "report": "reports/odds_hunter_x.json",
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
