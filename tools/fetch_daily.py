# -*- coding: utf-8 -*-
"""拉取全部在市可转债的日线并缓存（日频轮动回测的数据底座）

输出 data/daily_all.pkl:
    {
      "bars": {code: {yyyymmdd: {o,h,l,c,v}}},
      "meta": {code: {name, stock_code, sector, ...}},
      "dates": [yyyymmdd, ...]   # 交易日历
    }
"""
import csv
import os
import pickle
import sys
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.tdx import TdxFeed

CACHE = os.path.join(ROOT, "data", "daily_all.pkl")
POOL_CSV = os.path.join(ROOT, "..", "data", "cb_all.csv")

BUCKET = [
    ("T12", "科技"),
    ("T07", "机械电力"),
    ("T02", "化工有色"),
    ("T03", "消费农业"),
    ("T04", "家电轻工"),
    ("T05", "医药"),
    ("T06", "传媒商贸"),
    ("T08", "汽车交运"),
    ("T09", "建材地产"),
    ("T01", "能源"),
    ("T10", "金融"),
    ("T11", "公用环保"),
]


def sector_of(t: str) -> str:
    for pre, name in BUCKET:
        if t.startswith(pre):
            return name
    return "其他"


def load_industry():
    raw = open(r"C:\new_tdx\T0002\hq_cache\tdxhy.cfg", "rb").read().decode("gbk", "ignore")
    ind = {}
    for line in raw.splitlines():
        p = line.split("|")
        if len(p) >= 3:
            ind[p[1]] = p[2]
    return ind


def main():
    rows = list(csv.DictReader(open(POOL_CSV, encoding="utf-8-sig")))
    ind = load_industry()
    meta, codes = {}, []
    for r in rows:
        code = r.get("code")
        if not code or code not in {x.get("code") for x in rows}:
            continue
        stock = r.get("stock_code") or ""
        t = ind.get(stock, "")
        meta[code] = dict(name=r.get("name", ""), stock_code=stock,
                          sector=sector_of(t) if t else "其他",
                          is_tech=1 if r.get("is_tech") == "1" else 0)
        codes.append(code)
    codes = sorted(set(codes))
    print(f"标的：{len(codes)} 只")

    feed = TdxFeed()
    try:
        raw = feed.daily_bars_many(codes, count=600)
    finally:
        feed.close()

    bars = {}
    for code, rows_ in raw.items():
        d = {}
        for b in rows_ or []:
            key = f"{int(b.year)}{int(b.month):02d}{int(b.day):02d}"
            try:
                d[key] = dict(o=float(b.open), h=float(b.high), l=float(b.low),
                              c=float(b.close), v=float(getattr(b, "vol", 0) or 0))
            except (TypeError, ValueError):
                continue
        if len(d) >= 60:          # 至少 60 个交易日才纳入
            bars[code] = d

    dates = sorted({d for v in bars.values() for d in v})
    print(f"有效标的：{len(bars)} 只；交易日：{len(dates)} 天 "
          f"({dates[0]} ~ {dates[-1]})")

    sec = Counter(meta[c]["sector"] for c in bars)
    print("板块分布：", dict(sec.most_common()))

    with open(CACHE, "wb") as f:
        pickle.dump(dict(bars=bars, meta=meta, dates=dates), f)
    print("已缓存 ->", CACHE)


if __name__ == "__main__":
    main()