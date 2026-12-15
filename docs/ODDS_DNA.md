# ODDS DNA — Cross-Market Discovery

ODDS DNA studies relationships such as:

- Home win (1X2) odds around 1.70 → historical Over 2.5 frequency
- BTTS Yes odds → 1X2 / total-goals / exact-score outcome frequencies
- Over 2.5 odds → home/away win and scoreline frequencies

## Run

First download/load the historical odds archive:

```bash
python -m app.odds_hunter_x --download --start-year 2000
```

Then run cross-market discovery:

```bash
python -m app.odds_dna_cross_market
python -m unittest app.test_odds_dna_cross_market -v
```

Outputs:

- `reports/odds_dna_cross_market.json`
- `reports/odds_dna_cross_market.csv`

## Method

- Uses only actual historical bookmaker prices and settled market outcomes already present in ODDS HUNTER X observations.
- Matches predictor and target observations on the same fixture and bookmaker.
- The predictor and target must be different markets.
- Default odds-band width is 0.05 (e.g. 1.70–1.75); change with `--bucket-width`.
- Deduplicates each fixture/bookmaker/market/selection so duplicate CSV rows do not inflate sample size.
- Excludes MAX/AVG market aggregates by default; they are not executable bookmaker quotes.
- Splits chronologically by unique match date: earliest 80% for discovery, latest 20% for holdout evaluation.
- Reports training and holdout sample counts, hit rates, target-market baseline, lift in percentage points and Wilson 95% lower bound.
- Adds exact-score outcome targets (e.g. 2-1) from settled full-time scores carried by the source observations. These are score frequencies, not correct-score bookmaker prices.
- An evidence gate passes only if the lift is at least 5 percentage points in both periods and the holdout Wilson lower bound exceeds the training baseline.

## Important limits

A 90% conditional hit rate is not automatically a good bet. The target market's price and payout must be evaluated separately for expected value and ROI. The primary free football-data.co.uk archive mainly covers 1X2 and Over/Under 2.5; BTTS and other markets require real supplementary odds exports in the normalized schema documented in ODDS HUNTER X. Exact-score frequencies can be studied from the settled full-time scores carried by the historical observations. A correct-score betting value calculation still requires a real historical/current correct-score price; the system never fabricates one.

ODDS DNA is research and paper-testing only. It does not place bets and does not guarantee results.
