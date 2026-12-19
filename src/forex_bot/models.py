"""Typed data contracts shared by Miner, Screener, Trader and executor.

No module in this package lets an LLM place orders.  Language models may
propose factor ideas offline; every trading decision is produced by the
deterministic code in screener.py / trader.py and re-checked by risk.py.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum


class Decision(str, Enum):
    READY = "GOTOWY"
    WAIT = "CZEKAJ NA TRIGGER"
    NO_TRADE = "BRAK UKŁADU — NIE GRAJ"


class Direction(str, Enum):
    LONG = "LONG"
    SHORT = "SHORT"
    NONE = "NONE"


@dataclass(frozen=True)
class Bar:
    time: datetime
    open: float
    high: float
    low: float
    close: float
    tick_volume: float = 0.0


@dataclass(frozen=True)
class Quote:
    symbol: str
    bid: float
    ask: float
    time: datetime

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2.0

    @property
    def spread_price(self) -> float:
        return max(0.0, self.ask - self.bid)


@dataclass(frozen=True)
class SymbolSpec:
    """Broker symbol specification.  Verify against MT5 before any live use.

    pip_value_per_lot is expressed in account currency (assumed USD here).
    For pairs whose quote currency is not USD this is an approximation that
    must be replaced with the broker's tick value / tick size calculation.
    """

    symbol: str
    digits: int
    pip_size: float
    contract_size: float
    pip_value_per_lot: float
    volume_min: float = 0.01
    volume_max: float = 50.0
    volume_step: float = 0.01

    def price_to_pips(self, distance: float) -> float:
        return abs(distance) / self.pip_size if self.pip_size else 0.0

    def pips_to_price(self, pips: float) -> float:
        return pips * self.pip_size


# Default, conservative specs.  XAUUSD: 1 pip = 0.10 USD price move,
# 100 oz contract -> 10 USD per pip per lot.  BTCUSD: 1 pip = 1 USD,
# 1 unit contract -> 1 USD per pip per lot (verify at the broker).
DEFAULT_SPECS: dict[str, SymbolSpec] = {
    "EURUSD": SymbolSpec("EURUSD", 5, 0.0001, 100_000, 10.0),
    "GBPUSD": SymbolSpec("GBPUSD", 5, 0.0001, 100_000, 10.0),
    "AUDUSD": SymbolSpec("AUDUSD", 5, 0.0001, 100_000, 10.0),
    "NZDUSD": SymbolSpec("NZDUSD", 5, 0.0001, 100_000, 10.0),
    "USDJPY": SymbolSpec("USDJPY", 3, 0.01, 100_000, 6.5),
    "USDCHF": SymbolSpec("USDCHF", 5, 0.0001, 100_000, 11.0),
    "USDCAD": SymbolSpec("USDCAD", 5, 0.0001, 100_000, 7.5),
    "EURPLN": SymbolSpec("EURPLN", 5, 0.0001, 100_000, 2.5),
    "USDPLN": SymbolSpec("USDPLN", 5, 0.0001, 100_000, 2.5),
    "XAUUSD": SymbolSpec("XAUUSD", 2, 0.10, 100, 10.0),
    "BTCUSD": SymbolSpec("BTCUSD", 2, 1.0, 1, 1.0),
}


@dataclass(frozen=True)
class AccountState:
    equity: float
    balance: float
    currency: str = "USD"
    open_positions: int = 0
    daily_start_equity: float | None = None
    initial_balance: float | None = None
    open_symbols: tuple[str, ...] = ()
    # Accepted (dry-run or executed) new trades today, Europe/Warsaw day.
    trades_opened_today: int = 0
    # (symbol, close time) of recently closed trades, for the cooldown.
    last_closed_at: tuple[tuple[str, datetime], ...] = ()


@dataclass
class GateResult:
    name: str
    passed: bool
    detail: str
    hard_block: bool = False  # hard block -> BRAK UKŁADU, soft -> CZEKAJ


@dataclass
class TradePlan:
    symbol: str
    direction: Direction
    entry: float
    stop_loss: float
    tp1: float
    tp2: float
    lots: float
    risk_amount: float
    sl_pips: float
    tp1_pips: float
    tp2_pips: float
    cost_pips: float
    cost_pct_of_tp1: float
    tp1_net_pips: float
    partial_close_fraction: float = 0.5
    move_to_breakeven_after_tp1: bool = True
    signal_id: str = ""


@dataclass
class SetupAssessment:
    symbol: str
    decision: Decision
    direction: Direction
    grade: str  # A+ / A / B / C
    score: float  # -100..100 confluence
    bullish_signals: list[str] = field(default_factory=list)
    bearish_signals: list[str] = field(default_factory=list)
    gates: list[GateResult] = field(default_factory=list)
    trigger: str = ""
    invalidation: float | None = None
    plan: TradePlan | None = None
    regime: str = "unknown"
    timeframe_scores: dict[str, float] = field(default_factory=dict)
    assessed_at: datetime | None = None

    @property
    def failed_gates(self) -> list[GateResult]:
        return [g for g in self.gates if not g.passed]
