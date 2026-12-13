"""Best Buy Canada adapter using Best Buy CA public search & availability endpoints."""

import re
from typing import Any
from urllib.parse import quote_plus

from tracker.http import PlaywrightSession
from tracker.models import ProductOffer, Store
from tracker.retailers.base import RetailerAdapter

_VALID_SKU_RE = re.compile(r"^[A-Za-z0-9]\d{5,7}$")

# Verified Best Buy Canada stores within 30 miles of N2G 3G1 (Kitchener, ON)
N2G3G1_NEARBY_STORES: list[Store] = [
    Store("BestBuyCA", "935", "Best Buy Kitchener (Fairway)", "Kitchener, ON", 2.8),
    Store("BestBuyCA", "608", "Best Buy Waterloo", "Waterloo, ON", 5.2),
    Store("BestBuyCA", "995", "Best Buy Cambridge", "Cambridge, ON", 9.5),
    Store("BestBuyCA", "631", "Best Buy Guelph", "Guelph, ON", 15.8),
]


class BestBuyCAAdapter(RetailerAdapter):
    """Fetches price drops and store-level inventory from bestbuy.ca."""

    retailer_name = "BestBuyCA"
    BASE_URL = "https://www.bestbuy.ca"

    def __init__(self, timeout_s: int = 15) -> None:
        self.timeout_s = timeout_s
        self.session = PlaywrightSession(timeout_s=timeout_s)

    def close(self) -> None:
        self.session.close()

    def get_nearby_stores(self, postal_code: str, radius_miles: float = 30.0) -> list[Store]:
        # Currently seeded with verified N2G 3G1 stores within 30 miles.
        return [s for s in N2G3G1_NEARBY_STORES if s.distance_miles <= radius_miles]

    def _search_query(self, query: str, page_size: int = 50) -> list[dict[str, Any]]:
        url = (
            f"{self.BASE_URL}/api/v2/json/search"
            f"?query={quote_plus(query)}&pageSize={page_size}"
        )
        resp = self.session.get(url, timeout=self.timeout_s, referer=f"{self.BASE_URL}/")
        resp.raise_for_status()
        data = resp.json()
        return data.get("products", []) or []

    def _get_department_ids(self) -> list[str]:
        url = f"{self.BASE_URL}/api/v2/json/category/departments"
        resp = self.session.get(url, timeout=self.timeout_s, referer=f"{self.BASE_URL}/")
        resp.raise_for_status()
        subs = resp.json().get("subCategories", []) or []
        return [str(c["id"]) for c in subs if c.get("id")]

    def _search_category_offers(
        self, category_id: str, offer_type: str, max_pages: int = 20
    ) -> list[dict[str, Any]]:
        """Page through Best Buy direct offers (e.g. 'On Sale', 'On Clearance') in a department."""
        items: list[dict[str, Any]] = []
        path = (
            f"soldandshippedby0enrchstring%3ABest+Buy"
            f"%3Bcurrentoffers0enrchstring%3A{quote_plus(offer_type)}"
        )
        for page in range(1, max_pages + 1):
            url = (
                f"{self.BASE_URL}/api/v2/json/search"
                f"?categoryid={quote_plus(category_id)}&path={path}&pageSize=100&page={page}"
            )
            resp = self.session.get(url, timeout=self.timeout_s, referer=f"{self.BASE_URL}/")
            if resp.status_code != 200:
                break
            data = resp.json()
            products = data.get("products", []) or []
            if not products:
                break
            items.extend(products)
            total_pages = int(data.get("totalPages") or 0)
            if total_pages and page >= total_pages:
                break
        return items

    def _fetch_availability(
        self, skus: list[str], postal_code: str, store_ids: list[str]
    ) -> dict[str, dict[str, tuple[bool, int]]]:
        """Return {sku: {store_id: (in_stock, qty_on_hand)}} in batches of 50 SKUs."""
        result: dict[str, dict[str, tuple[bool, int]]] = {}
        valid_skus = [s for s in skus if _VALID_SKU_RE.match(s)]
        if not valid_skus:
            return result

        locs_param = "%7C".join(store_ids)
        clean_postal = postal_code.replace(" ", "").upper()

        for i in range(0, len(valid_skus), 50):
            batch = valid_skus[i : i + 50]
            skus_param = "%7C".join(batch)
            url = (
                f"{self.BASE_URL}/ecomm-api/availability/products"
                f"?accept=application/vnd.bestbuy.standardproduct.v1%2Bjson"
                f"&accept-language=en-CA&postalCode={clean_postal}"
                f"&locations={locs_param}&skus={skus_param}"
            )
            resp = self.session.get(url, timeout=self.timeout_s, referer=f"{self.BASE_URL}/")
            if resp.status_code != 200:
                continue
            for item in resp.json().get("availabilities", []):
                sku = str(item.get("sku", ""))
                store_map: dict[str, tuple[bool, int]] = {}
                for loc in item.get("pickup", {}).get("locations", []):
                    loc_id = str(loc.get("locationKey", ""))
                    qty = int(loc.get("quantityOnHand") or 0)
                    has_inv = bool(loc.get("hasInventory")) and qty > 0
                    store_map[loc_id] = (has_inv, qty)
                result[sku] = store_map
        return result

    def _fetch_product_detail(self, sku: str) -> dict[str, Any]:
        url = f"{self.BASE_URL}/api/v2/json/product/{sku}"
        resp = self.session.get(url, timeout=self.timeout_s, referer=f"{self.BASE_URL}/")
        if resp.status_code != 200:
            return {}
        return resp.json()

    def scan_price_drops(
        self,
        queries: list[str] | None,
        target_store: Store,
        comparison_stores: list[Store],
        postal_code: str,
        min_discount_pct: float = 15.0,
        in_stock_only: bool = False,
        enrich_details: bool = True,
    ) -> tuple[list[ProductOffer], dict[str, dict[str, tuple[bool, int]]]]:
        candidates_by_sku: dict[str, dict[str, Any]] = {}

        if queries:
            raw_items = []
            for query in queries:
                raw_items.extend(self._search_query(query, page_size=50))
        else:
            raw_items = []
            dept_ids = self._get_department_ids()
            for dept_id in dept_ids:
                raw_items.extend(self._search_category_offers(dept_id, "On Sale"))
                raw_items.extend(self._search_category_offers(dept_id, "On Clearance"))

        for p in raw_items:
            # Keep Best Buy direct items (exclude 3rd-party marketplace sellers)
            if p.get("isMarketplace"):
                continue
            if p.get("sellerId") not in (None, "bbyca"):
                continue

            reg = float(p.get("regularPrice") or 0)
            sale = float(p.get("salePrice") or 0)
            if reg <= 0 or sale <= 0 or sale >= reg:
                continue

            discount_pct = ((reg - sale) / reg) * 100
            if discount_pct < min_discount_pct:
                continue

            sku = str(p.get("sku", ""))
            if sku and sku not in candidates_by_sku:
                candidates_by_sku[sku] = p

        if not candidates_by_sku:
            return [], {}

        all_store_ids = [target_store.store_id] + [s.store_id for s in comparison_stores]
        availability = self._fetch_availability(
            list(candidates_by_sku.keys()), postal_code, all_store_ids
        )

        offers: list[ProductOffer] = []
        for sku, p in candidates_by_sku.items():
            store_avail = availability.get(sku, {})
            in_stock, qty = store_avail.get(target_store.store_id, (False, 0))
            if in_stock_only and not in_stock:
                continue

            detail = self._fetch_product_detail(sku) if enrich_details else {}
            upc = detail.get("upc")
            if not upc and isinstance(detail.get("upcs"), list) and detail["upcs"]:
                upc = detail["upcs"][0]

            product_url = p.get("productUrl") or f"/en-ca/product/{sku}"
            if product_url.startswith("/"):
                product_url = f"{self.BASE_URL}{product_url}"

            offers.append(
                ProductOffer(
                    retailer=self.retailer_name,
                    store_id=target_store.store_id,
                    sku=sku,
                    name=str(p.get("name", "")).strip(),
                    brand=str(detail.get("brandName") or p.get("brandName") or "").strip(),
                    url=product_url,
                    regular_price=float(p["regularPrice"]),
                    sale_price=float(p["salePrice"]),
                    is_clearance=bool(p.get("isClearance")),
                    in_stock=in_stock,
                    quantity_on_hand=qty,
                    upc=str(upc) if upc else None,
                    model_number=detail.get("modelNumber"),
                )
            )

        # Sort highest discount % first, prioritizing in-stock items
        offers.sort(key=lambda o: (o.in_stock, o.discount_pct), reverse=True)
        return offers, availability
