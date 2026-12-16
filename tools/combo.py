# -*- coding: utf-8 -*-
"""组合搜索：在"正股确认"基础上，叠加板块门槛、突破幅度、时段、买点

所有参数都来自 config，避免另立一套。
用法：python tools/combo.py 120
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

import csv  # noqa: E402

STOCK_OF = {}
for _r in csv.DictReader(open(os.path.join(ROOT, "..", "data", "cb_all.csv"),
                              encoding="utf-8-sig")):
    if _r.get("code") in S.WATCH_CODES and _r.get("stock_code"):
        STOCK_OF[_r["code"]] = _r["stock_code"]


class Stk:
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


def load_days(n_days):
    files = sorted(f for f in os.listdir(CACHE_CB) if f.startswith("ticks_"))[-n_days:]
    out, prev_close = [], None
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


# ---------------------------------------------------------------- 信号
def make_signal(cfg):
    def signal(code, bars, board, fired, stk):
        if fired >= C.MAX_SIGNALS_PER_DAY:
            return None
        if len(bars) < max(C.VOL_MA_N + 2, C.PIVOT_LOOKBACK // 2):
            return None
        bar = bars[-1]
        if not in_window(bar.t, cfg.get("windows") or C.TRADE_WINDOWS):
            return None
        if not (C.PRICE_MIN <= bar.close <= C.PRICE_MAX):
            return None
        if bar.amt < C.MIN_BAR_AMOUNT:
            return None

        bg = board.series[-1][1] if board.series else 0.0
        if bg < cfg.get("board_min", C.BOARD_MIN_GAIN):
            return None
        if not cfg.get("skip_board_ma") and not board.strong():
            return None

        if C.VWAP_FILTER:
            vw = vwap(bars)
            if vw is None or bar.close < vw:
                return None

        res = resistance_level(bars)
        if res is None:
            return None
        need = res * (1 + cfg.get("break_buf", C.BREAK_BUFFER)) + \
            C.ATR_BUFFER_MULT * atr(bars)
        if not (bars[-2].close <= need < bar.close):
            return None

        vols = [b.vol for b in bars[-(C.VOL_MA_N + 1):-1]]
        base = sum(vols) / len(vols) if vols else 0.0
        if base < C.MIN_BASE_VOL:
            return None
        if bar.vol / base < cfg.get("vol_mult", C.VOL_MULT):
            return None

        # 正股确认
        sc = cfg.get("stock_chg")
        if sc is not None:
            if stk is None:
                return None
            ch = stk.chg(bar.sec)
            if ch is None or ch < sc:
                return None
        if cfg.get("stock_vwap"):
            if stk is None:
                return None
            p, v = stk.at(bar.sec), stk.vwap(bar.sec)
            if p is None or v is None or p < v:
                return None

        return dict(code=code, side="BUY_BREAK", sec=bar.sec, t=bar.t,
                    price=bar.close, reason="combo")
    return signal


def run(days, cfg):
    sig_fn = make_signal(cfg)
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
                sig = sig_fn(c, seen[c], board, fired[c], stk_map.get(c))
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
    return dict(trades=trades, total=total,
                win=wins / trades if trades else 0,
                per_day=per_day)


def main():
    n_days = int(sys.argv[1]) if len(sys.argv) > 1 else 120
    days = load_days(n_days)
    print(f"样本：{len(days)} 天（{days[0][0]} ~ {days[-1][0]}）\n")

    configs = [
        ("基线", dict()),
        ("正股1%", dict(stock_chg=0.01)),
        ("正股0.5%", dict(stock_chg=0.005)),
        ("正股1.5%", dict(stock_chg=0.015)),
        ("正股2%", dict(stock_chg=0.02)),
        ("正股1%+板块0.3", dict(stock_chg=0.01, board_min=0.003)),
        ("正股1%+板块0.5", dict(stock_chg=0.01, board_min=0.005)),
        ("正股1%+突破0.3%", dict(stock_chg=0.01, break_buf=0.003)),
        ("正股1%+早盘", dict(stock_chg=0.01,
                          windows=[("09:35:00", "10:30:00")])),
        ("正股1%+VWAP", dict(stock_chg=0.01, stock_vwap=True)),
        ("正股1%+板块0.3+突破0.3", dict(stock_chg=0.01, board_min=0.003,
                                  break_buf=0.003)),
        ("正股1%+板块0.5+突破0.3", dict(stock_chg=0.01, board_min=0.005,
                                  break_buf=0.003)),
    ]

    print(f"{'配置':<24}{'笔数':>6}{'胜率':>7}{'累计':>10}{'每笔':>9}{'盈利天':>9}")
    rows = []
    for name, cfg in configs:
        r = run(days, cfg)
        per = r["total"] / r["trades"] * 100 if r["trades"] else 0
        wd = sum(1 for x in r["per_day"] if x > 0)
        rows.append((name, r["trades"], r["win"], r["total"], per, wd))
        print(f"{name:<24}{r['trades']:>6}{r['win']*100:>6.0f}%"
              f"{r['total']*100:>+9.2f}%{per:>+8.3f}%{wd:>6}/{len(days)}")

    print("\n基准：随机入场均值 +1.11%（5%~95%: -22.7% ~ +24.8%）")
    best = max(rows, key=lambda r: r[3])
    print(f"最好：{best[0]}  {best[3]*100:+.2f}%（{best[1]} 笔）")


if __name__ == "__main__":
    main()