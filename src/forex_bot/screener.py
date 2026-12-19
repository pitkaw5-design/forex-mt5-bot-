"""Screener: market regime, confluence and the five entry-quality gates.

Produces exactly one decision per instrument:
GOTOWY / CZEKAJ NA TRIGGER / BRAK UKŁADU — NIE GRAJ.
Bullish and bearish signals are always reported together.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

from .costs import CostModel
from .fundamental import CalendarEvent, is_news_blackout
from .models import (
    AccountState, Bar, Decision, Direction, GateResult, Quote,
    SetupAssessment, SymbolSpec, TradePlan,
)
from .risk import RiskManager
from .technical import TimeframeAnalysis, analyze_timeframe, confluence, grade_for

WARSAW = ZoneInfo("Europe/Warsaw")

# 2026/2027 holiday closures (broker-dependent; verify in MT5).
# (month, day) -> (gold_close, pairs_close) Warsaw time; None = closed all day.
HOLIDAY_CLOSURES_2026 = {
    (12, 24): (time(19, 45), time(23, 0)),
    (12, 25): None,
    (12, 31): (time(19, 45), time(23, 0)),
}
HOLIDAY_CLOSURES_2027 = {
    (1, 1): None,
}


def market_open(symbol: str, now: datetime) -> tuple[bool, str]:
    """Session / weekend / holiday gate.  BTC trades 24/7 (thin holidays)."""
    local = now.astimezone(WARSAW)
    if symbol.upper().startswith("BTC"):
        return True, "BTC: rynek 24/7 (uwaga na cienką płynność świąteczną)"
    if local.weekday() >= 5:
        return False, "weekend: rynek Forex zamknięty"
    closures = HOLIDAY_CLOSURES_2026 if local.year == 2026 else HOLIDAY_CLOSURES_2027
    entry = closures.get((local.month, local.day), "open")
    if entry is None:
        return False, f"święto {local.date()}: rynek zamknięty"
    if entry != "open":
        gold_close, pairs_close = entry  # type: ignore[misc]
        close_at = gold_close if symbol.upper().startswith("XAU") else pairs_close
        if local.time() >= close_at:
            return False, f"świąteczne wcześniejsze zamknięcie o {close_at.strftime('%H:%M')}"
        return True, f"dzień świąteczny: handel do {close_at.strftime('%H:%M')}, niska płynność"
    # Liquid sessions in Warsaw time: London + New York overlap focus.
    t = local.time()
    if time(9, 0) <= t <= time(17, 30):
        return True, "sesja londyńska / overlap z Nowym Jorkiem"
    if time(17, 30) < t <= time(22, 0):
        return True, "sesja nowojorska (niższa płynność po 17:30)"
    return False, "poza głównymi sesjami (niska płynność)"


def regime_of(analyses: dict[str, TimeframeAnalysis], score: float) -> str:
    h1 = analyses.get("H1")
    if h1 and h1.rsi is not None and (h1.rsi >= 75 or h1.rsi <= 25):
        return "trend wykupiony/wyprzedany"
    if abs(score) >= 55:
        return "trend"
    if abs(score) >= 35:
        return "trend słaby / przejściowy"
    return "range / brak kierunku"


def currency_strength(scores: dict[str, float]) -> dict[str, float]:
    """Rank currencies from pair confluence scores (cross-sectional view)."""
    totals: dict[str, list[float]] = {}
    for symbol, score in scores.items():
        if len(symbol) != 6 or symbol.startswith(("XAU", "BTC")):
            continue
        base, quote = symbol[:3], symbol[3:]
        totals.setdefault(base, []).append(score)
        totals.setdefault(quote, []).append(-score)
    return {ccy: round(sum(v) / len(v), 2) for ccy, v in totals.items() if v}


def _signal_id(symbol: str, direction: Direction, bar_time: datetime | None,
               entry: float, sl: float) -> str:
    raw = f"{symbol}|{direction.value}|{bar_time.isoformat() if bar_time else ''}|{entry:.5f}|{sl:.5f}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


class Screener:
    def __init__(self, cost_model: CostModel | None = None,
                 risk: RiskManager | None = None,
                 max_quote_age_seconds: float = 180.0,
                 sl_atr_multiplier: float = 1.5) -> None:
        self.costs = cost_model or CostModel()
        self.risk = risk or RiskManager()
        self.max_quote_age = max_quote_age_seconds
        # Validation base adopted 2026-12-19: SL = 1.5 x ATR(M30/H1),
        # clamped to 8-120 pips; TP1 = 1R, TP2 = 2R from the new R.
        # Screening showed 1xATR was too tight; 1.5xATR reduced the loss
        # but did NOT create an edge (see backtest-baza-sl15-limity.md).
        self.sl_atr_multiplier = sl_atr_multiplier

    def assess(
        self,
        symbol: str,
        bars_by_tf: dict[str, list[Bar]],
        quote: Quote,
        spec: SymbolSpec,
        account: AccountState,
        events: list[CalendarEvent] | None = None,
        now: datetime | None = None,
    ) -> SetupAssessment:
        now = now or datetime.now(tz=timezone.utc)
        events = events or []
        analyses = {tf: analyze_timeframe(tf, bars) for tf, bars in bars_by_tf.items()}
        score, coverage = confluence(analyses)
        grade = grade_for(score, coverage)
        direction = Direction.LONG if score > 0 else Direction.SHORT if score < 0 else Direction.NONE
        bullish = [s for a in analyses.values() for s in a.bullish]
        bearish = [s for a in analyses.values() for s in a.bearish]
        gates: list[GateResult] = []

        # Gate 1: confluence strength + data coverage.
        if coverage < 0.6:
            gates.append(GateResult("konfluencja", False,
                                    f"za mało danych: pokrycie interwałów {coverage:.0%}", hard_block=True))
        elif abs(score) < 35:
            gates.append(GateResult("konfluencja", False,
                                    f"brak kierunku: wynik {score:.0f}, ocena {grade}", hard_block=True))
        elif abs(score) < 55:
            gates.append(GateResult("konfluencja", False,
                                    f"słaba konfluencja: wynik {score:.0f}, ocena {grade}"))
        else:
            gates.append(GateResult("konfluencja", True,
                                    f"wynik {score:.0f}, ocena {grade}, pokrycie {coverage:.0%}"))

        # Plan first (needed by cost/location gates), even when waiting.
        plan = self._build_plan(symbol, direction, analyses, quote, spec, account, bars_by_tf)

        # Gate 2: room to support/resistance in trade direction.
        # Room is measured to the daily level first (panel pivot logic),
        # falling back to H1/M30 when D1 data is missing.
        ref = analyses.get("D1") or analyses.get("H1") or analyses.get("M30")
        if plan is None or ref is None or ref.support is None or ref.resistance is None:
            gates.append(GateResult("lokalizacja", False, "brak poziomów wsparcia/oporu", hard_block=True))
        else:
            if direction is Direction.LONG:
                room_pips = spec.price_to_pips(ref.resistance - quote.ask)
                level = f"opór {ref.resistance:.5f}"
            else:
                room_pips = spec.price_to_pips(quote.bid - ref.support)
                level = f"wsparcie {ref.support:.5f}"
            if room_pips >= plan.tp1_pips:
                gates.append(GateResult("lokalizacja", True,
                                        f"miejsce do celu: {room_pips:.1f} pips do {level}"))
            elif room_pips > plan.cost_pips:
                # Price at resistance/support in a trend is a pullback-wait,
                # not a dead setup: the trigger is the retracement.
                gates.append(GateResult("lokalizacja", False,
                                        f"mało miejsca: {room_pips:.1f} pips do {level}, TP1 {plan.tp1_pips:.1f} — czekaj na cofnięcie"))
            else:
                gates.append(GateResult("lokalizacja", False,
                                        f"cel zablokowany: {room_pips:.1f} pips do {level}", hard_block=True))

        # Gate 3: total entry cost (spread + RAW commission + slippage) vs TP1.
        if plan is None:
            gates.append(GateResult("koszt wejścia", False, "brak planu", hard_block=True))
        elif plan.cost_pct_of_tp1 <= self.costs.max_cost_pct_of_tp1:
            gates.append(GateResult(
                "koszt wejścia", True,
                f"koszt {plan.cost_pips:.2f} pips = {plan.cost_pct_of_tp1:.1f}% TP1, "
                f"TP1 netto {plan.tp1_net_pips:.1f} pips"))
        elif plan.cost_pct_of_tp1 <= 30.0:
            gates.append(GateResult(
                "koszt wejścia", False,
                f"koszt {plan.cost_pips:.2f} pips = {plan.cost_pct_of_tp1:.1f}% TP1 (za dużo na mały cel)"))
        else:
            gates.append(GateResult(
                "koszt wejścia", False,
                f"koszt {plan.cost_pips:.2f} pips zjada {plan.cost_pct_of_tp1:.1f}% TP1",
                hard_block=True))

        # Gate 4: macro calendar blackout.
        blackout, why = is_news_blackout(events, symbol, now)
        gates.append(GateResult("publikacje makro", not blackout,
                                why or "brak ważnej publikacji w oknie blackoutu"))

        # Gate 5: session, quote freshness, holiday mode, account risk.
        open_ok, session_detail = market_open(symbol, now)
        age = (now - quote.time).total_seconds()
        fresh = 0 <= age <= self.max_quote_age
        verdict = self.risk.check_account(account, symbol, now=now)
        if not open_ok:
            gates.append(GateResult("sesja i ryzyko", False, session_detail, hard_block=True))
        elif not verdict.allowed:
            gates.append(GateResult("sesja i ryzyko", False, "; ".join(verdict.reasons), hard_block=True))
        elif plan is not None and plan.lots <= 0:
            gates.append(GateResult("sesja i ryzyko", False,
                                    "wielkość pozycji poniżej minimum brokera przy limicie ryzyka",
                                    hard_block=True))
        elif not fresh:
            gates.append(GateResult("sesja i ryzyko", False,
                                    f"nieświeży kwotowanie: wiek {age:.0f}s"))
        else:
            gates.append(GateResult("sesja i ryzyko", True,
                                    f"{session_detail}; kwotowanie sprzed {age:.0f}s"))

        if any(g.hard_block and not g.passed for g in gates):
            decision = Decision.NO_TRADE
        elif any(not g.passed for g in gates):
            decision = Decision.WAIT
        else:
            decision = Decision.READY

        trigger = ""
        invalidation = plan.stop_loss if plan else None
        m15 = analyses.get("M15")
        if direction is Direction.LONG:
            anchor = m15.sma20 if m15 and m15.sma20 else None
            trigger = (f"cofnięcie do SMA20 M15 ({anchor:.5f}) i świeca M5 zamykająca się wzrostowo"
                       if anchor else "świeca M5 zamykająca się wzrostowo powyżej SMA20 M15")
        elif direction is Direction.SHORT:
            anchor = m15.sma20 if m15 and m15.sma20 else None
            trigger = (f"cofnięcie do SMA20 M15 ({anchor:.5f}) i świeca M5 zamykająca się spadkowo"
                       if anchor else "świeca M5 zamykająca się spadkowo poniżej SMA20 M15")

        return SetupAssessment(
            symbol=symbol, decision=decision, direction=direction, grade=grade,
            score=score, bullish_signals=bullish, bearish_signals=bearish,
            gates=gates, trigger=trigger, invalidation=invalidation, plan=plan,
            regime=regime_of(analyses, score),
            timeframe_scores={tf: a.score for tf, a in analyses.items()},
            assessed_at=now,
        )

    def _build_plan(self, symbol, direction, analyses, quote, spec, account, bars_by_tf):
        if direction is Direction.NONE:
            return None
        atr_price = None
        for tf in ("M30", "H1", "M15"):
            a = analyses.get(tf)
            if a and a.atr:
                atr_price = a.atr
                break
        if not atr_price:
            return None
        entry = quote.ask if direction is Direction.LONG else quote.bid
        cost_pips = self.costs.total_cost_pips(quote, spec)
        sl_pips = self.sl_atr_multiplier * spec.price_to_pips(atr_price)
        # SL comes from volatility, never widened just to hide entry cost.
        sl_pips = max(sl_pips, 8.0)
        sl_pips = min(sl_pips, 120.0)
        sign = 1.0 if direction is Direction.LONG else -1.0
        sl = entry - sign * spec.pips_to_price(sl_pips)
        tp1 = entry + sign * spec.pips_to_price(sl_pips)       # TP1 = 1R
        tp2 = entry + sign * spec.pips_to_price(2.0 * sl_pips)  # TP2 = 2R
        lots = self.risk.position_size(account.equity, spec, sl_pips)
        last_bar_time = None
        for tf in ("M5", "M15", "M30", "H1"):
            bars = bars_by_tf.get(tf) or []
            if bars:
                last_bar_time = bars[-1].time
                break
        return TradePlan(
            symbol=symbol, direction=direction, entry=entry, stop_loss=sl,
            tp1=tp1, tp2=tp2, lots=lots,
            risk_amount=self.risk.risk_amount(account.equity),
            sl_pips=round(sl_pips, 2), tp1_pips=round(sl_pips, 2),
            tp2_pips=round(2.0 * sl_pips, 2), cost_pips=round(cost_pips, 3),
            cost_pct_of_tp1=round(self.costs.cost_pct_of_target(quote, spec, sl_pips), 2),
            tp1_net_pips=round(self.costs.net_target_pips(quote, spec, sl_pips), 2),
            signal_id=_signal_id(symbol, direction, last_bar_time, entry, sl),
        )
