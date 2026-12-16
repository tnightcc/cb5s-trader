# -*- coding: utf-8 -*-
"""周期对比：同一批逐笔数据，合成 5/15/30/60 秒 K 线，看哪种周期信号质量更好

结论用于回答：5 秒是不是太碎、要不要退到 15 或 30 秒。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import config as C
from src.feed import ticks_to_bars
from src.runner import simulate
from tools.calibrate import load_bars

PERIODS = [5, 15, 30, 60]


def main():
    payload = load_bars(C.WATCH_CODES)
    if "ticks" not in payload:
        print("缓存里没有逐笔数据，请先跑一次: python run.py calibrate")
        return
    ticks, prev_close = payload["ticks"], payload["prev_close"]

    print("\n=== 不同 K 线周期对比（同一批逐笔，%d 只，%s）===" % (
        len(ticks), "2026-12-07"))
    print(" 周期   每只K线数  信号   成交   胜率    单笔均值   累计")
    old_hold = C.MAX_HOLD_BARS
    rows = []
    for bs in PERIODS:
        C.MAX_HOLD_BARS = max(10, C.MAX_HOLD_MINUTES * 60 // bs)
        bars = {code: ticks_to_bars(tk, bs) for code, tk in ticks.items()}
        pf, signals = simulate(bars, prev_close, quiet=True)
        s = pf.summary()
        rows.append((bs, len(signals), s["trades"], s["win_rate"], s["avg"], s["total"]))
        print(f" {bs:>3}s  {len(next(iter(bars.values()))):>8}  {len(signals):>4}  "
              f"{s['trades']:>4}  {s['win_rate'] * 100:>5.1f}%  "
              f"{s['avg'] * 100:>+8.2f}%  {s['total'] * 100:>+8.2f}%")
    C.MAX_HOLD_BARS = old_hold

    usable = [r for r in rows if r[2] >= 3]
    if usable:
        best = max(usable, key=lambda r: r[4])
        print(f"\n样本 >=3 笔里，单笔均值最好是 {best[0]} 秒周期"
              f"（{best[1]} 次信号，单笔 {best[4] * 100:+.2f}%）")
    print("提醒：单日样本，结论只能当参考；连续跑一周再看。")


if __name__ == "__main__":
    main()
