# -*- coding: utf-8 -*-
"""决定性对照：在同样的"强势日"里，突破信号 vs 随便买

如果"随便买"和"突破买"成绩差不多，说明突破信号没有贡献，
真正起作用的是"只在强势日交易"（也就是 beta 择时）。
"""
import os
import pickle
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, ROOT)

import settings as S
from src.feed import ticks_to_bars

CACHE = os.path.join(ROOT, "data", "tdx")
COST = 0.0022
BPM = 60 // S.BAR_SECONDS


def load(n_days):
    files = sorted(f for f in os.listdir(CACHE) if f.startswith("ticks_"))[-n_days:]
    out, prev = [], None
    for fn in files:
        with open(os.path.join(CACHE, fn), "rb") as f:
            d = pickle.load(f)
        bars = {c: ticks_to_bars(d.get(c, []), S.BAR_SECONDS) for c in S.WATCH_CODES}
        closes = {c: b[-1].close for c, b in bars.items() if b}
        if prev and closes:
            out.append((fn[6:14], bars, prev))
        prev = closes
    return out


def board_gain_at(bars, prev, sec):
    vals = []
    for c, bs in bars.items():
        if not prev.get(c):
            continue
        cand = [b for b in bs if b.sec <= sec]
        if cand:
            vals.append(cand[-1].close / prev[c] - 1)
    return sum(vals) / len(vals) if vals else 0.0


def day_return(bars, entry_sec, picks):
    r = 0.0
    n = 0
    for c in picks:
        bs = bars.get(c) or []
        e = [b for b in bs if b.sec >= entry_sec]
        if not e:
            continue
        r += bs[-1].close / e[0].close - 1
        n += 1
    return (r / n - COST) if n else 0.0


def main():
    n_days = int(sys.argv[1]) if len(sys.argv) > 1 else 399
    th = float(sys.argv[2]) / 100 if len(sys.argv) > 2 else 0.015
    days = load(n_days)
    print(f"样本 {len(days)} 天（{days[0][0]} ~ {days[-1][0]}），"
          f"强势日门槛 板块 >= {th*100:.1f}%\n")

    # 以 10:00 作为判定与入场时点
    entry_sec = (10 * 3600 + 0 * 60) - (9 * 3600 + 30 * 60)
    strong = []
    for ymd, bars, prev in days:
        g = board_gain_at(bars, prev, entry_sec)
        if g >= th:
            strong.append((ymd, bars, prev, g))

    print(f"强势日数量：{len(strong)} / {len(days)}")

    def summarize(name, picker):
        total = 0.0
        for ymd, bars, prev, g in strong:
            picks = picker(bars, prev, entry_sec)
            total += day_return(bars, entry_sec, picks)
        print(f"  {name:<28}{total*100:>+9.2f}%"
              f"   日均 {total/max(1,len(strong))*100:+.2f}%")

    def pick_strongest(bars, prev, sec):
        """买当时涨幅最高的 2 只（动量）"""
        rows = []
        for c, bs in bars.items():
            cand = [b for b in bs if b.sec <= sec]
            if cand and prev.get(c):
                rows.append((cand[-1].close / prev[c] - 1, c))
        rows.sort(reverse=True)
        return [c for _, c in rows[:2]]

    def pick_weakest(bars, prev, sec):
        rows = []
        for c, bs in bars.items():
            cand = [b for b in bs if b.sec <= sec]
            if cand and prev.get(c):
                rows.append((cand[-1].close / prev[c] - 1, c))
        rows.sort()
        return [c for _, c in rows[:2]]

    def pick_all(bars, prev, sec):
        return [c for c in bars if bars.get(c)]

    print("\n在强势日、10:00 入场、持有到收盘：")
    summarize("买涨幅最高的 2 只", pick_strongest)
    summarize("买涨幅最低的 2 只", pick_weakest)
    summarize("全部等权买入", pick_all)

    print("\n判读：若『买最强』和『突破信号』成绩接近，说明信号本身没贡献，")


if __name__ == "__main__":
    main()
