"""4-layer price drop verification engine."""

from urllib.parse import quote_plus

from tracker.db import TrackerDB
from tracker.models import DropVerification, ProductOffer, Store


def _layer1_other_stores(
    offer: ProductOffer,
    comparison_stores: list[Store],
    availability: dict[str, dict[str, tuple[bool, int]]],
) -> str:
    store_avail = availability.get(offer.sku, {})
    in_stock_parts: list[str] = []
    for st in comparison_stores:
        has_inv, qty = store_avail.get(st.store_id, (False, 0))
        if has_inv:
            short_city = st.city.split(",")[0]
            in_stock_parts.append(f"{short_city}:{qty}")

    if not comparison_stores:
        return "No nearby stores configured"
    if not in_stock_parts:
        return f"0/{len(comparison_stores)} nearby stores have stock"
    return f"{len(in_stock_parts)}/{len(comparison_stores)} nearby ({', '.join(in_stock_parts)})"


def _layer2_history(db: TrackerDB, offer: ProductOffer) -> tuple[float | None, float | None, float | None, bool, str]:
    today = offer.checked_at[:10]
    stats = db.get_history_stats(offer.retailer, offer.store_id, offer.sku, today)
    count = int(stats["count"] or 0)
    prev_price = stats["prev_price"]
    min_price = stats["min_price"]
    avg_price = stats["avg_price"]

    if count == 0 or prev_price is None:
        return None, None, None, False, "First scan (baseline saved)"

    if offer.sale_price < prev_price:
        is_atl = min_price is not None and offer.sale_price <= min_price
        tag = "NEW ALL-TIME LOW!" if is_atl else "NEW DROP!"
        return prev_price, min_price, avg_price, True, f"{tag} Was ${prev_price:.2f}"
    if offer.sale_price == prev_price:
        return prev_price, min_price, avg_price, False, f"Unchanged vs prev (${prev_price:.2f})"
    return prev_price, min_price, avg_price, False, f"Up from ${prev_price:.2f}"


def _layer3_other_retailers(db: TrackerDB, offer: ProductOffer) -> str:
    matches = db.find_other_retailer_prices(
        exclude_retailer=offer.retailer,
        upc=offer.upc,
        model_number=offer.model_number,
    )
    if not matches:
        ident = offer.upc or offer.model_number or "name"
        return f"No other retailer data yet (match key: {ident})"
    best = min(matches, key=lambda m: float(m["sale_price"]))
    return f"{best['retailer']}: ${float(best['sale_price']):.2f} ({best['checked_date']})"


def _layer4_amazon(offer: ProductOffer) -> tuple[str, str]:
    search_key = offer.upc or offer.model_number or offer.name[:60]
    url = f"https://www.amazon.ca/s?k={quote_plus(search_key)}"
    summary = f"Lookup key: {offer.upc or offer.model_number or 'title'}"
    return summary, url


def verify_offers(
    db: TrackerDB,
    offers: list[ProductOffer],
    comparison_stores: list[Store],
    availability: dict[str, dict[str, tuple[bool, int]]],
) -> list[DropVerification]:
    """Run all 4 comparison layers on each offer, then persist today's snapshot."""
    results: list[DropVerification] = []
    for offer in offers:
        other_stores_summary = _layer1_other_stores(offer, comparison_stores, availability)
        prev_price, hist_low, hist_avg, is_new_drop, history_note = _layer2_history(db, offer)
        other_retailers_summary = _layer3_other_retailers(db, offer)
        amazon_summary, amazon_url = _layer4_amazon(offer)

        # Save today's snapshot after querying history before today
        db.save_snapshot(offer)

        results.append(
            DropVerification(
                offer=offer,
                other_stores_summary=other_stores_summary,
                prev_price=prev_price,
                historical_low=hist_low,
                historical_avg=hist_avg,
                is_new_price_drop=is_new_drop,
                history_note=history_note,
                other_retailers_summary=other_retailers_summary,
                amazon_summary=amazon_summary,
                amazon_search_url=amazon_url,
            )
        )
    return results
