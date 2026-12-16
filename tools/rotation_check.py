# -*- coding: utf-8 -*-
"""对"反转+周频"做三项体检：
  1. 分年度收益（是否只靠某一年）
  2. 公平的随机对照（同样是周频调仓、同样持 3 只）
  3. 回看天数敏感性（3/5/7/10 日）
"""
import os
import pickle
import random
import statistics as st
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from tools.rotation_backtest import load, run_rotation, stats

COST = 0.0022


def yearly(bars, meta, dates, lookback, top_n, every):
    rets, info = run_rotation(bars, meta, dates, lookback=lookback, top_n=top_n,
                              reverse=True, rebalance_every=every)
    # 把日收益按年份聚合
    start = lookback + 1
    out = {}
    for k, r in enumerate(rets):
        day = dates[start + k]
        out.setdefault(day[:4], []).append(r)
    print(f"\n=== 反转{lookback}日 / 周频 / 持{top_n}只：分年度 ===")
    print(f"{'年份':<6}{'收益':>9}{'交易日':>7}")
    for y in sorted(out):
        eq = 1.0
        for r in out[y]:
            eq *= (1 + r)
        print(f"{y:<6}{(eq-1)*100:>8.1f}%{len(out[y]):>7}")
    s = stats(rets, "x")
    print(f"合计 {s['total']*100:+.1f}%  年化 {s['cagr']*100:+.1f}%  "
          f"回撤 {s['dd']*100:.1f}%  夏普 {s['sharpe']:.2f}  年换手 "
          f"{info['turnover']/len(rets)*244*100:.0f}%")
    return s, info


def random_weekly(bars, meta, dates, lookback=5, top_n=3, every=5, n_sim=200):
    """随机选 top_n 只，同样周频调仓、同样成本"""
    idx_candidates = {}
    for d in dates:
        idx_candidates[d] = [c for c in bars
                             if bars[c].get(d) and 100 <= bars[c][d]["c"] <= 180
                             and bars[c][d]["v"] > 0]
    random.seed(7)
    totals = []
    for _ in range(n_sim):
        eq = 1.0
        holds = []
        for i in range(lookback + 1, len(dates) - 1):
            if i % every == 0 or not holds:
                pool_ = idx_candidates[dates[i]]
                holds = random.sample(pool_, min(top_n, len(pool_))) if pool_ else []
            if not holds:
                continue
            t, n = dates[i], dates[i + 1]
            rs = [bars[c][n]["c"] / bars[c][t]["c"] - 1
                  for c in holds if bars[c].get(t) and bars[c].get(n)]
            if rs:
                eq *= (1 + sum(rs) / len(rs) - COST / every)
        totals.append(eq - 1)
    totals.sort()
    return totals


def main():
    bars, meta, dates = load()
    print(f"数据：{len(bars)} 只，{len(dates)} 天")

    base, info = yearly(bars, meta, dates, 5, 3, 5)

    print("\n=== 回看天数敏感性（周频、持3只）===")
    print(f"{'回看':<6}{'总收益':>10}{'年化':>9}{'回撤':>9}{'夏普':>7}")
    for lb in (3, 5, 7, 10, 15):
        r, inf = run_rotation(bars, meta, dates, lookback=lb, top_n=3,
                              reverse=True, rebalance_every=5)
        s = stats(r, str(lb))
        print(f"{lb:<6}{s['total']*100:>9.1f}%{s['cagr']*100:>8.1f}%"
              f"{s['dd']*100:>8.1f}%{s['sharpe']:>7.2f}")

    print("\n=== 公平随机对照（周频、持3只、同成本，200 次）===")
    rnd = random_weekly(bars, meta, dates)
    n = len(rnd)
    lo = rnd[int(n * 0.05)]
    hi = rnd[int(n * 0.95)]
    print(f"  随机均值   {sum(rnd)/n*100:+.1f}%")
    print(f"  5% 分位    {lo*100:+.1f}%")
    print(f"  95% 分位   {hi*100:+.1f}%")
    print(f"  反转策略   {base['total']*100:+.1f}%")
    better = sum(1 for x in rnd if x < base["total"]) / n
    print(f"  => 反转策略排在随机的 {better*100:.0f}% 分位")


if __name__ == "__main__":
    main()