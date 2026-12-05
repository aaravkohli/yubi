# Submission Header: Problem 5 – Autonomous Portfolio Management System

Candidate Name: Aarav Kohli

Institution & Roll Identifier: VIT Chennai | 23BCE1960

GitHub Repository Link: https://github.com/aaravkohli/yubi

Target Commit Hash: `<resolved from HEAD>`

## 1. Problem Definition

Run autonomous, long-only portfolio management for 50 clients across 504 sessions. Each account has its own suitability rules, liquidity needs, and risk ceilings. Every simulated fill must clear its active mandate, and any limit exception created by price movement or a mandate change must be surfaced and remediated when executable.

## 2. Solution Approach with Use Case

1. Load a client book, mandates, and session quotes. For example, a moderate-risk client may permit equities and exclude fossil-fuel exposure.
2. Each session, use prior close signals to propose buffered allocations. Rebalance in whole shares when positions move beyond the client's drift band.
3. Reassess every order against its active mandate and the shared venue budget. If the moderate-risk client bans a security it already holds, stop new buys and attempt an allowed unwind.
4. Independently replay accepted fills and publish reconciled account results and outstanding exceptions.

Headroom and drift bands sacrifice some capital deployment and responsiveness in exchange for lower turnover and fewer passive exceptions.

## 3. User Interface Design

Run `make run` and open `portfolio-dashboard.html`. Select a session, account, or holding to inspect executions. The trade explorer reports matched notional and fees and exposes post-fill cash and inventory. For generated scenarios, the dashboard includes baseline and stress paths. The CLI summary and optional JSON Lines audit journal describe the primary path. Replay verifies each record in sequence.

## 4. System Architecture & Technical Approach

The market agent calculates lagged exponentially weighted return and move magnitude. The allocation agent ranks admissible assets by bounded signal and asset risk, then allocates residual basis points under cash, symbol, sleeve, and risk budgets. Risk is the sum of risk-weighted position values divided by account NAV. The execution agent and compliance gate approve and commit exact integer-cent fills. A separate audit agent reconstructs balances, exposure, turnover, and volume from the same session inputs and the append-only fill sequence. Dictionaries index accounts and symbols. Canonical JSON and session priority rotation make replay deterministic.

## 5. Invariants, Concurrency & Edge Conditions

Each fill preserves nonnegative cash, nonnegative whole shares, and NAV conservation net of rounded fees. Buys obey suitability, current exposure bounds, and the drawdown stop. A single venue lock protects account revisions, one-use session order IDs, cumulative daily turnover, and shared per-symbol capacity. Stale holdings and halts block execution. The tests exercise concurrent duplicate orders, races for scarce volume, fees at exposure boundaries, policy changes, missing prices, and deliberately corrupted fills.

## 6. Empirical Benchmarks & Performance Metrics

The seed 7 baseline recorded 25,193 fills. All five opening exposure exceptions cleared by session close. The paired stress run recorded 11,097 fills and 60 account-sessions with outstanding closing exceptions.

In simulation benchmarks on Apple M2 (8 cores, 16 GB), macOS 27.2.1 and CPython 3.14.2, the 12-asset synthetic workloads used 504 sessions, a five-basis-point fee, and 10% volume participation. Across seeds 7, 19, and 43 with 50 clients, baseline median runtime was 2.30 s with a 6.84 ms median per-run p95 session. Aggregate returns were 10.56–12.89% versus 0% for all cash, with annualized Sharpe of 1.16–1.37 at a zero risk-free rate. Stress median runtime was 1.63 s, with drawdowns of 19.16–20.94% and 60–156 closing passive exception account-sessions per run. The 500-client run took 21.37 s with 62.85 ms p95. All 382,574 fills passed independent replay, with zero fill-caused breaches and zero unsuitable executions.

## 7. Trade-Off Analysis & Scalability Limits

The model uses a linear risk proxy, fixed fees, and quoted prices with shared capacity. This keeps risk and accounting independently verifiable and leaves market impact and correlation modeling for extensions. A 500-client, 120-session profile spent 4.12 s in allocation, 3.45 s in execution checks, and 3.35 s in replay. Parallelize allocation across account shards and merge proposals in deterministic venue order. Replay accounts in parallel after recording authoritative shared-volume order. Simultaneous weight exceptions can require atomic basket remediation when no single sale satisfies every limit.

## 8. AI Assistance Audit Log

OpenAI Codex (GPT-6) assisted with design, implementation, tests, and documentation. A regression test caught an error in the initial compliance gate. Exit fees reduced NAV, making a second newly restricted holding appear larger as a percentage of NAV and blocking the sale. The gate and independent auditor now check restricted holdings in shares and use exact NAV ratios for weight limits.
