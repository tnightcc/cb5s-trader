# -*- coding: utf-8 -*-
"""隔夜策略加强版：在"买最弱"基础上加经济逻辑过滤

变体：
  rev        买当日跌幅最大的（基准）
  rev_low    跌幅最大里，优先价格最低的（低价债有债底保护）
  rev_div    只买"板块涨、个股跌"的分化标的
  rev_lowdiv rev_div + 低价优先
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

    def pick(kind, r):
        rows = [(s["close"] / s["open"] - 1, s["close"], c)
                for c, s in r["st"].items() if s["open"] > 0 and r["nst"].get(c)]
        if not rows:
            return None
        rows.sort()                      # 跌幅最大在前
        if kind == "rev":
            return rows[0][2]
        if kind == "rev_low":
            cand = rows[:3]
            cand.sort(key=lambda x: x[1])   # 价格最低优先
            return cand[0][2]
        if kind == "rev_div":
            for chg, px, c in rows:
                if chg < 0:              # 板块涨、个股跌
                    return c
            return rows[0][2]
        if kind == "rev_lowdiv":
            cand = [x for x in rows[:5] if x[0] < 0] or rows[:3]
            cand.sort(key=lambda x: x[1])
            return cand[0][2]
        return None

    print(f"{'变体':<12}{'交易':>6}{'累计':>9}{'每次':>9}{'胜率':>7}{'正季度':>8}")
    for kind in ("rev", "rev_low", "rev_div", "rev_lowdiv"):
        used = [r for r in recs if r["board"] >= 0.005]
        per_day = []
        for r in used:
            c = pick(kind, r)
            if not c:
                continue
            s = r["st"][c]
            per_day.append((r["ymd"], r["nst"][c]["open"] / s["close"] - 1 - COST))
        if not per_day:
            continue
        total = sum(p for _, p in per_day)
        wins = sum(1 for _, p in per_day if p > 0)
        q = {}
        for d, p in per_day:
            key = f"{d[:4]}Q{(int(d[4:6])-1)//3 + 1}"
            q[key] = q.get(key, 0.0) + p
        pos_q = sum(1 for v in q.values() if v > 0)
        print(f"{kind:<12}{len(per_day):>6}{total*100:>+8.2f}%"
              f"{total/len(per_day)*100:>+8.3f}%{wins/len(per_day)*100:>6.0f}%"
              f"{pos_q:>5}/{len(q)}")

        pairs = sorted(per_day, key=lambda x: -x[1])
        top3 = sum(p for _, p in pairs[:3])
        print(f"{'':<12}剔前3天 {(total-top3)*100:+.2f}%   "
              f"最好 {pairs[0][0]} {pairs[0][1]*100:+.2f}%")


if __name__ == "__main__":
    main()