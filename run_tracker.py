"""CLI entry point for daily store price-drop tracking.

Example:
  python run_tracker.py --postal N2G3G1 --store 935 --queries "headphones,monitor,lego" --min-discount 20
"""

import argparse
import csv
import json
from pathlib import Path

from tracker.compare import verify_offers
from tracker.db import TrackerDB
from tracker.models import DropVerification
from tracker.retailers.bestbuy_ca import BestBuyCAAdapter
from tracker.retailers.homedepot_ca import HomeDepotCAAdapter
from tracker.retailers.rona_ca import RonaCAAdapter


def export_results(results: list[DropVerification], out_dir: Path, prefix: str = "latest") -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for r in results:
        o = r.offer
        rows.append(
            {
                "retailer": o.retailer,
                "store_id": o.store_id,
                "sku": o.sku,
                "model_number": o.model_number,
                "upc": o.upc,
                "name": o.name,
                "regular_price": o.regular_price,
                "sale_price": o.sale_price,
                "discount_pct": o.discount_pct,
                "deal_signal": o.deal_signal,
                "in_stock": o.in_stock,
                "qty": o.quantity_on_hand,
                "layer1_other_stores": r.other_stores_summary,
                "layer2_history": r.history_note,
                "layer3_other_retailers": r.other_retailers_summary,
                "layer4_amazon_url": r.amazon_search_url,
                "product_url": o.url,
                "checked_at": o.checked_at,
            }
        )

    for name in (prefix, "latest"):
        json_path = out_dir / f"{name}_drops.json"
        csv_path = out_dir / f"{name}_drops.csv"
        try:
            json_path.write_text(json.dumps(rows, indent=2), encoding="utf-8")
            if rows:
                with csv_path.open("w", newline="", encoding="utf-8") as f:
                    writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
                    writer.writeheader()
                    writer.writerows(rows)
        except PermissionError:
            print(f"Note: skipped writing {csv_path} (file is open in another program).")


def print_report(results: list[DropVerification], store_name: str, limit: int) -> None:
    print(f"\n=== Price Drops at {store_name} ({len(results)} found) ===\n")
    for idx, r in enumerate(results[:limit], 1):
        o = r.offer
        stock_str = f"IN STOCK ({o.quantity_on_hand})" if o.in_stock else "Out of stock locally"
        ident = o.upc or o.model_number or o.sku
        print(f"{idx}. {o.name}")
        print(
            f"   Price: ${o.sale_price:.2f} (was ${o.regular_price:.2f}, -{o.discount_pct:.1f}%) "
            f"| [{o.deal_signal}] | {stock_str} | ID: {ident}"
        )
        print(f"   [1] Other stores : {r.other_stores_summary}")
        print(f"   [2] Past history : {r.history_note}")
        print(f"   [3] Other chains : {r.other_retailers_summary}")
        print(f"   [4] Amazon check : {r.amazon_search_url}")
        print(f"   Link: {o.url}\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Track daily store price drops near N2G 3G1.")
    parser.add_argument(
        "--retailer",
        choices=["bestbuy", "homedepot", "rona"],
        default="bestbuy",
        help="Retailer to scan",
    )
    parser.add_argument("--postal", default="N2G3G1", help="Canadian postal code (default: N2G3G1)")
    parser.add_argument("--radius", type=float, default=30.0, help="Search radius in miles (default: 30)")
    parser.add_argument("--store", default="", help="Target store ID (default: nearest Kitchener store)")
    parser.add_argument(
        "--queries",
        default="",
        help="Comma-separated search terms (leave empty or pass --all for full-store sweep)",
    )
    parser.add_argument("--all", action="store_true", help="Sweep default departments/categories")
    parser.add_argument("--min-discount", type=float, default=20.0, help="Minimum discount %% (default: 20)")
    parser.add_argument("--in-stock-only", action="store_true", help="Show only items in stock at target store")
    parser.add_argument("--skip-details", action="store_true", help="Skip per-SKU model/UPC enrichment (BestBuy)")
    parser.add_argument("--limit", type=int, default=20, help="Max items to print (default: 20)")
    parser.add_argument(
        "--headed",
        action="store_true",
        help="Show the browser window (RONA: helps pass Cloudflare/DataDome)",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Force headless browser (RONA defaults to headed on Windows)",
    )
    args = parser.parse_args()

    if args.retailer == "homedepot":
        adapter = HomeDepotCAAdapter()
    elif args.retailer == "rona":
        headless = True if args.headless else (False if args.headed else None)
        adapter = RonaCAAdapter(headless=headless)
    else:
        adapter = BestBuyCAAdapter()
    nearby = adapter.get_nearby_stores(args.postal, args.radius)
    default_store_id = args.store or nearby[0].store_id
    target_store = next((s for s in nearby if s.store_id == default_store_id), nearby[0])
    comparison_stores = [s for s in nearby if s.store_id != target_store.store_id]

    db = TrackerDB("data/tracker.db")
    try:
        for st in nearby:
            db.upsert_store(st)

        queries = None if (args.all or not args.queries.strip()) else [q.strip() for q in args.queries.split(",") if q.strip()]
        scope = "ALL default categories" if queries is None else f"{len(queries)} queries"
        print(
            f"Scanning {target_store.name} (#{target_store.store_id}, {target_store.distance_miles} mi from {args.postal}) "
            f"across {scope} (min {args.min_discount:.0f}% off)..."
        )
        if args.retailer in ("homedepot", "rona"):
            offers, availability = adapter.scan_price_drops(
                queries=queries,
                target_store=target_store,
                comparison_stores=comparison_stores,
                postal_code=args.postal,
                min_discount_pct=args.min_discount,
                in_stock_only=args.in_stock_only,
                db=db,
            )
        else:
            offers, availability = adapter.scan_price_drops(
                queries=queries,
                target_store=target_store,
                comparison_stores=comparison_stores,
                postal_code=args.postal,
                min_discount_pct=args.min_discount,
                in_stock_only=args.in_stock_only,
                enrich_details=not args.skip_details,
            )

        results = verify_offers(db, offers, comparison_stores, availability)
        export_results(results, Path("data"), prefix=args.retailer)
        print_report(results, f"{target_store.name} (#{target_store.store_id})", args.limit)
        print(
            f"Saved daily history to data/tracker.db and exported "
            f"data/{args.retailer}_drops.csv + data/{args.retailer}_drops.json"
        )
    finally:
        adapter.close()
        db.close()


if __name__ == "__main__":
    main()
