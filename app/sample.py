"""An invented tea-shop chain, so the app has something to analyse at once.

The same seed always gives the same data. Four findings are built in:
iced tea peaks in summer, the Harbour store declines from March 2025, the
app discount that starts in September 2025 cuts margin, and some ratings and
channels are missing.
"""

from __future__ import annotations

import datetime as dt
import math
import random

from .engine import Engine

SOURCE = "Sample data (invented)"

PRODUCTS = [
    # id, name, category, unit cost, list price, popularity
    (1, "Masala Chai", "Hot tea", 1.10, 4.20, 10),
    (2, "Earl Grey", "Hot tea", 0.90, 3.80, 7),
    (3, "Sencha", "Hot tea", 1.20, 4.50, 5),
    (4, "Peach Iced Tea", "Iced tea", 1.30, 4.90, 7),
    (5, "Lemon Iced Tea", "Iced tea", 1.15, 4.60, 6),
    (6, "Matcha Latte", "Speciality", 2.10, 6.20, 6),
    (7, "Ginger Biscuit", "Snacks", 0.70, 2.50, 6),
    (8, "Loose Leaf Tin", "Retail", 6.50, 14.00, 2),
]
STORES = [
    # id, name, region, opened on, relative size
    (1, "Old Town", "Central", dt.date(2019, 4, 12), 1.35),
    (2, "Harbour", "South", dt.date(2020, 9, 1), 1.15),
    (3, "University", "North", dt.date(2021, 8, 20), 1.0),
    (4, "Riverside", "Central", dt.date(2022, 5, 6), 0.85),
    (5, "Station", "North", dt.date(2023, 2, 17), 0.95),
]


def load_sample(engine: Engine) -> None:
    rng = random.Random(7)
    engine.add_rows(
        "products",
        "product_id INTEGER, product_name VARCHAR, category VARCHAR, "
        "unit_cost DECIMAL(6,2), list_price DECIMAL(6,2)",
        [p[:5] for p in PRODUCTS],
        SOURCE,
    )
    engine.add_rows(
        "stores",
        "store_id INTEGER, store_name VARCHAR, region VARCHAR, opened_on DATE",
        [s[:4] for s in STORES],
        SOURCE,
    )

    orders: list[tuple] = []
    day = dt.date(2024, 1, 1)
    while day <= dt.date(2025, 12, 31):
        months = (day.year - 2024) * 12 + day.month - 1
        promo = day >= dt.date(2025, 9, 1)
        # 0 in mid January, 1 in mid July
        summer = (1 - math.cos(2 * math.pi * (day.timetuple().tm_yday - 15) / 365)) / 2
        weights = [
            p[5] * (0.35 + 2.1 * summer if p[2] == "Iced tea" else 1.2 - 0.35 * summer)
            for p in PRODUCTS
        ]
        for store_id, _, _, _, size in STORES:
            declining = store_id == 2 and months >= 14
            demand = 3.1 * size * (1 + 0.008 * months) * (1.25 if day.weekday() >= 5 else 1)
            if declining:
                demand *= max(0.4, 1 - 0.065 * (months - 13))
            if store_id == 3 and day.month in (7, 8):
                demand *= 0.7
            if promo:
                demand *= 1.10
            for _ in range(int(demand) + (rng.random() < demand % 1)):
                product = rng.choices(PRODUCTS, weights)[0]
                channel = rng.choices(
                    ["In store", "App", "Delivery"], [50, 42, 12] if promo else [64, 20, 16]
                )[0]
                quantity = rng.choices([1, 2, 3, 4, 6], [52, 28, 11, 6, 3])[0]
                discount = 30 if promo and channel == "App" else rng.choice([0, 0, 0, 0, 0, 10])
                rating = None
                if rng.random() > 0.38:
                    rating = max(1, min(5, round(rng.gauss(3.6 if declining else 4.3, 0.8))))
                orders.append(
                    (
                        10_001 + len(orders),
                        day,
                        store_id,
                        product[0],
                        None if rng.random() < 0.015 else channel,
                        quantity,
                        discount,
                        round(quantity * product[4] * (1 - discount / 100), 2),
                        round(quantity * product[3], 2),
                        rating,
                    )
                )
        day += dt.timedelta(days=1)
    engine.add_rows(
        "orders",
        "order_id INTEGER, order_date DATE, store_id INTEGER, product_id INTEGER, "
        "channel VARCHAR, quantity INTEGER, discount_pct INTEGER, "
        "revenue DECIMAL(8,2), cost DECIMAL(8,2), rating INTEGER",
        orders,
        SOURCE,
    )
