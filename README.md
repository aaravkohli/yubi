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

## Reference run

The default seed 7 report contains two simulated paths. The CLI summary and optional journal describe the primary path, which defaults to Baseline. Use `--stress` to make Stress the primary path. Switching the scenario in the browser changes the data shown throughout the report.

| Result across 50 accounts and 504 sessions | Baseline | Stress |
| --- | ---: | ---: |
| Audited fills | 25,193 | 11,097 |
| Aggregate return after fees | +10.56% | −19.04% |
| Maximum aggregate drawdown | 4.25% | 20.94% |
| Fill-caused compliance breaches | 0 | 0 |
| Unsuitable executions | 0 | 0 |
| Account-sessions outside exposure limits at open | 5 | 178 |
| Account-sessions outside exposure limits at close | 0 | 60 |
| Account-sessions with stale valuations | 0 | 825 |

An account contributes at most one count to each exception row per session, even if it exceeds several limits. The stress journal identifies the affected accounts and whether their exceptions persisted at close.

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
    Audit --> Output["JSON summary and optional JSONL journal"]
    Audit --> Dashboard["Offline dashboard with fills and session closes"]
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

## Inspect a trade in the dashboard

1. Open `portfolio-dashboard.html` and choose Baseline or Stress. For an evaluator-supplied JSON file, the dashboard shows the supplied path.
2. Choose portfolio value, drawdown, or daily fills. Focus the chart and use the arrow keys to move through sessions. Press Enter or select **Inspect session trades** to open the executions for the selected day.
3. Narrow the trade explorer by account, asset, side, or session. Its total traded value and fees update across all matching fills. Select a fill's date to inspect the execution price, order ID, account revision, and cash and shares after settlement.
4. To start from a position, expand **Closing asset allocation** and select an instrument. To investigate a limit, open **View exception log** and use its account and date in the trade explorer.

The standalone HTML embeds the data it displays, so it works offline and its size grows with trading activity. `make dashboard` runs the same evaluation as `make run`.

## Save and verify a run

The first command writes the primary summary and journal alongside the dashboard. The second regenerates the same primary scenario and verifies every journal record in sequence. Both commands use seed 7.

```sh
make run ARGS='--output summary.json --audit audit.jsonl'
PYTHONPATH=src python3 -m portfolio run --verify-audit audit.jsonl
```

The baseline reference audit SHA-256 is `d6fbb79b27d5177c76b334a8e809e611aa1677c7aa2123ea1c54082a63aec5f4`. Use `audit_sha256` to compare replays across machines. To produce a custom dashboard, pass `--input scenario.json --dashboard evaluation.html` to the run command. In Docker, use a writable mounted directory for any requested output files.

## Submission report

Run `make submission` from the frozen checkout to print the report with its exact commit SHA. The annotated `submission-problem-5-final` tag contains the rendered report. To read that copy directly after cloning the repository, use the following command.

```sh
git for-each-ref --format='%(contents)' refs/tags/submission-problem-5-final
```
