# -*- coding: utf-8 -*-
"""扩容抓取：48 只科技转债 + 对应 48 只正股，最近 N 个交易日（默认 680）

用法：python ml/fetch_expand.py 680
"""
import os
import pickle
import sys
import time
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ML_LIBS = os.path.join(ROOT, "ml", "libs")
if ML_LIBS not in sys.path:
    sys.path.insert(0, ML_LIBS)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import settings as S  # noqa: E402
from ml.universe import CODES, STOCK_OF  # noqa: E402
from src.feed import ticks_to_bars  # noqa: E402
from src.tdx import TdxFeed  # noqa: E402

TICKS = os.path.join(ROOT, "data", "tdx")
STOCKS = os.path.join(ROOT, "data", "stock3s")


def ticks_to_series(ticks, bar_seconds=3):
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
        g = grid.get(b)
        if g:
            last = g[0]
            c, v = g[0], g[1]
        else:
            c, v = (last if last is not None else 0.0), 0.0
        secs.append(b * bar_seconds)
        close.append(round(float(c), 3))
        vol.append(round(float(v), 2))
    return secs, close, vol


def missing_keys(path, keys, stock=False):
    if not os.path.exists(path):
        return list(keys)
    try:
        with open(path, "rb") as f:
            d = pickle.load(f)
    except Exception:
        return list(keys)
    out = []
    for k in keys:
        v = d.get(k)
        if not v:
            out.append(k)
            continue
        if stock:
            if not isinstance(v, dict) or len(v.get("close", [])) < 60:
                out.append(k)
    return out


def merge_pickle(path, new_data):
    old = {}
    if os.path.exists(path):
        try:
            with open(path, "rb") as f:
                old = pickle.load(f)
        except Exception:
            old = {}
    for k, v in new_data.items():
        if v:
            old[k] = v
    with open(path, "wb") as f:
        pickle.dump(old, f)


def main():
    n_days = int(sys.argv[1]) if len(sys.argv) > 1 else 680
    limit = int(sys.argv[2]) if len(sys.argv) > 2 else len(CODES)
    codes = list(CODES[:limit])
    if len(sys.argv) > 3:
        with open(sys.argv[3]) as f:
            codes += [x.strip() for x in f if x.strip()]
    stocks = sorted(set(STOCK_OF[c] for c in codes))
    os.makedirs(TICKS, exist_ok=True)
    os.makedirs(STOCKS, exist_ok=True)
    feed = TdxFeed()
    today = datetime.now().strftime("%Y%m%d")
    try:
        days = feed.daily_days(codes[0], count=n_days + 20)
        days = [d for d in days if d < today][-n_days:]
        print(f"目标 {len(days)} 天：{days[0]} ~ {days[-1]}，债 {len(CODES)} 只，"
              f"正股 {len(set(STOCK_OF.values()))} 只", flush=True)

        # ---- 正股日线（取昨收）----
        daily = feed.daily_bars_many(stocks, count=n_days + 200)
        prev_close = {}
        for stk, rows in daily.items():
            prev_close[stk] = {}
            seq = sorted(rows, key=lambda b: (b.year, b.month, b.day))
            for a, b in zip(seq, seq[1:]):
                key = f"{int(b.year):04d}{int(b.month):02d}{int(b.day):02d}"
                prev_close[stk][key] = float(a.close)
        print(f"正股日线：{len(daily)} 只有数据", flush=True)

        for k, ymd in enumerate(days, 1):
            t0 = time.time()
            # 转债：只补缺失代码
            tpath = os.path.join(TICKS, f"ticks_{ymd}.pkl")
            miss = missing_keys(tpath, codes)
            if miss:
                batch = feed.ticks_many(miss, ymd=int(ymd))
                if any(batch.values()):
                    merge_pickle(tpath, batch)
            # 正股：只补缺失代码
            spath = os.path.join(STOCKS, f"stock_{ymd}.pkl")
            miss_s = missing_keys(spath, stocks, stock=True)
            if miss_s:
                sbatch = feed.ticks_many(miss_s, ymd=int(ymd))
                sout = {}
                for stk in miss_s:
                    secs, close, vol = ticks_to_series(sbatch.get(stk, []))
                    if len(close) >= 60:
                        sout[stk] = dict(secs=secs, close=close, vol=vol,
                                         prev_close=prev_close.get(stk, {}).get(ymd, 0.0))
                if sout:
                    merge_pickle(spath, sout)
            if k % 10 == 0 or k == len(days):
                print(f"  [{k}/{len(days)}] {ymd} ticks={sum(len(v) for v in batch.values())} "
                      f"stocks={len(sout)} 用时 {time.time()-t0:.1f}s", flush=True)
    finally:
        feed.close()


if __name__ == "__main__":
    main()

