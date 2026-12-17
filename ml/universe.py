# -*- coding: utf-8 -*-
"""扩展后的研究标的池：48 只科技转债（来自 data/cb_tech.csv）"""
import csv
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POOL = os.path.join(ROOT, "..", "data", "cb_tech.csv")


def load():
    rows = list(csv.DictReader(open(POOL, encoding="utf-8-sig")))
    codes = [r["code"] for r in rows if r.get("code") and r.get("stock_code")]
    stock_of = {r["code"]: r["stock_code"] for r in rows if r.get("code") and r.get("stock_code")}
    return codes, stock_of


CODES, STOCK_OF = load()

if __name__ == "__main__":
    print(len(CODES), CODES)
    print("stocks:", len(set(STOCK_OF.values())))