"""Miner (offline only): factor proposals + deterministic validation.

An LLM (or a human) may *propose* a factor as data.  It can never trade,
never run code here, and a factor enters the library only after passing
the statistical gates below.  Factors are revalidated and retired when
they decay.  This is the AlphaCrafter Miner idea, implemented as code
instead of prompts.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from datetime import datetime, timezone


@dataclass
class FactorProposal:
    name: str
    description: str
    source: str = "human"  # human / llm / panel
    created_at: datetime = field(default_factory=lambda: datetime.now(tz=timezone.utc))


@dataclass
class FactorValidation:
    name: str
    ic: float
    rank_ic: float
    hit_ratio: float
    coverage: float
    observations: int
    passed: bool
    reasons: list[str] = field(default_factory=list)


def _pearson(xs: list[float], ys: list[float]) -> float:
    if len(xs) < 3 or len(xs) != len(ys):
        return 0.0
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    den = math.sqrt(sum((x - mx) ** 2 for x in xs) * sum((y - my) ** 2 for y in ys))
    return num / den if den else 0.0


def _ranks(values: list[float]) -> list[float]:
    """Average ranks, so ties do not create spurious correlation."""
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg = (i + j) / 2.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    return ranks


def validate_factor(
    proposal: FactorProposal,
    factor_values: list[float | None],
    forward_returns: list[float | None],
    min_abs_rank_ic: float = 0.03,
    min_coverage: float = 0.9,
    min_observations: int = 100,
) -> FactorValidation:
    """Validate a factor against forward returns (already cost-aware inputs
    are the caller's responsibility; thresholds must be re-tuned per market
    and horizon — do not copy equity thresholds 1:1 to Forex)."""
    pairs = [(f, r) for f, r in zip(factor_values, forward_returns)
             if f is not None and r is not None]
    coverage = len(pairs) / len(factor_values) if factor_values else 0.0
    reasons: list[str] = []
    if len(pairs) < min_observations:
        reasons.append(f"za mało obserwacji: {len(pairs)} < {min_observations}")
    if coverage < min_coverage:
        reasons.append(f"pokrycie danych {coverage:.0%} < {min_coverage:.0%}")
    if len(pairs) < 3:
        return FactorValidation(proposal.name, 0.0, 0.0, 0.5, coverage, len(pairs), False, reasons)
    xs = [p[0] for p in pairs]
    ys = [p[1] for p in pairs]
    ic = _pearson(xs, ys)
    rank_ic = _pearson(_ranks(xs), _ranks(ys))
    hits = sum(1 for x, y in pairs if (x > 0) == (y > 0) and x != 0 and y != 0)
    hit_ratio = hits / len(pairs)
    if abs(rank_ic) < min_abs_rank_ic:
        reasons.append(f"|RankIC| {abs(rank_ic):.3f} < {min_abs_rank_ic}")
    if abs(hit_ratio - 0.5) < 0.03:
        reasons.append(f"hit ratio {hit_ratio:.2f} bliski losowemu")
    return FactorValidation(
        name=proposal.name, ic=round(ic, 4), rank_ic=round(rank_ic, 4),
        hit_ratio=round(hit_ratio, 4), coverage=round(coverage, 4),
        observations=len(pairs), passed=not reasons, reasons=reasons,
    )


class FactorLibrary:
    """In-memory factor registry with revalidation / retirement."""

    def __init__(self) -> None:
        self._active: dict[str, FactorValidation] = {}
        self._retired: dict[str, FactorValidation] = {}

    def submit(self, proposal: FactorProposal, validation: FactorValidation) -> bool:
        if not validation.passed:
            return False
        self._active[proposal.name] = validation
        self._retired.pop(proposal.name, None)
        return True

    def revalidate(self, proposal: FactorProposal, validation: FactorValidation) -> bool:
        if validation.passed:
            return self.submit(proposal, validation)
        if proposal.name in self._active:
            self._retired[proposal.name] = self._active.pop(proposal.name)
        return False

    @property
    def active(self) -> dict[str, FactorValidation]:
        return dict(self._active)

    @property
    def retired(self) -> dict[str, FactorValidation]:
        return dict(self._retired)
