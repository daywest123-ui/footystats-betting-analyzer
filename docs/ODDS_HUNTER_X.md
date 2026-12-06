# ODDS HUNTER X

Historical football bookmaker-odds research module integrated into FootyStats Betting Analyzer.

## What it does
- Downloads free historical CSV files from football-data.co.uk.
- Extracts actual bookmaker prices for 1X2 and Over/Under 2.5 when present.
- Creates one observation per bookmaker, market and selection.
- Buckets decimal odds (default width 0.10).
- Reports sample size, hit rate, Wilson 95% lower confidence bound, average price and flat-stake ROI.
- Exports JSON and CSV reports.

## Run locally
```bash
pip install -r requirements.txt
python -m app.odds_hunter_x --download --start-year 2015
```

To analyze already downloaded files without network access:
```bash
python -m app.odds_hunter_x
```

## Reports
- `reports/odds_hunter_x.json`
- `reports/odds_hunter_x_buckets.csv`
- `reports/odds_hunter_x_observations.csv`

## Data coverage and honesty
The free primary archive contains reliable bookmaker odds mainly for 1X2 and O/U 2.5, with coverage varying by season and bookmaker. This module does NOT fabricate BTTS, HT/FT, corners, cards, correct-score or Asian-handicap prices. Those markets can be added through a second normalized odds file once a lawful/free source supplies both the price and settled outcome. Match results alone are not enough to backtest a betting market's ROI.

## Interpretation
- A high hit rate at short odds can still lose money.
- A positive historical ROI is not a guarantee or a forecast.
- Use minimum sample gates and confidence intervals.
- Keep chronological holdout testing separate from exploratory bucket discovery to reduce overfitting.
- Source attribution: football-data.co.uk.

No automatic betting or wagering is performed.
