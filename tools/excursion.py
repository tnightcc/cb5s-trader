# -*- coding: utf-8 -*-
"""算出：入场后 N 分钟内，价格最多能涨多少（MFE）、最多能跌多少（MAE）

用途：给止盈止损定阈值提供依据。
方法：对每个交易日、每只债、每个合法的 3 秒 K（交易时段内、价格区间内），
      向前看 N 分钟，统计最大浮盈和最大浮亏。
      这是"随机时点入场"的无条件分布，也是入场信号没有 alpha 时的合理近似。
"""
import glob
import os
import pickle
import statistics as st
import sys

sys.path.insert(0, os.getcwd())

import settings as S
from src.feed import ticks_to_bars

HORIZONS = [1, 3, 5, 10, 30, 60, 90]     # 分钟
COST_ROUND_TRIP = 0.0022                  # 往返成本（滑点+佣金）

files = sorted(glob.glob("data/tdx/ticks_*.pkl"))
data = {}
for p in files:
    ymd = os.path.basename(p)[6:14]
    d = pickle.load(open(p, "rb"))
    bars_by_code = {}
    for c, t in d.items():
        b = ticks_to_bars(t, S.BAR_SECONDS)
        if len(b) > 200:
            bars_by_code[c] = b
    if bars_by_code:
        data[ymd] = bars_by_code

print(f"样本：{len(data)} 个交易日，{len(next(iter(data.values())))} 只债\n")

bars_per_min = 60 // S.BAR_SECONDS


def in_trade_window(t):
    return any(a <= t <= b for a, b in S.TRADE_WINDOWS)


for h in HORIZONS:
    n = h * bars_per_min
    mfe, mae = [], []
    for ymd, bars_by_code in data.items():
        for code, bars in bars_by_code.items():
            for i in range(20, len(bars) - n, 7):      # 每 7 根取样，降相关性
                bar = bars[i]
                if not in_trade_window(bar.t):
                    continue
                if not (S.PRICE_MIN <= bar.close <= S.PRICE_MAX):
                    continue
                entry = bar.close
                win = bars[i + 1:i + 1 + n]
                if not win:
                    continue
                hi = max(x.high for x in win)
                lo = min(x.low for x in win)
                mfe.append(hi / entry - 1)
                mae.append(lo / entry - 1)
    if not mfe:
        continue

    def q(v, p):
        v = sorted(v)
        return v[min(len(v) - 1, int(len(v) * p))]

    print(f"=== 持有 {h:>2} 分钟（样本 {len(mfe)} 个窗口）===")
    print(f"  最大浮盈 MFE: 中位 {q(mfe,.5)*100:+.2f}%  "
          f"p75 {q(mfe,.75)*100:+.2f}%  p90 {q(mfe,.9)*100:+.2f}%  "
          f"p99 {q(mfe,.99)*100:+.2f}%")
    print(f"  最大浮亏 MAE: 中位 {q(mae,.5)*100:+.2f}%  "
          f"p25 {q(mae,.25)*100:+.2f}%  p10 {q(mae,.1)*100:+.2f}%  "
          f"p1  {q(mae,.01)*100:+.2f}%")
    hits = {tp: sum(1 for x in mfe if x >= tp) / len(mfe)
            for tp in (0.003, 0.005, 0.008, 0.010, 0.015, 0.020, 0.030)}
    print("  触发概率: " + "  ".join(f"+{k*100:.1f}%:{v*100:.0f}%" for k, v in hits.items()))
    print()

print("\n=== 成本视角 ===")
print(f"往返成本约 {COST_ROUND_TRIP*100:.2f}%，意味着每笔毛收益要 > {COST_ROUND_TRIP*100:.2f}% 才不亏")
