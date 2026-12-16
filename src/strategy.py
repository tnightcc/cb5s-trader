# -*- coding: utf-8 -*-
"""策略层：突破 + 爆量（主）、尾盘隔夜（次），以及板块强弱判断

突破的定义（和你说的“突破前面某一个高峰，不一定是最高峰”对齐）：
  1. 在最近 PIVOT_LOOKBACK 根 5 秒 K 里找“局部高点”——某根的高点比它前后
     各 PIVOT_LEG 根都高，且高出两侧低点至少 PIVOT_MIN_MOVE（0.15%），
     把插针、噪声过滤掉；
  2. 取最近 RESISTANCE_FROM 个局部高点里最高的那个当阻力，而不是取区间最高价。
     这样突破的是“最近真正压着价格的那个峰”，不是几个月前的老高点；
  3. 当根收盘价上穿阻力（前一根还在阻力下方）才算突破，避免横盘蹭线反复触发。

爆量的定义：
  当前 5 秒成交量 >= VOL_MULT × 前 VOL_MA_N 根均量（默认 3 倍）。
  倍数怎么定见 tools/calibrate.py 的实测结果。
"""
from dataclasses import dataclass

import config as C
from src.orderflow import tib


@dataclass
class Signal:
    code: str
    side: str            # BUY_BREAK / BUY_OVERNIGHT
    sec: int
    t: str
    price: float
    reason: str
    vol_ratio: float = 0.0
    resistance: float = 0.0


def sma(values, n):
    if len(values) < n or n <= 0:
        return None
    return sum(values[-n:]) / n


def in_window(hhmmss: str, windows) -> bool:
    for start, end in windows:
        if start <= hhmmss <= end:
            return True
    return False


def find_pivots(bars, leg: int, min_move: float):
    """返回 [(index, high)]，局部高点"""
    highs = [b.high for b in bars]
    lows = [b.low for b in bars]
    out = []
    for i in range(leg, len(bars) - leg):
        h = highs[i]
        if h < max(highs[i - leg:i + leg + 1]):
            continue
        around_low = min(lows[i - leg:i + leg + 1])
        if h <= 0 or (h - around_low) / h < min_move:
            continue
        out.append((i, h))
    return out


def resistance_level(bars):
    """最近几个局部高点里最高的那个；数据不足返回 None"""
    if len(bars) < C.PIVOT_LOOKBACK // 2:
        return None
    window = bars[-C.PIVOT_LOOKBACK:]
    pivots = find_pivots(window, C.PIVOT_LEG, C.PIVOT_MIN_MOVE)
    if not pivots:
        return None
    recent = pivots[-C.RESISTANCE_FROM:]
    return max(h for _, h in recent)


class Board:
    """板块强弱：等权涨幅 + 5 秒级均线"""

    def __init__(self, prev_close: dict):
        self.prev_close = {k: v for k, v in prev_close.items() if v}
        self.series = []      # [(sec, gain)]

    def gain(self, closes: dict) -> float:
        vals = []
        for code, price in closes.items():
            base = self.prev_close.get(code)
            if base and price:
                vals.append(price / base - 1.0)
        return sum(vals) / len(vals) if vals else 0.0

    def update(self, sec: int, closes: dict) -> float:
        g = self.gain(closes)
        self.series.append((sec, g))
        return g

    def breadth(self) -> float | None:
        return getattr(self, "_breadth", None)

    def set_breadth(self, b: float):
        self._breadth = b

    def ma(self, n: int = 20):
        if len(self.series) < n:
            return None
        return sum(g for _, g in self.series[-n:]) / n

    def strong(self) -> bool:
        if not self.series:
            return False
        g = self.series[-1][1]
        m = self.ma(20)
        if g < C.BOARD_MIN_GAIN:
            return False
        if m is not None and g < m - 0.001:
            return False
        if C.BOARD_USE_BREADTH:
            b = self.breadth()
            if b is not None and b < C.BOARD_BREADTH_MIN:
                return False
        return True


def breadth(closes: dict, prev_close: dict) -> float:
    """上涨家数占比：0~1"""
    n = up = 0
    for code, px in closes.items():
        base = prev_close.get(code)
        if not base or not px:
            continue
        n += 1
        if px > base:
            up += 1
    return up / n if n else 0.0


def vwap(bars) -> float | None:
    """当日均价线：成交额 / 成交张数（1 手 = 10 张）"""
    amt = sum(b.amt for b in bars)
    vol = sum(b.vol for b in bars) * 10
    return amt / vol if vol > 0 else None


def atr(bars, n: int = 20) -> float:
    """5 秒 ATR 近似：最近 n 根 (high-low) 的均值"""
    if len(bars) < n:
        return 0.0
    return sum(b.high - b.low for b in bars[-n:]) / n


def burst_ratio(bars, index):
    """当根对前 N 根均量，均量基数和成交额不足时不产生事件。"""
    if index < C.VOL_MA_N or bars[index].amt < C.MIN_BAR_AMOUNT:
        return None
    base = sum(b.vol for b in bars[index - C.VOL_MA_N:index]) / C.VOL_MA_N
    if base <= 0 or base < C.MIN_BASE_VOL:
        return None
    ratio = bars[index].vol / base
    return ratio if ratio >= C.VOL_MULT else None


def breakout_signal(code: str, bars: list, board: Board, fired_today: int) -> Signal | None:
    """策略 A：突破 + 爆量"""
    if fired_today >= C.MAX_SIGNALS_PER_DAY:
        return None
    if len(bars) < max(C.VOL_MA_N + 2, C.PIVOT_LOOKBACK // 2):
        return None

    bar = bars[-1]
    if not in_window(bar.t, C.TRADE_WINDOWS):
        return None
    if not (C.PRICE_MIN <= bar.close <= C.PRICE_MAX):
        return None
    ratio = burst_ratio(bars, len(bars) - 1)
    if ratio is None:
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

    prev = bars[-2]
    need = res * (1 + C.BREAK_BUFFER) + C.ATR_BUFFER_MULT * atr(bars)
    if not (prev.close <= need < bar.close):
        return None

    # 订单流：突破必须由主动买盘推动，不能是卖方砸出来的假量
    flow = tib(bars, C.TIB_WINDOW)
    if C.USE_TIB and flow is not None and flow < C.TIB_MIN:
        return None

    tag = f" 买盘{flow * 100:.0f}%" if flow is not None else ""
    return Signal(code=code, side="BUY_BREAK", sec=bar.sec, t=bar.t, price=bar.close,
                  reason=f"突破{res:.3f} 量比{ratio:.1f}x{tag}", vol_ratio=ratio,
                  resistance=res)


def overnight_candidates(bars_by_code: dict, board: Board) -> list:
    """策略 B：尾盘隔夜，按当日涨幅排序取前 N（次要策略，只做提醒）"""
    if not board.series or board.series[-1][1] < C.OVERNIGHT_BOARD_MIN_GAIN:
        return []
    ranked = []
    for code, bars in bars_by_code.items():
        if not bars:
            continue
        last = bars[-1]
        if not in_window(last.t, [C.OVERNIGHT_WINDOW]):
            continue
        if not (C.PRICE_MIN <= last.close <= C.PRICE_MAX):
            continue
        base = board.prev_close.get(code)
        if not base:
            continue
        ranked.append((last.close / base - 1, code, last))
    ranked.sort(reverse=True)
    return [Signal(code=c, side="BUY_OVERNIGHT", sec=b.sec, t=b.t, price=b.close,
                   reason=f"尾盘隔夜 当日涨{g * 100:+.2f}%")
            for g, c, b in ranked[:C.OVERNIGHT_MAX_POSITIONS]]



