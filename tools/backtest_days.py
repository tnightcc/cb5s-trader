# -*- coding: utf-8 -*-
"""多日回测：用 1 分钟历史 K 线，跑最近 N 个交易日

为什么是 1 分钟：
  3 秒级历史数据外部拿不到（腾讯成交明细只留当天）。这里的参数是按 1 分钟
  重新标定的"同一思路的粗粒度版"：找 30 分钟内的局部高点 + 5 分钟均量的 3 倍，
  不是 3 秒版的原参数，只能用来判断"这套逻辑在不同日型下是否成立"。

用法：python tools/backtest_days.py [天数]
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import config as C
import settings as S
from src.runner import simulate
from tools.history import load_history

# 1 分钟口径的等效参数（对应 3 秒版的 PIVOT_LOOKBACK=120 / VOL_MA_N=20）
M1_PARAMS = dict(
    PIVOT_LOOKBACK=30,      # 30 根 = 30 分钟
    VOL_MA_N=5,             # 5 根 = 5 分钟均量
    PIVOT_LEG=2,
    MIN_BAR_AMOUNT=1_000_000,   # 3 秒版 5 万的等效（60s/3s = 20 倍）
)


def day_return(bars_by_code, prev_close):
    vals = []
    for code, bars in bars_by_code.items():
        base = prev_close.get(code)
        if base and bars:
            vals.append(bars[-1].close / base - 1)
    return sum(vals) / len(vals) if vals else 0.0


def main(days=5):
    hist = load_history(S.WATCH_CODES, "m1", days + 1)
    all_days = sorted({d for v in hist.values() for d in v})
    use_days = all_days[-days:]
    print(f"\n可用交易日：{all_days}")
    print(f"回测区间：{use_days[0]} ~ {use_days[-1]}（1 分钟 K，{len(S.WATCH_CODES)} 只）\n")

    old = dict(
        PIVOT_LOOKBACK=C.PIVOT_LOOKBACK, VOL_MA_N=C.VOL_MA_N,
        PIVOT_LEG=C.PIVOT_LEG, MIN_BAR_AMOUNT=C.MIN_BAR_AMOUNT,
        MAX_HOLD_BARS=S.MAX_HOLD_BARS,
    )
    for k, v in M1_PARAMS.items():
        setattr(C, k, v)
    S.MAX_HOLD_BARS = S.MAX_HOLD_MINUTES       # 1 分钟 K：90 根 = 90 分钟

    rows, totals = [], []
    print(f"{'日期':<10}{'板块':>8}{'笔数':>6}{'胜率':>8}{'单笔':>9}{'累计':>9}{'最大回撤':>10}")
    for day in use_days:
        i = all_days.index(day)
        prev_day = all_days[i - 1] if i > 0 else None
        if not prev_day:
            continue
        bars_by_code, prev_close = {}, {}
        for code, days_map in hist.items():
            if day in days_map and prev_day in days_map:
                bars_by_code[code] = days_map[day]
                prev_close[code] = days_map[prev_day][-1].close
        if not bars_by_code:
            continue
        pf, _ = simulate(bars_by_code, prev_close, quiet=True)
        s = pf.summary()
        dr = day_return(bars_by_code, prev_close)
        curve, peak, dd = 0.0, 0.0, 0.0
        for t in pf.trades:
            curve += t.pnl_pct
            peak = max(peak, curve)
            dd = min(dd, curve - peak)
        rows.append((day, dr, s["trades"], s["win_rate"], s["avg"], s["total"], dd))
        totals.append(s)
        print(f"{day:<10}{dr*100:>+7.2f}%{s['trades']:>6}{s['win_rate']*100:>7.1f}%"
              f"{s['avg']*100:>+8.2f}%{s['total']*100:>+8.2f}%{dd*100:>+9.2f}%")

    for k, v in old.items():
        setattr(C if hasattr(C, k) else S, k, v)
    S.MAX_HOLD_BARS = old["MAX_HOLD_BARS"]

    if totals:
        n = sum(t["trades"] for t in totals)
        tot = sum(t["total"] for t in totals)
        win = [t["win_rate"] for t in totals if t["trades"]]
        print("-" * 62)
        print(f"合计：{n} 笔，日均单笔 "
              f"{(sum(t['avg'] for t in totals) / len(totals)) * 100:+.2f}%，"
              f"累计 {tot * 100:+.2f}%，盈利天数 {sum(1 for t in totals if t['total'] > 0)}/{len(totals)}")
    print("\n注意：1 分钟粒度 ≠ 3 秒策略，只能验证逻辑方向；3 秒级要等每日归档攒够。")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 5)
