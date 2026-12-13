"""Base interface for retailer adapters."""

from abc import ABC, abstractmethod

from tracker.models import ProductOffer, Store


class RetailerAdapter(ABC):
    """Contract that each retailer module (Best Buy, Walmart, Home Depot, etc.) implements."""

    retailer_name: str

    @abstractmethod
    def get_nearby_stores(self, postal_code: str, radius_miles: float = 30.0) -> list[Store]:
        """Return stores within radius_miles of postal_code."""

    @abstractmethod
    def scan_price_drops(
        self,
        queries: list[str],
        target_store: Store,
        comparison_stores: list[Store],
        postal_code: str,
        min_discount_pct: float = 15.0,
    ) -> tuple[list[ProductOffer], dict[str, dict[str, tuple[bool, int]]]]:
        """Scan queries for price drops at target_store and check stock at comparison_stores."""
