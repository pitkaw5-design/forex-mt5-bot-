"""Deterministic technical analysis (pure standard library).

Adapted from turbotrading PR #1 technical.py, including the PR #3 fixes
(RSI zero-loss -> 100/50, SMA NaN -> None).  Rewritten without pandas so
the core runs and is testable anywhere; indicators return None instead of
NaN when data is insufficient, and insufficient data never votes.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field

from .models import Bar


def sma(values: list[float], period: int) -> float | None:
    if period <= 0 or len(values) < period:
        return None
    return statistics.fmean(values[-period:])


def ema_series(values: list[float], period: int) -> list[float]:
    if not values or period <= 0:
        return []
    k = 2.0 / (period + 1.0)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1.0 - k))
    return out


def rsi(values: list[float], period: int = 14) -> float | None:
    if len(values) < period + 1:
        return None
    deltas = [values[i] - values[i - 1] for i in range(1, len(values))][-period:]
    gain = statistics.fmean(max(d, 0.0) for d in deltas)
    loss = statistics.fmean(max(-d, 0.0) for d in deltas)
    if loss == 0:
        return 100.0 if gain > 0 else 50.0  # PR #3 fix
    rs = gain / loss
    return 100.0 - 100.0 / (1.0 + rs)


def macd_hist(values: list[float], fast: int = 12, slow: int = 26, signal: int = 9) -> float | None:
    if len(values) < slow + signal:
        return None
    ef, es = ema_series(values, fast), ema_series(values, slow)
    line = [a - b for a, b in zip(ef, es)]
    sig = ema_series(line, signal)
    return line[-1] - sig[-1]


def atr(bars: list[Bar], period: int = 14) -> float | None:
    if len(bars) < period + 1:
        return None
    trs: list[float] = []
    for i in range(1, len(bars)):
        prev_close = bars[i - 1].close
        trs.append(max(
            bars[i].high - bars[i].low,
            abs(bars[i].high - prev_close),
            abs(bars[i].low - prev_close),
        ))
    return statistics.fmean(trs[-period:])


@dataclass
class TimeframeAnalysis:
    timeframe: str
    score: float  # -100..100
    price: float | None = None
    sma20: float | None = None
    sma50: float | None = None
    rsi: float | None = None
    macd_hist: float | None = None
    atr: float | None = None
    support: float | None = None
    resistance: float | None = None
    bullish: list[str] = field(default_factory=list)
    bearish: list[str] = field(default_factory=list)
    bars: int = 0


def analyze_timeframe(timeframe: str, bars: list[Bar]) -> TimeframeAnalysis:
    """Score one timeframe.  M1 is timing only and never votes in confluence
    (handled by the screener); this function still reports its indicators."""
    if len(bars) < 50:
        return TimeframeAnalysis(timeframe=timeframe, score=0.0, bars=len(bars),
                                 price=bars[-1].close if bars else None)
    closes = [b.close for b in bars]
    price = closes[-1]
    s20, s50 = sma(closes, 20), sma(closes, 50)
    r = rsi(closes, 14)
    hist = macd_hist(closes)
    a = atr(bars, 14)
    support = min(b.low for b in bars[-20:])
    resistance = max(b.high for b in bars[-20:])

    # Trend votes outweigh momentum votes, so a pullback inside an uptrend
    # lowers the score instead of flipping the whole timeframe bearish.
    weighted: list[tuple[float, float]] = []  # (signed value, weight)
    bullish: list[str] = []
    bearish: list[str] = []

    def vote(value: float, weight: float, bull: str, bear: str) -> None:
        weighted.append((value, weight))
        if value > 0 and bull:
            bullish.append(bull)
        elif value < 0 and bear:
            bearish.append(bear)

    if s20 is not None:
        vote(0.0 if price == s20 else 1.0 if price > s20 else -1.0, 1.0, f"{timeframe}: cena > SMA20", f"{timeframe}: cena < SMA20")
    if s20 is not None and s50 is not None:
        vote(0.0 if s20 == s50 else 1.0 if s20 > s50 else -1.0, 1.0, f"{timeframe}: SMA20 > SMA50", f"{timeframe}: SMA20 < SMA50")
    if s50 is not None:
        vote(0.0 if price == s50 else 1.0 if price > s50 else -1.0, 1.0, f"{timeframe}: cena > SMA50", f"{timeframe}: cena < SMA50")
    if hist is not None:
        vote(1.0 if hist > 0 else -1.0, 0.5, f"{timeframe}: MACD hist > 0", f"{timeframe}: MACD hist < 0")
    if r is not None:
        if r >= 55:
            vote(1.0, 0.5, f"{timeframe}: RSI {r:.0f} (momentum wzrostowe)", "")
        elif r <= 45:
            vote(-1.0, 0.5, "", f"{timeframe}: RSI {r:.0f} (momentum spadkowe)")
        else:
            weighted.append((0.0, 0.5))
    if len(closes) >= 11 and closes[-11] != 0:
        roc = (price / closes[-11] - 1.0) * 100.0
        if abs(roc) > 1e-9:
            vote(1.0 if roc > 0 else -1.0, 0.5,
                 f"{timeframe}: momentum 10 barów +{roc:.2f}%",
                 f"{timeframe}: momentum 10 barów {roc:.2f}%")

    total_weight = sum(w for _, w in weighted)
    score = (sum(v * w for v, w in weighted) / total_weight * 100.0) if total_weight else 0.0
    return TimeframeAnalysis(
        timeframe=timeframe, score=round(max(-100.0, min(100.0, score)), 2),
        price=price, sma20=s20, sma50=s50, rsi=r, macd_hist=hist, atr=a,
        support=support, resistance=resistance,
        bullish=[b for b in bullish if b], bearish=[b for b in bearish if b],
        bars=len(bars),
    )


# Confluence weights: higher timeframes anchor direction, M5 times entry.
# M1 weight is 0 by design (trigger timing only).
TIMEFRAME_WEIGHTS: dict[str, float] = {
    "D1": 0.30, "H1": 0.30, "M30": 0.20, "M15": 0.12, "M5": 0.08, "M1": 0.0,
}


def confluence(analyses: dict[str, TimeframeAnalysis]) -> tuple[float, float]:
    """Return (weighted score -100..100, coverage 0..1 of voting weight)."""
    total_w = sum(w for tf, w in TIMEFRAME_WEIGHTS.items() if w > 0)
    used_w = 0.0
    acc = 0.0
    for tf, weight in TIMEFRAME_WEIGHTS.items():
        if weight <= 0:
            continue
        a = analyses.get(tf)
        if a is None or a.bars < 50:
            continue
        acc += a.score * weight
        used_w += weight
    if used_w == 0:
        return 0.0, 0.0
    return round(acc / used_w, 2), round(used_w / total_w, 3)


def grade_for(score: float, coverage: float) -> str:
    s = abs(score)
    if coverage < 0.6:
        return "C"
    if s >= 75:
        return "A+"
    if s >= 55:
        return "A"
    if s >= 35:
        return "B"
    return "C"
