# BENQI: Liquid Staking and Lending on Avalanche

Is BENQI growing or shrinking once the AVAX price is removed, and how important is it to Avalanche staking?

**Live page:** https://ali3n110.github.io/benqi-dashboard/

A static page and a daily Python job. The job reads contracts at the last block of each UTC day, checks the results against a second path, and publishes only if every required check passes. This is an independent project, not affiliated with BENQI. Nothing here is financial advice.

## What it shows

- **Overview:** USD value against AVAX staked, each change split into price, net flows and rewards, fees, revenue, and TVL with and without double counting.
- **Liquid Staking:** stakes and unstake requests, the unstaking queue before and after November 24, 2026, BENQI's share of Avalanche staking, validators, where sAVAX is held, and its market price against redemption.
- **Lending:** all core markets, deposits and loans in tokens and USD, health factors, price stress, liquidations, concentration, and legacy markets.
- **QI:** staked QI, Miles and Ignite.

## Sources

| Data | Source | Second path |
|---|---|---|
| sAVAX supply, backing, rate | Contract at a fixed block | All mint, burn, reward and claim events since launch; lending oracle |
| Unstaking queue | Events | Contract balance and amount owed, both exact |
| Delegations | P-Chain API | Validator totals; Avalanche Builder Hub (logged) |
| Lending markets | Contracts with interest accrued in the same call | Sum over every borrower; DefiLlama |
| Health factors | Account balances and oracle prices | `getAccountLiquidity()` |
| Fees and revenue | Reward events and borrow indexes | DefiLlama |
| AVAX price | Chainlink feed on chain | DefiLlama |

Event logs come from a public Avalanche node, with Routescan as fallback. All sources are free and need no key. Formulas and choices are in [docs/DECISIONS.md](docs/DECISIONS.md).

## Files

- `scripts/build_data.py` runs the pipeline in `scripts/benqi/`. Exit codes: 0 published or already current, 1 a source failed, 2 a check failed.
- `scripts/verify_headlines.py` recalculates every KPI without using any pipeline code. Give it a URL to test the live page.
- `scripts/check_render.py` opens the page in headless Chrome and fails if a chart or table is missing.
- `scripts/backfill_delegations.py` can rebuild past delegations. It has not been completed, so that history starts with the dashboard.
- `data/*.json` is what the page reads. `data/validation.json` lists every check, `data/health.json` the state of the last run.
- `data/cache/` holds daily readings and events, so each run only fetches what is new.

## Run it

Python 3.12, no packages.

```
python -m unittest discover -s tests
python scripts/build_data.py
python scripts/verify_headlines.py
python -m http.server
```

A GitHub Action runs every day at 02:23 UTC, with a second try at 07:41 UTC. If a check fails, the last good data stays online and the page says it is stale.

## License

MIT for the code. uPlot is included under its own MIT license.
