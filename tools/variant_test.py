# -*- coding: utf-8 -*-
"""突破+爆量：120 天样本上的变体测试

在同一批数据、同一套风控和出场规则下，只改入场条件，看哪个变体最好。
对照组：随机入场（见 tools/random_control.py，均值 +1.11%，5%~95% 为 -22.7%~+24.8%）

变体：
  base     当前实现
  buffer   突破幅度门槛提高到 0.30%
  stand2   突破后连续 2 根收盘站稳阻力上方才买
  pullback 突破后 3 根内回落到阻力附近再买
  board30  板块门槛从 0% 提到 +0.3%
  morning  只在 09:35-10:30 做
"""
import os
import pickle
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import config as C
import settings as S
from src.feed import ticks_to_bars
from src.risk import PaperPortfolio
from src.strategy import Board, atr, breadth, find_pivots, in_window, resistance_level, vwap, tib

CACHE = os.path.join(ROOT, "data", "tdx")
BARS_PER_MIN = 60 // S.BAR_SECONDS


def load_days(codes, n_days):
    files = sorted(f for f in os.listdir(CACHE) if f.startswith("ticks_"))
    files = files[-n_days:]
    out = []
    prev_close = None
    for fn in files:
        ymd = fn[6:14]
        with open(os.path.join(CACHE, fn), "rb") as f:
            d = pickle.load(f)
        bars = {c: ticks_to_bars(d.get(c, []), S.BAR_SECONDS) for c in codes}
        closes = {c: b[-1].close for c, b in bars.items() if b}
        if prev_close and closes:
            out.append((ymd, bars, prev_close))
        prev_close = closes
    return out


def signal(code, bars, board, fired, variant, extra):
    if fired >= C.MAX_SIGNALS_PER_DAY:
        return None
    if len(bars) < max(C.VOL_MA_N + 2, C.PIVOT_LOOKBACK // 2):
        return None
    bar = bars[-1]

    windows = [("09:35:00", "10:30:00")] if variant == "morning" else C.TRADE_WINDOWS
    if not in_window(bar.t, windows):
        return None
    if not (C.PRICE_MIN <= bar.close <= C.PRICE_MAX):
        return None
    if bar.amt < C.MIN_BAR_AMOUNT:
        return None
    if variant == "board30":
        if board.series[-1][1] < 0.003:
            return None
    elif not board.strong():
        return None
    if C.VWAP_FILTER:
        vw = vwap(bars)
        if vw is None or bar.close < vw:
            return None

    res = resistance_level(bars)
    if res is None:
        return None

    buf = 0.003 if variant == "buffer" else C.BREAK_BUFFER
    need = res * (1 + buf) + (C.ATR_BUFFER_MULT * atr(bars) if variant != "buffer" else 0)

    if variant == "stand2":
        if len(bars) < 3:
            return None
        if not (bars[-2].close > need and bars[-1].close > need):
            return None
        if bars[-3].close > need:
            return None
    elif variant == "pullback":
        # 突破发生在 1~3 根之前，且当前回落到阻力附近
        broke = False
        for k in (2, 3, 4):
            if len(bars) >= k + 1:
                b0 = bars[-k - 1]
                b1 = bars[-k]
                if b0.close <= need < b1.close:
                    broke = True
                    break
        if not broke:
            return None
        if not (res * 0.999 <= bar.close <= res * 1.004):
            return None
        if bar.close <= bars[-2].close:
            return None
    else:
        if not (bars[-2].close <= need < bar.close):
            return None

    vols = [b.vol for b in bars[-(C.VOL_MA_N + 1):-1]]
    base = sum(vols) / len(vols) if vols else 0.0
    if base < C.MIN_BASE_VOL:
        return None
    ratio = bar.vol / base
    if ratio < C.VOL_MULT:
        return None

    return dict(code=code, sec=bar.sec, t=bar.t, price=bar.close, vol_ratio=ratio,
                resistance=res)


def run(days, variant):
    total = 0.0
    trades = 0
    wins = 0
    per_day = []

    for ymd, bars_by_code, prev_close in days:
        board = Board(prev_close)
        pf = PaperPortfolio()
        fired = {c: 0 for c in bars_by_code}
        seen = {c: [] for c in bars_by_code}
        last_close = {}
        by_sec = {}
        for c, bs in bars_by_code.items():
            for b in bs:
                by_sec.setdefault(b.sec, []).append((c, b))

        for sec in sorted(by_sec):
            for c, b in by_sec[sec]:
                seen[c].append(b)
                last_close[c] = b.close
            board.update(sec, last_close)
            board.set_breadth(breadth(last_close, prev_close))

            for c, b in by_sec[sec]:
                pf.on_bar(c, b)
            for c, b in by_sec[sec]:
                if not pf.can_open() or c in pf.positions:
                    continue
                if pf.cooldown.get(c, -1) > sec:
                    continue
                sig = signal(c, seen[c], board, fired[c], variant, None)
                if sig:
                    fired[c] += 1
                    sig["side"] = "BUY_BREAK"
                    pf.buy(type("S", (), sig), sig["price"])

        for c in list(pf.positions):
            bs = bars_by_code.get(c) or []
            if bs:
                pf.close(c, bs[-1], bs[-1].close, "收盘平仓")

        s = pf.summary()
        total += s["total"]
        trades += s["trades"]
        wins += round(s["win_rate"] * s["trades"])
        per_day.append(s["total"])

    win_days = sum(1 for x in per_day if x > 0)
    return dict(variant=variant, trades=trades, total=total,
                win_rate=wins / trades if trades else 0,
                win_days=f"{win_days}/{len(per_day)}")


def main():
    n_days = int(sys.argv[1]) if len(sys.argv) > 1 else 120
    codes = list(S.WATCH_CODES)
    print(f"加载最近 {n_days} 天逐笔...")
    days = load_days(codes, n_days)
    print(f"可用交易日：{len(days)}（{days[0][0]} ~ {days[-1][0]}）\n")

    rows = []
    for v in ("base", "buffer", "stand2", "pullback", "board30", "morning"):
        r = run(days, v)
        rows.append(r)
        print(f"  {r['variant']:<10}{r['trades']:>5}笔  "
              f"胜率 {r['win_rate']*100:>4.0f}%  "
              f"累计 {r['total']*100:>+8.2f}%  盈利天 {r['win_days']}")

    print("\n对照：随机入场 均值 +1.11%（5%~95%: -22.7% ~ +24.8%）")
    best = max(rows, key=lambda r: r["total"])
    print(f"最好变体：{best['variant']}  {best['total']*100:+.2f}%")


if __name__ == "__main__":
    main()
