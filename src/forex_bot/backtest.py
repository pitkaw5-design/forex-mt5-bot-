"""Walk-forward helpers and a conservative single-symbol bar backtest.

This is a research tool, not proof of profitability.  Entries fill on the
next bar, costs (spread + RAW commission + slippage) are charged on every
trade, and when SL and TP1 are both touched inside one bar the stop is
assumed to hit first.  Real validation still needs bid/ask tick data,
MT5 Strategy Tester, shadow mode and a demo account.
"""

from __future__ import annotations

from dataclasses import dataclass

from .journal import outcome_metrics
from .models import Bar, SymbolSpec
from .technical import analyze_timeframe, atr


@dataclass(frozen=True)
class WalkForwardWindow:
    train_start: int
    train_end: int
    test_start: int
    test_end: int


def walk_forward_windows(n_bars: int, train: int, test: int,
                         embargo: int = 0) -> list[WalkForwardWindow]:
    windows: list[WalkForwardWindow] = []
    start = 0
    while start + train + embargo + test <= n_bars:
        windows.append(WalkForwardWindow(
            train_start=start, train_end=start + train,
            test_start=start + train + embargo,
            test_end=start + train + embargo + test,
        ))
        start += test
    return windows


@dataclass
class BacktestResult:
    trades: int
    results_r: list[float]
    results_pips: list[float]
    metrics: dict


def backtest_bars(bars: list[Bar], spec: SymbolSpec, cost_pips: float,
                  score_threshold: float = 55.0, atr_mult_sl: float = 1.5) -> BacktestResult:
    """Momentum-confluence proxy strategy on one timeframe's bars.

    Signal at bar i close -> entry at bar i+1 open.  SL = 1.5 x ATR
    (validation base adopted 2026-12-19), TP1 = 1R
    (half position, then breakeven), TP2 = 2R.  Simplified R accounting:
    TP1+TP2 = +1.5R gross, TP1 then breakeven = +0.5R gross, SL = -1R;
    costs are subtracted in pips and converted with the trade's SL.
    """
    results_r: list[float] = []
    results_pips: list[float] = []
    i = 60
    while i < len(bars) - 1:
        window = bars[max(0, i - 199):i + 1]
        analysis = analyze_timeframe("BT", window)
        if abs(analysis.score) < score_threshold or not analysis.atr:
            i += 1
            continue
        direction = 1.0 if analysis.score > 0 else -1.0
        entry = bars[i + 1].open
        sl_dist = analysis.atr * atr_mult_sl
        sl_pips = spec.price_to_pips(sl_dist)
        if sl_pips <= 0:
            i += 1
            continue
        sl = entry - direction * sl_dist
        tp1 = entry + direction * sl_dist
        tp2 = entry + direction * 2.0 * sl_dist
        outcome_r: float | None = None
        hit_tp1 = False
        j = i + 1
        while j < len(bars):
            bar = bars[j]
            hit_sl = bar.low <= sl if direction > 0 else bar.high >= sl
            hit_tp2 = bar.high >= tp2 if direction > 0 else bar.low <= tp2
            hit_tp1_now = bar.high >= tp1 if direction > 0 else bar.low <= tp1
            if hit_sl and not hit_tp1:
                outcome_r = -1.0
                break
            if hit_tp1_now:
                hit_tp1 = True
                sl = entry  # breakeven after TP1
            if hit_tp2:
                outcome_r = 1.5
                break
            if hit_tp1 and hit_sl:
                outcome_r = 0.5
                break
            j += 1
        if outcome_r is None:
            break
        cost_r = cost_pips / sl_pips if sl_pips else 0.0
        net_r = outcome_r - cost_r
        results_r.append(round(net_r, 4))
        results_pips.append(round(net_r * sl_pips, 2))
        i = j + 1
    return BacktestResult(
        trades=len(results_r), results_r=results_r, results_pips=results_pips,
        metrics=outcome_metrics(results_r, results_pips),
    )
