"""Home Depot Canada adapter using homedepot.ca search API."""

from typing import Any
from urllib.parse import quote_plus

from tracker.http import PlaywrightSession
from tracker.models import ProductOffer, Store
from tracker.retailers.base import RetailerAdapter

# Verified Home Depot Canada stores within 30 miles of N2G 3G1 (Kitchener, ON)
N2G3G1_HD_STORES: list[Store] = [
    Store("HomeDepotCA", "7017", "Home Depot Kitchener (Gateway Park)", "Kitchener, ON", 4.6),
    Store("HomeDepotCA", "7105", "Home Depot Waterloo (King St N)", "Waterloo, ON", 4.9),
    Store("HomeDepotCA", "7166", "Home Depot Cambridge (Pinebush)", "Cambridge, ON", 8.8),
]

DEFAULT_HD_QUERIES = [
    "dewalt",
    "milwaukee",
    "ryobi",
    "ridgid",
    "makita",
    "bosch",
    "drill",
    "saw",
    "lumber",
    "plywood",
    "electrical",
    "plumbing",
    "paint",
    "lighting",
    "ladder",
    "hardware",
]

_MARKDOWN_CENTS = (".97", ".03", ".06")
_PROMO_BADGES = {
    "SB": "SPECIAL_BUY",
    "CLR": "CLEARANCE",
    "NLP": "NEW_LOWER_PRICE",
}


class HomeDepotCAAdapter(RetailerAdapter):
    """Fetches store-level price drops and stock from homedepot.ca."""

    retailer_name = "HomeDepotCA"
    BASE_URL = "https://www.homedepot.ca"

    def __init__(self, timeout_s: int = 15) -> None:
        self.timeout_s = timeout_s
        self.session = PlaywrightSession(timeout_s=timeout_s)

    def close(self) -> None:
        self.session.close()

    def get_nearby_stores(self, postal_code: str, radius_miles: float = 30.0) -> list[Store]:
        return [s for s in N2G3G1_HD_STORES if s.distance_miles <= radius_miles]

    def _search_store(
        self, query: str, store_id: str, max_pages: int = 3
    ) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for page in range(1, max_pages + 1):
            url = (
                f"{self.BASE_URL}/api/search/v1/search"
                f"?q={quote_plus(query)}&pageSize=24&page={page}&store={store_id}"
            )
            resp = self.session.get(url, timeout=self.timeout_s, referer=f"{self.BASE_URL}/")
            if resp.status_code != 200:
                break
            data = resp.json()
            prods = data.get("products", []) or []
            if not prods:
                break
            items.extend(prods)
            total = int((data.get("searchReport") or {}).get("totalProducts") or 0)
            if total and page * 24 >= total:
                break
        return items

    def _lookup_store_stock(
        self, skus: set[str], store_id: str
    ) -> dict[str, tuple[bool, int]]:
        """Check stock for specific SKUs at a comparison store by querying SKU code."""
        result: dict[str, tuple[bool, int]] = {}
        for sku in skus:
            url = (
                f"{self.BASE_URL}/api/search/v1/search"
                f"?q={quote_plus(sku)}&pageSize=24&page=1&store={store_id}"
            )
            resp = self.session.get(url, timeout=self.timeout_s, referer=f"{self.BASE_URL}/")
            if resp.status_code != 200:
                continue
            for p in resp.json().get("products", []) or []:
                if str(p.get("code", "")) == sku:
                    qty = int((p.get("storeStock") or {}).get("stockLevel") or 0)
                    result[sku] = (qty > 0, qty)
                    break
        return result

    def scan_price_drops(
        self,
        queries: list[str] | None,
        target_store: Store,
        comparison_stores: list[Store],
        postal_code: str,
        min_discount_pct: float = 15.0,
        in_stock_only: bool = False,
        max_pages: int = 2,
        db: Any = None,
    ) -> tuple[list[ProductOffer], dict[str, dict[str, tuple[bool, int]]]]:
        active_queries = queries if queries else DEFAULT_HD_QUERIES
        all_by_sku: dict[str, dict[str, Any]] = {}
        flagged_signals: dict[str, str] = {}

        for query in active_queries:
            for p in self._search_store(query, target_store.store_id, max_pages=max_pages):
                sku = str(p.get("code", ""))
                if not sku or sku in all_by_sku:
                    continue
                all_by_sku[sku] = p

                pricing = p.get("pricing") or {}
                display = pricing.get("displayPrice") or {}
                was = pricing.get("wasprice") or {}

                sale = float(display.get("value") or 0)
                reg = float(was.get("value") or 0)
                if sale <= 0:
                    continue

                qty = int((p.get("storeStock") or {}).get("stockLevel") or 0)
                if in_stock_only and qty <= 0:
                    continue

                badge_type = str((pricing.get("badge") or {}).get("type") or "").upper()
                price_str = f"{sale:.2f}"

                signal = None
                if reg > sale and ((reg - sale) / reg) * 100 >= min_discount_pct:
                    signal = "WAS_PRICE"
                elif badge_type in _PROMO_BADGES:
                    signal = _PROMO_BADGES[badge_type]
                elif price_str.endswith(_MARKDOWN_CENTS):
                    signal = f"CENT_ENDING_{price_str[-2:]}"
                elif db is not None:
                    stats = db.get_history_stats(
                        self.retailer_name,
                        target_store.store_id,
                        sku,
                        ProductOffer(
                            self.retailer_name, target_store.store_id, sku, "", "", "", sale, sale
                        ).checked_at[:10],
                    )
                    prev = stats.get("prev_price")
                    if prev is not None and sale < float(prev):
                        signal = "HISTORY_DROP"

                if signal:
                    flagged_signals[sku] = signal

        # Save baseline snapshots for ALL scanned non-flagged items so Layer 2 catches future drops
        if db is not None:
            for sku, p in all_by_sku.items():
                if sku in flagged_signals:
                    continue
                pricing = p.get("pricing") or {}
                sale = float((pricing.get("displayPrice") or {}).get("value") or 0)
                if sale <= 0:
                    continue
                reg = float((pricing.get("wasprice") or {}).get("value") or sale)
                qty = int((p.get("storeStock") or {}).get("stockLevel") or 0)
                product_url = str(p.get("url") or f"/product/{sku}")
                if product_url.startswith("/"):
                    product_url = f"{self.BASE_URL}{product_url}"
                db.save_snapshot(
                    ProductOffer(
                        retailer=self.retailer_name,
                        store_id=target_store.store_id,
                        sku=sku,
                        name=str(p.get("name", "")).strip(),
                        brand=str(p.get("brand", "")).strip(),
                        url=product_url,
                        regular_price=reg,
                        sale_price=sale,
                        is_clearance=False,
                        deal_signal="BASELINE",
                        in_stock=qty > 0,
                        quantity_on_hand=qty,
                        model_number=p.get("modelNumber"),
                    )
                )

        if not flagged_signals:
            return [], {}

        candidates_by_sku = {sku: all_by_sku[sku] for sku in flagged_signals}

        # Layer 1: Check stock at nearby Home Depot stores for top candidates (cap to keep fast)
        availability: dict[str, dict[str, tuple[bool, int]]] = {
            sku: {} for sku in candidates_by_sku
        }
        top_skus = {
            sku
            for sku, _ in sorted(
                candidates_by_sku.items(),
                key=lambda kv: float(
                    ((kv[1].get("pricing") or {}).get("wasprice") or {}).get("value", 0)
                    - ((kv[1].get("pricing") or {}).get("displayPrice") or {}).get("value", 0)
                ),
                reverse=True,
            )[:30]
        }
        for comp_store in comparison_stores:
            comp_stock = self._lookup_store_stock(top_skus, comp_store.store_id)
            for sku, status in comp_stock.items():
                availability[sku][comp_store.store_id] = status

        offers: list[ProductOffer] = []
        for sku, p in candidates_by_sku.items():
            pricing = p.get("pricing") or {}
            sale = float((pricing.get("displayPrice") or {}).get("value") or 0)
            reg = float((pricing.get("wasprice") or {}).get("value") or sale)
            qty = int((p.get("storeStock") or {}).get("stockLevel") or 0)
            in_stock = qty > 0
            availability[sku][target_store.store_id] = (in_stock, qty)

            badge_type = str((pricing.get("badge") or {}).get("type") or "").upper()
            is_clearance = badge_type == "CLR" or flagged_signals[sku].startswith("CENT_ENDING")

            product_url = str(p.get("url") or f"/product/{sku}")
            if product_url.startswith("/"):
                product_url = f"{self.BASE_URL}{product_url}"

            offers.append(
                ProductOffer(
                    retailer=self.retailer_name,
                    store_id=target_store.store_id,
                    sku=sku,
                    name=str(p.get("name", "")).strip(),
                    brand=str(p.get("brand", "")).strip(),
                    url=product_url,
                    regular_price=reg,
                    sale_price=sale,
                    is_clearance=is_clearance,
                    deal_signal=flagged_signals[sku],
                    in_stock=in_stock,
                    quantity_on_hand=qty,
                    upc=None,
                    model_number=p.get("modelNumber"),
                )
            )

        offers.sort(key=lambda o: (o.in_stock, o.discount_pct, o.deal_signal != "BASELINE"), reverse=True)
        return offers, availability
