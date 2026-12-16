# -*- coding: utf-8 -*-
"""批量模拟：在给定的 3 秒 K 线上跑一遍策略

这里的 simulate() 是**所有回测工具共用的唯一入口**
（calibrate / compare / sweep / backtest_days / backtest_multi /
  board_ab / random_control / daily_record 都调它）。

历史说明：
  早期这个文件里还有 replay() 和 live() 两个函数，用的是腾讯快照数据。
  数据源切到通达信后，实盘和回放统一由 src/engine.py 负责，
  那两段代码已经删除，避免出现"两套实盘逻辑、两个数据源"的分叉。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import config as C
from src.risk import PaperPortfolio
from src.strategy import Board, Signal, breakout_signal, breadth, overnight_candidates


def fmt_signal(sig: Signal, name: str = ""):
    return f"[{sig.t}] {sig.code}{(' ' + name) if name else ''} {sig.side} " \
           f"@ {sig.price:.3f}  {sig.reason}"


def simulate(bars_by_code, prev_close, quiet=True, verbose=False):
    """在给定 3 秒 K 线上跑一遍策略，返回 (组合, 信号列表)

    quiet 参数保留是为了兼容既有调用方；输出由 verbose 控制。
    """
    by_sec = {}
    for code, bars in bars_by_code.items():
        for b in bars:
            by_sec.setdefault(b.sec, []).append((code, b))

    board = Board(prev_close)
    pf = PaperPortfolio()
    fired = {c: 0 for c in bars_by_code}
    seen = {c: [] for c in bars_by_code}
    last_close = {}
    signals = []
    overnight_done = False

    for sec in sorted(by_sec):
        for code, bar in by_sec[sec]:
            seen[code].append(bar)
            last_close[code] = bar.close
        board.update(sec, last_close)
        board.set_breadth(breadth(last_close, prev_close))

        if not overnight_done:
            first = by_sec[sec][0][1]
            if C.OVERNIGHT_WINDOW[0] <= first.t <= C.OVERNIGHT_WINDOW[1]:
                overnight_done = True
                if verbose:
                    for sig in overnight_candidates({c: seen[c] for c in seen}, board):
                        print("  [隔夜提醒] " + fmt_signal(sig))

        for code, bar in by_sec[sec]:
            reason = pf.on_bar(code, bar)
            if reason and verbose:
                t = pf.trades[-1]
                print(f"  [平仓] {t.exit_t} {code} {t.reason} {t.pnl_pct * 100:+.2f}%")

        for code, bar in sorted(by_sec[sec], key=lambda item: (-item[1].amt, item[0])):
            if not pf.can_open():
                break
            if code in pf.positions or pf.cooldown.get(code, -1) > sec:
                continue
            sig = breakout_signal(code, seen[code], board, fired[code])
            if sig:
                fired[code] += 1
                pf.buy(sig, sig.price)
                signals.append(sig)
                if verbose:
                    print("  " + fmt_signal(sig))

    for code in list(pf.positions):
        bars = bars_by_code.get(code) or []
        if bars:
            pf.close(code, bars[-1], bars[-1].close, "收盘平仓")
    return pf, signals
