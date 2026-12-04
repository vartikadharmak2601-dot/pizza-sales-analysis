"""Pizza sales analysis: loads the Maven Analytics 'Pizza Place Sales' (2015) CSVs
into SQLite, runs the SQL queries below and writes one JSON file per result:
{rows, meta} where meta carries the SQL and this script."""
import json, math, sqlite3, sys, pathlib
import pandas as pd

HERE = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else ".")
OUT = HERE / "out"
OUT.mkdir(exist_ok=True)
SELF = pathlib.Path(__file__).read_text()

con = sqlite3.connect(":memory:")
for t in ["orders", "order_details", "pizzas", "pizza_types"]:
    pd.read_csv(HERE / f"{t}.csv").to_sql(t, con, index=False)

# One flat view used by every query
con.executescript("""
CREATE VIEW sales AS
SELECT od.order_id, o.date, o.time, od.quantity, p.size, p.price,
       od.quantity * p.price AS line_revenue, pt.name, pt.category
FROM order_details od
JOIN orders o       ON o.order_id = od.order_id
JOIN pizzas p       ON p.pizza_id = od.pizza_id
JOIN pizza_types pt ON pt.pizza_type_id = p.pizza_type_id;
""")

QUERIES = {
"kpis": """
SELECT ROUND(SUM(line_revenue), 2)                                   AS revenue,
       COUNT(DISTINCT order_id)                                      AS orders,
       SUM(quantity)                                                 AS pizzas_sold,
       ROUND(SUM(line_revenue) / COUNT(DISTINCT order_id), 2)        AS avg_order_value,
       ROUND(1.0 * SUM(quantity) / COUNT(DISTINCT order_id), 2)      AS avg_pizzas_per_order,
       ROUND(1.0 * COUNT(DISTINCT order_id) / COUNT(DISTINCT date), 1) AS avg_orders_per_day
FROM sales""",
"monthly": """
SELECT strftime('%Y-%m', date)          AS month,
       ROUND(SUM(line_revenue), 2)      AS revenue,
       COUNT(DISTINCT order_id)         AS orders
FROM sales GROUP BY month ORDER BY month""",
"weekday": """
SELECT CASE strftime('%w', date) WHEN '1' THEN 'Mon' WHEN '2' THEN 'Tue' WHEN '3' THEN 'Wed'
       WHEN '4' THEN 'Thu' WHEN '5' THEN 'Fri' WHEN '6' THEN 'Sat' ELSE 'Sun' END AS weekday,
       COUNT(DISTINCT order_id)    AS orders,
       ROUND(SUM(line_revenue), 2) AS revenue
FROM sales GROUP BY strftime('%w', date)
ORDER BY (CAST(strftime('%w', date) AS INT) + 6) % 7""",
"hourly": """
SELECT CAST(substr(time, 1, 2) AS INT) AS hour,
       COUNT(DISTINCT order_id)        AS orders,
       ROUND(SUM(line_revenue), 2)     AS revenue
FROM sales GROUP BY hour ORDER BY hour""",
"category": """
SELECT category,
       ROUND(SUM(line_revenue), 2) AS revenue,
       SUM(quantity)               AS pizzas_sold,
       ROUND(100.0 * SUM(line_revenue) / (SELECT SUM(line_revenue) FROM sales), 1) AS revenue_share_pct
FROM sales GROUP BY category ORDER BY revenue DESC""",
"size": """
SELECT size,
       ROUND(SUM(line_revenue), 2) AS revenue,
       SUM(quantity)               AS pizzas_sold,
       ROUND(100.0 * SUM(line_revenue) / (SELECT SUM(line_revenue) FROM sales), 1) AS revenue_share_pct
FROM sales GROUP BY size
ORDER BY CASE size WHEN 'S' THEN 1 WHEN 'M' THEN 2 WHEN 'L' THEN 3 WHEN 'XL' THEN 4 ELSE 5 END""",
"pizzas": """
SELECT name, category,
       ROUND(SUM(line_revenue), 2) AS revenue,
       SUM(quantity)               AS pizzas_sold,
       COUNT(DISTINCT order_id)    AS orders
FROM sales GROUP BY name, category ORDER BY revenue DESC""",
"order_values": """
SELECT order_id, SUM(line_revenue) AS order_value FROM sales GROUP BY order_id""",
}

results = {k: pd.read_sql(v, con) for k, v in QUERIES.items()}

# A/B test design for a price change: how many orders per arm to detect a given
# lift in revenue per order (two-sided alpha 0.05, power 0.80), using the real
# spread of order values; and the volume drop at which a price rise stops paying.
ov = results.pop("order_values")["order_value"]
mu, sd = ov.mean(), ov.std(ddof=1)
per_day = results["kpis"]["avg_orders_per_day"].iloc[0]
Z_A, Z_B = 1.959964, 0.841621
ab_rows = []
for pct in [3, 5, 8, 10, 15]:
    delta = mu * pct / 100
    n = math.ceil(2 * ((Z_A + Z_B) * sd / delta) ** 2)
    ab_rows.append({
        "price_change_pct": pct,
        "breakeven_volume_drop_pct": round(100 * pct / (100 + pct), 1),
        "orders_per_arm": n,
        "days_needed": math.ceil(2 * n / per_day),
    })
results["abtest"] = pd.DataFrame(ab_rows)
QUERIES["abtest"] = (QUERIES.pop("order_values") +
    f"\n-- then in Python: mean={mu:.2f}, sd={sd:.2f}; n per arm = 2*((1.96+0.84)*sd/delta)^2;"
    "\n-- break-even volume drop = p/(1+p); days = 2n / avg orders per day")

for k, df in results.items():
    payload = {
        "rows": df.to_dict(orient="records"),
        "meta": [
            {"label": "SQL", "value": QUERIES[k].strip(), "type": "code", "lang": "sql"},
            {"label": "analysis.py", "value": SELF, "type": "code", "lang": "python"},
            {"label": "Input", "value": "Maven Analytics Pizza Place Sales (2015): orders, order_details, pizzas, pizza_types"},
        ],
    }
    (OUT / f"{k}.json").write_text(json.dumps(payload, default=float))
    print(k, len(df)); print(df.head(12).to_string()); print()
