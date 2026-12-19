"""Command line entry point.  Dry-run / shadow only from the CLI.

Live execution is deliberately not exposed here: it requires constructing
Executor(live=True) in code, FOREX_BOT_LIVE=1, a connected MT5 adapter and
the kill-switch off.  See README section "Bezpieczeństwo".
"""

from __future__ import annotations

import argparse
import math
from datetime import datetime, timedelta, timezone

from .config import load_config
from .models import AccountState, Bar, Quote
from .pipeline import run_cycle


def synthetic_bars(start_price: float, drift: float, n: int = 260,
                   end: datetime | None = None) -> list[Bar]:
    """Deterministic demo data (not market data)."""
    end = end or datetime.now(tz=timezone.utc)
    bars: list[Bar] = []
    price = start_price
    for i in range(n):
        wave = math.sin(i / 9.0) * start_price * 0.0006
        open_ = price
        close = price + drift + wave * 0.1
        high = max(open_, close) + start_price * 0.0004
        low = min(open_, close) - start_price * 0.0004
        bars.append(Bar(time=end - timedelta(minutes=(n - i) * 30),
                        open=open_, high=high, low=low, close=close))
        price = close
    return bars


def demo_cycle() -> int:
    config = load_config()
    now = datetime.now(tz=timezone.utc)
    # Monday 10:00 Warsaw-ish demo clock so the session gate can pass;
    # clearly labelled synthetic data, never a trading recommendation.
    bars: dict[str, dict[str, list[Bar]]] = {}
    quotes: dict[str, Quote] = {}
    seeds = {"EURUSD": (1.0850, 0.00004), "GBPUSD": (1.2700, -0.00005),
             "XAUUSD": (4335.0, 0.35), "BTCUSD": (47000.0, 4.0)}
    for symbol, (price, drift) in seeds.items():
        tf_bars = synthetic_bars(price, drift, end=now)
        bars[symbol] = {tf: tf_bars for tf in config.timeframes}
        last = tf_bars[-1].close
        spread = price * 0.00008
        quotes[symbol] = Quote(symbol=symbol, bid=last, ask=last + spread, time=now)
    config.instruments = list(seeds)
    account = AccountState(equity=10_000.0, balance=10_000.0,
                           daily_start_equity=10_000.0, initial_balance=10_000.0)
    result = run_cycle(config, bars, quotes, account, now=now)
    print("DEMO (dane syntetyczne, dry-run) — ranking układów:")
    for a in result.assessments:
        plan = a.plan
        plan_txt = (f"plan {plan.direction.value} {plan.lots} lota, SL {plan.sl_pips:.1f} pips, "
                    f"koszt {plan.cost_pips:.2f} pips ({plan.cost_pct_of_tp1:.1f}% TP1)"
                    if plan else "brak planu")
        print(f"- {a.symbol}: {a.decision.value} | ocena {a.grade} | wynik {a.score:.0f} | {plan_txt}")
        for g in a.failed_gates:
            print(f"    bramka [{g.name}]: {g.detail}")
    print(f"Siła walut: {result.currency_strength}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="forex-mt5-bot",
                                     description="Deterministyczny bot Forex/MT5 (dry-run)")
    parser.add_argument("--demo", action="store_true",
                        help="jeden cykl na danych syntetycznych, bez MT5 i bez zleceń")
    args = parser.parse_args(argv)
    if args.demo:
        return demo_cycle()
    parser.print_help()
    print("\nTryb live nie jest dostępny z CLI. Zobacz README.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
