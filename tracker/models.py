"""Core data models for the multi-retailer price drop tracker."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional


@dataclass(frozen=True)
class Store:
    retailer: str
    store_id: str
    name: str
    city: str
    distance_miles: float


@dataclass
class ProductOffer:
    retailer: str
    store_id: str
    sku: str
    name: str
    brand: str
    url: str
    regular_price: float
    sale_price: float
    is_clearance: bool = False
    deal_signal: str = "SALE"
    in_stock: bool = False
    quantity_on_hand: Optional[int] = None
    upc: Optional[str] = None
    model_number: Optional[str] = None
    checked_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    @property
    def discount_amount(self) -> float:
        return round(max(0.0, self.regular_price - self.sale_price), 2)

    @property
    def discount_pct(self) -> float:
        if self.regular_price <= 0:
            return 0.0
        return round((self.discount_amount / self.regular_price) * 100, 1)


@dataclass
class DropVerification:
    """Result of the 4-layer price drop verification."""

    offer: ProductOffer
    # Layer 1: Same retailer, other stores within 30 miles
    other_stores_summary: str
    # Layer 2: Past price history in SQLite
    prev_price: Optional[float]
    historical_low: Optional[float]
    historical_avg: Optional[float]
    is_new_price_drop: bool
    history_note: str
    # Layer 3: Other retailers (by UPC / model / name)
    other_retailers_summary: str
    # Layer 4: Amazon.ca reference
    amazon_summary: str
    amazon_search_url: str
