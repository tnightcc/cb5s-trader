# -*- coding: utf-8 -*-
"""引擎层：把 数据 → 策略 → 风控 → 执行 → 落库 → 监控 串成一台机器

两种驱动方式共用同一套逻辑：
  run_replay(ticks)  —— 回放历史逐笔，验证策略（不接券商，用 PaperBroker 记账）
  run_live()         —— 实时轮询快照，盘中运行（券商可换 QMT）

事件模型：一根 K 线收盘 = 一个事件。所有判断都在 K 线收盘时做，不用盘中跳动，
避免同一根 K 线反复触发（这也是主流做法：bar 驱动，而不是 tick 驱动）。
"""
import os
import sys
import time
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import settings as S
from src.broker import make_broker
from src.feed import ticks_to_bars
from src.monitor import Monitor
from src.risk import RiskManager
from src.store import Store
from src.strategy import Board, breakout_signal, breadth, overnight_candidates


def market_open(now: datetime = None) -> bool:
    """是否在可交易时段（含午休判断），用于策略层判断"""
    now = now or datetime.now()
    if now.weekday() >= 5:
        return False
    hm = now.strftime("%H:%M:%S")
    return ("09:15:00" <= hm <= "11:35:00") or ("12:55:00" <= hm <= "15:05:00")


def session_active(now: datetime = None) -> bool:
    """进程是否应该继续运行：整个交易日（含午休），收盘后才退出"""
    now = now or datetime.now()
    if now.weekday() >= 5:
        return False
    hm = now.strftime("%H:%M:%S")
    return "09:10:00" <= hm <= "15:05:00"


def lunch_break(now: datetime = None) -> bool:
    now = now or datetime.now()
    hm = now.strftime("%H:%M:%S")
    return "11:35:00" < hm < "12:55:00"


def _cutoff(ticks_by_code):
    latest = max((7200 if "11:30:00" <= t.t < "13:00:00" else t.sec
                  for ticks in ticks_by_code.values() for t in ticks or ()), default=0)
    return latest - latest % S.BAR_SECONDS


class Engine:
    def __init__(self, codes=None, broker=None, store=None, monitor=None, quiet=False):
        self.codes = list(codes or S.WATCH_CODES)
        self.broker = broker or make_broker()
        self.store = store if store is not None else Store()
        self.mon = monitor or Monitor()
        self.quiet = quiet
        self.risk = RiskManager(self.broker, self.store, self.mon)
        self.board = Board({})
        self.bars = {c: [] for c in self.codes}
        self.fired = {c: 0 for c in self.codes}
        self.names = {}
        self.marks = {}
        self._ticks = {c: {} for c in self.codes}
        self._last_board_sec = -1
        self._base_ts = self._today_open_ts()
        self.broker.connect()

    @staticmethod
    def _today_open_ts() -> float:
        now = datetime.now()
        open_dt = now.replace(hour=9, minute=30, second=0, microsecond=0)
        return open_dt.timestamp()

    def _event_ts(self, bar) -> float:
        """把 K 线的 sec 折算成当天真实时间戳（午休已折算）"""
        lunch = 90 * 60 if bar.sec >= 7200 else 0
        return self._base_ts + bar.sec + S.BAR_SECONDS + lunch

    # ------------------------------------------------------------ 预热
    def warmup(self, ticks_by_code: dict, prev_close: dict, names: dict = None, *, live=False):
        """用当日已发生的逐笔预热 K 线，避免开盘后指标要等很久"""
        self.board = Board(prev_close)
        self.marks.clear()
        self._last_board_sec = -1
        self.names = names or self.names
        by_sec = {}
        cutoff = _cutoff(ticks_by_code) if live else None
        for code in self.codes:
            bars = ticks_to_bars(ticks_by_code.get(code, []), S.BAR_SECONDS, closed_before=cutoff)
            self.bars[code] = bars
            for b in bars:
                by_sec.setdefault(b.sec, []).append((code, b))

        for sec in sorted(by_sec):
            for code, bar in by_sec[sec]:
                self.marks[code] = bar.close
            if sec != self._last_board_sec:
                self.board.update(sec, self.marks)
                self._last_board_sec = sec
        if self.bars:
            self.risk.roll_day(self.marks)
            if not self.risk.day_start_equity:
                self.risk.day_start_equity = self.risk.equity(self.marks)

    # ------------------------------------------------------------ 事件
    def on_bar(self, code: str, bar, allow_entry=True):
        if code not in self.bars:
            return None
        return self._on_slice([(code, bar)], allow_entry).get(code)

    def _on_slice(self, items, allow_entry=True):
        """同一时刻先完成横截面和所有退出，再分配仓位。迟到行情只补历史。"""
        first = items[0][1]
        for code, bar in items:
            self.bars[code].append(bar)
            self.marks[code] = bar.close
        if first.sec < self._last_board_sec:
            return {}
        self.risk.now = self._event_ts(first)
        if first.sec == self._last_board_sec:
            self.board.series.pop()
        self.board.update(first.sec, self.marks)
        self.board.set_breadth(breadth(self.marks, self.board.prev_close))
        self._last_board_sec = first.sec
        for code, bar in items:
            self.risk.on_bar(code, bar, self.marks)
        if S.FLATTEN_AT_CLOSE and first.t >= S.FLATTEN_TIME:
            self.risk.flatten_all({c: b[-1] for c, b in self.bars.items() if b})
            return {}
        if not allow_entry:
            return {}
        ranked = sorted(items, key=lambda item: (-item[1].amt, item[0]))
        return {code: self._try_entry(code) for code, bar in ranked}

    def _try_entry(self, code):
        if code in self.risk.pos:
            return None
        if self.risk.in_cooldown(code):
            return None
        if self.fired[code] >= S.MAX_SIGNALS_PER_DAY:
            return None

        sig = breakout_signal(code, self.bars[code], self.board, self.fired[code])
        if not sig:
            return None
        self.fired[code] += 1
        bg = self.board.series[-1][1] if self.board.series else 0.0
        self.store.log_signal(sig.code, sig.side, sig.price, sig.reason,
                              sig.vol_ratio, sig.resistance, bg, ts=self.risk.now)
        if not self.quiet:
            self.mon.signal(sig, self.names.get(code, ""), bg)
        res = self.risk.enter(sig, self.marks)
        return sig if res else None

    # ------------------------------------------------------------ 回放
    def run_replay(self, ticks_by_code: dict, prev_close: dict, names: dict = None):
        self.warmup({}, prev_close, names)
        self.fired = {code: 0 for code in self.codes}
        by_sec = {}
        cutoff = _cutoff({c: ticks_by_code.get(c) for c in self.codes}) + S.BAR_SECONDS
        for code in self.codes:
            for b in ticks_to_bars(ticks_by_code.get(code, []), S.BAR_SECONDS, closed_before=cutoff):
                by_sec.setdefault(b.sec, []).append((code, b))

        for sec in sorted(by_sec):
            self._on_slice(by_sec[sec])
        return self.risk

    def _ingest_batch(self, batch: dict, last_fed: dict) -> list:
        """把一批增量逐笔并进内存，只把"已收盘"的 K 线喂给策略

        返回本次新喂入的 [(code, bar)]，便于测试。
        关键：K 线一律由 ticks_to_bars(全部当日逐笔) 重建，
        和回测走同一个函数，保证实盘与回测同源、同口径。
        """
        by_sec = {}
        cutoff = _cutoff({c: ticks for c, ticks in (batch or {}).items() if c in self.bars})
        for code, ticks in (batch or {}).items():
            if not ticks or code not in self.bars:
                continue
            store = self._ticks.setdefault(code, {})
            for t in ticks:
                store[t.t] = t
        for code in self.codes:
            store = self._ticks.get(code)
            if not store or last_fed.get(code, -1) >= cutoff - S.BAR_SECONDS:
                continue
            all_ticks = sorted(store.values(), key=lambda t: t.sec)
            bars = ticks_to_bars(all_ticks, S.BAR_SECONDS, closed_before=cutoff)
            for bar in bars:
                if last_fed.get(code, -1) < bar.sec < cutoff:
                    last_fed[code] = bar.sec
                    by_sec.setdefault(bar.sec, []).append((code, bar))
        fed = []
        for sec in sorted(by_sec):
            self._on_slice(by_sec[sec])
            fed.extend(by_sec[sec])
        return fed

    # ------------------------------------------------------------ 实盘
    def run_live(self):
        """实盘：数据源 = 通达信逐笔（与回测完全同源）

        早期版本用的是腾讯快照合成 K 线，那会导致两个问题：
          1. 快照没有买卖方向，Bar 上的 buy_amt/sell_amt 恒为 0，订单流特征在实盘永远为空；
          2. 快照是累计量做差，和逐笔聚合出来的 K 线在边界上不一致。
        现在统一走 ticks_many()，回测和实盘吃同一份数据。
        """
        from src.tdx import TdxFeed

        self.mon.info(f"引擎启动：{len(self.codes)} 只 / {S.BAR_SECONDS}s K / 券商={S.BROKER}")
        feed = TdxFeed()
        self._tdx = feed

        q = feed.quotes(self.codes)
        prev_close = {c: v["pre_close"] for c, v in q.items() if c in self.codes}
        self.names = {c: c for c in self.codes}
        self._quotes = q

        # 预热：拉当日已发生的全部逐笔，把 K 线补齐（和回测入口一致）
        self._ticks = {c: {t.t: t for t in (feed.ticks(c) or [])} for c in self.codes}
        warm = {c: sorted(v.values(), key=lambda t: t.sec) for c, v in self._ticks.items()}
        self.warmup(warm, prev_close, self.names, live=True)
        avg = sum(len(v) for v in self.bars.values()) // max(1, len(self.codes))
        self.mon.info(f"预热完成（通达信逐笔）：平均 {avg} 根 K 线")

        last_fed = {c: (self.bars[c][-1].sec if self.bars.get(c) else -1) for c in self.codes}
        last_beat = 0.0
        last_eq_log = 0.0

        while True:
            now = datetime.now()
            if not session_active(now):
                self.mon.info("收盘，引擎退出")
                break
            if lunch_break(now):
                time.sleep(20)
                continue

            try:
                batch = feed.ticks_recent(self.codes, count=300)
                if not batch or not any(batch.values()):
                    raise RuntimeError("empty batch")
            except Exception as e:
                self.mon.warn(f"逐笔请求失败，2 秒后重试：{e}")
                time.sleep(2)
                continue

            self._ingest_batch(batch, last_fed)

            try:
                self._quotes = feed.quotes(self.codes)
            except Exception:
                pass

            now_ts = time.time()
            if now_ts - last_beat > S.HEARTBEAT_SECONDS:
                last_beat = now_ts
                bg = self.board.series[-1][1] if self.board.series else 0.0
                self.mon.heartbeat(self.risk, self.marks, bg)
            if now_ts - last_eq_log > 60:
                last_eq_log = now_ts
                pos_value = sum(p.qty * self.marks.get(c, p.entry_px)
                                for c, p in self.risk.pos.items())
                self.store.log_equity(self.risk.equity(self.marks),
                                      self.broker.cash(), pos_value,
                                      len(self.risk.pos))

            time.sleep(S.POLL_SECONDS)

        self.report()

    # ------------------------------------------------------------ 收尾
    def report(self):
        stats = self.store.stats()
        eq = self.risk.equity(self.marks)
        self.mon.info(f"收盘统计：成交 {stats['n']} 笔，胜率 {stats['win'] * 100:.1f}%，"
                      f"已实现 {stats['pnl']:+.2f} 元，净值 {eq:,.2f}，"
                      f"持仓 {len(self.risk.pos)} 只")





