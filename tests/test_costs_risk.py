import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from forex_bot.costs import CostModel
from forex_bot.models import DEFAULT_SPECS, AccountState, Quote
from forex_bot.risk import RiskLimits, RiskManager


class TestRawCosts(unittest.TestCase):
    def setUp(self):
        self.costs = CostModel()  # 3 USD/side/lot, slippage 0.2
        self.eurusd = DEFAULT_SPECS["EURUSD"]
        self.now = datetime(2026, 12, 21, 9, 30, tzinfo=timezone.utc)

    def test_commission_is_0_6_pip_on_eurusd(self):
        self.assertAlmostEqual(self.costs.commission_pips(self.eurusd), 0.6)

    def test_total_cost_spread_plus_commission_plus_slippage(self):
        quote = Quote("EURUSD", bid=1.08500, ask=1.08510, time=self.now)  # 1.0 pip spread
        self.assertAlmostEqual(self.costs.total_cost_pips(quote, self.eurusd), 1.8)

    def test_cost_pct_of_small_target(self):
        quote = Quote("EURUSD", bid=1.08500, ask=1.08501, time=self.now)  # 0.1 pip
        # total 0.9 pip; on a 5-pip TP1 that is 18% -> above the 15% gate
        self.assertAlmostEqual(self.costs.cost_pct_of_target(quote, self.eurusd, 5.0), 18.0)
        self.assertAlmostEqual(self.costs.net_target_pips(quote, self.eurusd, 10.0), 9.1)

    def test_gold_commission_matches_piotr_screenshot(self):
        # 0.08 lot XAUUSD, commission -0.48 USD = 6 USD/lot round turn.
        xau = DEFAULT_SPECS["XAUUSD"]
        self.assertAlmostEqual(self.costs.commission_pips(xau), 0.6)
        quote = Quote("XAUUSD", bid=4335.80, ask=4335.80, time=self.now)
        money = self.costs.total_cost_money(quote, xau, lots=0.08)
        # commission 0.48 + slippage allowance 0.2 pip * 10 USD * 0.08 = 0.16
        self.assertAlmostEqual(money, 0.64)


class TestRisk(unittest.TestCase):
    def setUp(self):
        self.risk = RiskManager(RiskLimits(kill_file="/nonexistent/KILL"))
        self.spec = DEFAULT_SPECS["EURUSD"]
        self.account = AccountState(equity=10_000, balance=10_000,
                                    daily_start_equity=10_000, initial_balance=10_000)

    def test_position_size_risks_half_percent(self):
        # 0.5% of 10k = 50 USD; SL 10 pips * 10 USD/pip/lot -> 0.5 lot
        self.assertEqual(self.risk.position_size(10_000, self.spec, 10.0), 0.5)

    def test_position_size_never_rounds_up_to_minimum(self):
        # Tiny equity: computed size below 0.01 lot must reject, not clamp up.
        self.assertEqual(self.risk.position_size(100, self.spec, 50.0), 0.0)

    def test_daily_loss_limit_blocks(self):
        acc = AccountState(equity=9_750, balance=10_000, daily_start_equity=10_000,
                           initial_balance=10_000)
        verdict = self.risk.check_account(acc, "EURUSD")
        self.assertFalse(verdict.allowed)
        self.assertTrue(any("dzienny limit" in r for r in verdict.reasons))

    def test_max_open_and_same_symbol_block(self):
        acc = AccountState(equity=10_000, balance=10_000, open_positions=3,
                           open_symbols=("EURUSD", "GBPUSD", "XAUUSD"),
                           daily_start_equity=10_000, initial_balance=10_000)
        self.assertFalse(self.risk.check_account(acc, "EURUSD").allowed)

    def test_kill_switch_blocks(self):
        risk = RiskManager(RiskLimits(kill_switch=True, kill_file="/nonexistent/KILL"))
        self.assertFalse(risk.check_account(self.account, "EURUSD").allowed)


if __name__ == "__main__":
    unittest.main()
