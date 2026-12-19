"""Hard risk limits.  Every plan must pass here before any executor sees it.

Adapted from turbotrading PR #1 RiskManager, with safety fixes:
- position size is never rounded UP to volume_min (that would exceed the
  risk budget); if the computed size is below the minimum, the trade is
  rejected (0 lots),
- kill-switch (config flag, environment variable, or a KILL file),
- per-symbol and correlated-currency exposure caps.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .models import AccountState, SymbolSpec


@dataclass(frozen=True)
class RiskLimits:
    max_risk_per_trade_pct: float = 0.5
    max_open_trades: int = 3
    max_daily_loss_pct: float = 2.0
    max_total_drawdown_pct: float = 10.0
    max_positions_per_currency: int = 2
    # Trade-frequency limits adopted 2026-12-19 as the validation base
    # (screening variant 3): no re-entry on a symbol for 4h after its
    # previous trade closed, and at most 3 accepted new trades per
    # Europe/Warsaw day across the whole portfolio.
    cooldown_hours: float = 4.0
    max_new_trades_per_day: int = 3
    kill_switch: bool = False
    kill_file: str = "KILL"


@dataclass
class RiskVerdict:
    allowed: bool
    reasons: list[str] = field(default_factory=list)


class RiskManager:
    def __init__(self, limits: RiskLimits | None = None) -> None:
        self.limits = limits or RiskLimits()

    def kill_switch_active(self) -> bool:
        if self.limits.kill_switch:
            return True
        if os.environ.get("FOREX_BOT_KILL", "").strip() in ("1", "true", "TRUE"):
            return True
        return bool(self.limits.kill_file) and Path(self.limits.kill_file).exists()

    def check_account(self, account: AccountState, symbol: str,
                      now: datetime | None = None) -> RiskVerdict:
        reasons: list[str] = []
        lim = self.limits
        if self.kill_switch_active():
            reasons.append("kill-switch aktywny")
        if account.equity <= 0:
            reasons.append("brak kapitału (equity <= 0)")
        if account.open_positions >= lim.max_open_trades:
            reasons.append(f"limit otwartych pozycji ({lim.max_open_trades}) osiągnięty")
        if symbol in account.open_symbols:
            reasons.append(f"pozycja na {symbol} już otwarta")
        # Correlated exposure: count open symbols sharing a currency leg.
        legs = {symbol[:3], symbol[3:6]} if len(symbol) >= 6 else {symbol}
        for leg in legs:
            sharing = sum(1 for s in account.open_symbols if leg in (s[:3], s[3:6]))
            if sharing >= lim.max_positions_per_currency:
                reasons.append(f"limit ekspozycji na walutę {leg} ({lim.max_positions_per_currency})")
                break
        if account.trades_opened_today >= lim.max_new_trades_per_day:
            reasons.append(
                f"limit nowych transakcji dziennie osiągnięty: "
                f"{account.trades_opened_today} >= {lim.max_new_trades_per_day}")
        now = now or datetime.now(tz=timezone.utc)
        for closed_symbol, closed_at in account.last_closed_at:
            if closed_symbol != symbol:
                continue
            until = closed_at + timedelta(hours=lim.cooldown_hours)
            if now < until:
                remaining_h = (until - now).total_seconds() / 3600.0
                reasons.append(
                    f"cooldown po zamknięciu {symbol}: ponowne wejście "
                    f"najwcześniej za {remaining_h:.1f}h "
                    f"({lim.cooldown_hours:.0f}h od zamknięcia)")
            break
        daily_start = account.daily_start_equity or account.equity
        if daily_start > 0:
            daily_loss = (daily_start - account.equity) / daily_start * 100.0
            if daily_loss >= lim.max_daily_loss_pct:
                reasons.append(
                    f"dzienny limit straty osiągnięty: {daily_loss:.2f}% >= {lim.max_daily_loss_pct}%"
                )
        initial = account.initial_balance or account.balance
        if initial > 0:
            dd = (initial - account.equity) / initial * 100.0
            if dd >= lim.max_total_drawdown_pct:
                reasons.append(
                    f"limit całkowitego obsunięcia osiągnięty: {dd:.2f}% >= {lim.max_total_drawdown_pct}%"
                )
        return RiskVerdict(allowed=not reasons, reasons=reasons)

    def position_size(self, equity: float, spec: SymbolSpec, sl_pips: float) -> float:
        """Lots risking max_risk_per_trade_pct; 0.0 means 'do not trade'."""
        if equity <= 0 or sl_pips <= 0 or spec.pip_value_per_lot <= 0:
            return 0.0
        risk_amount = equity * self.limits.max_risk_per_trade_pct / 100.0
        raw = risk_amount / (sl_pips * spec.pip_value_per_lot)
        step = spec.volume_step or 0.01
        lots = math.floor(raw / step + 1e-9) * step
        lots = round(lots, 8)
        if lots < spec.volume_min:
            return 0.0  # never round up beyond the risk budget
        return min(lots, spec.volume_max)

    def risk_amount(self, equity: float) -> float:
        return equity * self.limits.max_risk_per_trade_pct / 100.0
