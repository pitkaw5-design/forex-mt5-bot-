"""MetaTrader 5 adapter (Windows terminal required for live data/orders).

Adapted from turbotrading PR #1 mt5_connector.py.  The MetaTrader5 package
is imported lazily; on Linux / CI this module loads fine and every method
fails closed.  Credentials come only from environment variables and are
never logged.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any

from .models import Bar, Direction, Quote

TIMEFRAMES: dict[str, int] = {
    "M1": 1, "M5": 5, "M15": 15, "M30": 30,
    "H1": 16385, "H4": 16388, "D1": 16408,
}


def _load_mt5():  # pragma: no cover - depends on Windows terminal
    try:
        import MetaTrader5 as mt5  # type: ignore[import]
        return mt5
    except ImportError:
        return None


class MT5Adapter:
    def __init__(self, magic: int = 20261219, deviation_points: int = 20) -> None:
        self.magic = magic
        self.deviation = deviation_points
        self._mt5 = _load_mt5()
        self._connected = False

    @property
    def available(self) -> bool:
        return self._mt5 is not None

    def connect(self) -> bool:  # pragma: no cover - Windows only
        if self._mt5 is None:
            return False
        login = int(os.environ.get("MT5_LOGIN", "0") or 0)
        password = os.environ.get("MT5_PASSWORD", "")
        server = os.environ.get("MT5_SERVER", "")
        kwargs: dict[str, Any] = {"timeout": 60_000}
        if login:
            kwargs.update(login=login, password=password, server=server)
        self._connected = bool(self._mt5.initialize(**kwargs))
        return self._connected

    def disconnect(self) -> None:  # pragma: no cover - Windows only
        if self._mt5 is not None and self._connected:
            self._mt5.shutdown()
            self._connected = False

    def get_bars(self, symbol: str, timeframe: str, count: int = 500) -> list[Bar]:  # pragma: no cover
        if self._mt5 is None or not self._connected:
            return []
        rates = self._mt5.copy_rates_from_pos(symbol, TIMEFRAMES[timeframe], 0, count)
        if rates is None:
            return []
        return [Bar(time=datetime.fromtimestamp(int(r[0]), tz=timezone.utc),
                    open=float(r[1]), high=float(r[2]), low=float(r[3]),
                    close=float(r[4]), tick_volume=float(r[5])) for r in rates]

    def get_quote(self, symbol: str) -> Quote | None:  # pragma: no cover
        if self._mt5 is None or not self._connected:
            return None
        tick = self._mt5.symbol_info_tick(symbol)
        if tick is None:
            return None
        return Quote(symbol=symbol, bid=float(tick.bid), ask=float(tick.ask),
                     time=datetime.fromtimestamp(int(tick.time), tz=timezone.utc))

    def open_market(self, symbol: str, direction: Direction, lots: float,
                    sl: float, tp: float, comment: str) -> dict[str, Any]:  # pragma: no cover
        if self._mt5 is None or not self._connected:
            raise RuntimeError("MT5 niedostępne / brak połączenia — zlecenie niewysłane")
        tick = self._mt5.symbol_info_tick(symbol)
        if tick is None:
            raise RuntimeError(f"brak kwotowania {symbol}")
        order_type = self._mt5.ORDER_TYPE_BUY if direction is Direction.LONG else self._mt5.ORDER_TYPE_SELL
        price = float(tick.ask if direction is Direction.LONG else tick.bid)
        request = {
            "action": self._mt5.TRADE_ACTION_DEAL,
            "symbol": symbol,
            "volume": float(lots),
            "type": order_type,
            "price": price,
            "sl": float(sl),
            "tp": float(tp),
            "deviation": self.deviation,
            "magic": self.magic,
            "comment": comment[:31],
            "type_time": self._mt5.ORDER_TIME_GTC,
            "type_filling": self._mt5.ORDER_FILLING_IOC,
        }
        result = self._mt5.order_send(request)
        if result is None:
            raise RuntimeError(f"order_send zwrócił None: {self._mt5.last_error()}")
        return {"retcode": int(result.retcode), "order": int(result.order),
                "comment": str(result.comment)}
