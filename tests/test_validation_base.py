"""Validation base adopted 2026-12-19: SL 1.5xATR + trade-frequency limits.

Screening (backtest-warianty-wejscia.md) showed these reduce the loss but
do not create an edge; these tests pin the mechanics, not profitability.
No SMA20 pullback trigger is required (it made results worse).
"""
import os
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from forex_bot.config import BotConfig, load_config
from forex_bot.executor import Executor, SignalRegistry
from forex_bot.journal import DecisionJournal
from forex_bot.models import DEFAULT_SPECS, AccountState, Decision
from forex_bot.pipeline import run_cycle
from forex_bot.risk import RiskLimits, RiskManager
from forex_bot.screener import Screener
from forex_bot.technical import analyze_timeframe
from test_screener_executor import ACCOUNT, NOW, quote_for, trending_bars

LIMITS = RiskLimits(kill_file="/nonexistent/KILL")


class TestWiderStopLoss(unittest.TestCase):
    def setUp(self):
        self.bars = trending_bars()
        self.spec = DEFAULT_SPECS["EURUSD"]

    def test_default_sl_is_1p5_atr_and_tp_from_new_r(self):
        screener = Screener(risk=RiskManager(LIMITS))
        self.assertEqual(screener.sl_atr_multiplier, 1.5)
        a = screener.assess("EURUSD", self.bars, quote_for(self.bars),
                            self.spec, ACCOUNT, now=NOW)
        atr_pips = self.spec.price_to_pips(analyze_timeframe("M30", self.bars["M30"]).atr)
        expected_sl = min(max(1.5 * atr_pips, 8.0), 120.0)
        self.assertAlmostEqual(a.plan.sl_pips, round(expected_sl, 2), places=2)
        self.assertAlmostEqual(a.plan.tp1_pips, a.plan.sl_pips)        # TP1 = 1R
        self.assertAlmostEqual(a.plan.tp2_pips, 2 * a.plan.sl_pips)    # TP2 = 2R
        self.assertAlmostEqual(a.plan.entry - a.plan.stop_loss,
                               self.spec.pips_to_price(a.plan.sl_pips), places=5)

    def test_config_file_carries_validation_base(self):
        cfg = load_config()
        self.assertEqual(cfg.sl_atr_multiplier, 1.5)
        self.assertEqual(cfg.risk.cooldown_hours, 4.0)
        self.assertEqual(cfg.risk.max_new_trades_per_day, 3)
        self.assertEqual(cfg.costs.commission_per_side_per_lot, 3.0)

    def test_cost_gate_still_blocks_above_15pct_of_tp1(self):
        screener = Screener(risk=RiskManager(LIMITS))
        a = screener.assess("EURUSD", self.bars,
                            quote_for(self.bars, spread_pips=8.0),
                            self.spec, ACCOUNT, now=NOW)
        self.assertGreater(a.plan.cost_pct_of_tp1, 15.0)
        self.assertEqual(a.decision, Decision.NO_TRADE)
        self.assertTrue(any(g.name == "koszt wejścia" and not g.passed
                            for g in a.gates))


class TestTradeFrequencyLimits(unittest.TestCase):
    def setUp(self):
        self.risk = RiskManager(LIMITS)
        self.bars = trending_bars()
        self.spec = DEFAULT_SPECS["EURUSD"]

    def test_cooldown_4h_after_close_same_symbol_only(self):
        acc = replace(ACCOUNT, last_closed_at=(("EURUSD", NOW - timedelta(hours=1)),))
        verdict = self.risk.check_account(acc, "EURUSD", now=NOW)
        self.assertFalse(verdict.allowed)
        self.assertTrue(any("cooldown" in r for r in verdict.reasons))
        # Other symbol unaffected; after 4h the same symbol is free again.
        self.assertTrue(self.risk.check_account(acc, "GBPUSD", now=NOW).allowed)
        later = NOW + timedelta(hours=3, minutes=1)
        self.assertTrue(self.risk.check_account(acc, "EURUSD", now=later).allowed)

    def test_daily_limit_3_new_trades(self):
        acc = replace(ACCOUNT, trades_opened_today=3)
        verdict = self.risk.check_account(acc, "EURUSD", now=NOW)
        self.assertFalse(verdict.allowed)
        self.assertTrue(any("limit nowych transakcji" in r for r in verdict.reasons))
        acc2 = replace(ACCOUNT, trades_opened_today=2)
        self.assertTrue(self.risk.check_account(acc2, "EURUSD", now=NOW).allowed)

    def test_cooldown_rejection_is_journalled_with_reason(self):
        acc = replace(ACCOUNT, last_closed_at=(("EURUSD", NOW - timedelta(hours=2)),))
        screener = Screener(risk=self.risk)
        a = screener.assess("EURUSD", self.bars, quote_for(self.bars),
                            self.spec, acc, now=NOW)
        self.assertEqual(a.decision, Decision.NO_TRADE)
        with tempfile.TemporaryDirectory() as tmp:
            journal = DecisionJournal(Path(tmp) / "decisions.jsonl")
            executor = Executor(live=False, risk=self.risk, journal=journal,
                                registry=SignalRegistry(Path(tmp) / "s.json"))
            result = executor.execute(a)
            self.assertEqual(result.status, "blocked")
            entries = journal.read_all()
            self.assertEqual(len(entries), 1)
            gates = entries[0]["gates"]
            self.assertTrue(any("cooldown" in g["detail"] for g in gates))

    def test_pipeline_enforces_daily_limit_within_one_cycle(self):
        symbols = ["EURUSD", "GBPUSD", "AUDUSD", "NZDUSD"]
        config = BotConfig(
            instruments=symbols,
            risk=replace(LIMITS, max_positions_per_currency=99),
        )
        bars = {s: self.bars for s in symbols}
        quotes = {s: quote_for(self.bars, symbol=s) for s in symbols}
        with tempfile.TemporaryDirectory() as tmp:
            journal = DecisionJournal(Path(tmp) / "decisions.jsonl")
            executor = Executor(live=False, risk=RiskManager(config.risk),
                                journal=journal,
                                registry=SignalRegistry(Path(tmp) / "s.json"))
            result = run_cycle(config, bars, quotes, ACCOUNT, now=NOW,
                               executor=executor)
            statuses = [e.status for e in result.executions]
            self.assertEqual(statuses.count("dry_run"), 3, statuses)
            self.assertEqual(statuses.count("blocked"), 1, statuses)
            blocked = [a for a in result.assessments
                       if any(g.name == "limity transakcji" for g in a.gates)]
            self.assertEqual(len(blocked), 1)
            self.assertTrue(any("limit nowych transakcji" in g.detail
                                for g in blocked[0].gates))
            # Rejection with reason is in the journal.
            entries = journal.read_all()
            self.assertTrue(any(
                any("limit nowych transakcji" in g["detail"] for g in e.get("gates", []))
                for e in entries))

    def test_pipeline_reads_cooldown_and_daily_count_from_journal(self):
        config = BotConfig(instruments=["EURUSD"], risk=LIMITS)
        with tempfile.TemporaryDirectory() as tmp:
            journal = DecisionJournal(Path(tmp) / "decisions.jsonl")
            journal.record_event("trade_closed", {"symbol": "EURUSD"},
                                 when=NOW - timedelta(hours=1))
            executor = Executor(live=False, risk=self.risk, journal=journal,
                                registry=SignalRegistry(Path(tmp) / "s.json"))
            result = run_cycle(config, {"EURUSD": self.bars},
                               {"EURUSD": quote_for(self.bars)}, ACCOUNT,
                               now=NOW, executor=executor)
            self.assertEqual(result.assessments[0].decision, Decision.NO_TRADE)
            self.assertTrue(any("cooldown" in g.detail
                                for g in result.assessments[0].gates))


class TestLiveStillBlocked(unittest.TestCase):
    def test_live_without_env_flag_never_calls_broker(self):
        bars = trending_bars()
        screener = Screener(risk=RiskManager(LIMITS))
        a = screener.assess("EURUSD", bars, quote_for(bars),
                            DEFAULT_SPECS["EURUSD"], ACCOUNT, now=NOW)
        if a.decision is not Decision.READY:
            self.skipTest(f"synthetic setup not READY ({a.decision.value})")
        broker = mock.Mock()
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {}, clear=True):
            executor = Executor(live=True, broker=broker,
                                risk=RiskManager(LIMITS),
                                registry=SignalRegistry(Path(tmp) / "s.json"))
            result = executor.execute(a)
        self.assertEqual(result.status, "blocked")
        broker.open_market.assert_not_called()


if __name__ == "__main__":
    unittest.main()
