# Autonomous Portfolio Management System

A deterministic multi-agent simulator that manages 50 separately mandated portfolios over 504 trading sessions, representing two simulated years. It generates, executes, and independently audits trades in a long-only, single-currency market. The default run exercises 25,200 account-sessions.

## Run the evaluation

```sh
make run
```

Use Python 3.11 or later and Make. The sample market and client book are generated from seed 7 as part of the run. The Make target also builds an offline report at `portfolio-dashboard.html`. The CLI writes a JSON summary to standard output and exits with code 2 on invalid input or any reconciliation failure. The application uses only the Python standard library.

For an immutable runtime, the Dockerfile pins the official Python 3.14.2 multi-platform image by digest. The running container needs no network access.

```sh
docker build -t yubi-portfolio . && docker run --rm --network none yubi-portfolio
```

## Agent workflow

```mermaid
flowchart LR
    Feed["Session quotes and mandate updates"] --> Market["Market agent"]
    Market --> Allocation["Client allocation agent"]
    Allocation --> Execution["Execution agent"]
    Feed --> Execution
    Execution --> Compliance["Compliance agent"]
    Compliance --> Execution
    Execution --> Ledger["Account ledger and venue capacity"]
    Ledger --> Audit["Independent audit agent"]
    Feed --> Audit
    Audit --> Output["Summary and optional JSONL journal"]
```

1. The market agent updates executable marks, while allocation scores use prices observed through the previous completed session. Missing or halted quotes affect execution eligibility immediately.
2. The allocation agent computes constrained target weights from each mandate, then converts differences into whole-share orders. Targets leave headroom under exposure ceilings. A drift band avoids unnecessary trading. An account with a passive exception proposes corrective sells, and a drawdown stop turns off its buys.
3. The execution agent applies new mandates at the session boundary and rotates client priority daily. Within an account, sells precede buys. One lock protects the ledger, order receipts, fees, turnover, and shared venue capacity. Quantities may be reduced and rechecked before settlement.
4. The compliance agent evaluates the exact post-fee portfolio before approving a fill. The audit agent replays accepted fills from starting cash using its own accounting and constraints. It checks the resulting exposures, position and cash balances, revisions, and counters against the execution ledger.

## Invariants

| Control | Rule |
| --- | --- |
| Suitability | Purchases require an allowed sleeve and risk tier and must pass the symbol and tag restrictions. |
| Portfolio limits | Post-fee cash, individual weights, sleeve weights, and risk-weighted exposure are checked in integer cents and basis points. Risk exposure is the sum of each position value multiplied by its asset risk weight, divided by NAV. |
| Funding and custody | Cash and whole-share inventories cannot go negative. Each fill changes cash by signed notional and fees, and NAV falls by precisely the fee at the execution mark. |
| Turnover and liquidity | Gross daily notional across buys and sells is capped against opening account NAV. All clients consume the same per-symbol daily volume budget. |
| Freshness | Accounts with an unquoted holding cannot trade. Last known marks are still reported for valuation and flagged as stale. A halt can supply a current mark while preventing fills in that symbol. |
| Retry and isolation | Order IDs are single-use within a session. The day and account revision bind an order to the state it saw. Cash, inventory, and revisions are private to each account. |
| Passive exposure | A market move or mandate change can put an existing holding outside limits before a trade. The venue blocks buys and permits only sales that improve at least one exception without creating or worsening any other exception. Restricted positions are measured in shares and exposure limits in NAV ratios. |

The summary distinguishes fill-caused breaches and unsuitable buys from passive exposure exceptions at the open or close. A blocked or unpriced holding can leave a passive exception outstanding. The audit journal lists those accounts and rules by session. The simulator models market orders at supplied session prices, fixed basis-point fees rounded up to a cent, and immediate settlement.

## Stress, replay, and custom evaluation

```sh
make test
make benchmark ARGS='--scale'
make run ARGS='--seed 19 --stress --audit audit.jsonl --per-account'
make run ARGS='--seed 19 --stress --verify-audit audit.jsonl'
PYTHONPATH=src python3 -m portfolio generate --seed 19 --stress --output scenario.json
make run ARGS='--input scenario.json --output summary.json'
```

The stress generator adds correlated price gaps, volume shortages, missing quotes, halts, and temporary mandate tightening. The generator and runner share the same input format. Every run prints a scenario SHA-256 and a canonical audit SHA-256. Timings vary by machine and are outside the audit hash. Per-account output includes ending cash, positions, drawdown, return, fills, fees, and exception counts.

### Evaluation JSON contract

| Object | Fields |
| --- | --- |
| Root | `assets`, `clients`, and `sessions` arrays. Optional `market` with `fee_bps` and `participation_bps`, defaulting to 5 and 1,000. |
| Asset | Unique `symbol`, `sleeve`, `risk_tier` from 1 to 5, `risk_weight_bps`, optional `tags` string array. |
| Client | Unique `account_id`, positive integer `cash_cents`, and `mandate`. Each account starts in cash. |
| Mandate | `max_risk_tier`, `max_risk_bps`, `min_cash_bps`, `max_position_bps`, `sleeve_caps_bps` (object keyed by sleeve), `max_turnover_bps`, `drawdown_stop_bps`, `rebalance_band_bps`, optional `banned_tags` and `banned_symbols` string arrays. An omitted sleeve has a zero cap. |
| Session | Strictly increasing ISO `day`, `quotes` keyed by symbol, optional `mandates` keyed by account ID. A mandate update replaces the full previous mandate. |
| Quote | Positive integer `price_cents`, nonnegative integer `volume` in shares, and optional boolean `halted`. Missing quotes may be omitted from the object. |

All basis-point fields take integers from 0 to 10,000. A drawdown stop of 0 pauses buys after any drawdown. Price, initial cash, and quoted volume accept up to 10¹⁵ in their respective units. The input loader rejects duplicate JSON keys, unknown fields or identifiers, and out-of-order dates. The scheduler operates on arbitrary assets, clients, and sleeve names from the input.

Run `make submission` from the frozen checkout to render the Problem 5 technical report with its exact Git commit SHA. The annotated `submission-problem-5-explorer` tag also carries the rendered report.

## Interactive dashboard

Open `portfolio-dashboard.html` after `make run`. The HTML embeds daily closes and account results from the same audited run as the JSON summary. Generated markets include a second scenario for baseline/stress comparison. An input file displays only the supplied scenario. Switch between NAV, drawdown, and daily fills. Select a chart session, account, or closing asset allocation to see its executions. The trade explorer filters by account, asset, side, and date and recalculates matched notional and fees. The report embeds all fills locally, so file size grows with trading activity. Both modes work offline.

```sh
make run ARGS='--seed 19 --audit audit.jsonl --output summary.json'
make run ARGS='--input scenario.json --dashboard evaluation.html'
```

`make dashboard` also runs the integrated evaluation. To produce only the JSON output, run `PYTHONPATH=src python3 -m portfolio run`. The container supports the same `run --dashboard PATH` option using a writable mounted output directory.
