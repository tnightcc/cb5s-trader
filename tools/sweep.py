# -*- coding: utf-8 -*-
"""止盈止损方案对比：同一批行情，跑不同 (止盈, 止损, 持有时间) 组合

用法：python tools/sweep.py
结果写进 docs/止盈止损对比.md
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import settings as S
from src.runner import simulate
from tools.calibrate import load_bars

PROFILES = [
    ("当前", 0.030, -0.020, 30),
    ("A 缩目标", 0.015, -0.010, 20),
    ("A+ 更短", 0.010, -0.008, 15),
    ("B 放时间", 0.030, -0.020, 90),
    ("B+ 更久", 0.030, -0.020, 150),
]


def max_drawdown(pnls):
    curve, peak, dd = 0.0, 0.0, 0.0
    for p in pnls:
        curve += p
        peak = max(peak, curve)
        dd = min(dd, curve - peak)
    return dd


def main():
    payload = load_bars(S.WATCH_CODES)
    bars_by_code, prev_close = payload["bars"], payload["prev_close"]

    old = (S.TAKE_PROFIT, S.STOP_LOSS, S.MAX_HOLD_BARS)
    rows = []
    print(f"\n{'方案':<10}{'止盈':>6}{'止损':>7}{'持有':>6}{'笔数':>6}"
          f"{'胜率':>8}{'单笔':>9}{'累计':>9}{'最大回撤':>10}")
    for name, tp, sl, hold_min in PROFILES:
        S.TAKE_PROFIT, S.STOP_LOSS = tp, sl
        S.MAX_HOLD_BARS = max(5, hold_min * 60 // S.BAR_SECONDS)
        pf, _ = simulate(bars_by_code, prev_close, quiet=True)
        s = pf.summary()
        dd = max_drawdown([t.pnl_pct for t in pf.trades])
        rows.append((name, tp, sl, hold_min, s["trades"], s["win_rate"],
                     s["avg"], s["total"], dd))
        print(f"{name:<10}{tp*100:>5.1f}%{sl*100:>6.1f}%{hold_min:>5}m"
              f"{s['trades']:>6}{s['win_rate']*100:>7.1f}%"
              f"{s['avg']*100:>+8.2f}%{s['total']*100:>+8.2f}%{dd*100:>+9.2f}%")

    S.TAKE_PROFIT, S.STOP_LOSS, S.MAX_HOLD_BARS = old

    best = max(rows, key=lambda r: r[6]) if rows else None
    if best:
        print(f"\n单笔均值最好：{best[0]}（{best[1]*100:.1f}% / {best[2]*100:.1f}% / "
              f"{best[3]} 分钟），单笔 {best[6]*100:+.2f}%，共 {best[4]} 笔")
    print("提醒：单日样本，别据此定终值；至少 5 个交易日后再看。")
    return rows


if __name__ == "__main__":
    main()
