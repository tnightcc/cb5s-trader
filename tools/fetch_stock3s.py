# -*- coding: utf-8 -*-
"""抓取正股 3 秒序列（与转债逐日对齐），供"正股联动"信号使用

输出 data/stock3s/<ymd>.pkl:
    {
      "stock_code": {
          "secs": [0, 3, 6, ...],       # 3 秒网格（午休已折算）
          "close": [...],               # 对应收盘价（无成交则沿用前值）
          "vol": [...],                 # 该 3 秒成交量（手）
          "prev_close": float,          # 正股昨收
      }, ...
    }

为什么先聚合成序列再存：正股原始逐笔 13 只 × 119 天体积太大，
我们只需要"价格是否在走强"，聚合成 3 秒序列足够，体积降到 1/10。
"""
import csv
import os
import pickle
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import settings as S
from src.tdx import TdxFeed

CACHE_CB = os.path.join(ROOT, "data", "tdx")
CACHE_STK = os.path.join(ROOT, "data", "stock3s")
POOL_CSV = os.path.join(ROOT, "..", "data", "cb_all.csv")


def load_map():
    """可转债 -> 正股"""
    m = {}
    for r in csv.DictReader(open(POOL_CSV, encoding="utf-8-sig")):
        code, stk = r.get("code"), r.get("stock_code")
        if code and stk and code in S.WATCH_CODES:
            m[code] = stk
    return m


def ticks_to_series(ticks, bar_seconds=3):
    """逐笔 -> (secs, close, vol) 的等距序列"""
    if not ticks:
        return [], [], []
    grid = {}
    for t in ticks:
        b = t.sec // bar_seconds
        cur = grid.get(b)
        if cur is None:
            grid[b] = [t.price, t.vol]
        else:
            cur[0] = t.price
            cur[1] += t.vol
    if not grid:
        return [], [], []
    lo, hi = min(grid), max(grid)
    secs, close, vol = [], [], []
    last = None
    for b in range(lo, hi + 1):
        sec = b * bar_seconds
        g = grid.get(b)
        if g:
            last = g[0]
            c, v = g[0], g[1]
        else:
            c, v = (last if last is not None else 0.0), 0.0
        secs.append(sec)
        close.append(round(float(c), 3))
        vol.append(round(float(v), 2))
    return secs, close, vol


def main():
    n_days = int(sys.argv[1]) if len(sys.argv) > 1 else 120
    os.makedirs(CACHE_STK, exist_ok=True)
    cmap = load_map()
    print(f"可转债 {len(cmap)} 只 -> 正股：{list(cmap.values())}")

    cb_days = sorted(f[6:14] for f in os.listdir(CACHE_CB) if f.startswith("ticks_"))
    cb_days = cb_days[-n_days:]
    print(f"目标 {len(cb_days)} 天：{cb_days[0]} ~ {cb_days[-1]}")

    stocks = sorted(set(cmap.values()))
    feed = TdxFeed()
    try:
        # 正股日线（取昨收）
        daily = feed.daily_bars_many(stocks, count=400)
        prev_close = {}
        for stk, rows in daily.items():
            prev_close[stk] = {}
            seq = sorted(rows, key=lambda b: (b.year, b.month, b.day))
            for a, b in zip(seq, seq[1:]):
                key = f"{int(b.year)}{int(b.month):02d}{int(b.day):02d}"
                prev_close[stk][key] = float(a.close)
        print(f"正股日线：{len(daily)} 只有数据")

        done = 0
        for k, ymd in enumerate(cb_days, 1):
            path = os.path.join(CACHE_STK, f"stock_{ymd}.pkl")
            if os.path.exists(path):
                done += 1
                continue
            batch = feed.ticks_many(stocks, ymd=int(ymd))
            if not any(batch.values()):
                print(f"  [{k}/{len(cb_days)}] {ymd} 正股无数据，跳过")
                continue
            out = {}
            for stk in stocks:
                secs, close, vol = ticks_to_series(batch.get(stk, []))
                if len(close) < 60:
                    continue
                out[stk] = dict(secs=secs, close=close, vol=vol,
                                prev_close=prev_close.get(stk, {}).get(ymd, 0.0))
            if out:
                with open(path, "wb") as f:
                    pickle.dump(out, f)
                done += 1
            if k % 10 == 0 or k == len(cb_days):
                print(f"  [{k}/{len(cb_days)}] {ymd} 正股 {len(out)}/{len(stocks)} 只  "
                      f"累计 {done} 天")
    finally:
        feed.close()
    print(f"完成：{done} 天已缓存 -> {CACHE_STK}")


if __name__ == "__main__":
    main()