# -*- coding: utf-8 -*-
"""多日回测：直接用通达信的历史逐笔（3 秒一笔），不再受"只有当天"限制

用法：
  python tools/backtest_multi.py 10            回测最近 10 个交易日
  python tools/backtest_multi.py 10 --ab       A/B 对比各开关组合

数据缓存：data/tdx/ticks_<ymd>.pkl，重复跑不会重复下载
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
from src.runner import simulate

CACHE = os.path.join(ROOT, "data", "tdx")

ON_KEYS = ("USE_TIB", "USE_TRAILING", "BOARD_USE_BREADTH")


def _set(**kw):
    """同时写 config 和 settings（settings 是 from config import * 的副本，必须同步）"""
    for k, v in kw.items():
        setattr(C, k, v)
        setattr(S, k, v)


def trading_days(feed, need: int, probe_code: str = "118035"):
    days = feed.daily_days(probe_code, count=need + 10)
    return days[-(need + 1):]


def load_day(feed, codes, ymd):
    ymd = int(ymd)   # daily_days 返回字符串，接口要整数
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, f"ticks_{ymd}.pkl")
    if os.path.exists(path):
        with open(path, "rb") as f:
            data = pickle.load(f)
        if sum(len(v) for v in data.values()) > 0:
            return data
    data = {}
    for code in codes:
        try:
            data[code] = feed.ticks(code, ymd=ymd)
        except Exception:
            data[code] = []
    total = sum(len(v) for v in data.values())
    if total == 0:
        print(f"  {ymd}: 全部为空，不写缓存")
        return data
    with open(path, "wb") as f:
        pickle.dump(data, f)
    return data


def build_days(feed, codes, days):
    out = []
    prev_close = None
    for ymd in days:
        ymd = int(ymd)
        ticks = load_day(feed, codes, ymd)
        n = sum(len(v) for v in ticks.values())
        if n == 0:
            print(f"  {ymd}: 无数据，跳过")
            continue
        last_t = max((v[-1].t for v in ticks.values() if v), default="")
        if last_t and last_t < "14:50:00":
            print(f"  {ymd}: incomplete day (last tick {last_t}), skipped")
            continue
        bars = {c: ticks_to_bars(ticks.get(c, []), S.BAR_SECONDS) for c in codes}
        closes = {c: b[-1].close for c, b in bars.items() if b}
        empty = [c for c in codes if not bars.get(c)]
        if empty:
            print(f"  {ymd}: {len(empty)} 只无逐笔 {empty[:4]}")
        if prev_close:
            out.append((ymd, bars, prev_close))
        prev_close = closes
        print(f"  {ymd}: {n} 笔, {len(closes)} 只有效")
    return out


def run(days_data):
    rows, tot_n, tot_pnl = [], 0, 0.0
    for ymd, bars, prev in days_data:
        pf, _ = simulate(bars, prev, quiet=True)
        s = pf.summary()
        board = [bars[c][-1].close / prev[c] - 1
                 for c in bars if bars.get(c) and prev.get(c)]
        dr = sum(board) / len(board) if board else 0.0
        curve = peak = dd = 0.0
        for t in pf.trades:
            curve += t.pnl_pct
            peak = max(peak, curve)
            dd = min(dd, curve - peak)
        rows.append((ymd, dr, s["trades"], s["win_rate"], s["avg"], s["total"], dd))
        tot_n += s["trades"]
        tot_pnl += s["total"]
    return rows, tot_n, tot_pnl


def show(rows, tot_n, tot_pnl, title=""):
    if title:
        print(f"\n--- {title} ---")
    print(f"{'日期':<10}{'板块':>8}{'笔数':>6}{'胜率':>8}{'单笔':>9}{'累计':>9}{'回撤':>9}")
    for ymd, dr, n, wr, avg, tot, dd in rows:
        print(f"{ymd:<10}{dr*100:>+7.2f}%{n:>6}{wr*100:>7.1f}%"
              f"{avg*100:>+8.2f}%{tot*100:>+8.2f}%{dd*100:>+8.2f}%")
    win_days = sum(1 for r in rows if r[5] > 0)
    print(f"{'合计':<10}{'':>8}{tot_n:>6}{'':>8}{'':>9}{tot_pnl*100:>+8.2f}%"
          f"  盈利天 {win_days}/{max(1, len(rows))}")


def ab(days_data):
    old = {k: getattr(C, k) for k in ON_KEYS}
    variants = [
        ("基线(全关)", dict(USE_TIB=False, USE_TRAILING=False, BOARD_USE_BREADTH=False)),
        ("+TIB@0.55", dict(USE_TIB=True, TIB_MIN=0.55, USE_TRAILING=False,
                           BOARD_USE_BREADTH=False)),
        ("+TIB@0.65", dict(USE_TIB=True, TIB_MIN=0.65, USE_TRAILING=False,
                           BOARD_USE_BREADTH=False)),
        ("+TIB@0.75", dict(USE_TIB=True, TIB_MIN=0.75, USE_TRAILING=False,
                           BOARD_USE_BREADTH=False)),
        ("+移动止盈", dict(USE_TIB=False, USE_TRAILING=True, BOARD_USE_BREADTH=False)),
        ("+板块广度", dict(USE_TIB=False, USE_TRAILING=False, BOARD_USE_BREADTH=True)),
        ("三者叠加", dict(USE_TIB=True, TIB_MIN=0.65, USE_TRAILING=True,
                          BOARD_USE_BREADTH=True)),
    ]
    results = []
    for name, cfg in variants:
        for k in ON_KEYS:
            _set(**{k: cfg.get(k, False)})
        for k, v in cfg.items():
            if k not in ON_KEYS:
                _set(**{k: v})
        rows, n, pnl = run(days_data)
        win_days = sum(1 for r in rows if r[5] > 0)
        results.append((name, n, pnl, win_days, len(rows)))
        print(f"  {name:<12}{n:>5}笔  {pnl*100:>+8.2f}%  盈利天 {win_days}/{len(rows)}")
    for k, v in old.items():
        _set(**{k: v})
    best = max(results, key=lambda r: r[2]) if results else None
    if best:
        print(f"\n累计最好：{best[0]}  {best[2]*100:+.2f}%（{best[1]} 笔，"
              f"盈利天 {best[3]}/{best[4]}）")
    return results


def main():
    n_days = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    do_ab = "--ab" in sys.argv

    from src.tdx import TdxFeed
    feed = TdxFeed()
    codes = list(S.WATCH_CODES)
    print(f"取最近 {n_days} 个交易日...")
    days = trading_days(feed, n_days)
    print(f"交易日：{days[0]} ~ {days[-1]}")
    days_data = build_days(feed, codes, days)
    feed.close()
    if not days_data:
        print("没有可用数据")
        return

    rows, n, pnl = run(days_data)
    show(rows, n, pnl, "当前配置")
    if do_ab:
        print("\n=== A/B 对比 ===")
        ab(days_data)


if __name__ == "__main__":
    main()
