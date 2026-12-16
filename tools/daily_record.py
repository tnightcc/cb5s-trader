# -*- coding: utf-8 -*-
"""每日收盘自动记录

做三件事：
  1. 归档当天逐笔到 data/ticks_YYYYMMDD.pkl（3 秒级数据只有当天，必须存，否则永远回测不了）
  2. 用当天数据跑一遍回放，出信号/成交/盈亏
  3. 追加一行到 docs/每日记录.csv，周末看这张表就能判断策略有没有失效

用法：
  python run.py record          收盘后跑一次（15:05 之后）
  或双击 每日收盘记录.bat

定时自动跑（Windows 计划任务，用户态即可）：
  schtasks /create /tn "转债每日记录" /tr "cmd /c cd /d <项目路径> && python run.py record" /sc daily /st 15:10
"""
import csv
import os
import pickle
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import settings as S
from src.feed import fetch_snapshots, fetch_ticks, ticks_to_bars
from src.runner import simulate

RECORD = os.path.join(ROOT, "docs", "每日记录.csv")
HEADER = ["日期", "标的数", "逐笔数", "板块涨跌%", "信号", "成交", "胜率%",
          "单笔均值%", "累计%", "最大回撤%", "备注"]


def archive_ticks(codes, day: str):
    path = os.path.join(ROOT, S.DATA_DIR, f"ticks_{day}.pkl")
    if os.path.exists(path):
        with open(path, "rb") as f:
            return pickle.load(f), path
    data = {}
    try:
        from src.tdx import TdxFeed
        feed = TdxFeed()
        for c in codes:
            data[c] = feed.ticks(c)
        feed.close()
        src = "tdx"
    except Exception as e:
        print(f"  [提示] 通达信源不可用，回落腾讯：{e}")
        data = {c: fetch_ticks(c) for c in codes}
        src = "tencent"
    print(f"  数据源: {src}")
    # 完整性校验：腾讯接口会限流，抓空页时不能当成"当天没数据"静默放过
    missing = [c for c in codes if not data.get(c)]
    if missing:
        print(f"  [警告] {len(missing)} 只没抓到逐笔，逐个重试：{','.join(missing)}")
        for c in missing:
            time.sleep(1.0)
            data[c] = fetch_ticks(c)
        still = [c for c in codes if not data.get(c)]
        if still:
            print(f"  [错误] 重试后仍为空：{','.join(still)}（行情源可能限流，稍后重跑 record）")
        else:
            print("  [重试成功] 全部有数据")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        pickle.dump(data, f)
    return data, path


def main(codes=None):
    codes = list(codes or S.WATCH_CODES)
    day = time.strftime("%Y%m%d")
    print(f"[记录] {day}，{len(codes)} 只")

    ticks, path = archive_ticks(codes, day)
    n_ticks = sum(len(v) for v in ticks.values())
    print(f"  逐笔已归档：{path}（{n_ticks} 笔）")

    prev_close = {}
    try:
        from src.tdx import TdxFeed
        _f = TdxFeed()
        try:
            prev_close = {c: v["pre_close"] for c, v in _f.quotes(codes).items()}
        finally:
            _f.close()
    except Exception:
        pass
    if not prev_close:
        snaps = fetch_snapshots(codes)
        prev_close = {c: snaps[c]["prev_close"] for c in snaps if c in codes}
    bars = {c: ticks_to_bars(ticks.get(c, []), S.BAR_SECONDS) for c in codes}

    board = []
    for c in codes:
        if c in prev_close and bars.get(c):
            board.append(bars[c][-1].close / prev_close[c] - 1)
    board_gain = sum(board) / len(board) if board else 0.0

    pf, signals = simulate(bars, prev_close, quiet=True)
    s = pf.summary()
    curve = peak = dd = 0.0
    for t in pf.trades:
        curve += t.pnl_pct
        peak = max(peak, curve)
        dd = min(dd, curve - peak)

    empty = [c for c in codes if not ticks.get(c)]
    note = ""
    if empty:
        note = f"数据缺失{len(empty)}只:{','.join(empty[:5])}"
    elif ticks:
        pct_ok = min(len(ticks.get(c, [])) for c in codes)
        note = f"逐笔最少{pct_ok}笔"

    row = [day, len(codes), n_ticks, f"{board_gain * 100:+.2f}", len(signals),
           s["trades"], f"{s['win_rate'] * 100:.1f}", f"{s['avg'] * 100:+.2f}",
           f"{s['total'] * 100:+.2f}", f"{dd * 100:+.2f}", note]

    new_file = not os.path.exists(RECORD)
    os.makedirs(os.path.dirname(RECORD), exist_ok=True)
    with open(RECORD, "a", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(HEADER)
        w.writerow(row)

    print(f"  板块 {board_gain * 100:+.2f}%  信号 {len(signals)}  成交 {s['trades']} 笔  "
          f"胜率 {s['win_rate'] * 100:.1f}%  累计 {s['total'] * 100:+.2f}%")
    print(f"  已追加到 {RECORD}")
    return row


if __name__ == "__main__":
    main(sys.argv[1:] or None)


