import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from forex_bot.cli import synthetic_bars
from forex_bot.executor import Executor, SignalRegistry
from forex_bot.fundamental import CalendarEvent
from forex_bot.journal import DecisionJournal
from forex_bot.models import DEFAULT_SPECS, AccountState, Decision, Quote
from forex_bot.risk import RiskLimits, RiskManager
from forex_bot.screener import Screener, currency_strength, market_open

# Monday 21 Dec 2026, 10:00 Warsaw = 09:00 UTC, London session.
NOW = datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc)
ACCOUNT = AccountState(equity=10_000, balance=10_000,
                       daily_start_equity=10_000, initial_balance=10_000)


def _series(price, steps, spike_at=None, spike=0.0):
    from forex_bot.models import Bar
    bars, p = [], price
    for i, step in enumerate(steps):
        open_, close = p, p + step
        high = max(open_, close) + 0.0002 + (spike if i == spike_at else 0.0)
        bars.append(Bar(time=NOW - timedelta(minutes=(len(steps) - i) * 30),
                        open=open_, high=high,
                        low=min(open_, close) - 0.0002, close=close))
        p = close
    return bars


def trending_bars(price=1.0850, drift=0.00008):
    if drift == 0.0:
        # Genuinely directionless: alternating closes around a flat mean.
        steps = [0.0] * 260
        bars = _series(price, steps)
        return {tf: bars for tf in ("M1", "M5", "M15", "M30", "H1", "D1")}
    up = [drift] * 260
    # D1: uptrend with an earlier spike high -> room to daily resistance.
    d1 = _series(price, [drift] * 245 + [-drift * 0.3] * 10 + [drift * 0.6] * 5,
                 spike_at=244, spike=0.0018)
    # H1/M30: uptrend, shallow pullback, resuming.
    h1 = _series(price, [drift] * 240 + [-drift * 0.4] * 12 + [drift * 0.8] * 8)
    # M15/M5: deeper pullback then uptick (trigger forming).
    m15 = _series(price, [drift] * 235 + [-drift * 0.5] * 18 + [drift * 0.9] * 7)
    return {"M1": m15, "M5": m15, "M15": m15, "M30": h1, "H1": h1, "D1": d1}


def quote_for(bars, spread_pips=0.3, symbol="EURUSD", when=NOW):
    last = bars["M5"][-1].close
    spec = DEFAULT_SPECS[symbol]
    return Quote(symbol=symbol, bid=last, ask=last + spread_pips * spec.pip_size, time=when)


class TestScreenerDecisions(unittest.TestCase):
    def setUp(self):
        self.screener = Screener(risk=RiskManager(RiskLimits(kill_file="/nonexistent/KILL")))
        self.spec = DEFAULT_SPECS["EURUSD"]

    def test_strong_uptrend_can_be_ready(self):
        bars = trending_bars()
        a = self.screener.assess("EURUSD", bars, quote_for(bars), self.spec, ACCOUNT, now=NOW)
        self.assertGreater(a.score, 35)
        self.assertIn(a.decision, (Decision.READY, Decision.WAIT))
        self.assertTrue(a.bullish_signals)
        self.assertIsNotNone(a.plan)
        self.assertAlmostEqual(a.plan.tp1_pips, a.plan.sl_pips)       # TP1 = 1R
        self.assertAlmostEqual(a.plan.tp2_pips, 2 * a.plan.sl_pips)   # TP2 = 2R

    def test_flat_market_is_no_trade(self):
        bars = trending_bars(drift=0.0)
        a = self.screener.assess("EURUSD", bars, quote_for(bars), self.spec, ACCOUNT, now=NOW)
        self.assertEqual(a.decision, Decision.NO_TRADE)

    def test_news_blackout_waits(self):
        bars = trending_bars()
        events = [CalendarEvent("CPI", "USD", NOW + timedelta(minutes=10), "high")]
        a = self.screener.assess("EURUSD", bars, quote_for(bars), self.spec, ACCOUNT,
                                 events=events, now=NOW)
        self.assertNotEqual(a.decision, Decision.READY)
        self.assertTrue(any(g.name == "publikacje makro" and not g.passed for g in a.gates))

    def test_huge_spread_blocks_small_target(self):
        bars = trending_bars()
        a = self.screener.assess("EURUSD", bars, quote_for(bars, spread_pips=8.0),
                                 self.spec, ACCOUNT, now=NOW)
        self.assertEqual(a.decision, Decision.NO_TRADE)
        self.assertTrue(any(g.name == "koszt wejścia" and not g.passed for g in a.gates))

    def test_weekend_market_closed_except_btc(self):
        saturday = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
        self.assertFalse(market_open("EURUSD", saturday)[0])
        self.assertTrue(market_open("BTCUSD", saturday)[0])
        christmas = datetime(2026, 12, 25, 10, 0, tzinfo=timezone.utc)
        self.assertFalse(market_open("XAUUSD", christmas)[0])

    def test_currency_strength_ranking(self):
        strength = currency_strength({"EURUSD": 80, "GBPUSD": 40, "USDJPY": -60})
        self.assertGreater(strength["EUR"], strength["USD"])


class TestExecutorIdempotency(unittest.TestCase):
    def test_dry_run_duplicate_signal_not_sent_twice(self):
        screener = Screener(risk=RiskManager(RiskLimits(kill_file="/nonexistent/KILL")))
        bars = trending_bars()
        assessment = screener.assess("EURUSD", bars, quote_for(bars),
                                     DEFAULT_SPECS["EURUSD"], ACCOUNT, now=NOW)
        if assessment.decision is not Decision.READY:
            self.skipTest(f"synthetic setup not READY ({assessment.decision.value})")
        with tempfile.TemporaryDirectory() as tmp:
            executor = Executor(
                live=False,
                risk=RiskManager(RiskLimits(kill_file="/nonexistent/KILL")),
                journal=DecisionJournal(Path(tmp) / "decisions.jsonl"),
                registry=SignalRegistry(Path(tmp) / "signals.json"),
            )
            first = executor.execute(assessment)
            second = executor.execute(assessment)
            self.assertEqual(first.status, "dry_run")
            self.assertEqual(second.status, "duplicate")
            self.assertEqual(len(DecisionJournal(Path(tmp) / "decisions.jsonl").read_all()), 3)

    def test_live_without_env_flag_is_blocked(self):
        screener = Screener(risk=RiskManager(RiskLimits(kill_file="/nonexistent/KILL")))
        bars = trending_bars()
        assessment = screener.assess("EURUSD", bars, quote_for(bars),
                                     DEFAULT_SPECS["EURUSD"], ACCOUNT, now=NOW)
        if assessment.decision is not Decision.READY:
            self.skipTest("synthetic setup not READY")
        with tempfile.TemporaryDirectory() as tmp:
            executor = Executor(live=True, broker=None,
                                risk=RiskManager(RiskLimits(kill_file="/nonexistent/KILL")),
                                registry=SignalRegistry(Path(tmp) / "s.json"))
            result = executor.execute(assessment)
            self.assertEqual(result.status, "blocked")


if __name__ == "__main__":
    unittest.main()
