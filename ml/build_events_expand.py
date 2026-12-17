# -*- coding: utf-8 -*-
"""扩容版事件数据集：放宽候选条件

相对原 build_events.py 的改动：
  · 标的池 = 48 只科技转债（ml/universe.py）
  · 候选条件放宽：
      - 量比门槛 3.0 → 1.5
      - 不要求板块 strong（只要求板块涨幅 ≥ -0.5%）
      - 不要求站上 VWAP（VWAP 只作为特征）
      - 价格区间 100~160 → 95~175
      - 单根成交额 5 万 → 3 万
      - 每只每日最多信号 3 → 6
      - 时间窗口略微放宽
  · 仍然要求"突破阻力位"（老师定义的核心）
  · 每个事件额外记录 strict_pass：是否满足原来那套严格条件
  · 正股特征、板块特征、20 根特征、标签方式完全沿用

用法：python ml/build_events_expand.py [天数]
"""
import os
import pickle
import sys
import warnings

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ML_LIBS = os.path.join(ROOT, "ml", "libs")
if ML_LIBS not in sys.path:
    sys.path.insert(0, ML_LIBS)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

warnings.filterwarnings("ignore")

import config as C  # noqa: E402
import settings as S  # noqa: E402
from ml.build_events import Stk, board_series, label_event  # noqa: E402
from ml.universe import CODES, STOCK_OF  # noqa: E402
from src.feed import hhmmss_to_sec, ticks_to_bars  # noqa: E402
from src.strategy import atr, in_window, resistance_level  # noqa: E402
from src.window20 import features as win_features  # noqa: E402

TICKS = os.path.join(ROOT, "data", "tdx")
STOCKS = os.path.join(ROOT, "data", "stock3s")
OUT = os.path.join(ROOT, "ml", "events_expand.csv")

# 放宽后的候选配置
CAND = dict(
    vol_mult=1.5,
    board_min=-0.005,
    require_board_strong=False,
    vwap_filter=False,
    price_lo=95.0,
    price_hi=175.0,
    min_amt=30000.0,
    max_signals=6,
    windows=[("09:35:00", "11:25:00"), ("13:00:00", "14:50:00")],
)


def seconds_windows(windows):
    return [(hhmmss_to_sec(a), hhmmss_to_sec(b)) for a, b in windows]


CAND_WIN = seconds_windows(CAND["windows"])
STRICT_WIN = seconds_windows(C.TRADE_WINDOWS)


def load_bars_stocks(ymd, codes):
    with open(os.path.join(TICKS, f"ticks_{ymd}.pkl"), "rb") as f:
        raw = pickle.load(f)
    bars = {c: ticks_to_bars(raw.get(c, []), S.BAR_SECONDS) for c in codes}
    bars = {c: b for c, b in bars.items() if len(b) > 30}
    stocks = {}
    p = os.path.join(STOCKS, f"stock_{ymd}.pkl")
    if os.path.exists(p):
        with open(p, "rb") as f:
            sr = pickle.load(f)
        for c, stk in STOCK_OF.items():
            if c in bars and stk in sr:
                stocks[c] = Stk(sr[stk])
    return bars, stocks


def main():
    n_days = int(sys.argv[1]) if len(sys.argv) > 1 else 9999
    files = sorted(f for f in os.listdir(TICKS) if f.startswith("ticks_"))
    files = files[-n_days:]
    # 这 4 只债的 3 秒逐笔存在两套价格交替的数据异常（如 33 与 176），先剔除
    BAD = {"118072", "118076", "118060", "123263", "118044", "123209"}
    codes = [c for c in CODES if c not in BAD]
    rows = []
    prev_close = None

    for k, fn in enumerate(files, 1):
        ymd = int(fn[6:14])
        bars_by_code, stocks = load_bars_stocks(ymd, codes)
        closes = {c: b[-1].close for c, b in bars_by_code.items() if b}
        if prev_close and closes:
            bstat = board_series(bars_by_code, prev_close)
            for c, bars in bars_by_code.items():
                n = len(bars)
                if n < max(C.VOL_MA_N + 2, C.PIVOT_LOOKBACK // 2):
                    continue
                close = np.array([b.close for b in bars], dtype=float)
                vol = np.array([b.vol for b in bars], dtype=float)
                amt = np.array([b.amt for b in bars], dtype=float)
                sec = np.array([b.sec for b in bars], dtype=int)
                prev = np.roll(close, 1)
                prev[0] = close[0]
                cs = np.concatenate(([0.0], np.cumsum(vol)))
                base = np.full(n, np.nan)
                base[C.VOL_MA_N:] = (cs[C.VOL_MA_N:n] - cs[0:n - C.VOL_MA_N]) / C.VOL_MA_N
                cuma = np.concatenate(([0.0], np.cumsum(amt)))
                cumv = np.concatenate(([0.0], np.cumsum(vol)))

                mask = (
                    (close >= CAND["price_lo"]) & (close <= CAND["price_hi"])
                    & (amt >= CAND["min_amt"])
                    & (base >= C.MIN_BASE_VOL)
                    & (vol >= CAND["vol_mult"] * base)
                    & (close > prev)
                )
                tm = np.zeros(n, dtype=bool)
                for a, b in CAND_WIN:
                    tm |= (sec >= a) & (sec <= b)
                mask &= tm
                mask[:max(C.VOL_MA_N + 2, C.PIVOT_LOOKBACK // 2)] = False
                cand_idx = np.where(mask)[0]

                fired = 0
                strict_fired = 0
                for idx in cand_idx:
                    if fired >= CAND["max_signals"]:
                        break
                    b = bars[idx]
                    bs = bstat.get(b.sec)
                    if bs is None or bs["gain"] < CAND["board_min"]:
                        continue
                    vw = cuma[idx] / (cumv[idx] * 10) if cumv[idx] > 0 else np.nan
                    if CAND.get("require_board_strong") and not bs["strong"]:
                        continue
                    if CAND.get("vwap_filter") and not (vw > 0 and b.close >= vw):
                        continue
                    res = resistance_level(bars[:idx + 1])
                    if res is None:
                        continue
                    atr_val = atr(bars[:idx + 1])
                    need = res * (1 + C.BREAK_BUFFER) + C.ATR_BUFFER_MULT * atr_val
                    if not (bars[idx - 1].close <= need < b.close):
                        continue
                    base_v = base[idx]
                    if base_v <= 0:
                        continue
                    ratio = b.vol / base_v
                    if ratio < CAND["vol_mult"]:
                        continue

                    fired += 1
                    # 是否也满足原严格条件（用于对照原策略）
                    strict = (
                        in_window(b.t, C.TRADE_WINDOWS)
                        and C.PRICE_MIN <= b.close <= C.PRICE_MAX
                        and b.amt >= C.MIN_BAR_AMOUNT
                        and ratio >= C.VOL_MULT
                        and bs["gain"] >= C.BOARD_MIN_GAIN
                        and bs["strong"]
                        and (not C.VWAP_FILTER or (vw > 0 and b.close >= vw))
                    )
                    strict_pass = bool(strict and strict_fired < C.MAX_SIGNALS_PER_DAY)
                    if strict_pass:
                        strict_fired += 1

                    w20 = win_features(bars[idx - 19:idx + 1])
                    lbl = label_event(bars, idx, b.close)
                    stk = stocks.get(c)
                    sf = dict(stk_chg=None, stk_vwap_dist=None, stk_mom60=None,
                              stk_hi20=None, stk_vol_ratio=None)
                    if stk is not None:
                        p = stk.at(b.sec)
                        v = stk.vwap(b.sec)
                        sf = dict(
                            stk_chg=stk.chg(b.sec),
                            stk_vwap_dist=(p / v - 1) if p and v else None,
                            stk_mom60=stk.ret(b.sec, 60),
                            stk_hi20=stk.hi_dist(b.sec, 20),
                            stk_vol_ratio=stk.vol_ratio(b.sec),
                        )
                    day_high = float(close[:idx + 1].max())
                    day_low = float(close[:idx + 1].min())
                    rows.append(dict(
                        date=ymd, code=c, idx=idx, t=b.t, sec=b.sec,
                        entry=b.close,
                        slope=w20["slope"], r2=w20["r2"], slope_acc=w20["slope_acc"],
                        pos=w20["pos"], rng=w20["rng"],
                        vol_ratio20=w20["vol_ratio"], up_ratio=w20["up_ratio"],
                        pv_corr=w20["pv_corr"],
                        bar_ret=b.close / bars[idx - 1].close - 1,
                        vol_ratio_bar=ratio,
                        vwap_dist=(b.close / vw - 1) if vw and vw == vw else None,
                        res_dist=b.close / res - 1,
                        atr_pct=atr_val / b.close * 100,
                        amt=b.amt,
                        minute=b.sec / 60.0,
                        is_morning=1 if b.sec < 7200 else 0,
                        is_open30=1 if b.sec < 1800 else 0,
                        day_ret=b.close / bars[0].open - 1,
                        day_range=(day_high - day_low) / bars[0].open * 100,
                        board_gain=bs["gain"], board_breadth=bs["breadth"],
                        board_ma20_gap=(bs["gain"] - bs["ma20"]) if bs["ma20"] else None,
                        board_strong=1 if bs["strong"] else 0,
                        strict_pass=1 if strict_pass else 0,
                        **sf,
                        pnl_pct=lbl["pnl_pct"], net_pnl=lbl["net_pnl"],
                        win=1 if lbl["net_pnl"] > 0 else 0,
                        exit_reason=lbl["exit_reason"], hold_bars=lbl["hold_bars"],
                        max_favorable=lbl["max_favorable"],
                    ))
        prev_close = closes
        if k % 20 == 0 or k == len(files):
            print(f"  [{k}/{len(files)}] {ymd} 累计事件 {len(rows)}", flush=True)

    df = pd.DataFrame(rows)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    df.to_csv(OUT, index=False, encoding="utf-8-sig")
    print(f"\n事件数 {len(df)} -> {OUT}")
    if len(df):
        print("strict_pass 占比:", round(df["strict_pass"].mean() * 100, 1), "%")
        print(df["exit_reason"].value_counts().to_string())
        print(f"胜率 {df['win'].mean()*100:.1f}%  平均净收益 {df['net_pnl'].mean()*100:+.3f}%")


if __name__ == "__main__":
    main()


