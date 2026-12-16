# -*- coding: utf-8 -*-
"""验证隔夜最优配置：+7.86% 是稳定收益还是又靠几天？

配置：板块≥0.5% 的日子，收盘买"当日跌得最多"的 1 只，次日开盘卖。
"""
import os
import pickle
import random
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, ROOT)

import settings as S
from src.feed import ticks_to_bars

CACHE = os.path.join(ROOT, "data", "tdx")
COST = 0.0022


def load(n_days):
    files = sorted(f for f in os.listdir(CACHE) if f.startswith("ticks_"))[-n_days:]
    out = []
    for fn in files:
        with open(os.path.join(CACHE, fn), "rb") as f:
            d = pickle.load(f)
        bars = {c: ticks_to_bars(d.get(c, []), S.BAR_SECONDS) for c in S.WATCH_CODES}
        out.append((fn[6:14], {c: b for c, b in bars.items() if len(b) > 100}))
    return out


def stats(bars):
    o = {}
    for c, bs in bars.items():
        if len(bs) < 100:
            continue
        o[c] = dict(open=bs[0].open, close=bs[-1].close)
    return o


def main():
    n_days = int(sys.argv[1]) if len(sys.argv) > 1 else 398
    days = load(n_days)
    recs = []
    for i in range(len(days) - 1):
        st, nst = stats(days[i][1]), stats(days[i + 1][1])
        if len(st) < 5:
            continue
        g = [s["close"] / s["open"] - 1 for s in st.values() if s["open"] > 0]
        recs.append(dict(ymd=days[i][0], st=st, nst=nst,
                         board=sum(g) / len(g) if g else 0.0))

    BM, N = 0.005, 1
    used = [r for r in recs if r["board"] >= BM]
    per_day = []
    for r in used:
        rows = sorted((s["close"] / s["open"] - 1, c)
                      for c, s in r["st"].items() if s["open"] > 0)
        c = rows[0][1]
        s, nb = r["st"][c], r["nst"].get(c)
        ret = (nb["open"] / s["close"] - 1 - COST) if nb else 0.0
        per_day.append((r["ymd"], ret))

    pairs = sorted(per_day, key=lambda x: -x[1])
    total = sum(p for _, p in per_day)
    top3 = sum(p for _, p in pairs[:3])
    wins = sum(1 for _, p in per_day if p > 0)

    print(f"配置：板块≥{BM*100:.1f}% / 买最弱 1 只 / 次日开盘卖")
    print(f"  交易 {len(per_day)} 次   累计 {total*100:+.2f}%   "
          f"胜率 {wins/len(per_day)*100:.0f}%")
    print(f"  最好一天 {pairs[0][0]} {pairs[0][1]*100:+.2f}%")
    print(f"  前三天合计 {top3*100:+.2f}%   剔除后 {(total-top3)*100:+.2f}%")
    print("  最好的 5 天：")
    for d, p in pairs[:5]:
        print(f"    {d}  {p*100:+.2f}%")
    print("  最差的 5 天：")
    for d, p in pairs[-5:]:
        print(f"    {d}  {p*100:+.2f}%")

    # 随机对照：同样日子，随机挑 1 只
    random.seed(3)
    sims = []
    for _ in range(300):
        tot = 0.0
        for r in used:
            c = random.choice([x for x in r["st"] if r["nst"].get(x)])
            s = r["st"][c]
            tot += r["nst"][c]["open"] / s["close"] - 1 - COST
        sims.append(tot)
    sims.sort()
    lo, hi = sims[int(len(sims)*0.05)], sims[int(len(sims)*0.95)]
    better = sum(1 for x in sims if x < total) / len(sims)
    print(f"\n随机挑 1 只（300 次）：均值 {sum(sims)/len(sims)*100:+.2f}%  "
          f"5%~95% [{lo*100:+.2f}%, {hi*100:+.2f}%]")
    print(f"我们的配置排在随机分布的 {better*100:.0f}% 分位")


if __name__ == "__main__":
    main()