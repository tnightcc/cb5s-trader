# -*- coding: utf-8 -*-
"""止盈止损网格：随机入场、不同 TP/SL/持有时间 下的净收益

这是"入场没有 alpha 时"的基线。你的入场信号必须明显好过这张表，才算有价值。
"""
import glob
import os
import pickle
import statistics as st
import sys

sys.path.insert(0, os.getcwd())

import settings as S
from src.feed import ticks_to_bars

COST = 0.0022
bars_per_min = 60 // S.BAR_SECONDS

files = sorted(glob.glob("data/tdx/ticks_*.pkl"))
data = {}
for p in files:
    d = pickle.load(open(os.path.basename(p) and p, "rb"))
    bb = {}
    for c, t in d.items():
        b = ticks_to_bars(t, S.BAR_SECONDS)
        if len(b) > 200:
            bb[c] = b
    if bb:
        data[os.path.basename(p)[6:14]] = bb


def in_window(t):
    return any(a <= t <= b for a, b in S.TRADE_WINDOWS)


# 先采样出所有 (bars, i) 候选，避免每个参数组合重扫
samples = []
for ymd, bb in data.items():
    for code, bars in bb.items():
        for i in range(20, len(bars) - 90 * bars_per_min, 7):
            b = bars[i]
            if in_window(b.t) and S.PRICE_MIN <= b.close <= S.PRICE_MAX:
                samples.append((bars, i))
print(f"候选入场点：{len(samples)} 个（{len(data)} 天）\n")


def simulate(tp, sl, minutes):
    n = minutes * bars_per_min
    total = 0.0
    wins = stops = times = 0
    for bars, i in samples:
        entry = bars[i].close
        up = entry * (1 + tp)
        dn = entry * (1 - sl)
        end = min(len(bars), i + 1 + n)
        ret = None
        for j in range(i + 1, end):
            x = bars[j]
            if x.high >= up:
                ret = tp
                wins += 1
                break
            if x.low <= dn:
                ret = -sl
                stops += 1
                break
        if ret is None:
            ret = bars[end - 1].close / entry - 1
            times += 1
        total += ret
    m = len(samples)
    return (total / m - COST) * 100, wins / m * 100, stops / m * 100, times / m * 100


print(f"{'持有':>5}{'止盈':>7}{'止损':>7}{'净收益%':>9}{'止盈率':>8}{'止损率':>8}{'到点率':>8}")
grid = [
    (90, 3.0, 2.0),      # 现状
    (3, 0.5, 0.3), (3, 0.3, 0.3), (3, 0.3, 0.2),
    (10, 0.5, 0.3), (10, 0.8, 0.4), (10, 1.0, 0.5),
    (30, 1.0, 0.5), (30, 1.5, 0.7), (30, 0.8, 0.5),
    (60, 1.5, 0.8), (60, 2.0, 1.0), (60, 1.0, 0.6),
    (90, 2.0, 1.0), (90, 1.5, 0.8),
]
for minutes, tp, sl in grid:
    net, w, s, t = simulate(tp / 100, sl / 100, minutes)
    print(f"{minutes:>4}m{tp:>7.1f}{sl:>7.1f}{net:>9.3f}"
          f"{w:>7.0f}%{s:>7.0f}%{t:>7.0f}%")

print("\n说明：净收益 = 毛收益 - 0.22% 往返成本。这是随机入场的基线，")
print("      入场信号必须明显好于同格数值，才算有 alpha。")
