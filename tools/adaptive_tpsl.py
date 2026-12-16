# -*- coding: utf-8 -*-
"""波动率自适应止盈止损 vs 固定止盈止损

自适应阈值的算法（不使用未来数据）：
    vol% = (最近 N 根 K 的最高收盘 - 最低收盘) / 当前收盘      # 实际波幅
    止盈 = k_tp × vol%       （再做上下限裁剪）
    止损 = k_sl × vol%

注意：3 秒 K 的 high == low（数据源只给一个价格），
      所以波幅只能用**收盘价**的滚动极差来算，不能用 high-low。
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
BPM = 60 // S.BAR_SECONDS      # 每分钟多少根 K

files = sorted(glob.glob("data/tdx/ticks_*.pkl"))
data = {}
for p in files:
    d = pickle.load(open(p, "rb"))
    bb = {}
    for c, t in d.items():
        b = ticks_to_bars(t, S.BAR_SECONDS)
        if len(b) > 700:
            bb[c] = b
    if bb:
        data[os.path.basename(p)[6:14]] = bb


def in_window(t):
    return any(a <= t <= b for a, b in S.TRADE_WINDOWS)


def build_samples(max_minutes=90):
    """采样入场点，并预先把每根 K 的滚动波幅算好"""
    out = []
    need = max_minutes * BPM
    for ymd, bb in data.items():
        for code, bars in bb.items():
            n = len(bars)
            for i in range(600, n - need, 7):
                b = bars[i]
                if not in_window(b.t):
                    continue
                if not (S.PRICE_MIN <= b.close <= S.PRICE_MAX):
                    continue
                out.append((bars, i))
    return out


samples = build_samples()
print(f"候选入场点：{len(samples)}（{len(data)} 天）\n")


def vol_range(bars, i, n):
    """最近 n 根收盘价的极差 / 当前收盘价（%）"""
    seg = bars[max(0, i - n + 1):i + 1]
    if len(seg) < n // 2:
        return None
    hi = max(x.close for x in seg)
    lo = min(x.close for x in seg)
    return (hi - lo) / bars[i].close * 100


def run_fixed(tp_pct, sl_pct, minutes):
    n = minutes * BPM
    tot = win = loss = timeout = 0
    for bars, i in samples:
        entry = bars[i].close
        up, dn = entry * (1 + tp_pct / 100), entry * (1 - sl_pct / 100)
        end = min(len(bars), i + 1 + n)
        ret = None
        for j in range(i + 1, end):
            px = bars[j].close
            if px >= up:
                ret = tp_pct / 100; win += 1; break
            if px <= dn:
                ret = -sl_pct / 100; loss += 1; break
        if ret is None:
            ret = bars[end - 1].close / entry - 1; timeout += 1
        tot += ret
    m = len(samples)
    return (tot / m - COST) * 100, win / m * 100, loss / m * 100, timeout / m * 100


def run_adaptive(n_vol, k_tp, k_sl, minutes, cap_lo=0.0015, cap_hi=0.025):
    n = minutes * BPM
    tot = win = loss = timeout = 0
    tps, sls = [], []
    for bars, i in samples:
        v = vol_range(bars, i, n_vol)
        if v is None or v <= 0:
            continue
        tp = min(max(k_tp * v / 100, cap_lo), cap_hi)
        sl = min(max(k_sl * v / 100, cap_lo * 0.6), cap_hi * 0.7)
        entry = bars[i].close
        up, dn = entry * (1 + tp), entry * (1 - sl)
        end = min(len(bars), i + 1 + n)
        ret = None
        for j in range(i + 1, end):
            px = bars[j].close
            if px >= up:
                ret = tp; win += 1; break
            if px <= dn:
                ret = -sl; loss += 1; break
        if ret is None:
            ret = bars[end - 1].close / entry - 1; timeout += 1
        tot += ret
        tps.append(tp); sls.append(sl)
    m = len(samples)
    return ((tot / m - COST) * 100, win / m * 100, loss / m * 100,
            timeout / m * 100, st.median(tps) * 100, st.median(sls) * 100)


print("=== 基线：固定止盈止损 ===")
print(f"{'持有':>5}{'止盈':>7}{'止损':>7}{'净收益%':>10}{'止盈率':>8}{'止损率':>8}{'到点率':>8}")
for minutes, tp, sl in [(90, 3.0, 2.0), (60, 2.0, 1.0), (60, 1.0, 0.5), (30, 1.5, 0.7)]:
    net, w, l, t = run_fixed(tp, sl, minutes)
    print(f"{minutes:>4}m{tp:>7.1f}{sl:>7.1f}{net:>10.3f}{w:>7.0f}%{l:>7.0f}%{t:>7.0f}%")

print("\n=== 自适应：阈值 = k × 30分钟滚动波幅 ===")
print(f"{'窗口':>5}{'k_tp':>6}{'k_sl':>6}{'持有':>5}{'净收益%':>10}"
      f"{'止盈率':>7}{'止损率':>7}{'到点率':>7}{'典型止盈':>9}{'典型止损':>9}")
best = None
for n_vol in (300, 600, 900):
    for k_tp, k_sl in ((2.0, 1.0), (2.5, 1.2), (3.0, 1.5)):
        for minutes in (30, 60):
            r = run_adaptive(n_vol, k_tp, k_sl, minutes)
            net, w, l, t, mtp, msl = r
            tag = f"{n_vol//BPM:>4}m{k_tp:>6.1f}{k_sl:>6.1f}{minutes:>4}m"
            print(f"{tag}{net:>10.3f}{w:>6.0f}%{l:>6.0f}%{t:>6.0f}%"
                  f"{mtp:>8.2f}%{msl:>8.2f}%")
            if best is None or net > best[0]:
                best = (net, n_vol, k_tp, k_sl, minutes, mtp, msl)

print(f"\n自适应里最好的一组：净 {best[0]:+.3f}%  "
      f"(窗口 {best[1]//BPM} 分钟, k_tp={best[2]}, k_sl={best[3]}, 持有 {best[4]} 分钟)")
print(f"  典型止盈 {best[5]:.2f}%，典型止损 {best[6]:.2f}%")
