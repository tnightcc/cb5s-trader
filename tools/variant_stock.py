# -*- coding: utf-8 -*-
"""正股联动验证：在原有"突破+爆量"上叠加正股确认

变体：
  base    原策略（纯转债突破+爆量）—— 用于确认本工具能复现 -36.7%
  stk_hi  正股同时处于近 20 根（60秒）高点
  stk_vwap 正股站在当日分时均价上方
  stk_1pct 正股当日涨幅 >= 1%
  stk_02   正股近 60 秒涨幅 >= 0.2%（同步拉升）
  stk_vc   正股站上 VWAP 且当日涨幅 >= 1%
  stk_all  正股满足"高点 + VWAP + 涨幅"

对照基准：随机入场 均值 +1.11%（5%~95%: -22.7% ~ +24.8%）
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
from src.strategy import Board, atr, breadth, in_window, resistance_level, vwap

CACHE_CB = os.path.join(ROOT, "data", "tdx")
CACHE_STK = os.path.join(ROOT, "data", "stock3s")
STOCK_OF = {}


def load_stock_map():
    import csv
    m = {}
    for r in csv.DictReader(open(os.path.join(ROOT, "..", "data", "cb_all.csv"),
                                 encoding="utf-8-sig")):
        if r.get("code") in S.WATCH_CODES and r.get("stock_code"):
            m[r["code"]] = r["stock_code"]
    return m


class Stk:
    """正股 3 秒序列 + 常用查询"""

    def __init__(self, d):
        self.secs = d["secs"]
        self.close = d["close"]
        self.vol = d["vol"]
        self.prev = d.get("prev_close") or 0.0
        self.t0 = self.secs[0] if self.secs else 0
        self.cum_amt, self.cum_vol = [], []
        a = v = 0.0
        for c, vv in zip(self.close, self.vol):
            a += c * vv
            v += vv
            self.cum_amt.append(a)
            self.cum_vol.append(v)

    def idx(self, sec):
        i = (sec - self.t0) // S.BAR_SECONDS
        return i if 0 <= i < len(self.close) else None

    def at(self, sec):
        i = self.idx(sec)
        return self.close[i] if i is not None else None

    def vwap(self, sec):
        i = self.idx(sec)
        if i is None or self.cum_vol[i] <= 0:
            return None
        return self.cum_amt[i] / self.cum_vol[i]

    def high(self, sec, bars=20):
        i = self.idx(sec)
        if i is None or i < bars:
            return None
        return max(self.close[i - bars + 1:i + 1])

    def chg(self, sec):
        p = self.at(sec)
        if p is None or not self.prev:
            return None
        return p / self.prev - 1


def load_days(n_days):
    files = sorted(f for f in os.listdir(CACHE_CB) if f.startswith("ticks_"))[-n_days:]
    out = []
    prev_close = None
    for fn in files:
        ymd = fn[6:14]
        with open(os.path.join(CACHE_CB, fn), "rb") as f:
            d = pickle.load(f)
        bars = {c: ticks_to_bars(d.get(c, []), S.BAR_SECONDS) for c in S.WATCH_CODES}
        stk = {}
        p = os.path.join(CACHE_STK, f"stock_{ymd}.pkl")
        if os.path.exists(p):
            with open(p, "rb") as f:
                raw = pickle.load(f)
            stk = {c: Stk(raw[s]) for c, s in STOCK_OF.items() if s in raw}
        closes = {c: b[-1].close for c, b in bars.items() if b}
        if prev_close and closes:
            out.append((ymd, bars, prev_close, stk))
        prev_close = closes
    return out


def stock_ok(variant, stk, sec):
    """正股确认；数据缺失时返回 False（宁可漏，不可乱）"""
    if stk is None:
        return False
    if variant == "stk_hi":
        p, h = stk.at(sec), stk.high(sec, 20)
        return p is not None and h is not None and p >= h * 0.999
    if variant == "stk_vwap":
        p, v = stk.at(sec), stk.vwap(sec)
        return p is not None and v is not None and p >= v
    if variant == "stk_1pct":
        c = stk.chg(sec)
        return c is not None and c >= 0.01
    if variant == "stk_02":
        p, h = stk.at(sec), stk.at(sec - 60)
        return p is not None and h is not None and p / h - 1 >= 0.002
    if variant == "stk_vc":
        p, v = stk.at(sec), stk.vwap(sec)
        c = stk.chg(sec)
        return (p is not None and v is not None and p >= v
                and c is not None and c >= 0.01)
    if variant == "stk_all":
        p, v, h = stk.at(sec), stk.vwap(sec), stk.high(sec, 20)
        c = stk.chg(sec)
        return (p is not None and v is not None and h is not None and c is not None
                and p >= v and p >= h * 0.999 and c >= 0.005)
    return True


def signal(code, bars, board, fired, variant, stk):
    if fired >= C.MAX_SIGNALS_PER_DAY:
        return None
    if len(bars) < max(C.VOL_MA_N + 2, C.PIVOT_LOOKBACK // 2):
        return None
    bar = bars[-1]
    if not in_window(bar.t, C.TRADE_WINDOWS):
        return None
    if not (C.PRICE_MIN <= bar.close <= C.PRICE_MAX):
        return None
    if bar.amt < C.MIN_BAR_AMOUNT:
        return None
    if not board.strong():
        return None
    if C.VWAP_FILTER:
        vw = vwap(bars)
        if vw is None or bar.close < vw:
            return None

    res = resistance_level(bars)
    if res is None:
        return None
    need = res * (1 + C.BREAK_BUFFER) + C.ATR_BUFFER_MULT * atr(bars)
    if not (bars[-2].close <= need < bar.close):
        return None

    vols = [b.vol for b in bars[-(C.VOL_MA_N + 1):-1]]
    base = sum(vols) / len(vols) if vols else 0.0
    if base < C.MIN_BASE_VOL:
        return None
    ratio = bar.vol / base
    if ratio < C.VOL_MULT:
        return None

    # 正股确认（base 不做）
    if variant != "base":
        if not stock_ok(variant, stk, bar.sec):
            return None

    return dict(code=code, side="BUY_BREAK", sec=bar.sec, t=bar.t,
                price=bar.close, reason=f"{variant} {res:.3f}")


def run(days, variant):
    trades = wins = 0
    total = 0.0
    per_day = []
    for ymd, bars_by_code, prev_close, stk_map in days:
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
                sig = signal(c, seen[c], board, fired[c], variant, stk_map.get(c))
                if sig:
                    fired[c] += 1
                    pf.buy(type("X", (), sig), sig["price"])

        for c in list(pf.positions):
            bs = bars_by_code.get(c) or []
            if bs:
                pf.close(c, bs[-1], bs[-1].close, "收盘平仓")
        s = pf.summary()
        total += s["total"]
        trades += s["trades"]
        wins += round(s["win_rate"] * s["trades"])
        per_day.append(s["total"])

    return dict(variant=variant, trades=trades, total=total,
                win=wins / trades if trades else 0,
                win_days=f"{sum(1 for x in per_day if x > 0)}/{len(per_day)}")


def main():
    global STOCK_OF
    n_days = int(sys.argv[1]) if len(sys.argv) > 1 else 120
    STOCK_OF = load_stock_map()
    print(f"可转债->正股：{STOCK_OF}")
    print(f"加载 {n_days} 天...")
    days = load_days(n_days)
    print(f"可用 {len(days)} 天（{days[0][0]} ~ {days[-1][0]}），"
          f"正股覆盖 {len(days[0][3])}/{len(S.WATCH_CODES)} 只\n")

    print(f"{'变体':<10}{'笔数':>6}{'胜率':>7}{'累计':>10}{'每笔':>9}{'盈利天':>9}")
    rows = []
    for v in ("base", "stk_hi", "stk_vwap", "stk_1pct", "stk_02", "stk_vc", "stk_all"):
        r = run(days, v)
        rows.append(r)
        per = r["total"] / r["trades"] * 100 if r["trades"] else 0
        print(f"{v:<10}{r['trades']:>6}{r['win']*100:>6.0f}%"
              f"{r['total']*100:>+9.2f}%{per:>+8.3f}%{r['win_days']:>9}")

    print("\n基准：随机入场均值 +1.11%（5%~95%: -22.7% ~ +24.8%）")
    best = max(rows, key=lambda r: r["total"])
    print(f"最好：{best['variant']}  {best['total']*100:+.2f}%  "
          f"({best['trades']} 笔)")


if __name__ == "__main__":
    main()