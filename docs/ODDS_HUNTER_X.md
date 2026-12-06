# ODDS HUNTER X

Historical football bookmaker-odds research module integrated into FootyStats Betting Analyzer.

## What it does
- Downloads free historical CSV files from football-data.co.uk (concurrent retrieval with retry handling).
- Extracts actual bookmaker prices for 1X2 and Over/Under 2.5 when present.
- Creates one observation per bookmaker, market and selection.
- Buckets decimal odds (default width 0.10), with each bookmaker analyzed separately.
- Deduplicates repeated fixture/bookmaker observations so one match cannot inflate a bucket's sample size.
- Selects positive-ROI bookmaker/market/selection/odds buckets on the first 80% of match dates and evaluates them on the later 20% holdout period.
- Builds a conservative holdout portfolio with at most one bet per fixture, choosing the market signal using training ROI and the best eligible listed bookmaker quote. The archived early snapshot is a price proxy, not proof that a user could fill the bet at that exact price.
- Computes a deterministic date-cluster bootstrap 95% confidence interval; the decision remains `NO_BET` unless the unique-fixture holdout ROI is positive and its lower confidence bound exceeds zero.
- Compares early snapshot 1X2 prices with the same bookmaker's closing odds when complete closing triples are available, reporting de-vigged closing-line value (CLV).
- Reports sample size, hit rate, Wilson 95% lower confidence bound, average price and flat-stake ROI.
- Treats unsuffixed Football-Data odds as an archived early/pre-closing snapshot, not a guaranteed executable fill; closing prices are only available in later seasons and selected books.
- Exports JSON and CSV reports.

## Run locally
```bash
pip install -r requirements.txt
python -m app.odds_hunter_x --download --start-year 2000
```

To analyze already downloaded files without network access:
```bash
python -m app.odds_hunter_x
```

## Reports
- `reports/odds_hunter_x.json`
- `reports/odds_hunter_x_buckets.csv`
- `reports/odds_hunter_x_observations.csv`
- `reports/odds_hunter_x_portfolio.csv`

The JSON report includes `chronological_holdout`, with train/test date boundaries, bucket-level test diagnostics and a unique-fixture portfolio result. It also records overall and per-market date-cluster bootstrap confidence intervals to avoid treating same-day results as independent. It also includes `closing_line_value`, comparing same-book opening snapshots with de-vigged closing probabilities where full closing odds are available. Buckets are selected using training data only; holdout metrics are not used to select them. The portfolio gate returns `NO_BET` unless its out-of-sample ROI is positive and the date-cluster bootstrap 95% lower bound is above zero, even if isolated odds buckets show positive results. `MAX` and `AVG` market aggregates are reported separately and excluded from executable bookmaker signals and holdout decisions.

## Data coverage and honesty
The free primary archive contains reliable bookmaker odds mainly for 1X2 and O/U 2.5, with coverage varying by season and bookmaker. This module does NOT fabricate BTTS, HT/FT, corners, cards, correct-score or Asian-handicap prices. Those markets can be added through a second normalized odds file once a lawful/free source supplies both the price and settled outcome. Match results alone are not enough to backtest a betting market's ROI.

### Additional free-market import: Footiqo

For wider market coverage, manually export the **Odds** table as CSV from a public Footiqo league page and place the file in `data/odds_hunter/import/`. The adapter recognizes the public export columns for H/D/A, Over/Under 0.5–4.5 and BTTS Yes/No, calculates settled outcomes from the included full-time score, and labels the price source as 1xBet via Footiqo. It never invents a missing price. This is a manual export/import path, not an automated Footiqo scraper.

## Interpretation
- A high hit rate at short odds can still lose money.
- A positive historical ROI is not a guarantee or a forecast.
- Use minimum sample gates and confidence intervals.
- Keep chronological holdout testing separate from exploratory bucket discovery to reduce overfitting.
- Source attribution: football-data.co.uk.

No automatic betting or wagering is performed.

## Supplementary market imports

To analyze historical prices for BTTS, HT/FT, corners, cards, correct score, double chance, team goals, Asian handicap or other markets, place CSV files in `data/odds_hunter/import/` using this exact normalized schema:

```csv
date,league,home_team,away_team,bookmaker,market,selection,odds,won,source
2024-08-01,Example League,Home FC,Away FC,BookA,BTTS,Yes,1.85,1,licensed-or-public-source-name
2024-08-01,Example League,Home FC,Away FC,BookA,HT/FT,1/X,18.0,0,licensed-or-public-source-name
```

- `date`: YYYY-MM-DD (or a recognized day/month date)
- `odds`: actual decimal bookmaker price greater than 1.00
- `won`: settled outcome, exactly 1 or 0
- `source`: dataset/source attribution

The importer validates prices and settled outcomes. It does not derive a price from a score, and it does not treat result-only datasets as odds datasets. Keep the source's license and attribution terms with every imported file.
