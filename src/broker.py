# -*- coding: utf-8 -*-
"""执行层：券商接口抽象

- PaperBroker：纸面撮合，立即成交，带滑点和佣金。默认用它，安全、可回放。
- QMTBroker：迅投 QMT / 券商量化客户端。**需要券商开通量化权限**，
  没有权限时会在 connect() 处直接报错并给出说明。

换券商只需要实现 Broker 的三个方法，策略和风控代码不用动。
"""
import itertools
import time
from dataclasses import dataclass, field

import settings as S


def fill_price(price: float, side: str) -> float:
    factor = 1 + S.SLIPPAGE if side == "BUY" else 1 - S.SLIPPAGE
    return round(price * factor, 3)


def commission(amount: float) -> float:
    return round(max(amount * S.COMMISSION_RATE, S.MIN_COMMISSION), 2)


def order_quantity(price: float, budget: float) -> int:
    return int(budget / (price * S.LOT_SIZE)) * S.LOT_SIZE


def net_return(entry_px: float, exit_px: float, qty: int) -> float:
    """输入为已计滑点的成交价。收益分母含买入佣金。"""
    cost = entry_px * qty
    sale = exit_px * qty
    return (sale - commission(sale)) / (cost + commission(cost)) - 1


@dataclass
class Order:
    code: str
    side: str           # BUY / SELL
    price: float
    qty: int            # 张
    reason: str = ""
    oid: int = 0
    status: str = "NEW"     # NEW / FILLED / REJECTED
    filled_price: float = 0.0
    filled_qty: int = 0
    fee: float = 0.0
    ts: float = field(default_factory=time.time)


class Broker:
    """执行层接口：三个方法 + 账户查询"""

    def connect(self):
        raise NotImplementedError

    def place(self, order: Order) -> Order:
        raise NotImplementedError

    def cash(self) -> float:
        raise NotImplementedError

    def positions(self) -> dict:
        raise NotImplementedError

    def equity(self, marks: dict) -> float:
        raise NotImplementedError

    def close(self):
        pass


class PaperBroker(Broker):
    """纸面撮合：按给定价格 ± 滑点立即成交，扣佣金"""

    def __init__(self, cash: float = None):
        self._cash = float(cash if cash is not None else S.INIT_CASH)
        self._pos = {}          # code -> dict(qty, cost)
        self._ids = itertools.count(1)
        self.realized = 0.0

    def connect(self):
        return True

    def place(self, order: Order) -> Order:
        order.oid = next(self._ids)
        px = fill_price(order.price, order.side)
        amount = px * order.qty
        fee = commission(amount)

        if order.side == "BUY":
            if amount + fee > self._cash:
                order.status = "REJECTED"
                order.reason += " 资金不足"
                return order
            self._cash -= amount + fee
            p = self._pos.setdefault(order.code, dict(qty=0, cost=0.0))
            p["cost"] = (p["cost"] * p["qty"] + amount + fee) / (p["qty"] + order.qty)
            p["qty"] += order.qty
        else:
            p = self._pos.get(order.code)
            if not p or p["qty"] < order.qty:
                order.status = "REJECTED"
                order.reason += " 持仓不足"
                return order
            self._cash += amount - fee
            self.realized += (px - p["cost"]) * order.qty - fee
            p["qty"] -= order.qty
            if p["qty"] == 0:
                self._pos.pop(order.code, None)

        order.status = "FILLED"
        order.filled_price = round(px, 3)
        order.filled_qty = order.qty
        order.fee = round(fee, 2)
        return order

    def cash(self) -> float:
        return self._cash

    def positions(self) -> dict:
        return {k: dict(v) for k, v in self._pos.items()}

    def equity(self, marks: dict) -> float:
        total = self._cash
        for code, p in self._pos.items():
            total += p["qty"] * marks.get(code, p["cost"])
        return total


class QMTBroker(Broker):
    """迅投 QMT 适配器（骨架）

    开通条件（各家券商略有差异）：
      1. 券商开通"量化交易权限"，通常要求资产 50 万以上 + 临柜/线上签署风险协议；
      2. 安装券商的 QMT 客户端（miniQMT），启动时勾选"极简模式"；
      3. pip install xtquant（一般随客户端提供，在安装目录下）。

    对接步骤：
      from xtquant.xttrader import XtQuantTrader
      from xtquant.xttype import StockAccount
      trader = XtQuantTrader(path, session_id)
      trader.start(); trader.connect()
      acc = StockAccount(account_id)
      trader.subscribe(acc)
      # 下单：trader.order_stock(acc, code, order_type, volume, price_type, price)
      # 可转债：order_type = xtconstant.STOCK_BUY / STOCK_SELL，volume 单位"张"
    """

    def __init__(self, account_id: str = "", qmt_path: str = ""):
        self.account_id = account_id
        self.qmt_path = qmt_path

    def connect(self):
        try:
            import xtquant  # noqa: F401
        except ImportError:
            raise RuntimeError(
                "未检测到 xtquant。要实盘自动下单，需要：\n"
                "  1) 向你的券商申请开通『量化交易权限』（多数要求资产 50 万+）；\n"
                "  2) 安装券商的 miniQMT 客户端并启动极简模式；\n"
                "  3) 把客户端自带的 xtquant 装进 Python 环境；\n"
                "  4) 在 sysconfig.py 把 BROKER 改成 'qmt'，填 account_id 和 qmt_path。\n"
                "在此之前请用 paper 模式（默认），它不影响策略验证。"
            )
        raise NotImplementedError(
            "QMT 下单代码需要按你券商的实际账户参数补全：order_stock 的参数、"
            "委托回报订阅、撤单逻辑。把账户类型告诉我，我可以补这一层。"
        )

    def place(self, order: Order) -> Order:
        raise NotImplementedError

    def cash(self) -> float:
        raise NotImplementedError

    def positions(self) -> dict:
        raise NotImplementedError

    def equity(self, marks: dict) -> float:
        raise NotImplementedError


def make_broker():
    if S.BROKER == "paper":
        return PaperBroker()
    if S.BROKER == "qmt":
        return QMTBroker()
    raise ValueError(f"未知 BROKER: {S.BROKER}")

