# -*- coding: utf-8 -*-
"""策略二：尾盘隔夜验证

老师笔记：收盘前 30 分钟（14:30-15:00）观察行情是否延续到收盘，
筛选可能次日高开的标的，收盘前买入，次日高开卖出。

本工具测：
  1. 不同选债方式（涨幅最高/最低/尾盘最强/随机）
  2. 不同出场（次日开盘卖 / 次日收盘卖）
  3. 不同板块门槛
并给出"隔夜跳空"本身的统计：全市场每天平均跳空多少。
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


def day_stats(bars):
    """日内的关键价格：开盘、收盘、14:30 后收盘、日内涨幅（相对开盘）"""
    out = {}
    for c, bs in bars.items():
        if len(bs) < 100:
            continue
        late = [b for b in bs if b.t >= "14:30:00"]
        out[c] = dict(
            open=bs[0].open,
            close=bs[-1].close,
            late_start=late[0].open if late else bs[-1].close,
            high=max(b.high for b in bs),
            low=min(b.low for b in bs),
        )
    return out


def board_ret(stats):
    v = [s["close"] / s["open"] - 1 for s in stats.values() if s["open"] > 0]
    return sum(v) / len(v) if v else 0.0


def pick(kind, stats, n=2):
    if kind == "all":
        return list(stats)
    if kind == "random":
        return random.sample(list(stats), min(n, len(stats)))
    if kind == "mom":
        rows = sorted((s["close"] / s["open"] - 1, c) for c, s in stats.items())
        return [c for _, c in rows[-n:]]
    if kind == "rev":
        rows = sorted((s["close"] / s["open"] - 1, c) for c, s in stats.items())
        return [c for _, c in rows[:n]]
    if kind == "late":          # 尾盘 30 分钟最强
        rows = sorted((s["close"] / s["late_start"] - 1, c) for c, s in stats.items())
        return [c for _, c in rows[-n:]]
    if kind == "high":          # 收盘接近日内最高
        rows = sorted((s["close"] / s["high"] if s["high"] else 1, c)
                      for c, s in stats.items())
        return [c for _, c in rows[-n:]]
    return []


def main():
    n_days = int(sys.argv[1]) if len(sys.argv) > 1 else 398
    days = load(n_days)
    print(f"样本 {len(days)} 天（{days[0][0]} ~ {days[-1][0]}）\n")

    # 逐日统计
    recs = []
    for i in range(len(days) - 1):
        ymd, bars = days[i]
        nymd, nbars = days[i + 1]
        st = day_stats(bars)
        nst = day_stats(nbars)
        if len(st) < 5:
            continue
        recs.append(dict(ymd=ymd, nymd=nymd, st=st, nst=nst,
                         board=board_ret(st)))
    print(f"有效配对 {len(recs)} 组\n")

    # 隔夜跳空基准
    gaps = []
    for r in recs:
        for c, s in r["st"].items():
            n = r["nst"].get(c)
            if n and s["close"] > 0:
                gaps.append(n["open"] / s["close"] - 1)
    if gaps:
        gaps.sort()
        q = lambda p: gaps[int(len(gaps) * p)]
        print("全样本隔夜跳空（次日开盘 / 今日收盘 - 1）：")
        print(f"  均值 {sum(gaps)/len(gaps)*100:+.3f}%   中位 {q(.5)*100:+.3f}%   "
              f"p10 {q(.1)*100:+.2f}%   p90 {q(.9)*100:+.2f}%")
        print(f"  高开占比 {sum(1 for g in gaps if g > 0)/len(gaps)*100:.0f}%\n")

    def run(kind, board_min, exit_mode):
        total = 0.0
        n = 0
        for r in recs:
            if r["board"] < board_min:
                continue
            picks = pick(kind, r["st"])
            rs = []
            for c in picks:
                s = r["st"][c]
                nb = r["nst"].get(c)
                if not nb or s["close"] <= 0:
                    continue
                px = nb["open"] if exit_mode == "open" else nb["close"]
                rs.append(px / s["close"] - 1)
            if rs:
                total += sum(rs) / len(rs) - COST
                n += 1
        return total, n

    print(f"{'选债方式':<12}{'板块门槛':>8}{'出场':>6}{'累计':>10}{'次数':>6}{'每次':>9}")
    for kind in ("all", "mom", "rev", "late", "high", "random"):
        for bmin in (0.0, 0.005):
            for em in ("open", "close"):
                random.seed(1)
                tot, n = run(kind, bmin, em)
                per = tot / n * 100 if n else 0
                print(f"{kind:<12}{bmin*100:>7.1f}%{em:>6}"
                      f"{tot*100:>+9.2f}%{n:>6}{per:>+8.3f}%")


if __name__ == "__main__":
    main()