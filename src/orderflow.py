# -*- coding: utf-8 -*-
"""订单流特征

现有系统只用"价格 + 成交量"，把逐笔里的买卖方向浪费了。这里补三类特征：

1. 成交方向不平衡 TIB（Trade Imbalance）
       近 N 根 3 秒 K 的 主动买成交额 / (主动买 + 主动卖)
   > 0.5 表示买方主动。回测、实盘都能算（只要逐笔带方向）。

2. 大单净流入 LNF（Large-order Net Flow）
       单笔成交额超过阈值（默认 20 万）的主动买 - 主动卖
   转债盘口薄，大单往往代表方向。

3. 盘口不平衡 OBI（Order Book Imbalance）
       (买五档总量 - 卖五档总量) / (买 + 卖)
   需要五档快照，只有实盘能算，回测没有历史盘口，所以只用于实盘观察/记录。

关键取舍：能用 OBI 是好事，但它**没法回测**（历史五档拿不到），
所以策略的硬性过滤只用 TIB/LNF，OBI 先记录、验证有效后再考虑上。
"""
from dataclasses import dataclass

DEFAULT_LARGE_AMT = 200_000.0   # 大单门槛：20 万元


def tib(bars: list, n: int = 10) -> float | None:
    """成交方向不平衡：最近 n 根 K 线的主动买占比"""
    if not bars or len(bars) < 1:
        return None
    window = bars[-n:] if n > 0 else bars
    buy = sum(getattr(b, "buy_amt", 0.0) for b in window)
    sell = sum(getattr(b, "sell_amt", 0.0) for b in window)
    total = buy + sell
    if total <= 0:
        return None
    return buy / total


def large_net_flow(ticks: list, min_amt: float = DEFAULT_LARGE_AMT) -> float:
    """大单净流入（元）：主动买大单 - 主动卖大单"""
    net = 0.0
    for t in ticks:
        if t.amt < min_amt:
            continue
        if t.side == "B":
            net += t.amt
        elif t.side == "S":
            net -= t.amt
    return net


def obi(quote: dict, levels: int = 5) -> float | None:
    """盘口不平衡：(买量 - 卖量) / (买量 + 卖量)，取前 levels 档"""
    bid = quote.get("bid") or []
    ask = quote.get("ask") or []
    if not bid and not ask:
        return None
    b = sum(v for _, v in bid[:levels])
    a = sum(v for _, v in ask[:levels])
    if b + a <= 0:
        return None
    return (b - a) / (b + a)


def spread(quote: dict) -> float | None:
    """相对价差（%），衡量流动性成本"""
    b1, a1 = quote.get("bid1") or 0, quote.get("ask1") or 0
    if not b1 or not a1 or b1 <= 0:
        return None
    return (a1 - b1) / b1 * 100


@dataclass
class FlowSnapshot:
    """一根 K 线收盘时的订单流状态"""
    tib10: float | None = None     # 最近 10 根（30 秒）主动买占比
    tib3: float | None = None      # 最近 3 根（9 秒）
    obi: float | None = None       # 盘口不平衡（仅实盘）
    spread_pct: float | None = None


def snapshot(bars: list, quote: dict | None = None) -> FlowSnapshot:
    return FlowSnapshot(tib10=tib(bars, 10), tib3=tib(bars, 3),
                        obi=obi(quote) if quote else None,
                        spread_pct=spread(quote) if quote else None)