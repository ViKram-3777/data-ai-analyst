"""Starter questions with saved queries, so they work without an API key."""

SAVED = [
    {
        "id": "store-trend",
        "question": "Which store is losing revenue, and since when?",
        "needs": {"orders", "stores"},
        "charts": [
            {
                "title": "Monthly revenue by store",
                "type": "line",
                "x": "month",
                "y": "revenue",
                "series": "store",
                "unit": "$",
                "sql": """SELECT date_trunc('month', o.order_date)::DATE AS month,
       s.store_name AS store,
       sum(o.revenue) AS revenue
FROM orders o
JOIN stores s USING (store_id)
GROUP BY ALL
ORDER BY month, store""",
            },
            {
                "title": "Change in revenue, 2025 against 2024",
                "type": "bar",
                "x": "store",
                "y": "change_pct",
                "unit": "%",
                "sql": """WITH yearly AS (
  SELECT s.store_name AS store,
         sum(o.revenue) FILTER (year(o.order_date) = 2024) AS y2024,
         sum(o.revenue) FILTER (year(o.order_date) = 2025) AS y2025
  FROM orders o
  JOIN stores s USING (store_id)
  GROUP BY 1
)
SELECT store, round(100.0 * (y2025 - y2024) / y2024, 1) AS change_pct
FROM yearly
ORDER BY change_pct""",
            },
        ],
    },
    {
        "id": "discount-margin",
        "question": "What did the app discount do to our margin?",
        "needs": {"orders"},
        "charts": [
            {
                "title": "Gross margin by channel, per month in 2025",
                "type": "line",
                "x": "month",
                "y": "margin_pct",
                "series": "channel",
                "unit": "%",
                "sql": """SELECT date_trunc('month', order_date)::DATE AS month,
       channel,
       round(100.0 * (sum(revenue) - sum(cost)) / sum(revenue), 1) AS margin_pct
FROM orders
WHERE channel IS NOT NULL AND order_date >= DATE '2025-01-01'
GROUP BY ALL
ORDER BY month, channel""",
            }
        ],
    },
    {
        "id": "season",
        "question": "How seasonal is each product category?",
        "needs": {"orders", "products"},
        "charts": [
            {
                "title": "Items sold per month, by category",
                "type": "line",
                "x": "month",
                "y": "items",
                "series": "category",
                "unit": "",
                "sql": """SELECT date_trunc('month', o.order_date)::DATE AS month,
       p.category,
       sum(o.quantity) AS items
FROM orders o
JOIN products p USING (product_id)
GROUP BY ALL
ORDER BY month, category""",
            }
        ],
    },
    {
        "id": "top-products",
        "question": "Which products earn the most profit?",
        "needs": {"orders", "products"},
        "charts": [
            {
                "title": "Gross profit by product, 2024 and 2025",
                "type": "bar",
                "x": "product",
                "y": "profit",
                "unit": "$",
                "sql": """SELECT p.product_name AS product,
       sum(o.revenue - o.cost) AS profit
FROM orders o
JOIN products p USING (product_id)
GROUP BY 1
ORDER BY profit DESC""",
            }
        ],
    },
]


def available(table_names: set[str]) -> list[dict]:
    return [
        {"id": s["id"], "question": s["question"]} for s in SAVED if s["needs"] <= table_names
    ]


def find(saved_id: str) -> dict | None:
    return next((s for s in SAVED if s["id"] == saved_id), None)
