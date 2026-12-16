# -*- coding: utf-8 -*-
"""为"突破+爆量"信号构建 ML 事件数据集（meta-labeling）

每个事件 = 一次突破候选信号（与基线同一套条件），并记录：
  · 信号时刻的 20 根 K 线特征 / 正股特征 / 板块特征 / 时间特征
  · 该信号按基线出场规则走完后的结果（标签）

关键原则：特征只用信号时刻及之前的信息；标签才用未来。
"""
import os
import pickle
import sys
import warnings

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, ROOT)

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

warnings.filterwarnings("ignore")

import config as C  # noqa: E402
import settings as S  # noqa: E402
from src.feed import ticks_to_bars  # noqa: E402
from src.feat20 import bars_features  # noqa: E402
from src.strategy import (Board, atr, breadth, in_window,  # noqa: E402
                          resistance_level, vwap)
from src.window20 import features as win_features  # noqa: E402

CACHE_TICKS = os.path.join(ROOT, "data", "tdx")
CACHE_STK = os.path.join(ROOT, "data", "stock3s")
DATA_CSV = os.path.join(ROOT, "..", "data", "cb_all.csv")
OUT = os.path.join(ROOT, "ml", "events.csv")
STOCK_OF = {}


def load_stock_map():
    import csv
    m = {}
    for r in csv.DictReader(open(DATA_CSV, encoding="utf-8-sig")):
        if r.get("code") in S.WATCH_CODES and r.get("stock_code"):
            m[r["code"]] = r["stock_code"]
    return m


class Stk:
    """正股 3 秒序列 + 常用查询（与 tools/combo.py 同口径）"""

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

    def chg(self, sec):
        p = self.at(sec)
        if p is None or not self.prev:
            return None
        return p / self.prev - 1

    def ret(self, sec, lookback_sec):
        p, q = self.at(sec), self.at(sec - lookback_sec)
        if p is None or q is None or q <= 0:
            return None
        return p / q - 1

    def hi_dist(self, sec, n_bars=20):
        i = self.idx(sec)
        if i is None or i < n_bars:
            return None
        h = max(self.close[i - n_bars + 1:i + 1])
        p = self.close[i]
        return p / h - 1 if h > 0 else None

    def vol_ratio(self, sec, short=5, long=20):
        i = self.idx(sec)
        if i is None or i < long:
            return None
        vs = self.close  # placeholder
        short_m = sum(self.vol[i - short + 1:i + 1]) / short
        long_m = sum(self.vol[i - long + 1:i + 1]) / long
        return short_m / long_m if long_m > 0 else None


def load_day(ymd: int, codes):
    with open(os.path.join(CACHE_TICKS, f"ticks_{ymd}.pkl"), "rb") as f:
        raw = pickle.load(f)
    bars = {c: ticks_to_bars(raw.get(c, []), S.BAR_SECONDS) for c in codes}
    bars = {c: b for c, b in bars.items() if len(b) > 30}
    p = os.path.join(CACHE_STK, f"stock_{ymd}.pkl")
    stocks = {}
    if os.path.exists(p):
        with open(p, "rb") as f:
            sr = pickle.load(f)
        stocks = {c: Stk(sr[s]) for c, s in STOCK_OF.items() if s in sr}
    return bars, stocks


def board_series(bars_by_code, prev_close):
    """每个 sec 的板块状态"""
    by_sec = {}
    for c, bs in bars_by_code.items():
        for b in bs:
            by_sec.setdefault(b.sec, []).append((c, b))
    board = Board(prev_close)
    last_close = {}
    out = {}
    for sec in sorted(by_sec):
        for c, b in by_sec[sec]:
            last_close[c] = b.close
        board.update(sec, last_close)
        board.set_breadth(breadth(last_close, prev_close))
        out[sec] = dict(gain=board.series[-1][1], breadth=board.breadth(),
                        strong=board.strong(), ma20=board.ma(20))
    return out


def label_event(bars, idx, entry_price):
    """按 PaperPortfolio 同一套出场规则模拟未来，返回标签"""
    entry = entry_price * (1 + S.SLIPPAGE)
    target = entry * (1 + S.TAKE_PROFIT)
    stop = entry * (1 + S.STOP_LOSS)
    peak = entry
    end = min(len(bars), idx + 1 + S.MAX_HOLD_BARS)
    exit_px, reason, exit_idx = None, "收盘/超时", len(bars) - 1
    for j in range(idx + 1, end):
        x = bars[j].close
        peak = max(peak, x)
        if x >= target:
            exit_px, reason, exit_idx = x, "止盈", j
            break
        if x <= stop:
            exit_px, reason, exit_idx = x, "止损", j
            break
        if S.USE_TRAILING and peak >= entry * (1 + S.TRAIL_ARM) \
                and x <= peak * (1 - S.TRAIL_DRAWDOWN):
            exit_px, reason, exit_idx = x, "移动止盈", j
            break
    if exit_px is None:
        exit_idx = end - 1
        exit_px = bars[exit_idx].close if exit_idx > idx else entry_price
    exit_exec = exit_px * (1 - S.SLIPPAGE)
    pnl = exit_exec / entry - 1
    return dict(exit_idx=exit_idx, exit_price=exit_px, exit_reason=reason,
                pnl_pct=pnl, net_pnl=pnl - 2 * S.COMMISSION_RATE,
                hold_bars=exit_idx - idx,
                max_favorable=peak / entry - 1)


def gen_day(ymd, prev_close, codes, rows_out):
    bars_by_code, stocks = load_day(ymd, codes)
    if not bars_by_code:
        return 0
    bstat = board_series(bars_by_code, prev_close)
    feats = {c: bars_features(b) for c, b in bars_by_code.items()}
    fired = {c: 0 for c in bars_by_code}
    any_close = next(iter(bars_by_code.values()))[0].close if bars_by_code else 0

    # 事件候选筛查
    for c, bars in bars_by_code.items():
        f = feats.get(c)
        if f is None:
            continue
        vols = np.array([b.vol for b in bars], dtype=float)
        closes = np.array([b.close for b in bars], dtype=float)
        opens = bars[0].open
        day_high = -1e18
        day_low = 1e18
        n = len(bars)
        for idx in range(max(C.VOL_MA_N + 2, C.PIVOT_LOOKBACK // 2), n):
            b = bars[idx]
            day_high = max(day_high, b.close)
            day_low = min(day_low, b.close)
            if fired.get(c, 0) >= C.MAX_SIGNALS_PER_DAY:
                break
            if not in_window(b.t, C.TRADE_WINDOWS):
                continue
            if not (C.PRICE_MIN <= b.close <= C.PRICE_MAX):
                continue
            if b.amt < C.MIN_BAR_AMOUNT:
                continue
            if b.close <= bars[idx - 1].close:
                continue
            base = float(vols[idx - C.VOL_MA_N:idx].mean())
            if base < C.MIN_BASE_VOL:
                continue
            ratio = b.vol / base
            if ratio < C.VOL_MULT:
                continue
            bs = bstat.get(b.sec)
            if bs is None or bs["gain"] < C.BOARD_MIN_GAIN or not bs["strong"]:
                continue
            if C.VWAP_FILTER:
                vw = vwap(bars[:idx + 1])
                if vw is None or b.close < vw:
                    continue
            res = resistance_level(bars[:idx + 1])
            if res is None:
                continue
            need = res * (1 + C.BREAK_BUFFER) + C.ATR_BUFFER_MULT * atr(bars[:idx + 1])
            if not (bars[idx - 1].close <= need < b.close):
                continue

            # ---- 特征 ----
            w20 = win_features(bars[idx - 19:idx + 1])
            vw = vwap(bars[:idx + 1])
            lbl = label_event(bars, idx, b.close)
            stk = stocks.get(c)
            sf = {}
            if stk is not None:
                sf = dict(
                    stk_chg=stk.chg(b.sec),
                    stk_vwap_dist=(stk.at(b.sec) / stk.vwap(b.sec) - 1)
                    if stk.at(b.sec) and stk.vwap(b.sec) else None,
                    stk_mom60=stk.ret(b.sec, 60),
                    stk_hi20=stk.hi_dist(b.sec, 20),
                    stk_vol_ratio=stk.vol_ratio(b.sec),
                )
            else:
                sf = dict(stk_chg=None, stk_vwap_dist=None, stk_mom60=None,
                          stk_hi20=None, stk_vol_ratio=None)

            row = dict(
                date=ymd, code=c, idx=idx, t=b.t, sec=b.sec,
                entry=b.close,
                # 20 根特征
                slope=w20["slope"], r2=w20["r2"], slope_acc=w20["slope_acc"],
                pos=w20["pos"], rng=w20["rng"], vol_ratio20=w20["vol_ratio"],
                up_ratio=w20["up_ratio"], pv_corr=w20["pv_corr"],
                # 当前 bar
                bar_ret=b.close / bars[idx - 1].close - 1,
                vol_ratio_bar=ratio,
                vwap_dist=(b.close / vw - 1) if vw else None,
                res_dist=(b.close / res - 1) if res else None,
                atr_pct=(atr(bars[:idx + 1]) / b.close * 100) if b.close else None,
                amt=b.amt,
                # 时间
                minute=b.sec / 60.0,
                is_morning=1 if b.sec < 7200 else 0,
                is_open30=1 if b.sec < 1800 else 0,
                # 当日
                day_ret=b.close / opens - 1 if opens else None,
                day_range=(day_high - day_low) / opens * 100 if opens else None,
                # 板块
                board_gain=bs["gain"], board_breadth=bs["breadth"],
                board_ma20_gap=(bs["gain"] - bs["ma20"]) if bs["ma20"] else None,
                board_strong=1 if bs["strong"] else 0,
                # 正股
                **sf,
                # 标签
                pnl_pct=lbl["pnl_pct"], net_pnl=lbl["net_pnl"],
                win=1 if lbl["net_pnl"] > 0 else 0,
                exit_reason=lbl["exit_reason"], hold_bars=lbl["hold_bars"],
                max_favorable=lbl["max_favorable"],
            )
            # 去掉 numpy 标量类型隐患
            rows_out.append(row)
            fired[c] = fired.get(c, 0) + 1
    return len(bars_by_code)


def main():
    global STOCK_OF
    n_days = int(sys.argv[1]) if len(sys.argv) > 1 else 9999
    STOCK_OF = load_stock_map()
    files = sorted(f for f in os.listdir(CACHE_TICKS) if f.startswith("ticks_"))
    files = files[-n_days:]
    codes = list(S.WATCH_CODES)
    rows = []
    prev_close = None
    for k, fn in enumerate(files, 1):
        ymd = int(fn[6:14])
        bars, _ = load_day(ymd, codes)
        closes = {c: b[-1].close for c, b in bars.items() if b}
        if prev_close and closes:
            gen_day(ymd, prev_close, codes, rows)
        prev_close = closes
        if k % 20 == 0 or k == len(files):
            print(f"  [{k}/{len(files)}] {ymd}  累计事件 {len(rows)}")

    df = pd.DataFrame(rows)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    df.to_csv(OUT, index=False, encoding="utf-8-sig")
    print(f"\n事件数 {len(df)}  ->  {OUT}")
    if len(df):
        print(df[["date", "code", "entry", "pnl_pct", "net_pnl", "win",
                  "exit_reason"]].head(5).to_string(index=False))
        print("\n标签分布：")
        print(df["exit_reason"].value_counts())
        print(f"胜率 {df['win'].mean()*100:.1f}%   "
              f"每笔均值 {df['net_pnl'].mean()*100:+.3f}%   "
              f"总收益 {df['net_pnl'].sum()*100:+.1f}%")


if __name__ == "__main__":
    main()