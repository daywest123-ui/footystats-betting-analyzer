# FootyStats Betting Analyzer

FootyStats football match analysis and betting signal system.

## Project goal

Analyze football matches using statistical data and produce transparent signals for:

- Match result (1X2)
- Over/Under goals
- Both Teams To Score (BTTS)
- Team goals
- First-half markets
- HT/FT 9-outcome matrix
- Corners/cards when reliable data is available

The system is designed for analysis and paper/backtesting first. It does not place bets automatically.

## Architecture

1. Data ingestion
2. Data normalization
3. Feature engineering
4. Multi-engine probability model
5. HT/FT venue-aware model
6. Value calculation
7. Risk / NO BET gating
8. Backtesting and calibration
9. Persistent learning
10. Reporting / notifications
11. Optional Coda synchronization

## Data source

FootyStats will be the primary statistical source. The keyless open-data layer uses public football datasets and DataFC/Sofascore where available. API credentials, if required by the chosen access method, must be stored in environment variables and never committed to Git.

## Signal categories

- BANKO: high model confidence and sufficient supporting data
- VALUE: model probability materially exceeds implied market probability
- SURPRISE: lower-confidence, higher-variance opportunity
- NO BET: insufficient data, excessive risk, missing market price, or weak evidence

No signal is guaranteed to win. Historical backtesting and calibration are required before relying on any model output.

## Open-source intelligence layer

The project includes an optional DataFC (Sofascore-backed) intelligence layer for:

- historical HT/FT frequencies
- first-half draw / scoreless-half rates
- second-half 1+ and 2+ goal rates
- recent home/away HT/FT patterns
- H2H as a secondary, down-weighted signal
- fair-odds calculation from model probability
- no bookmaker price is invented

The venue-aware HT/FT engine evaluates exactly nine outcomes:

1/1, 1/X, 1/2, X/1, X/X, X/2, 2/1, 2/X, 2/2

Home-team home history and away-team away history are the primary evidence; H2H is secondary and capped at 10%.

## Coda dashboard

A matching Coda workspace is maintained as the analysis control center:

- Match table
- Market table
- HT/FT matrix
- Model weights
- Learning / backtest log
- Data-source register
- Top Confidence and Value candidate views

Optional GitHub Actions to Coda synchronization is available through app/coda_sync.py.

To enable it, create a Coda API token and add it to the repository as CODA_API_TOKEN.

The workflow uses the existing Coda document and match-table IDs configured in .github/workflows/daily-football-scan.yml.

## Mobile design

A Figma mobile dashboard was created for the MATCH ANALYZER X interface, including:

- overview dashboard
- match detail
- 1X2 probability cards
- HT/FT 9-outcome matrix
- fair/value gate
- mobile-first layout

## Automation

The GitHub Actions scanner runs on a six-hour schedule, can be started manually, installs dependencies, runs unit tests, executes the automatic fixture scan, runs the downstream analysis stages, publishes a summary, saves the report artifact, and can optionally sync scanned fixtures into Coda.

## Testing

Changes to the HT/FT engine include regression tests in app/test_htft_matrix.py.

The CI pipeline must pass unit tests before downstream analysis stages are trusted.

## ODDS HUNTER X — historical bookmaker odds research

A dedicated research module has been added to the existing project.

- Downloads free historical match/odds CSVs from football-data.co.uk (default seasons 2000 onward, 19 supported divisions).
- Evaluates 1X2 and Over/Under 2.5 prices where actual bookmaker quotes exist.
- Separates bookmaker quotes from market maximum/average aggregates.
- Compares the best and worst quoted price for the same match/market/selection.
- Measures odds-band sample size, hit rate, Wilson 95% lower bound and flat-stake ROI.
- Imports other historical markets (BTTS, HT/FT, corners, cards, correct score, double chance, team goals and handicaps) from the normalized CSV schema described in docs/ODDS_HUNTER_X.md.
- Never invents missing prices or treats result-only data as a historical odds record.

Run locally:
```bash
python -m app.odds_hunter_x --download --start-year 2000
```

## ODDS DNA — cross-market discovery

ODDS DNA builds on the actual historical bookmaker observations collected by ODDS HUNTER X. It tests relationships such as “1X2 home odds near 1.70 → Over 2.5” by matching the same fixture and bookmaker, then comparing the target-market hit rate with its historical baseline.

- Default odds bands are 0.05 wide.
- Predictor and target must be different markets.
- Each fixture/bookmaker/market/selection is counted once.
- MAX/AVG aggregate quotes are excluded by default.
- Earlier match dates are used for discovery; later dates are a strict holdout.
- Reports sample counts, conditional hit rates, baseline rates, percentage-point lift and Wilson 95% lower bounds.
- Uses settled full-time scores to calculate conditional exact-score frequencies (without inventing correct-score prices).
- A rule is flagged only when its lift persists in the holdout and its holdout Wilson lower bound exceeds the training baseline.

Run:
```bash
python -m app.odds_dna_cross_market
python -m unittest app.test_odds_dna_cross_market -v
```

See [docs/ODDS_DNA.md](docs/ODDS_DNA.md) for methodology and limitations. The primary free archive mainly covers 1X2 and Over/Under 2.5; BTTS and other markets require real supplementary odds exports. Cross-market hit rates are not automatically profitable bets: price, margin, and prospective paper results must be evaluated separately.

The GitHub Actions workflow `ODDS HUNTER X + ODDS DNA Historical Research` runs monthly and can be started manually from the Actions tab.
