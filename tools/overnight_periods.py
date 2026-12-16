# -*- coding: utf-8 -*-
"""分期检验：隔夜"买最弱"配置在不同时间段是否都成立

如果只有某一段赚钱，说明是特定行情，不是稳定 edge。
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

    BM = 0.005
    used = [r for r in recs if r["board"] >= BM]

    def run(rs):
        tot, n = 0.0, 0
        for r in rs:
            rows = sorted((s["close"] / s["open"] - 1, c)
                          for c, s in r["st"].items() if s["open"] > 0)
            c = rows[0][1]
            nb = r["nst"].get(c)
            if not nb:
                continue
            tot += nb["open"] / r["st"][c]["close"] - 1 - COST
            n += 1
        return tot, n

    # 按季度
    print(f"{'季度':<10}{'交易':>6}{'累计':>9}{'每次':>9}")
    quarters = {}
    for r in used:
        q = f"{r['ymd'][:4]}Q{(int(r['ymd'][4:6])-1)//3 + 1}"
        quarters.setdefault(q, []).append(r)
    pos_q = 0
    for q in sorted(quarters):
        tot, n = run(quarters[q])
        per = tot / n * 100 if n else 0
        if tot > 0:
            pos_q += 1
        print(f"{q:<10}{n:>6}{tot*100:>+8.2f}%{per:>+8.3f}%")
    print(f"\n正收益季度：{pos_q}/{len(quarters)}")

    # 前后两半
    half = len(used) // 2
    print("\n前后半段：")
    for name, rs in (("前一半", used[:half]), ("后一半", used[half:])):
        tot, n = run(rs)
        print(f"  {name}  {n} 次  {tot*100:+.2f}%  每次 {tot/n*100:+.3f}%")


if __name__ == "__main__":
    main()