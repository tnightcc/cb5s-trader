# -*- coding: utf-8 -*-
"""隔夜策略细扫：买最弱 × 持仓数 × 板块门槛 × 出场方式

目标：判断"隔夜 + 买弱"能不能翻正，还是同样受制于 0.068% 的跳空均值。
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
    print(f"配对 {len(recs)} 天\n")

    print(f"{'持仓数':>5}{'板块门槛':>9}{'出场':>7}{'累计':>10}{'次数':>6}{'每次':>9}")
    best = None
    for n in (1, 2, 3, 5):
        for bmin in (-0.02, -0.01, -0.005, 0.0, 0.005, 0.01):
            for em in ("open", "close"):
                total, cnt = 0.0, 0
                for r in recs:
                    if r["board"] < bmin:
                        continue
                    rows = sorted((s["close"] / s["open"] - 1, c)
                                  for c, s in r["st"].items() if s["open"] > 0)
                    picks = [c for _, c in rows[:n]]
                    rs = []
                    for c in picks:
                        s, nb = r["st"][c], r["nst"].get(c)
                        if not nb:
                            continue
                        px = nb["open"] if em == "open" else nb["close"]
                        rs.append(px / s["close"] - 1)
                    if rs:
                        total += sum(rs) / len(rs) - COST
                        cnt += 1
                per = total / cnt * 100 if cnt else 0
                if cnt >= 30:
                    print(f"{n:>5}{bmin*100:>8.1f}%{em:>7}"
                          f"{total*100:>+9.2f}%{cnt:>6}{per:>+8.3f}%")
                    if best is None or total > best[0]:
                        best = (total, n, bmin, em, cnt, per)

    if best:
        print(f"\n最好：持仓 {best[1]} 只 / 板块≥{best[2]*100:.1f}% / {best[3]} 出场 "
              f"-> {best[0]*100:+.2f}%（{best[4]} 次，每次 {best[5]:+.3f}%）")
    print("参照：隔夜跳空均值 +0.068%，往返成本 0.22%")


if __name__ == "__main__":
    main()