"""Entry-cost model for the QUO Markets RAW account.

RAW pricing (public terms, verified by Piotr's MT5 screenshot):
spread from 0.1 pip on majors + commission 3 USD per side per lot.
The advertised spread floor is NOT a typical spread; typical London-session
spreads must be measured in MT5 and supplied by the user / live quote.
"""

from __future__ import annotations

from dataclasses import dataclass

from .models import Quote, SymbolSpec


@dataclass(frozen=True)
class CostModel:
    commission_per_side_per_lot: float = 3.0  # USD, QUO Markets RAW
    slippage_pips: float = 0.2  # conservative allowance, tune from fills
    max_cost_pct_of_tp1: float = 15.0

    def commission_pips(self, spec: SymbolSpec) -> float:
        """Round-turn commission expressed in pips (independent of lot size)."""
        if spec.pip_value_per_lot <= 0:
            return float("inf")
        return (2.0 * self.commission_per_side_per_lot) / spec.pip_value_per_lot

    def spread_pips(self, quote: Quote, spec: SymbolSpec) -> float:
        return spec.price_to_pips(quote.spread_price)

    def total_cost_pips(self, quote: Quote, spec: SymbolSpec) -> float:
        return self.spread_pips(quote, spec) + self.commission_pips(spec) + self.slippage_pips

    def total_cost_money(self, quote: Quote, spec: SymbolSpec, lots: float) -> float:
        return self.total_cost_pips(quote, spec) * spec.pip_value_per_lot * lots

    def cost_pct_of_target(self, quote: Quote, spec: SymbolSpec, target_pips: float) -> float:
        if target_pips <= 0:
            return float("inf")
        return self.total_cost_pips(quote, spec) / target_pips * 100.0

    def net_target_pips(self, quote: Quote, spec: SymbolSpec, target_pips: float) -> float:
        return target_pips - self.total_cost_pips(quote, spec)
