"""Economic-calendar blackout logic (deterministic, injectable events).

Adapted from turbotrading PR #1 fundamental.py, but the core takes events
as data instead of fetching them itself: tests and backtests stay offline
and reproducible.  Fetching is an explicit, separate step (fetch_events).
"""

from __future__ import annotations

import json
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone


@dataclass(frozen=True)
class CalendarEvent:
    title: str
    currency: str
    time: datetime  # timezone-aware
    impact: str = "high"  # high / medium / low


def symbol_currencies(symbol: str) -> list[str]:
    sym = symbol.upper().replace(".", "")
    if len(sym) == 6:
        return [sym[:3], sym[3:]]
    return ["USD"]


def minutes_to_next_event(
    events: list[CalendarEvent], symbol: str, now: datetime
) -> tuple[float | None, CalendarEvent | None]:
    """Minutes until the next relevant high-impact event (negative if past)."""
    relevant = [e for e in events
                if e.impact.lower() == "high"
                and e.currency.upper() in symbol_currencies(symbol)]
    if not relevant:
        return None, None
    upcoming = [e for e in relevant if e.time >= now]
    if upcoming:
        nxt = min(upcoming, key=lambda e: e.time)
        return (nxt.time - now).total_seconds() / 60.0, nxt
    last = max(relevant, key=lambda e: e.time)
    return (last.time - now).total_seconds() / 60.0, last


def is_news_blackout(
    events: list[CalendarEvent], symbol: str, now: datetime,
    minutes_before: int = 30, minutes_after: int = 15,
) -> tuple[bool, str]:
    relevant = [e for e in events
                if e.impact.lower() == "high"
                and e.currency.upper() in symbol_currencies(symbol)]
    for e in relevant:
        delta = (e.time - now).total_seconds() / 60.0
        if -minutes_after <= delta <= minutes_before:
            return True, f"{e.currency} {e.title} za {delta:.0f} min"
    return False, ""


def parse_forexfactory_feed(payload: list[dict]) -> list[CalendarEvent]:
    """Parse the ForexFactory weekly JSON format used by the original code."""
    events: list[CalendarEvent] = []
    for item in payload:
        raw_date = str(item.get("date", ""))
        dt: datetime | None = None
        for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S"):
            try:
                dt = datetime.strptime(raw_date, fmt)
                break
            except ValueError:
                continue
        if dt is None:
            try:
                dt = datetime.fromisoformat(raw_date.replace("Z", "+00:00"))
            except ValueError:
                continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        events.append(CalendarEvent(
            title=str(item.get("title", "")),
            currency=str(item.get("country", "")).upper(),
            time=dt,
            impact=str(item.get("impact", "low")).lower(),
        ))
    return events


def fetch_events(url: str, timeout: float = 15.0) -> list[CalendarEvent]:
    """Explicit network fetch; never called implicitly by the pipeline."""
    req = urllib.request.Request(url, headers={"User-Agent": "forex-mt5-bot/0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (user-configured URL)
        payload = json.loads(resp.read().decode("utf-8"))
    return parse_forexfactory_feed(payload)
