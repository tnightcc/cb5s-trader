# -*- coding: utf-8 -*-
"""板块门槛 A/B：用已有的 3 秒归档数据，比较不同 BOARD_MIN_GAIN 的表现

数据来源：data/ticks_YYYYMMDD.pkl（每日 record 归档）
前收盘：从 hist_m1 缓存里取前一交易日最后一根收盘
用法：python tools/board_ab.py
"""
import os
import pickle
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import config as C
import settings as S
from src.feed import ticks_to_bars
from src.runner import simulate

THRESHOLDS = [-0.005, -0.002, 0.0, 0.002, 0.005]


def prev_closes_from_hist(day: str, codes):
    """从 hist_m1 缓存里拿 day 的前一交易日收盘价"""
    from tools.history import load_history
    try:
        hist = load_history(list(codes), "m1", 6)
    except Exception:
        return {}
    out = {}
    for code in codes:
        days = hist.get(code) or {}
        earlier = [d for d in sorted(days) if d < day]
        if earlier:
            out[code] = days[earlier[-1]][-1].close
    return out


def main():
    files = sorted(p for p in os.listdir(os.path.join(ROOT, "data"))
                   if p.startswith("ticks_") and p.endswith(".pkl"))
    if not files:
        print("没有归档数据，先跑 python run.py record")
        return

    days = []
    for fn in files:
        day = fn.replace("ticks_", "").replace(".pkl", "")
        with open(os.path.join(ROOT, "data", fn), "rb") as f:
            ticks = pickle.load(f)
        prev = prev_closes_from_hist(day, list(ticks))
        if not prev:
            print(f"{day}: 缺前收盘，跳过")
            continue
        bars = {c: ticks_to_bars(t, S.BAR_SECONDS) for c, t in ticks.items()}
        days.append((day, bars, prev))
        print(f"{day}: {len(ticks)} 只，前收盘 {len(prev)} 只")

    print(f"\n{'板块门槛':<10}", end="")
    for day, _, _ in days:
        print(f"{day:>22}", end="")
    print(f"{'合计':>10}")
    print(f"{'':<10}", end="")
    for _ in days:
        print(f"{'笔数/胜率/累计':>22}", end="")
    print()

    old = C.BOARD_MIN_GAIN
    total_rows = []
    for th in THRESHOLDS:
        C.BOARD_MIN_GAIN = th
        line = f"{th*100:>+8.2f}% "
        tot_n, tot_pnl = 0, 0.0
        wins_all = []
        per_day = []
        for day, bars, prev in days:
            pf, _ = simulate(bars, prev, quiet=True)
            s = pf.summary()
            tot_n += s["trades"]
            tot_pnl += s["total"]
            per_day.append(s)
            line += f"{s['trades']:>4}笔 {s['win_rate']*100:>5.0f}% {s['total']*100:>+6.2f}%"
        line += f"{tot_n:>6}笔 {tot_pnl*100:>+7.2f}%"
        print(line)
        total_rows.append((th, tot_n, tot_pnl, per_day))
    C.BOARD_MIN_GAIN = old

    usable = [r for r in total_rows if r[1] > 0]
    if usable:
        best = max(usable, key=lambda r: r[2])
        print(f"\n累计最好的门槛：{best[0]*100:+.2f}%（{best[1]} 笔，{best[2]*100:+.2f}%）")
    print("\n提醒：只有 2 天样本，行业普遍要求 20+ 天。这里只用来判断方向。")


if __name__ == "__main__":
    main()
