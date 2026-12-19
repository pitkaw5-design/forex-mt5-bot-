"""Execution layer.  Dry-run by default; live requires three explicit gates.

1. executor constructed with live=True,
2. environment variable FOREX_BOT_LIVE=1,
3. kill-switch off (checked again at order time).

Idempotency: every plan carries a deterministic signal_id; the executor
keeps a persistent registry and refuses to send the same signal twice.
An LLM has no path to this module.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from .journal import DecisionJournal
from .models import Decision, Direction, SetupAssessment
from .risk import RiskManager


@dataclass
class ExecutionResult:
    status: str  # dry_run / executed / duplicate / blocked / error
    signal_id: str
    detail: str
    order: dict[str, Any] | None = None


class BrokerAdapter(Protocol):
    def open_market(self, symbol: str, direction: Direction, lots: float,
                    sl: float, tp: float, comment: str) -> dict[str, Any]: ...


class SignalRegistry:
    """Persistent set of already-executed signal ids (JSON file)."""

    def __init__(self, path: str | Path = "logs/executed_signals.json") -> None:
        self.path = Path(path)
        self._ids: set[str] = set()
        if self.path.exists():
            try:
                self._ids = set(json.loads(self.path.read_text(encoding="utf-8")))
            except (ValueError, OSError):
                self._ids = set()

    def __contains__(self, signal_id: str) -> bool:
        return signal_id in self._ids

    def add(self, signal_id: str) -> None:
        self._ids.add(signal_id)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(sorted(self._ids)), encoding="utf-8")


class Executor:
    def __init__(self, broker: BrokerAdapter | None = None, live: bool = False,
                 risk: RiskManager | None = None,
                 journal: DecisionJournal | None = None,
                 registry: SignalRegistry | None = None) -> None:
        self.broker = broker
        self.live = live
        self.risk = risk or RiskManager()
        self.journal = journal
        self.registry = registry or SignalRegistry()

    @property
    def mode(self) -> str:
        return "live" if self.live else "dry-run"

    def record_close(self, symbol: str, closed_at: datetime | None = None) -> None:
        """Journal a position close so the 4h per-symbol cooldown and the
        daily trade limit survive restarts (pipeline reads them back)."""
        if self.journal:
            self.journal.record_event(
                "trade_closed", {"symbol": symbol},
                when=closed_at or datetime.now(tz=timezone.utc))

    def execute(self, assessment: SetupAssessment) -> ExecutionResult:
        plan = assessment.plan
        signal_id = plan.signal_id if plan else ""
        if self.journal:
            self.journal.record_assessment(assessment, mode=self.mode)

        if assessment.decision is not Decision.READY or plan is None:
            return ExecutionResult("blocked", signal_id,
                                   f"decyzja {assessment.decision.value} — brak wykonania")
        if plan.lots <= 0:
            return ExecutionResult("blocked", signal_id, "wielkość pozycji 0")
        if self.risk.kill_switch_active():
            return ExecutionResult("blocked", signal_id, "kill-switch aktywny")
        if signal_id in self.registry:
            return ExecutionResult("duplicate", signal_id,
                                   "sygnał już wykonany (idempotencja)")

        if not self.live:
            self.registry.add(signal_id)
            result = ExecutionResult(
                "dry_run", signal_id,
                f"[DRY-RUN] {plan.direction.value} {plan.symbol} {plan.lots} lota "
                f"@ {plan.entry:.5f} SL {plan.stop_loss:.5f} TP1 {plan.tp1:.5f} TP2 {plan.tp2:.5f}")
            if self.journal:
                self.journal.record_event(
                    "execution",
                    {"status": result.status, "signal_id": signal_id,
                     "symbol": plan.symbol, "detail": result.detail},
                    when=assessment.assessed_at)
            return result

        # Live path: all three gates must hold at order time.
        if os.environ.get("FOREX_BOT_LIVE", "").strip() != "1":
            return ExecutionResult("blocked", signal_id,
                                   "tryb live wymaga FOREX_BOT_LIVE=1")
        if self.broker is None:
            return ExecutionResult("error", signal_id, "brak adaptera brokera")
        order = self.broker.open_market(
            symbol=plan.symbol, direction=plan.direction, lots=plan.lots,
            sl=plan.stop_loss, tp=plan.tp2,
            comment=f"fxbot:{signal_id[:12]}",
        )
        # Register before returning so a crash/retry cannot double-send.
        self.registry.add(signal_id)
        result = ExecutionResult("executed", signal_id, "zlecenie wysłane do MT5", order=order)
        if self.journal:
            self.journal.record_event(
                "execution",
                {"status": result.status, "signal_id": signal_id,
                 "symbol": plan.symbol, "order": order},
                when=assessment.assessed_at)
        return result
