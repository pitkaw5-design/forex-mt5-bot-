"""Append-only decision journal (JSONL) and outcome metrics.

Every assessment that reaches the executor is journalled with its gates,
so results can be audited and expectancy measured in pips and R.
"""

from __future__ import annotations

import json
import statistics
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .models import SetupAssessment


class DecisionJournal:
    def __init__(self, path: str | Path = "logs/decisions.jsonl") -> None:
        self.path = Path(path)

    def record_assessment(self, assessment: SetupAssessment, mode: str = "dry-run") -> dict[str, Any]:
        entry: dict[str, Any] = {
            "time": (assessment.assessed_at or datetime.now(tz=timezone.utc)).isoformat(),
            "mode": mode,
            "symbol": assessment.symbol,
            "decision": assessment.decision.value,
            "direction": assessment.direction.value,
            "grade": assessment.grade,
            "score": assessment.score,
            "regime": assessment.regime,
            "bullish": assessment.bullish_signals,
            "bearish": assessment.bearish_signals,
            "gates": [asdict(g) for g in assessment.gates],
            "trigger": assessment.trigger,
            "plan": asdict(assessment.plan) if assessment.plan else None,
        }
        # Direction enum inside plan is not JSON serialisable by default.
        if entry["plan"] is not None:
            entry["plan"]["direction"] = assessment.plan.direction.value  # type: ignore[union-attr]
        self._append(entry)
        return entry

    def record_event(self, kind: str, payload: dict[str, Any],
                     when: datetime | None = None) -> None:
        self._append({"time": (when or datetime.now(tz=timezone.utc)).isoformat(),
                      "kind": kind, **payload})

    def _append(self, entry: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def read_all(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]


def outcome_metrics(results_r: list[float], results_pips: list[float]) -> dict[str, float]:
    """Win rate, expectancy (R), profit factor from closed-trade results."""
    if not results_r:
        return {"trades": 0, "win_rate": 0.0, "expectancy_r": 0.0,
                "profit_factor": 0.0, "total_pips": 0.0}
    wins = [r for r in results_r if r > 0]
    losses = [r for r in results_r if r < 0]
    gross_win = sum(wins)
    gross_loss = abs(sum(losses))
    return {
        "trades": len(results_r),
        "win_rate": round(len(wins) / len(results_r), 4),
        "expectancy_r": round(statistics.fmean(results_r), 4),
        "profit_factor": round(gross_win / gross_loss, 4) if gross_loss else float("inf"),
        "total_pips": round(sum(results_pips), 2),
    }
