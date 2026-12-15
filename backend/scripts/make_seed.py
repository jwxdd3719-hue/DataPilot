"""生成演示数据 backend/seed_data/sales_data.csv（开发文档 §11：seed=42，约 600 行，确定性）。

用法（backend 目录下）：python scripts/make_seed.py
"""
import csv
import random
from datetime import date, timedelta
from pathlib import Path

random.seed(42)

REGIONS = {"华东": 2600.0, "华北": 2100.0, "华南": 2350.0, "西南": 1850.0}  # 地区效应
CHANNELS = ["线上", "线下", "分销"]
CATEGORIES = ["办公用品", "电子产品", "家居", "服饰"]
N_ROWS = 600
START = date(2026, 1, 1)


def main() -> None:
    out = Path(__file__).resolve().parents[1] / "seed_data" / "sales_data.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    customer_region: dict[str, str] = {}  # 客户固定归属一个地区（保证组内结构）
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(
            ["order_id", "order_date", "region", "channel", "customer_id", "category", "amount", "quantity"]
        )
        for i in range(1, N_ROWS + 1):
            region = random.choice(list(REGIONS))
            cid = f"C{random.randint(1, 40):03d}"
            region = customer_region.setdefault(cid, region)
            channel = random.choice(CHANNELS)
            category = random.choice(CATEGORIES)
            amount = round(
                REGIONS[region] + random.gauss(0, 420) * (1.4 if channel == "线上" else 1.0), 2
            )
            qty = random.randint(1, 9)
            day = START + timedelta(days=random.randint(0, 300))
            w.writerow([f"O{i:05d}", day.isoformat(), region, channel, cid, category, amount, qty])
    print(f"written: {out} ({N_ROWS} rows)")


if __name__ == "__main__":
    main()
