"""Configuration (TOML, standard library only).  Secrets never live here:
MT5_LOGIN / MT5_PASSWORD / MT5_SERVER come from the environment only."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .costs import CostModel
from .risk import RiskLimits

DEFAULT_INSTRUMENTS = [
    "EURUSD", "GBPUSD", "USDJPY", "USDCHF", "USDCAD", "AUDUSD", "NZDUSD",
    "XAUUSD", "BTCUSD",
]
DEFAULT_TIMEFRAMES = ["M1", "M5", "M15", "M30", "H1", "D1"]


@dataclass
class BotConfig:
    instruments: list[str] = field(default_factory=lambda: list(DEFAULT_INSTRUMENTS))
    timeframes: list[str] = field(default_factory=lambda: list(DEFAULT_TIMEFRAMES))
    costs: CostModel = field(default_factory=CostModel)
    risk: RiskLimits = field(default_factory=RiskLimits)
    sl_atr_multiplier: float = 1.5
    calendar_url: str = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
    journal_path: str = "logs/decisions.jsonl"
    registry_path: str = "logs/executed_signals.json"


def load_config(path: str | Path | None = None) -> BotConfig:
    cfg = BotConfig()
    if path is None:
        default = Path(__file__).resolve().parents[2] / "config" / "settings.toml"
        path = default if default.exists() else None
    if path is None:
        return cfg
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    bot = data.get("bot", {})
    cfg.instruments = list(bot.get("instruments", cfg.instruments))
    cfg.timeframes = list(bot.get("timeframes", cfg.timeframes))
    cfg.calendar_url = str(bot.get("calendar_url", cfg.calendar_url))
    cfg.journal_path = str(bot.get("journal_path", cfg.journal_path))
    cfg.registry_path = str(bot.get("registry_path", cfg.registry_path))
    costs = data.get("costs", {})
    cfg.costs = CostModel(
        commission_per_side_per_lot=float(costs.get("commission_per_side_per_lot", 3.0)),
        slippage_pips=float(costs.get("slippage_pips", 0.2)),
        max_cost_pct_of_tp1=float(costs.get("max_cost_pct_of_tp1", 15.0)),
    )
    trader = data.get("trader", {})
    cfg.sl_atr_multiplier = float(trader.get("sl_atr_multiplier", 1.5))
    risk = data.get("risk", {})
    cfg.risk = RiskLimits(
        max_risk_per_trade_pct=float(risk.get("max_risk_per_trade_pct", 0.5)),
        max_open_trades=int(risk.get("max_open_trades", 3)),
        max_daily_loss_pct=float(risk.get("max_daily_loss_pct", 2.0)),
        max_total_drawdown_pct=float(risk.get("max_total_drawdown_pct", 10.0)),
        max_positions_per_currency=int(risk.get("max_positions_per_currency", 2)),
        cooldown_hours=float(risk.get("cooldown_hours", 4.0)),
        max_new_trades_per_day=int(risk.get("max_new_trades_per_day", 3)),
        kill_switch=bool(risk.get("kill_switch", False)),
        kill_file=str(risk.get("kill_file", "KILL")),
    )
    return cfg
