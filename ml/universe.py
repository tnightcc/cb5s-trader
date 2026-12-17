# -*- coding: utf-8 -*-
"""研究标的池：48 只科技转债 + 全市场筛选出的非科技转债

- 科技池：data/cb_tech.csv（48 只）
- 非科技池：ml/non_tech_codes.txt（全市场筛选后的新增标的）
- 正股映射：data/cb_all.csv（覆盖全部转债）
"""
import csv
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TECH = os.path.join(ROOT, "..", "data", "cb_tech.csv")
ALL = os.path.join(ROOT, "..", "data", "cb_all.csv")
EXTRA = os.path.join(ROOT, "ml", "non_tech_codes.txt")


def load():
    tech_rows = list(csv.DictReader(open(TECH, encoding="utf-8-sig")))
    all_rows = {r["code"]: r for r in csv.DictReader(open(ALL, encoding="utf-8-sig"))}
    tech_codes = [r["code"] for r in tech_rows if r.get("code") and r.get("stock_code")]
    extra_codes = []
    if os.path.exists(EXTRA):
        extra_codes = [x.strip() for x in open(EXTRA) if x.strip()]
    codes = []
    for c in tech_codes + extra_codes:
        if c not in codes:
            codes.append(c)
    stock_of = {}
    for c in codes:
        r = all_rows.get(c)
        if r and r.get("stock_code"):
            stock_of[c] = r["stock_code"]
    return codes, stock_of


CODES, STOCK_OF = load()

if __name__ == "__main__":
    print(len(CODES), CODES[:5], "...", CODES[-5:])
    print("stocks:", len(set(STOCK_OF.values())))