"""Seat-tier pricing and occupancy-based surge snapshots."""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Final

BASE_PRICES_CENTS: Final[dict[str, int]] = {
    "VIP": 5000,
    "RECLINER": 3500,
    "STANDARD": 2500,
}
SURGE_THRESHOLD = Decimal("0.80")
SURGE_MULTIPLIER = Decimal("1.15")


@dataclass(frozen=True)
class SeatPrice:
    """The immutable price decision for one seat."""

    tier: str
    base_price_cents: int
    surge_applied: bool
    price_cents: int


class PricingEngine:
    """Calculate prices from tier and occupancy at the time of a hold."""

    def price_seat(self, tier: str, occupancy_ratio: Decimal) -> SeatPrice:
        normalized_tier = tier.upper()
        try:
            base_price = BASE_PRICES_CENTS[normalized_tier]
        except KeyError as error:
            raise ValueError(f"Unknown seat tier: {tier}") from error

        surge_applied = occupancy_ratio > SURGE_THRESHOLD
        final_price = (
            (Decimal(base_price) * SURGE_MULTIPLIER).quantize(
                Decimal("1"),
                rounding=ROUND_HALF_UP,
            )
            if surge_applied
            else base_price
        )
        return SeatPrice(
            tier=normalized_tier,
            base_price_cents=base_price,
            surge_applied=surge_applied,
            price_cents=int(final_price),
        )

    def snapshot(
        self,
        seats: list[dict[str, str]],
        occupancy_ratio: Decimal,
    ) -> dict[str, dict[str, int | str | bool]]:
        """Create a JSON-ready per-seat price snapshot."""
        snapshot: dict[str, dict[str, int | str | bool]] = {}
        for seat in seats:
            price = self.price_seat(seat["tier"], occupancy_ratio)
            snapshot[seat["label"]] = {
                "tier": price.tier,
                "base_price_cents": price.base_price_cents,
                "surge_applied": price.surge_applied,
                "price_cents": price.price_cents,
            }
        return snapshot
