from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, timedelta
from threading import Barrier
import unittest

from portfolio.audit import AuditAgent, AuditError
from portfolio.execution import ExecutionAgent
from portfolio.model import Asset, Client, Mandate, MarketRules, Order, Quote, Session

DAY = date(2025, 1, 2)
ASSETS = {
    "A": Asset("A", "equity", 2, 2_000, frozenset({"screened"})),
    "B": Asset("B", "equity", 3, 5_000),
}
POLICY = Mandate(5, 10_000, 0, 10_000, {"equity": 10_000}, 10_000, 10_000, 0)
QUOTES = {symbol: Quote(100, 100_000) for symbol in ASSETS}


def ordered(venue, day=DAY, mandates=None, quotes=None):
    session = Session(day, QUOTES if quotes is None else quotes, mandates or {})
    venue.open(session)
    return session


def place(venue, order_id, symbol="A", side="buy", size=1, *, account="one", day=DAY, resize=False):
    revision = venue.account(account).revision
    return venue.submit(Order(order_id, account, day, revision, symbol, side, size), allow_resize=resize)


class ExecutionTests(unittest.TestCase):
    def venue(self, cash=10_000, mandate=POLICY, rules=MarketRules(), second=None):
        clients = (Client("one", cash, mandate),)
        if second is not None:
            clients += (Client("two", cash, second),)
        return ExecutionAgent(ASSETS, clients, rules)

    def test_unsuitable_asset_rejected_without_mutation(self):
        for limited in (
            replace(POLICY, banned_tags={"screened"}),
            replace(POLICY, banned_symbols={"A"}),
            replace(POLICY, max_risk_tier=1),
            replace(POLICY, sleeve_caps_bps={}),
        ):
            with self.subTest(limited=limited):
                venue = self.venue(mandate=limited)
                ordered(venue)
                self.assertEqual(place(venue, "blocked").reason, "unsuitable_asset")
                ledger = venue.close()
                self.assertEqual(ledger.accounts["one"].cash_cents, 10_000)
                self.assertEqual(ledger.accounts["one"].revision, 0)
                self.assertEqual(ledger.fills, ())

    def test_caps_and_cash_include_rounded_fee(self):
        venue = self.venue(cash=1_000, mandate=replace(POLICY, min_cash_bps=5_000))
        ordered(venue)
        self.assertEqual(place(venue, "too-much", size=5).reason, "would_breach_exposure")
        fill = place(venue, "resized", size=5, resize=True).fill
        self.assertIsNotNone(fill)
        self.assertEqual((fill.order.quantity, fill.cash_after_cents, fill.fee_cents), (4, 599, 1))
        self.assertEqual(place(venue, "short", side="sell", size=5).reason, "insufficient_units")

    def test_position_sleeve_and_risk_caps(self):
        for limited in (
            replace(POLICY, max_position_bps=2_000),
            replace(POLICY, sleeve_caps_bps={"equity": 2_000}),
            replace(POLICY, max_risk_bps=400),
        ):
            with self.subTest(limited=limited):
                venue = self.venue(cash=1_000, mandate=limited, rules=MarketRules(fee_bps=0))
                ordered(venue)
                self.assertEqual(place(venue, "cap", size=3).reason, "would_breach_exposure")
                self.assertEqual(place(venue, "at-cap", size=2).fill.order.quantity, 2)

    def test_turnover_opening_equity_both_sides_and_session_reset(self):
        venue = self.venue(cash=1_000, mandate=replace(POLICY, max_turnover_bps=5_000))
        ordered(venue)
        self.assertIsNotNone(place(venue, "buy", size=4).fill)
        self.assertEqual(place(venue, "sell-too-much", side="sell", size=2).reason, "turnover_limit")
        next_day = DAY + timedelta(days=1)
        venue.close()
        ordered(venue, next_day)
        self.assertEqual(place(venue, "buy", side="sell", size=4, day=next_day).fill.shares_after, 0)
        self.assertEqual(place(venue, "late", day=DAY).reason, "inactive_session")

    def test_missing_marks_and_halts_fail_closed(self):
        venue = self.venue()
        ordered(venue)
        self.assertIsNotNone(place(venue, "buy").fill)
        venue.close()
        next_day = DAY + timedelta(days=1)
        ordered(venue, next_day, quotes={"B": QUOTES["B"]})
        self.assertEqual(place(venue, "stale", "B", day=next_day).reason, "stale_valuation")
        venue.close()
        day = next_day + timedelta(days=1)
        ordered(venue, day, quotes={"A": Quote(100, 10_000, True)})
        self.assertEqual(place(venue, "halted", "A", side="sell", day=day).reason, "halted_asset")
        self.assertEqual(place(venue, "absent", "B", day=day).reason, "missing_quote")

    def test_drawdown_blocks_buys_and_allows_sell(self):
        venue = self.venue(cash=1_000, mandate=replace(POLICY, drawdown_stop_bps=500))
        ordered(venue)
        self.assertIsNotNone(place(venue, "buy", size=8).fill)
        venue.close()
        next_day = DAY + timedelta(days=1)
        ordered(venue, next_day, quotes={"A": Quote(70, 10_000), "B": QUOTES["B"]})
        self.assertEqual(place(venue, "caught", "B", day=next_day).reason, "drawdown_stop")
        self.assertIsNotNone(place(venue, "reduce", day=next_day, side="sell", size=8).fill)

    def test_sell_can_reduce_one_of_two_simultaneously_restricted_positions(self):
        venue = self.venue()
        ordered(venue)
        self.assertIsNotNone(place(venue, "buy-a", "A").fill)
        self.assertIsNotNone(place(venue, "buy-b", "B").fill)
        venue.close()
        next_day = DAY + timedelta(days=1)
        restricted = replace(POLICY, banned_symbols={"A", "B"})
        ordered(venue, next_day, {"one": restricted})
        self.assertIsNotNone(place(venue, "exit-a", "A", side="sell", day=next_day).fill)
        self.assertIsNotNone(place(venue, "exit-b", "B", side="sell", day=next_day).fill)
        self.assertEqual(venue.account("one").shares, {})

    def test_sell_does_not_create_a_fee_induced_weight_breach(self):
        venue = self.venue(cash=1_002)
        ordered(venue)
        self.assertIsNotNone(place(venue, "small", "A").fill)
        self.assertIsNotNone(place(venue, "half", "B", size=5).fill)
        venue.close()
        next_day = DAY + timedelta(days=1)
        ordered(venue, next_day, {"one": replace(POLICY, max_position_bps=5_000)})
        self.assertEqual(place(venue, "tips-cap", "A", side="sell", day=next_day).reason, "would_breach_exposure")
        self.assertEqual(venue.account("one").shares, {"A": 1, "B": 5})

    def test_duplicate_and_stale_orders_are_atomic_under_concurrency(self):
        venue = self.venue()
        ordered(venue)
        first = Order("once", "one", DAY, 0, "A", "buy", 2)
        distinct = replace(first, order_id="other")
        start = Barrier(8)

        def submit(index):
            start.wait(timeout=5)
            return venue.submit(first if index < 7 else distinct)

        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(submit, range(8)))
        self.assertEqual(sum(d.fill is not None for d in outcomes), 1)
        self.assertEqual(sum(d.reason == "duplicate_order" for d in outcomes), 6)
        self.assertEqual(sum(d.reason == "stale_revision" for d in outcomes), 1)
        self.assertEqual(venue.account("one").shares, {"A": 2})

    def test_two_accounts_share_same_atomic_liquidity_budget(self):
        venue = self.venue(second=POLICY)
        ordered(venue, quotes={"A": Quote(100, 60)})
        start = Barrier(2)

        def submit(account_id):
            start.wait(timeout=5)
            return venue.submit(Order(account_id, account_id, DAY, 0, "A", "buy", 5), allow_resize=True)

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(submit, ["one", "two"]))
        self.assertEqual(sorted(d.fill.order.quantity for d in outcomes), [1, 5])
        self.assertEqual(venue.close().used_volume, {"A": 6})

    def test_bad_sizes_and_nonmonotonic_sessions(self):
        venue = self.venue()
        ordered(venue)
        for size in (-1, 0, True, 1.5):
            with self.subTest(size=size):
                self.assertEqual(place(venue, "invalid", size=size).reason, "invalid_order")
        venue.close()
        with self.assertRaisesRegex(ValueError, "increasing"):
            ordered(venue)


class ReplayTests(unittest.TestCase):
    def test_tampered_fill_fails_independent_reconciliation(self):
        client = Client("one", 10_000, POLICY)
        rules = MarketRules()
        venue = ExecutionAgent(ASSETS, [client], rules)
        session = ordered(venue)
        fill = place(venue, "buy").fill
        ledger = venue.close()
        active = AuditAgent(ASSETS, (client,), rules)
        with self.assertRaisesRegex(AuditError, "fee mismatch"):
            active.reconcile(session, replace(ledger, fills=(replace(fill, fee_cents=0),)), lambda _: None)

    def test_replay_rejects_a_coherent_but_unsuitable_fill(self):
        client = Client("one", 10_000, POLICY)
        screened = replace(client, mandate=replace(POLICY, banned_symbols={"A"}))
        rules = MarketRules()
        venue = ExecutionAgent(ASSETS, [client], rules)
        session = ordered(venue)
        place(venue, "buy")
        auditor = AuditAgent(ASSETS, (screened,), rules)
        with self.assertRaisesRegex(AuditError, "restricted_holding"):
            auditor.reconcile(session, venue.close(), lambda _: None)


if __name__ == "__main__":
    unittest.main()
