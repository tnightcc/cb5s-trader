# -*- coding: utf-8 -*-
"""漏斗诊断：统计每道过滤条件卡掉了多少根 K 线"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import config as C
from src.strategy import atr, find_pivots, in_window, resistance_level, vwap
from tools.calibrate import load_bars

payload = load_bars(C.WATCH_CODES)
bars_by_code, prev_close = payload["bars"], payload["prev_close"]

# 板块：先按时间推进算出 gain 序列
secs = sorted({b.sec for bars in bars_by_code.values() for b in bars})
by_sec = {}
for code, bars in bars_by_code.items():
    for b in bars:
        by_sec.setdefault(b.sec, {})[code] = b

closes, gains = {}, []
for sec in secs:
    closes.update({c: b.close for c, b in by_sec[sec].items()})
    g = [closes[c] / prev_close[c] - 1 for c in closes if prev_close.get(c)]
    gains.append((sec, sum(g) / len(g) if g else 0.0))

gain_at = dict(gains)
board_ma = {}
for i, (sec, g) in enumerate(gains):
    if i >= 20:
        board_ma[sec] = sum(x for _, x in gains[i - 19:i + 1]) / 20

counts = dict(total=0, time=0, price=0, amount=0, board=0, vwap_ok=0,
              has_res=0, breakout=0, vol_base=0, vol_mult=0)
examples = []

for code, bars in bars_by_code.items():
    for i in range(max(C.VOL_MA_N + 2, C.PIVOT_LOOKBACK // 2), len(bars)):
        bar = bars[i]
        hist = bars[:i + 1]
        counts["total"] += 1
        if not in_window(bar.t, C.TRADE_WINDOWS):
            continue
        counts["time"] += 1
        if not (C.PRICE_MIN <= bar.close <= C.PRICE_MAX):
            continue
        counts["price"] += 1
        if bar.amt < C.MIN_BAR_AMOUNT:
            continue
        counts["amount"] += 1
        g = gain_at.get(bar.sec, 0.0)
        ma = board_ma.get(bar.sec)
        if not (g > 0 and (ma is None or g >= ma)):
            continue
        counts["board"] += 1
        vw = vwap(hist)
        if C.VWAP_FILTER and (vw is None or bar.close < vw):
            continue
        counts["vwap_ok"] += 1
        res = resistance_level(hist)
        if res is None:
            continue
        counts["has_res"] += 1
        need = res * (1 + C.BREAK_BUFFER) + C.ATR_BUFFER_MULT * atr(hist)
        if not (hist[-2].close <= need < bar.close):
            continue
        counts["breakout"] += 1
        vols = [b.vol for b in bars[i - C.VOL_MA_N:i]]
        base = sum(vols) / len(vols) if vols else 0
        if base < C.MIN_BASE_VOL:
            continue
        counts["vol_base"] += 1
        if bar.vol / base < C.VOL_MULT:
            continue
        counts["vol_mult"] += 1
        examples.append((bar.t, code, bar.close, res, round(bar.vol / base, 1)))

print("=== 过滤漏斗（13 只，全时段）===")
labels = [("total", "全部 K 线"), ("time", "→ 时间窗口内"), ("price", "→ 价格区间内"),
          ("amount", "→ 成交额达标"), ("board", "→ 板块强"), ("vwap_ok", "→ 站上 VWAP"),
          ("has_res", "→ 找到阻力位"), ("breakout", "→ 发生突破"),
          ("vol_base", "→ 均量基数够"), ("vol_mult", f"→ 量比 ≥ {C.VOL_MULT}")]
for k, label in labels:
    print(f"  {label:<18} {counts[k]:>7d}")

gvals = [g for _, g in gains]
print(f"\n板块当日涨幅：收盘 {gvals[-1]*100:+.2f}%，最高 {max(gvals)*100:+.2f}%，"
      f"最低 {min(gvals)*100:+.2f}%，>0 的时间占比 {sum(1 for g in gvals if g > 0)/len(gvals)*100:.0f}%")
print("\n通过全部条件的样例:", examples[:10] if examples else "无")
