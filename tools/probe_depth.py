# -*- coding: utf-8 -*-
"""探测：通达信 3 秒逐笔的历史深度与抓取速度

目的：判断能不能把回测样本从 12 天扩到 100+ 天。
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.tdx import TdxFeed

# 从近到远抽样，看哪些日期还有逐笔
DATES = [
    20261211, 20261204, 20261127, 20261120, 20261113,
    20261106, 20261030, 20261016, 20260918, 20260814,
    20260717, 20260619, 20260515, 20260417, 20260313,
    20260213, 20260116, 20251212, 20251114, 20251017,
    20250912, 20250815, 20250711, 20250613, 20250516,
    20250418, 20250314, 20250214, 20250117, 20241213,
    20241115, 20241018, 20240913, 20240816, 20240712,
    20240614, 20240517, 20240419, 20240315, 20240223,
]

CODE = "118035"


def main():
    f = TdxFeed()
    f.quotes([CODE])          # 建连
    ok, bad = [], []
    t0 = time.time()
    try:
        for ymd in DATES:
            t1 = time.time()
            ticks = f.ticks(CODE, ymd=ymd, retries=0)
            dt = time.time() - t1
            mark = "OK " if ticks else "-- "
            if ticks:
                ok.append((ymd, len(ticks), ticks[0].t, ticks[-1].t))
            else:
                bad.append(ymd)
            print(f"  {ymd}  {mark} {len(ticks):>5} 笔  {dt*1000:>5.0f}ms")
    finally:
        f.close()

    print(f"\n总耗时 {time.time()-t0:.1f}s")
    print(f"有数据：{len(ok)} 个日期，无数据：{len(bad)} 个")
    if ok:
        print(f"最早可用：{ok[-1][0]}   最晚：{ok[0][0]}")
        print(f"   样例（最早那天）：{ok[-1][1]} 笔  {ok[-1][2]} ~ {ok[-1][3]}")


if __name__ == "__main__":
    main()