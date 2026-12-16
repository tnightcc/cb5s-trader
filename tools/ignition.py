# -*- coding: utf-8 -*-
"""起爆信号 + 斜率止损 + 昨日筛选（重构版：特征每天只算一次，多配置共用）

维度：
  入场  base     原「突破+爆量」
        ignite   20 根状态机：斜率转正 + 加速 + 放量 + 位置高
        ignite_r2 起爆 + 趋势清晰(R²>0.5)
        coil     起爆，且 5 根前处于蓄势（波幅收窄）——老师的"整理后转强"
  出场  fixed    +3% / -2% / 90 分钟
        slope    斜率（5 根）转负即出
        slope_h  斜率转负 或 -2% 硬止损
  筛选  top_k    昨日涨幅前 k 名才观察

用法：python tools/ignition.py 120
"""
import os
import pickle
import sys
import warnings

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, ROOT)

import numpy as np

warnings.filterwarnings("ignore")

import config as C  # noqa: E402
import settings as S  # noqa: E402
from src.feat20 import bars_features  # noqa: E402
from src.feed import ticks_to_bars  # noqa: E402
from src.risk import PaperPortfolio  # noqa: E402
from src.strategy import (Board, atr, breadth, in_window,  # noqa: E402
                          resistance_level, vwap)

CACHE = os.path.join(ROOT, "data", "tdx")


def load_days(n_days):
    files = sorted(f for f in os.listdir(CACHE) if f.startswith("ticks_"))[-n_days:]
    out, prev = [], None
    for fn in files:
        with open(os.path.join(CACHE, fn), "rb") as f:
            d = pickle.load(f)
        bars = {c: ticks_to_bars(d.get(c, []), S.BAR_SECONDS) for c in S.WATCH_CODES}
        bars = {c: b for c, b in bars.items() if len(b) > 25}
        closes = {c: b[-1].close for c, b in bars.items() if b}
        if prev and closes:
            out.append((fn[6:14], bars, prev))
        prev = closes
    return out


def compute_feats(bars_by_code):
    return {c: bars_features(b) for c, b in bars_by_code.items()}


def yesterday_top(prev_bars, k):
    rows = []
    for c, bs in prev_bars.items():
        if bs:
            rows.append((bs[-1].close / bs[0].open - 1, c))
    rows.sort(reverse=True)
    return {c for _, c in rows[:k]}


# ---------------------------------------------------------------- 单日模拟
def simulate_day(bars_by_code, prev_close, feats, cfg, watch):
    board = Board(prev_close)
    pf = PaperPortfolio()
    fired = {c: 0 for c in bars_by_code}
    last_close = {}
    by_sec = {}
    for c, bs in bars_by_code.items():
        for idx, b in enumerate(bs):
            by_sec.setdefault(b.sec, []).append((c, idx, b))

    entry = cfg.get("entry", "base")
    exit_mode = cfg.get("exit", "fixed")
    board_min = cfg.get("board_min", 0.0)
    tp = cfg.get("tp", 0.03)
    hard_sl = cfg.get("sl", 0.02)
    max_bars = cfg.get("max_min", 90) * 60 // S.BAR_SECONDS

    for sec in sorted(by_sec):
        items = by_sec[sec]
        for c, idx, b in items:
            last_close[c] = b.close
        board.update(sec, last_close)
        board.set_breadth(breadth(last_close, prev_close))

        # ---- 出场 ----
        for c, idx, b in items:
            pos = pf.positions.get(c)
            if not pos:
                continue
            pos.bars_held += 1
            pos.peak = max(pos.peak, b.high)
            px = b.close
            f = feats.get(c)
            sl5 = np.nan
            if f is not None and idx < len(f["slope5"]):
                sl5 = f["slope5"][idx]
            sl20 = np.nan
            rng20 = np.nan
            if f is not None and idx < len(f["slope"]):
                sl20 = f["slope"][idx]
                rng20 = f["rng"][idx]

            reason = None
            if px >= pos.entry * (1 + tp):
                reason = "止盈"
            elif px <= pos.entry * (1 - hard_sl):
                reason = "硬止损"
            elif exit_mode == "slope_h":
                # 5 根斜率转负（原始版，噪声大）
                if sl5 == sl5 and sl5 < 0:
                    reason = "斜率止损"
            elif exit_mode == "slope20":
                # 20 根斜率转负（慢，抗噪）
                if sl20 == sl20 and sl20 < 0:
                    reason = "斜率20止损"
            elif exit_mode == "slope_th":
                # 斜率明显转负才出（阈值 -0.008%/根）
                if sl5 == sl5 and sl5 < -0.008:
                    reason = "斜率阈值止损"
            elif exit_mode == "slope_hold":
                # 斜率转负但至少持有 10 根（给趋势时间）
                if pos.bars_held >= 10 and sl5 == sl5 and sl5 < 0:
                    reason = "斜率(延迟)止损"
            elif exit_mode == "trail":
                # 波动率自适应移动止损：从最高点回撤 1.5 倍当前波幅
                if rng20 == rng20 and rng20 > 0 and \
                        px <= pos.peak * (1 - 1.5 * rng20 / 100):
                    reason = "自适应移动止损"
            elif exit_mode == "line":
                # 跌破 20 根回归通道下沿（用均值 - 0.3 倍波幅近似）
                if f is not None and idx < len(f["close"]):
                    m20 = float(np.mean(f["close"][idx - 19:idx + 1])) if idx >= 19 else np.nan
                    if m20 == m20 and rng20 == rng20 and \
                            px <= m20 * (1 - 0.3 * rng20 / 100):
                        reason = "跌破通道"
            if reason:
                pf.close(c, b, px, reason, stopped=reason != "止盈")
            elif pos.bars_held >= max_bars:
                pf.close(c, b, px, "超时")

        # ---- 入场 ----
        if not pf.can_open():
            continue
        for c, idx, b in items:
            if not pf.can_open() or c in pf.positions:
                continue
            if pf.cooldown.get(c, -1) > sec:
                continue
            if watch is not None and c not in watch:
                continue
            if fired.get(c, 0) >= C.MAX_SIGNALS_PER_DAY:
                continue
            if not in_window(b.t, C.TRADE_WINDOWS):
                continue
            if not (C.PRICE_MIN <= b.close <= C.PRICE_MAX):
                continue
            if b.amt < C.MIN_BAR_AMOUNT:
                continue
            if (board.series[-1][1] if board.series else 0) < board_min:
                continue
            if not board.strong():
                continue
            f = feats.get(c)
            if f is None or idx >= len(f["slope"]):
                continue

            ok = False
            if entry == "base":
                if C.VWAP_FILTER:
                    vw = vwap(bars_by_code[c][:idx + 1])
                    if vw is None or b.close < vw:
                        continue
                res = resistance_level(bars_by_code[c][:idx + 1])
                if res is None:
                    continue
                need = res * (1 + C.BREAK_BUFFER) + \
                    C.ATR_BUFFER_MULT * atr(bars_by_code[c][:idx + 1])
                if idx == 0 or not (bars_by_code[c][idx - 1].close <= need < b.close):
                    continue
                vs = [x.vol for x in bars_by_code[c][max(0, idx - C.VOL_MA_N):idx]]
                bv = sum(vs) / len(vs) if vs else 0
                if bv <= 0 or b.vol / bv < C.VOL_MULT:
                    continue
                ok = True
            else:
                sl, acc = f["slope"][idx], f["slope_acc"][idx]
                vr, posv, r2v = f["vol_ratio"][idx], f["pos"][idx], f["r2"][idx]
                if not (sl == sl and acc == acc):
                    continue
                if sl > 0.010 and acc > 0.010 and vr > 1.5 and posv > 0.8:
                    ok = True
                if entry == "ignite_r2" and ok:
                    ok = r2v == r2v and r2v > 0.5
                if entry == "coil" and ok:
                    r5 = f["rng"][idx - 5] if idx >= 5 else np.nan
                    ok = r5 == r5 and r5 < 0.12
            if not ok:
                continue

            sig = dict(code=c, side="BUY", sec=b.sec, t=b.t, price=b.close,
                       reason=entry)
            fired[c] = fired.get(c, 0) + 1
            pf.buy(type("X", (), sig), sig["price"])

    for c in list(pf.positions):
        bs = bars_by_code.get(c) or []
        if bs:
            pf.close(c, bs[-1], bs[-1].close, "收盘")
    s = pf.summary()
    return s


def main():
    n_days = int(sys.argv[1]) if len(sys.argv) > 1 else 120
    days = load_days(n_days)
    print(f"样本 {len(days)} 天（{days[0][0]} ~ {days[-1][0]}）")

    cases = [
        ("base/30分钟", dict(entry="base", exit="fixed", max_min=30)),
        ("base/60分钟", dict(entry="base", exit="fixed", max_min=60)),
        ("base/90分钟", dict(entry="base", exit="fixed", max_min=90)),
        ("base/180分钟", dict(entry="base", exit="fixed", max_min=180)),
        ("base/持有到收盘", dict(entry="base", exit="fixed", max_min=330)),
        ("ignite/30分钟", dict(entry="ignite", exit="fixed", max_min=30)),
        ("ignite/90分钟", dict(entry="ignite", exit="fixed", max_min=90)),
        ("ignite/180分钟", dict(entry="ignite", exit="fixed", max_min=180)),
        ("ignite/持有到收盘", dict(entry="ignite", exit="fixed", max_min=330)),
        ("ignite收盘/昨日5", dict(entry="ignite", exit="fixed", max_min=330, top_k=5)),
    ]
    acc = {name: dict(total=0.0, trades=0, wins=0, per_day=[]) for name, _ in cases}

    for di, (ymd, bars_by_code, prev_close) in enumerate(days):
        feats = compute_feats(bars_by_code)
        prev_bars = days[di - 1][1] if di > 0 else None
        for name, cfg in cases:
            watch = None
            if cfg.get("top_k") and prev_bars:
                watch = yesterday_top(prev_bars, cfg["top_k"])
            s = simulate_day(bars_by_code, prev_close, feats, cfg, watch)
            a = acc[name]
            a["total"] += s["total"]
            a["trades"] += s["trades"]
            a["wins"] += round(s["win_rate"] * s["trades"])
            a["per_day"].append(s["total"])
        if (di + 1) % 20 == 0:
            print(f"  {di+1}/{len(days)} 天...")

    print(f"\n{'方案':<24}{'笔数':>6}{'胜率':>6}{'总收益':>10}{'每笔':>9}{'剔前3天':>9}")
    for name, _ in cases:
        a = acc[name]
        pairs = sorted(a["per_day"], reverse=True)
        top3 = sum(pairs[:3])
        per = a["total"] / a["trades"] * 100 if a["trades"] else 0
        wr = a["wins"] / a["trades"] * 100 if a["trades"] else 0
        print(f"{name:<24}{a['trades']:>6}{wr:>5.0f}%"
              f"{a['total']*100:>+9.2f}%{per:>+8.3f}%"
              f"{(a['total']-top3)*100:>+8.2f}%")


if __name__ == "__main__":
    main()

