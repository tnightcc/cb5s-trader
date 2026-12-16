# -*- coding: utf-8 -*-
"""持久化：SQLite 记录信号、委托、成交、净值曲线

目的：进程重启后能还原持仓和当日盈亏，也能事后做绩效分析。
"""
import os
import sqlite3
import time

import settings as S

SCHEMA = """
CREATE TABLE IF NOT EXISTS signals (
    ts REAL, day TEXT, code TEXT, side TEXT, price REAL, reason TEXT,
    vol_ratio REAL, resistance REAL, board_gain REAL
);
CREATE TABLE IF NOT EXISTS orders (
    oid INTEGER, ts REAL, day TEXT, code TEXT, side TEXT, qty INTEGER,
    price REAL, filled_price REAL, fee REAL, status TEXT, reason TEXT
);
CREATE TABLE IF NOT EXISTS trades (
    day TEXT, code TEXT, entry_ts REAL, entry_px REAL, exit_ts REAL, exit_px REAL,
    qty INTEGER, pnl REAL, pnl_pct REAL, reason TEXT, hold_bars INTEGER
);
CREATE TABLE IF NOT EXISTS equity (
    ts REAL, day TEXT, equity REAL, cash REAL, pos_value REAL, positions INTEGER
);
CREATE INDEX IF NOT EXISTS idx_sig_day ON signals(day);
CREATE INDEX IF NOT EXISTS idx_ord_day ON orders(day);
"""


class Store:
    def __init__(self, path: str = S.DB_PATH):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    @staticmethod
    def day(ts: float = None) -> str:
        return time.strftime("%Y-%m-%d", time.localtime(ts or time.time()))

    def log_signal(self, code, side, price, reason, vol_ratio=0.0,
                   resistance=0.0, board_gain=0.0, ts=None):
        ts = ts or time.time()
        self.conn.execute(
            "INSERT INTO signals VALUES (?,?,?,?,?,?,?,?,?)",
            (ts, self.day(ts), code, side, price, reason,
             float(vol_ratio or 0), float(resistance or 0), float(board_gain or 0)))
        self.conn.commit()

    def log_order(self, o, ts=None):
        ts = o.ts if ts is None else ts
        self.conn.execute(
            "INSERT INTO orders VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (o.oid, ts, self.day(ts), o.code, o.side, o.qty, o.price,
             o.filled_price, o.fee, o.status, o.reason))
        self.conn.commit()

    def log_trade(self, code, entry_ts, entry_px, exit_ts, exit_px, qty,
                  pnl, pnl_pct, reason, hold_bars):
        self.conn.execute(
            "INSERT INTO trades VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (self.day(exit_ts), code, entry_ts, entry_px, exit_ts, exit_px,
             qty, pnl, pnl_pct, reason, hold_bars))
        self.conn.commit()

    def log_equity(self, equity, cash, pos_value, n_pos, ts=None):
        ts = ts or time.time()
        self.conn.execute(
            "INSERT INTO equity VALUES (?,?,?,?,?,?)",
            (ts, self.day(ts), equity, cash, pos_value, n_pos))
        self.conn.commit()

    def today_trades(self, day: str = None):
        day = day or self.day()
        return self.conn.execute(
            "SELECT code, entry_px, exit_px, qty, pnl, pnl_pct, reason "
            "FROM trades WHERE day=? ORDER BY exit_ts", (day,)).fetchall()

    def day_start_equity(self, day: str = None) -> float | None:
        day = day or self.day()
        row = self.conn.execute(
            "SELECT equity FROM equity WHERE day=? ORDER BY ts LIMIT 1", (day,)).fetchone()
        return row[0] if row else None

    def stats(self, day: str = None):
        day = day or self.day()
        rows = self.today_trades(day)
        if not rows:
            return dict(n=0, win=0.0, pnl=0.0)
        wins = sum(1 for r in rows if r[4] > 0)
        return dict(n=len(rows), win=wins / len(rows), pnl=sum(r[4] for r in rows))

    def close(self):
        self.conn.close()

