# -*- coding: utf-8 -*-
"""批量归档历史 3 秒逐笔

用法：
  python tools/fetch_bulk.py 120        # 最近 120 个交易日
  python tools/fetch_bulk.py 120 13     # 每次并发 13 只（默认全部自选）

数据落到 data/tdx/ticks_YYYYMMDD.pkl，和 backtest_multi.py 共用缓存。
已存在的日期自动跳过，可以反复跑、断点续传。
"""
import os
import pickle
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import settings as S
from src.tdx import TdxFeed

CACHE = os.path.join(ROOT, "data", "tdx")


def main():
    n_days = int(sys.argv[1]) if len(sys.argv) > 1 else 100
    codes = list(S.WATCH_CODES)
    os.makedirs(CACHE, exist_ok=True)

    feed = TdxFeed()
    try:
        days = feed.daily_days(codes[0], count=n_days + 10)
    finally:
        pass
    days = [int(d) for d in days][-n_days:]
    print(f"目标：{len(days)} 个交易日 ({days[0]} ~ {days[-1]})，{len(codes)} 只债")

    done = skip = 0
    t_start = time.time()
    try:
        for k, ymd in enumerate(days, 1):
            path = os.path.join(CACHE, f"ticks_{ymd}.pkl")
            if os.path.exists(path):
                try:
                    with open(path, "rb") as f:
                        d = pickle.load(f)
                    if sum(len(v) for v in d.values()) > 0:
                        skip += 1
                        continue
                except Exception:
                    pass
            try:
                batch = feed.ticks_many(codes, ymd=ymd)
            except Exception as e:
                print(f"  {ymd} 失败: {e}")
                continue
            total = sum(len(v) for v in batch.values())
            if total == 0:
                print(f"  {ymd} 全空，跳过")
                continue
            bad = [c for c in codes if not batch.get(c)]
            with open(path, "wb") as f:
                pickle.dump(batch, f)
            done += 1
            elapsed = time.time() - t_start
            eta = elapsed / max(1, done) * (len(days) - k)
            print(f"  [{k}/{len(days)}] {ymd}  {total:>6} 笔  "
                  f"{'缺' + str(len(bad)) + '只' if bad else '齐'}  "
                  f"已用 {elapsed:.0f}s  预计剩余 {eta:.0f}s")
    finally:
        feed.close()

    print(f"\n完成：新抓 {done} 天，跳过 {skip} 天，总耗时 {time.time()-t_start:.0f}s")
    files = [f for f in os.listdir(CACHE) if f.startswith("ticks_")]
    print(f"缓存共 {len(files)} 个交易日")


if __name__ == "__main__":
    main()