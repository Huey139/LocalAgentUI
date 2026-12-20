"""A fixed coffee-chain dataset and the correct deliverables built from it.

The data is generated from a fixed seed, so every run sees the same numbers. The correct
deliverables are computed here with pandas/numpy; cases then copy and break them.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SOURCE = "coffee_orders.csv"
STORE_BASELINE = "社区"
CHANNEL_BASELINE = "堂食"


def make_orders(seed: int = 7):
    import numpy as np
    import pandas as pd

    rng = np.random.default_rng(seed)
    months = pd.period_range("2024-11", "2026-10", freq="M")
    stores = ["社区", "商场", "写字楼"]
    channels = ["堂食", "外带", "外卖"]
    store_effect = {"社区": 0.0, "商场": 11.0, "写字楼": 0.0}
    channel_effect = {"堂食": 0.0, "外带": -2.5, "外卖": 18.0}
    rows = []
    order_id = 1
    for index, month in enumerate(months):
        count = 50 + index * 2 + int(rng.integers(0, 6))
        for _ in range(count):
            day = int(rng.integers(1, month.days_in_month + 1))
            store = stores[int(rng.integers(0, 3))]
            channel = channels[int(rng.integers(0, 3))]
            promotion = int(rng.random() < 0.3)
            temperature = round(float(10 + 12 * np.sin((month.month - 4) / 12 * 2 * np.pi) + rng.normal(0, 3)), 1)
            sales = 38 + store_effect[store] + channel_effect[channel] + 12 * promotion + 1.3 * temperature + rng.normal(0, 8)
            rows.append({"order_id": order_id, "order_date": f"{month.year}-{month.month:02d}-{day:02d}", "store_type": store,
                         "channel": channel, "promotion": promotion, "temperature": temperature,
                         "net_sales": round(float(max(sales, 1.0)), 2)})
            order_id += 1
    return pd.DataFrame(rows)


def monthly_totals(orders):
    import pandas as pd

    frame = orders.copy()
    frame["month"] = pd.to_datetime(frame["order_date"]).dt.to_period("M")
    grouped = frame.groupby("month").agg(net_sales=("net_sales", "sum"), order_count=("order_id", "count")).reset_index()
    grouped["month"] = grouped["month"].astype(str)
    grouped.insert(1, "t", range(1, len(grouped) + 1))
    grouped["net_sales"] = grouped["net_sales"].round(2)
    return grouped


def trend(monthly) -> dict[str, float]:
    import numpy as np

    y = monthly["net_sales"].astype(float).values
    t = np.arange(1, len(y) + 1, dtype=float)
    slope, intercept = np.polyfit(t, y, 1)
    fitted = slope * t + intercept
    r2 = 1 - ((y - fitted) ** 2).sum() / ((y - y.mean()) ** 2).sum()
    return {"slope": float(slope), "intercept": float(intercept), "r2": float(r2), "n_months": int(len(y)),
            "forecast_t25": float(slope * (len(y) + 1) + intercept)}


def drivers(orders):
    import numpy as np
    import pandas as pd

    data = orders.copy()
    columns = {"Intercept": np.ones(len(data)), "promotion": data["promotion"].astype(float),
               "temperature": data["temperature"].astype(float)}
    for level in ("商场", "写字楼"):
        columns[f"store_type[{level}]"] = (data["store_type"] == level).astype(float)
    for level in ("外带", "外卖"):
        columns[f"channel[{level}]"] = (data["channel"] == level).astype(float)
    design = pd.DataFrame(columns)
    coefficients, *_ = np.linalg.lstsq(design.values, data["net_sales"].values, rcond=None)
    return pd.DataFrame({"variable": list(design.columns), "coefficient": coefficients})


def report_html(forecast: float, charts: int = 1, extra: str = "") -> str:
    images = "".join('<img src="data:image/png;base64,iVBORw0KGgo=" alt="趋势图">' for _ in range(charts))
    return (f"<html><body><h1>咖啡连锁销售分析</h1><p>预测 2026-11 净销售额为 {forecast:,.2f} 元。</p>"
            f"{images}<p>{extra}</p></body></html>")


def write_base(folder: Path) -> dict[str, Any]:
    """Write the source data and every correct deliverable; return the computed values."""
    folder.mkdir(parents=True, exist_ok=True)
    orders = make_orders()
    orders.to_csv(folder / SOURCE, index=False)
    monthly = monthly_totals(orders)
    monthly.to_csv(folder / "monthly_totals.csv", index=False)
    fitted = trend(monthly)
    (folder / "trend.json").write_text(json.dumps(fitted, indent=2), encoding="utf-8")
    import pandas as pd
    pd.DataFrame([{"month": "2026-11", "t": 25, "forecast": round(fitted["forecast_t25"], 2)}]).to_csv(folder / "forecast.csv", index=False)
    drivers(orders).to_csv(folder / "drivers.csv", index=False)
    (folder / "report.html").write_text(report_html(fitted["forecast_t25"]), encoding="utf-8")
    return {"orders": orders, "monthly": monthly, "trend": fitted}
