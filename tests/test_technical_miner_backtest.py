import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from forex_bot.backtest import backtest_bars, walk_forward_windows
from forex_bot.cli import synthetic_bars
from forex_bot.journal import outcome_metrics
from forex_bot.miner import FactorLibrary, FactorProposal, validate_factor
from forex_bot.models import DEFAULT_SPECS
from forex_bot.technical import analyze_timeframe, rsi, sma


class TestTechnicalFixes(unittest.TestCase):
    def test_rsi_zero_loss_is_100_and_flat_is_50(self):
        self.assertEqual(rsi([float(i) for i in range(30)]), 100.0)
        self.assertEqual(rsi([1.0] * 30), 50.0)

    def test_sma_insufficient_data_is_none_not_nan(self):
        self.assertIsNone(sma([1.0, 2.0], 20))

    def test_insufficient_bars_score_zero(self):
        bars = synthetic_bars(1.0850, 0.0001, n=30)
        self.assertEqual(analyze_timeframe("H1", bars).score, 0.0)


class TestMiner(unittest.TestCase):
    def test_good_factor_passes_and_bad_is_retired(self):
        proposal = FactorProposal("momentum_test", "test")
        values = [float(i % 7 - 3) for i in range(200)]
        returns = [v * 0.001 for v in values]  # perfectly aligned
        validation = validate_factor(proposal, values, returns)
        self.assertTrue(validation.passed)
        library = FactorLibrary()
        self.assertTrue(library.submit(proposal, validation))
        decayed = validate_factor(proposal, values, [-r for r in returns],
                                  min_abs_rank_ic=0.03)
        # Perfectly anti-aligned also has |RankIC| = 1; use noise instead.
        noise = [0.001 if i % 2 else -0.001 for i in range(200)]
        decayed = validate_factor(proposal, values, noise)
        self.assertFalse(library.revalidate(proposal, decayed))
        self.assertIn("momentum_test", library.retired)


class TestBacktestAndMetrics(unittest.TestCase):
    def test_walk_forward_windows_do_not_overlap_test(self):
        windows = walk_forward_windows(1000, train=400, test=100, embargo=10)
        self.assertTrue(windows)
        for w in windows:
            self.assertLessEqual(w.train_end + 10, w.test_start)

    def test_backtest_charges_costs(self):
        bars = synthetic_bars(1.0850, 0.00006, n=600)
        cheap = backtest_bars(bars, DEFAULT_SPECS["EURUSD"], cost_pips=0.9)
        expensive = backtest_bars(bars, DEFAULT_SPECS["EURUSD"], cost_pips=5.0)
        if cheap.trades and expensive.trades:
            self.assertGreater(sum(cheap.results_r), sum(expensive.results_r))

    def test_outcome_metrics(self):
        m = outcome_metrics([1.5, -1.0, 0.5, -1.0], [15, -10, 5, -10])
        self.assertEqual(m["trades"], 4)
        self.assertEqual(m["win_rate"], 0.5)
        self.assertEqual(m["total_pips"], 0.0)


if __name__ == "__main__":
    unittest.main()
