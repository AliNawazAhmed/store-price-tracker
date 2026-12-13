"""SQLite persistence for products, stores, and daily price history."""

import sqlite3
from pathlib import Path
from typing import Optional

from tracker.models import ProductOffer, Store


class TrackerDB:
    """Manages daily price snapshots and historical comparisons in SQLite."""

    def __init__(self, db_path: str | Path = "data/tracker.db") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS stores (
                retailer TEXT NOT NULL,
                store_id TEXT NOT NULL,
                name TEXT NOT NULL,
                city TEXT NOT NULL,
                distance_miles REAL NOT NULL,
                PRIMARY KEY (retailer, store_id)
            );

            CREATE TABLE IF NOT EXISTS products (
                retailer TEXT NOT NULL,
                sku TEXT NOT NULL,
                upc TEXT,
                model_number TEXT,
                name TEXT NOT NULL,
                brand TEXT,
                url TEXT,
                PRIMARY KEY (retailer, sku)
            );

            CREATE INDEX IF NOT EXISTS idx_products_upc ON products(upc);
            CREATE INDEX IF NOT EXISTS idx_products_model ON products(model_number);

            CREATE TABLE IF NOT EXISTS price_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                retailer TEXT NOT NULL,
                store_id TEXT NOT NULL,
                sku TEXT NOT NULL,
                regular_price REAL NOT NULL,
                sale_price REAL NOT NULL,
                discount_pct REAL NOT NULL,
                is_clearance INTEGER NOT NULL DEFAULT 0,
                in_stock INTEGER NOT NULL DEFAULT 0,
                quantity_on_hand INTEGER,
                checked_date TEXT NOT NULL,
                checked_at TEXT NOT NULL,
                UNIQUE (retailer, store_id, sku, checked_date)
            );

            CREATE INDEX IF NOT EXISTS idx_snapshots_lookup
                ON price_snapshots(retailer, store_id, sku, checked_date);
            """
        )
        self.conn.commit()

    def upsert_store(self, store: Store) -> None:
        self.conn.execute(
            """
            INSERT INTO stores (retailer, store_id, name, city, distance_miles)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(retailer, store_id) DO UPDATE SET
                name = excluded.name,
                city = excluded.city,
                distance_miles = excluded.distance_miles
            """,
            (store.retailer, store.store_id, store.name, store.city, store.distance_miles),
        )
        self.conn.commit()

    def upsert_product(self, offer: ProductOffer) -> None:
        self.conn.execute(
            """
            INSERT INTO products (retailer, sku, upc, model_number, name, brand, url)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(retailer, sku) DO UPDATE SET
                upc = COALESCE(excluded.upc, products.upc),
                model_number = COALESCE(excluded.model_number, products.model_number),
                name = excluded.name,
                brand = COALESCE(excluded.brand, products.brand),
                url = excluded.url
            """,
            (
                offer.retailer,
                offer.sku,
                offer.upc,
                offer.model_number,
                offer.name,
                offer.brand,
                offer.url,
            ),
        )

    def save_snapshot(self, offer: ProductOffer) -> None:
        self.upsert_product(offer)
        checked_date = offer.checked_at[:10]
        self.conn.execute(
            """
            INSERT INTO price_snapshots (
                retailer, store_id, sku, regular_price, sale_price,
                discount_pct, is_clearance, in_stock, quantity_on_hand,
                checked_date, checked_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(retailer, store_id, sku, checked_date) DO UPDATE SET
                regular_price = excluded.regular_price,
                sale_price = excluded.sale_price,
                discount_pct = excluded.discount_pct,
                is_clearance = excluded.is_clearance,
                in_stock = excluded.in_stock,
                quantity_on_hand = excluded.quantity_on_hand,
                checked_at = excluded.checked_at
            """,
            (
                offer.retailer,
                offer.store_id,
                offer.sku,
                offer.regular_price,
                offer.sale_price,
                offer.discount_pct,
                int(offer.is_clearance),
                int(offer.in_stock),
                offer.quantity_on_hand,
                checked_date,
                offer.checked_at,
            ),
        )
        self.conn.commit()

    def get_history_stats(
        self, retailer: str, store_id: str, sku: str, today_date: str
    ) -> dict[str, Optional[float] | int]:
        """Return prior snapshot stats before today_date for Layer 2 comparison."""
        rows = self.conn.execute(
            """
            SELECT sale_price, checked_date
            FROM price_snapshots
            WHERE retailer = ? AND store_id = ? AND sku = ? AND checked_date < ?
            ORDER BY checked_date DESC
            """,
            (retailer, store_id, sku, today_date),
        ).fetchall()

        if not rows:
            return {"count": 0, "prev_price": None, "min_price": None, "avg_price": None}

        prices = [float(r["sale_price"]) for r in rows]
        return {
            "count": len(prices),
            "prev_price": prices[0],
            "min_price": min(prices),
            "avg_price": round(sum(prices) / len(prices), 2),
        }

    def find_other_retailer_prices(
        self,
        exclude_retailer: str,
        upc: Optional[str],
        model_number: Optional[str],
    ) -> list[dict]:
        """Find latest recorded prices for matching UPC or model_number at other retailers."""
        if not upc and not model_number:
            return []

        clauses = []
        params: list[str] = [exclude_retailer]
        if upc:
            clauses.append("p.upc = ?")
            params.append(upc)
        if model_number:
            clauses.append("p.model_number = ?")
            params.append(model_number)

        where_match = " OR ".join(clauses)
        rows = self.conn.execute(
            f"""
            SELECT p.retailer, p.sku, p.name, s.store_id, s.sale_price, s.regular_price, s.checked_date
            FROM products p
            JOIN price_snapshots s
              ON p.retailer = s.retailer AND p.sku = s.sku
            WHERE p.retailer != ? AND ({where_match})
            ORDER BY s.checked_date DESC
            LIMIT 10
            """,
            params,
        ).fetchall()
        return [dict(r) for r in rows]

    def close(self) -> None:
        self.conn.close()
