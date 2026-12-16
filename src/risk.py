# -*- coding: utf-8 -*-
"""风控层

两个东西：
- PaperPortfolio：回测用的轻量账本（tools/calibrate.py 仍在用，保留）
- RiskManager：自动化系统用的事前风控 + 事中监控 + 事后记录
    * 开仓前：日内亏损熔断、持仓数上限、单只仓位上限、下单频率限制、时段限制
    * 持仓中：+3% 止盈 / -2% 止损 / 30 分钟超时
    * 平仓后：写库、算盈亏、进冷却
"""
import csv
import time
from collections import deque
from dataclasses import dataclass

import settings as S
from src.broker import Order, fill_price, net_return, order_quantity


# ---------------------------------------------------------------- 回测账本
@dataclass
class Position:
    code: str
    side: str
    entry: float
    entry_sec: int
    entry_t: str
    bars_held: int = 0
    peak: float = 0.0
    qty: int = 1

    def target(self):
        return self.entry * (1 + S.TAKE_PROFIT)

    def stop(self):
        return self.entry * (1 + S.STOP_LOSS)

    def pnl(self, price):
        return net_return(self.entry, price, self.qty)


@dataclass
class Trade:
    code: str
    side: str
    entry_t: str
    entry_px: float
    exit_t: str
    exit_px: float
    pnl_pct: float
    reason: str
    hold_bars: int


class PaperPortfolio:
    """回测用：不接券商，按收盘价成交，带滑点"""

    def __init__(self, log_dir: str = S.LOG_DIR):
        self.positions: dict[str, Position] = {}
        self.trades: list[Trade] = []
        self.cooldown: dict[str, int] = {}
        self.log_dir = log_dir

    def can_open(self) -> bool:
        return len(self.positions) < S.MAX_POSITIONS

    def buy(self, sig, price: float):
        px = fill_price(price, "BUY")
        qty = max(S.LOT_SIZE, order_quantity(price, S.ORDER_AMOUNT))
        self.positions[sig.code] = Position(code=sig.code, side=sig.side, entry=px,
                                            entry_sec=sig.sec, entry_t=sig.t, peak=px, qty=qty)
        return self.positions[sig.code]

    def on_bar(self, code: str, bar):
        pos = self.positions.get(code)
        if not pos:
            return None
        pos.bars_held += 1
        if bar.vol <= 0:
            return None
        pos.peak = max(pos.peak, bar.high)
        px = bar.close
        if px >= pos.target():
            return self.close(code, bar, px, "止盈+3%")
        if px <= pos.stop():
            return self.close(code, bar, px, "止损-2%")
        # 移动止盈：先有浮盈，再从最高点回撤
        if S.USE_TRAILING and pos.peak >= pos.entry * (1 + S.TRAIL_ARM):
            if px <= pos.peak * (1 - S.TRAIL_DRAWDOWN):
                return self.close(code, bar, px, "移动止盈")
        if pos.bars_held >= S.MAX_HOLD_BARS:
            return self.close(code, bar, px, "超时平仓")
        return None

    def close(self, code: str, bar, price: float, reason: str, *, stopped=None) -> str:
        pos = self.positions.pop(code)
        px = fill_price(price, "SELL")
        trade = Trade(code=code, side=pos.side, entry_t=pos.entry_t, entry_px=pos.entry,
                      exit_t=bar.t, exit_px=px, pnl_pct=pos.pnl(px),
                      reason=reason, hold_bars=pos.bars_held)
        self.trades.append(trade)
        if stopped is None:
            stopped = "止损" in reason
        if stopped:
            self.cooldown[code] = bar.sec + S.COOLDOWN_MINUTES * 60
        return reason

    def summary(self) -> dict:
        n = len(self.trades)
        if not n:
            return dict(trades=0, win_rate=0.0, avg=0.0, total=0.0, open=len(self.positions))
        wins = [t for t in self.trades if t.pnl_pct > 0]
        return dict(trades=n, win_rate=len(wins) / n,
                    avg=sum(t.pnl_pct for t in self.trades) / n,
                    total=sum(t.pnl_pct for t in self.trades),
                    open=len(self.positions))

    def dump_csv(self, path: str):
        if not self.trades:
            return
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["代码", "方向", "买入时间", "买入价", "卖出时间", "卖出价",
                        "收益率%", "平仓原因", "持有K线数"])
            for t in self.trades:
                w.writerow([t.code, t.side, t.entry_t, f"{t.entry_px:.3f}", t.exit_t,
                            f"{t.exit_px:.3f}", f"{t.pnl_pct * 100:.2f}", t.reason, t.hold_bars])


# ---------------------------------------------------------------- 实盘风控
@dataclass
class LivePosition:
    code: str
    qty: int
    entry_px: float
    entry_ts: float
    entry_t: str
    bars: int = 0
    peak: float = 0.0
    reason: str = ""
    entry_fee: float = 0.0

    def target(self):
        return self.entry_px * (1 + S.TAKE_PROFIT)

    def stop(self):
        return self.entry_px * (1 + S.STOP_LOSS)


class RiskManager:
    def __init__(self, broker, store=None, monitor=None):
        self.broker = broker
        self.store = store
        self.mon = monitor
        self.pos: dict[str, LivePosition] = {}
        self.day = time.strftime("%Y-%m-%d")
        self.day_start_equity = None
        self.halted = False
        self._order_ts = deque(maxlen=50)
        self.cooldown: dict[str, float] = {}
        self.now = time.time()      # 事件时钟：回放时用 K 线时间，实盘用墙钟

    # ---------------- 账户
    def equity(self, marks):
        return self.broker.equity(marks)

    def daily_pnl_pct(self, marks):
        eq = self.equity(marks)
        if not self.day_start_equity:
            return 0.0
        return eq / self.day_start_equity - 1

    def roll_day(self, marks):
        today = time.strftime("%Y-%m-%d")
        if today != self.day:
            self.day = today
            self.day_start_equity = self.equity(marks)
            self.halted = False
            self._order_ts.clear()

    # ---------------- 开仓前检查
    def can_enter(self, marks, hhmmss: str):
        if self.halted:
            return False, "已熔断"
        if len(self.pos) >= S.MAX_POSITIONS:
            return False, "持仓已满"
        if hhmmss >= S.ENTRY_CUTOFF:
            return False, "临近收盘不再开仓"
        if self.daily_pnl_pct(marks) <= S.MAX_DAILY_LOSS_PCT:
            self.halted = True
            return False, "当日亏损超限，停止开仓"
        now = self.now
        recent = [t for t in self._order_ts if now - t < 60]
        if len(recent) >= S.MAX_ORDERS_PER_MIN:
            return False, "下单频率超限"
        if self._order_ts and now - self._order_ts[-1] < S.MIN_ORDER_INTERVAL:
            return False, "下单间隔过短"
        return True, ""

    def size_for(self, price: float, marks) -> int:
        eq = self.equity(marks)
        budget = min(S.ORDER_AMOUNT, eq * S.MAX_POSITION_PCT)
        return order_quantity(price, budget)

    # ---------------- 交易
    def enter(self, sig, marks):
        ok, why = self.can_enter(marks, sig.t)
        if not ok:
            self._warn(f"跳过 {sig.code}: {why}")
            return None
        qty = self.size_for(sig.price, marks)
        if not qty:
            self._warn(f"跳过 {sig.code}: 预算不足一手")
            return None
        order = Order(code=sig.code, side="BUY", price=sig.price, qty=qty,
                      reason=sig.reason, ts=self.now)
        res = self.broker.place(order)
        self._order_ts.append(self.now)
        if self.store:
            self.store.log_order(res)
        if res.status != "FILLED":
            self._warn(f"买入被拒 {sig.code}: {res.reason}")
            return None
        self.pos[sig.code] = LivePosition(code=sig.code, qty=res.filled_qty,
                                          entry_px=res.filled_price, entry_ts=res.ts,
                                          entry_t=sig.t, peak=res.filled_price,
                                          reason=sig.reason, entry_fee=res.fee)
        if self.mon:
            self.mon.trade("买入", sig.code, res.filled_price, res.filled_qty, sig.reason, t=sig.t)
        return res

    def on_bar(self, code: str, bar, marks):
        p = self.pos.get(code)
        if not p:
            return
        p.bars += 1
        if bar.vol <= 0:
            return
        p.peak = max(p.peak, bar.high)
        if bar.close >= p.target():
            self.exit(code, bar.close, bar.t, "止盈+3%")
        elif bar.close <= p.stop():
            self.exit(code, bar.close, bar.t, "止损-2%")
        elif (S.USE_TRAILING and p.peak >= p.entry_px * (1 + S.TRAIL_ARM)
              and bar.close <= p.peak * (1 - S.TRAIL_DRAWDOWN)):
            self.exit(code, bar.close, bar.t, "移动止盈")
        elif p.bars >= S.MAX_HOLD_BARS:
            self.exit(code, bar.close, bar.t, "超时平仓")

    def exit(self, code: str, price: float, t: str, reason: str):
        p = self.pos.get(code)
        if not p:
            return
        order = Order(code=code, side="SELL", price=price, qty=p.qty, reason=reason, ts=self.now)
        res = self.broker.place(order)
        self._order_ts.append(self.now)
        if self.store:
            self.store.log_order(res)
        if res.status != "FILLED":
            self._warn(f"卖出被拒 {code}: {res.reason}")
            return
        cost = p.entry_px * res.filled_qty + p.entry_fee
        pnl = res.filled_price * res.filled_qty - res.fee - cost
        pnl_pct = pnl / cost
        if self.store:
            self.store.log_trade(code, p.entry_ts, p.entry_px, res.ts, res.filled_price,
                                 res.filled_qty, pnl, pnl_pct, reason, p.bars)
        if self.mon:
            self.mon.trade("卖出", code, res.filled_price, res.filled_qty,
                           f"{reason} {pnl_pct * 100:+.2f}%", t=t)
        if "止损" in reason:
            self.cooldown[code] = self.now + S.COOLDOWN_MINUTES * 60
        self.pos.pop(code, None)

    def flatten_all(self, bars: dict, reason="收盘强平"):
        for code in list(self.pos):
            bar = bars.get(code)
            if bar:
                self.exit(code, bar.close, bar.t, reason)

    def _warn(self, msg):
        if self.mon:
            self.mon.warn(msg)

    def in_cooldown(self, code: str) -> bool:
        return self.now < self.cooldown.get(code, 0)




