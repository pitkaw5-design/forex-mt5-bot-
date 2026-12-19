"""One deterministic cycle: Screener -> ranking -> Executor (dry-run default).

Trade-frequency limits (validation base adopted 2026-12-19) are enforced
twice: by the Screener's risk gate using the account snapshot, and again
here before each execution, because several GOTOWY assessments from one
cycle share that snapshot.  Accepted trades and position closes are read
back from the decision journal, so the max-3-trades-per-day limit and the
4h per-symbol cooldown survive restarts.  Rejections are journalled with
the failed gate and its reason.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .config import BotConfig
from .executor import ExecutionResult, Executor, SignalRegistry
from .fundamental import CalendarEvent
from .journal import DecisionJournal
from .models import (
    DEFAULT_SPECS, AccountState, Bar, Decision, GateResult, Quote,
    SetupAssessment,
)
from .risk import RiskManager
from .screener import Screener, currency_strength

WARSAW = ZoneInfo("Europe/Warsaw")


@dataclass
class CycleResult:
    assessments: list[SetupAssessment]
    executions: list[ExecutionResult]
    currency_strength: dict[str, float]


def _activity_from_journal(journal: DecisionJournal | None,
                           now: datetime) -> tuple[int, tuple[tuple[str, datetime], ...]]:
    """(accepted trades today Warsaw, latest close per symbol) from journal."""
    if journal is None:
        return 0, ()
    today = now.astimezone(WARSAW).date()
    accepted_today = 0
    last_closed: dict[str, datetime] = {}
    for entry in journal.read_all():
        try:
            when = datetime.fromisoformat(entry["time"])
        except (KeyError, ValueError):
            continue
        if entry.get("kind") == "execution" and entry.get("status") in ("dry_run", "executed"):
            if when.astimezone(WARSAW).date() == today:
                accepted_today += 1
        elif entry.get("kind") == "trade_closed" and entry.get("symbol"):
            symbol = entry["symbol"]
            if symbol not in last_closed or when > last_closed[symbol]:
                last_closed[symbol] = when
    return accepted_today, tuple(sorted(last_closed.items()))


def run_cycle(
    config: BotConfig,
    bars: dict[str, dict[str, list[Bar]]],
    quotes: dict[str, Quote],
    account: AccountState,
    events: list[CalendarEvent] | None = None,
    now: datetime | None = None,
    executor: Executor | None = None,
) -> CycleResult:
    now = now or datetime.now(tz=timezone.utc)
    risk = RiskManager(config.risk)
    screener = Screener(cost_model=config.costs, risk=risk,
                        sl_atr_multiplier=config.sl_atr_multiplier)
    if executor is None:
        executor = Executor(
            live=False, risk=risk,
            journal=DecisionJournal(config.journal_path),
            registry=SignalRegistry(config.registry_path),
        )
    # Merge caller-supplied activity with the journal so limits hold
    # across cycles and restarts.
    journal_today, journal_closed = _activity_from_journal(executor.journal, now)
    closed = dict(account.last_closed_at)
    for symbol, when in journal_closed:
        if symbol not in closed or when > closed[symbol]:
            closed[symbol] = when
    account = replace(
        account,
        trades_opened_today=max(account.trades_opened_today, journal_today),
        last_closed_at=tuple(sorted(closed.items())),
    )
    assessments: list[SetupAssessment] = []
    for symbol in config.instruments:
        quote = quotes.get(symbol)
        spec = DEFAULT_SPECS.get(symbol)
        if quote is None or spec is None:
            continue
        assessments.append(screener.assess(
            symbol, bars.get(symbol, {}), quote, spec, account,
            events=events, now=now,
        ))
    # Rank: GOTOWY first, then grade/score strength.  One clear list,
    # no flood of conflicting signals.
    order = {"GOTOWY": 0, "CZEKAJ NA TRIGGER": 1, "BRAK UKŁADU — NIE GRAJ": 2}
    assessments.sort(key=lambda a: (order[a.decision.value], -abs(a.score)))

    executions: list[ExecutionResult] = []
    live_account = account
    for assessment in assessments:
        if assessment.decision is Decision.READY:
            verdict = risk.check_account(live_account, assessment.symbol, now=now)
            if not verdict.allowed:
                assessment.gates.append(GateResult(
                    "limity transakcji", False, "; ".join(verdict.reasons),
                    hard_block=True))
                assessment.decision = Decision.NO_TRADE
        result = executor.execute(assessment)
        executions.append(result)
        if result.status in ("dry_run", "executed"):
            live_account = replace(
                live_account,
                trades_opened_today=live_account.trades_opened_today + 1,
                open_positions=live_account.open_positions + 1,
                open_symbols=live_account.open_symbols + (assessment.symbol,),
            )
    strength = currency_strength({a.symbol: a.score for a in assessments})
    return CycleResult(assessments=assessments, executions=executions,
                       currency_strength=strength)
