# -*- coding: utf-8 -*-
"""样本外检验：参数只在训练段选，验证段只跑一次

这一步是判断"隔夜买最弱"到底是真信号还是过拟合的关键。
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


def build(n_days):
    days = load(n_days)
    recs = []
    for i in range(len(days) - 1):
        st, nst = stats(days[i][1]), stats(days[i + 1][1])
        if len(st) < 5:
            continue
        g = [s["close"] / s["open"] - 1 for s in st.values() if s["open"] > 0]
        recs.append(dict(ymd=days[i][0], st=st, nst=nst,
                         board=sum(g) / len(g) if g else 0.0))
    return recs


def evaluate(recs, n_pick, bmin, em, side="rev"):
    total, cnt = 0.0, 0
    for r in recs:
        if r["board"] < bmin:
            continue
        rows = sorted((s["close"] / s["open"] - 1, c)
                      for c, s in r["st"].items() if s["open"] > 0 and r["nst"].get(c))
        if not rows:
            continue
        picks = [c for _, c in (rows[:n_pick] if side == "rev" else rows[-n_pick:])]
        rs = []
        for c in picks:
            s = r["st"][c]
            nb = r["nst"][c]
            px = nb["open"] if em == "open" else nb["close"]
            rs.append(px / s["close"] - 1)
        if rs:
            total += sum(rs) / len(rs) - COST
            cnt += 1
    return total, cnt


def main():
    n_days = int(sys.argv[1]) if len(sys.argv) > 1 else 398
    recs = build(n_days)
    split = int(len(recs) * 0.6)
    train, test = recs[:split], recs[split:]
    print(f"训练段 {len(train)} 天（{train[0]['ymd']} ~ {train[-1]['ymd']}）")
    print(f"验证段 {len(test)} 天（{test[0]['ymd']} ~ {test[-1]['ymd']}）\n")

    # ---- 只在训练段选参数 ----
    best = None
    for side in ("rev", "mom"):
        for n in (1, 2, 3):
            for bmin in (-0.01, -0.005, 0.0, 0.005, 0.01):
                for em in ("open", "close"):
                    tot, cnt = evaluate(train, n, bmin, em, side)
                    if cnt < 40:
                        continue
                    if best is None or tot > best[0]:
                        best = (tot, side, n, bmin, em, cnt)

    if not best:
        print("训练段没有足够的样本可选参数")
        return

    tot, side, n, bmin, em, cnt = best
    print(f"训练段最优：{side} / {n} 只 / 板块≥{bmin*100:.1f}% / {em} 出场")
    print(f"  训练段：{tot*100:+.2f}%（{cnt} 次，每次 {tot/cnt*100:+.3f}%）\n")

    # ---- 验证段只跑一次 ----
    t_tot, t_cnt = evaluate(test, n, bmin, em, side)
    print(f"验证段（只跑一次）：{t_tot*100:+.2f}%"
          f"（{t_cnt} 次，每次 {t_tot/t_cnt*100:+.3f}%）")

    # ---- 对照：同样参数，随机选 ----
    import random
    random.seed(11)
    sims = []
    for _ in range(300):
        s = 0.0
        for r in test:
            if r["board"] < bmin:
                continue
            pool = [c for c in r["st"] if r["nst"].get(c) and r["st"][c]["open"] > 0]
            if not pool:
                continue
            picks = random.sample(pool, min(n, len(pool)))
            rr = []
            for c in picks:
                px = r["nst"][c]["open"] if em == "open" else r["nst"][c]["close"]
                rr.append(px / r["st"][c]["close"] - 1)
            s += sum(rr) / len(rr) - COST
        sims.append(s)
    sims.sort()
    mean = sum(sims) / len(sims)
    hi = sims[int(len(sims) * 0.95)]
    better = sum(1 for x in sims if x < t_tot) / len(sims)
    print(f"\n验证段随机对照：均值 {mean*100:+.2f}%，95% 分位 {hi*100:+.2f}%")
    print(f"验证段成绩排在随机分布 {better*100:.0f}% 分位")
    verdict = "通过" if (t_tot > 0 and t_tot > hi) else "未通过"
    print(f"\n判定：{verdict}（要求：验证段 > 0 且 > 随机 95% 分位）")


if __name__ == "__main__":
    main()