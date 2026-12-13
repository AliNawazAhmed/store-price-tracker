"""RONA Canada adapter using Playwright Chromium + catalog search HTML."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote_plus

from tracker.models import ProductOffer, Store
from tracker.retailers.base import RetailerAdapter
from tracker.stealth_html import StealthHtmlSession

# Verified RONA stores within ~30 miles of N2G 3G1 (Kitchener, ON)
N2G3G1_RONA_STORES: list[Store] = [
    Store("RonaCA", "83710", "RONA+ Kitchener", "Kitchener, ON", 2.1),
    Store("RonaCA", "82889", "RONA+ Waterloo West", "Waterloo, ON", 4.0),
    Store("RonaCA", "83224", "RONA+ Cambridge", "Cambridge, ON", 9.8),
    Store("RonaCA", "08281", "RONA Dawson Building Centres", "Guelph, ON", 14.5),
]

DEFAULT_RONA_QUERIES = [
    "dewalt",
    "milwaukee",
    "ryobi",
    "makita",
    "bosch",
    "drill",
    "saw",
    "lumber",
    "plywood",
    "paint",
    "lighting",
    "plumbing",
    "electrical",
    "ladder",
]

_TILE_RE = re.compile(
    r'<div class="product-tile js-product-tile"[^>]*'
    r'data-sku="(?P<sku>[^"]+)"[^>]*'
    r'data-price="(?P<price>[^"]*)"[^>]*'
    r'data-price-regular="(?P<regular>[^"]*)"[^>]*>(?P<body>.*?)'
    r'(?=<div class="product-tile js-product-tile"|$)',
    re.S,
)
_HREF_RE = re.compile(r'href="(https://www\.rona\.ca/en/product/[^"]+)"')
_BRAND_RE = re.compile(r'class="product-tile__brand">\s*([^<]+)\s*<')
_TITLE_RE = re.compile(r'class="product-tile__title[^"]*"[^>]*>\s*([^<]+)\s*<')
_INV_RE = re.compile(r"<!-- inventoryQuantity:\s*([0-9]*)\s*-->")
_MODEL_RE = re.compile(r"/en/product/[^/]+-([a-z0-9-]+)-\d{5,}$", re.I)


def parse_rona_search_html(html: str) -> list[dict[str, Any]]:
    """Parse RONA catalog search HTML into product dicts."""
    items: list[dict[str, Any]] = []
    for match in _TILE_RE.finditer(html):
        sku = match.group("sku").strip()
        body = match.group("body")
        try:
            sale = float(match.group("price") or 0)
            reg = float(match.group("regular") or 0)
        except ValueError:
            continue
        if sale <= 0:
            continue
        if reg <= 0:
            reg = sale

        href_m = _HREF_RE.search(body)
        brand_m = _BRAND_RE.search(body)
        title_m = _TITLE_RE.search(body)
        inv_m = _INV_RE.search(body)
        qty = int(inv_m.group(1)) if inv_m and inv_m.group(1) else 0
        url = href_m.group(1) if href_m else f"https://www.rona.ca/en/search?q={sku}"
        model = None
        model_m = _MODEL_RE.search(url)
        if model_m:
            model = model_m.group(1).upper()

        nearby = "available nearby" in body.lower()
        in_stock = qty > 0 and not nearby
        if nearby and qty > 0:
            # Quantity refers to a nearby store, not necessarily the selected one.
            in_stock = False

        items.append(
            {
                "sku": sku,
                "name": (title_m.group(1).strip() if title_m else sku),
                "brand": (brand_m.group(1).strip() if brand_m else ""),
                "url": url,
                "sale_price": sale,
                "regular_price": reg,
                "quantity_on_hand": qty if in_stock else (0 if not nearby else qty),
                "in_stock": in_stock,
                "available_nearby": nearby,
                "is_price_drop": "price_drop.png" in body or "price-box--rebate" in body,
                "model_number": model,
            }
        )
    return items


class RonaCAAdapter(RetailerAdapter):
    """Fetches store-level price drops from rona.ca via Chromium HTML pages."""

    retailer_name = "RonaCA"
    BASE_URL = "https://www.rona.ca"
    ONLINE_STORE_ID = "10151"
    CATALOG_ID = "10051"

    def __init__(self, timeout_s: int = 90, headless: bool | None = None) -> None:
        import sys

        # DataDome is much happier with a visible Chrome window on Windows.
        if headless is None:
            headless = sys.platform != "win32"
        self.timeout_s = timeout_s
        self.headless = headless
        self.session = StealthHtmlSession(timeout_s=timeout_s, headless=headless, min_interval_s=2.5)
        self._blocked = False
        self._warmed = False

    def close(self) -> None:
        self.session.close()

    def get_nearby_stores(self, postal_code: str, radius_miles: float = 30.0) -> list[Store]:
        return [s for s in N2G3G1_RONA_STORES if s.distance_miles <= radius_miles]

    def _ensure_warm(self) -> None:
        if self._warmed:
            return
        mode = "headless" if self.headless else "headed Chrome window"
        print(
            f"Opening RONA ({mode}; solving Cloudflare/DataDome if needed — "
            "first load can take ~1–2 min)..."
        )
        self.session.warm(f"{self.BASE_URL}/en")
        self._warmed = True

    def _mark_blocked(self, status_code: int, context: str) -> None:
        if self._blocked:
            return
        self._blocked = True
        print(
            f"Note: RONA started blocking requests (HTTP {status_code}) during {context}. "
            "Keeping results collected so far and skipping remaining comparison-store checks. "
            "Re-run later with fewer queries if needed."
        )

    def _search_store(
        self, query: str, store_code: str, page: int = 1
    ) -> list[dict[str, Any]] | None:
        """Return products, or None if the session is blocked / should stop."""
        if self._blocked:
            return None

        self._ensure_warm()
        url = (
            f"{self.BASE_URL}/webapp/wcs/stores/servlet/RonaAjaxCatalogSearchView"
            f"?catalogId={self.CATALOG_ID}&keywords={quote_plus(query)}"
            f"&searchKey=RonaEN&page={page}&storeId={self.ONLINE_STORE_ID}"
            f"&langId=-1&content=Products&storeIdentifier={quote_plus(store_code)}"
        )
        resp = self.session.get_html(url, referer=f"{self.BASE_URL}/en")
        if resp.status_code in (0, 403):
            self._mark_blocked(resp.status_code or 403, f"search '{query}' @ store {store_code}")
            return None
        if resp.status_code != 200:
            return []
        return parse_rona_search_html(resp.text)

    def _comparison_availability(
        self,
        queries: list[str],
        wanted_skus: set[str],
        comparison_stores: list[Store],
        max_pages: int,
    ) -> dict[str, dict[str, tuple[bool, int]]]:
        """Reuse the same search queries at nearby stores instead of per-SKU lookups."""
        availability: dict[str, dict[str, tuple[bool, int]]] = {sku: {} for sku in wanted_skus}
        if not wanted_skus or not comparison_stores:
            return availability

        # Nearest two comparison stores is enough for Layer 1 without tripping DataDome.
        stores = comparison_stores[:2]
        print(
            f"Checking stock at {len(stores)} nearby RONA store(s) via the same search queries "
            f"(not per-SKU)..."
        )
        for store in stores:
            if self._blocked:
                break
            found: dict[str, tuple[bool, int]] = {}
            for query in queries:
                if self._blocked:
                    break
                for page in range(1, max_pages + 1):
                    products = self._search_store(query, store.store_id, page=page)
                    if products is None:
                        break
                    if not products:
                        break
                    for p in products:
                        sku = p["sku"]
                        if sku in wanted_skus and sku not in found:
                            found[sku] = (bool(p["in_stock"]), int(p["quantity_on_hand"] or 0))
                    if len(found) >= len(wanted_skus):
                        break
                if len(found) >= len(wanted_skus):
                    break
            for sku, status in found.items():
                availability[sku][store.store_id] = status
        return availability

    def scan_price_drops(
        self,
        queries: list[str] | None,
        target_store: Store,
        comparison_stores: list[Store],
        postal_code: str,
        min_discount_pct: float = 15.0,
        in_stock_only: bool = False,
        max_pages: int = 1,
        db: Any = None,
    ) -> tuple[list[ProductOffer], dict[str, dict[str, tuple[bool, int]]]]:
        active_queries = queries if queries else DEFAULT_RONA_QUERIES
        all_by_sku: dict[str, dict[str, Any]] = {}
        flagged: dict[str, str] = {}

        for query in active_queries:
            if self._blocked:
                break
            for page in range(1, max_pages + 1):
                products = self._search_store(query, target_store.store_id, page=page)
                if products is None:
                    break
                if not products:
                    break
                for p in products:
                    sku = p["sku"]
                    if sku in all_by_sku:
                        continue
                    all_by_sku[sku] = p

                    sale = float(p["sale_price"])
                    reg = float(p["regular_price"])
                    if in_stock_only and not p["in_stock"]:
                        continue

                    signal = None
                    if reg > sale and ((reg - sale) / reg) * 100 >= min_discount_pct:
                        signal = "WAS_PRICE"
                    elif p.get("is_price_drop") and reg > sale:
                        signal = "PRICE_DROP"
                    elif db is not None:
                        stats = db.get_history_stats(
                            self.retailer_name,
                            target_store.store_id,
                            sku,
                            ProductOffer(
                                self.retailer_name,
                                target_store.store_id,
                                sku,
                                "",
                                "",
                                "",
                                sale,
                                sale,
                            ).checked_at[:10],
                        )
                        prev = stats.get("prev_price")
                        if prev is not None and sale < float(prev):
                            signal = "HISTORY_DROP"

                    if signal:
                        flagged[sku] = signal

        if db is not None:
            for sku, p in all_by_sku.items():
                if sku in flagged:
                    continue
                sale = float(p["sale_price"])
                reg = float(p["regular_price"] or sale)
                db.save_snapshot(
                    ProductOffer(
                        retailer=self.retailer_name,
                        store_id=target_store.store_id,
                        sku=sku,
                        name=p["name"],
                        brand=p["brand"],
                        url=p["url"],
                        regular_price=reg,
                        sale_price=sale,
                        is_clearance=False,
                        deal_signal="BASELINE",
                        in_stock=bool(p["in_stock"]),
                        quantity_on_hand=int(p["quantity_on_hand"] or 0),
                        model_number=p.get("model_number"),
                    )
                )

        if not flagged:
            return [], {}

        candidates = {sku: all_by_sku[sku] for sku in flagged if sku in all_by_sku}
        # Keep Layer 1 cheap: only top discounts, and only via reused queries.
        top_skus = {
            sku
            for sku, _ in sorted(
                candidates.items(),
                key=lambda kv: float(kv[1]["regular_price"]) - float(kv[1]["sale_price"]),
                reverse=True,
            )[:30]
        }
        availability = self._comparison_availability(
            queries=active_queries,
            wanted_skus=top_skus,
            comparison_stores=comparison_stores,
            max_pages=1,
        )

        offers: list[ProductOffer] = []
        for sku, p in candidates.items():
            sale = float(p["sale_price"])
            reg = float(p["regular_price"] or sale)
            qty = int(p["quantity_on_hand"] or 0)
            in_stock = bool(p["in_stock"])
            availability.setdefault(sku, {})
            availability[sku][target_store.store_id] = (in_stock, qty if in_stock else 0)
            offers.append(
                ProductOffer(
                    retailer=self.retailer_name,
                    store_id=target_store.store_id,
                    sku=sku,
                    name=p["name"],
                    brand=p["brand"],
                    url=p["url"],
                    regular_price=reg,
                    sale_price=sale,
                    is_clearance=flagged[sku] == "PRICE_DROP",
                    deal_signal=flagged[sku],
                    in_stock=in_stock,
                    quantity_on_hand=qty if in_stock else 0,
                    model_number=p.get("model_number"),
                )
            )

        offers.sort(key=lambda o: (o.in_stock, o.discount_pct), reverse=True)
        return offers, availability
