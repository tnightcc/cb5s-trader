# -*- coding: utf-8 -*-
"""爆量倍数校准：用 3 秒 K 线做网格搜索

回答两个问题：
  1. 成交量的分布是几倍于均量？（分位数）
  2. 倍数取多少，胜率和盈亏最平衡？

数据源：通达信逐笔（与实盘/回测同源）。历史某天用 ymd 指定。
用法：
  python run.py calibrate                    # 今天
  python tools/calibrate.py 20261209         # 指定历史日期
"""
import os
import pickle
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import settings as S
from src.feed import ticks_to_bars  # noqa: E402

GRID = [1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 5.0]
TDX_CACHE = os.path.join(ROOT, "data", "tdx")


def _load_day(feed, codes, ymd):
    """取某日逐笔（优先用 backtest_multi 的缓存）"""
    if not ymd:
        return {c: feed.ticks(c) for c in codes}
    path = os.path.join(TDX_CACHE, f"ticks_{ymd}.pkl")
    if os.path.exists(path):
        with open(path, "rb") as f:
            data = pickle.load(f)
        if sum(len(v) for v in data.values()) > 0:
            return data
    data = {c: feed.ticks(c, ymd=ymd) for c in codes}
    if sum(len(v) for v in data.values()) == 0:
        return data
    os.makedirs(TDX_CACHE, exist_ok=True)
    with open(path, "wb") as f:
        pickle.dump(data, f)
    return data


def _prev_close(feed, codes, ymd):
    """前一交易日收盘：用日线，避免拉全天逐笔"""
    out = {}
    for c in codes:
        try:
            bars = feed.minute_bars(c, count=240)
            if bars:
                out[c] = float(bars[-1].close)
        except Exception:
            continue
    if ymd:
        # 指定历史日期时，前收盘取前一交易日的日线
        days = feed.daily_days(codes[0], 20)
        earlier = [d for d in days if int(d) < int(ymd)]
        if earlier:
            prev_day = int(earlier[-1])
            out = {}
            for c in codes:
                t = _load_day(feed, [c], prev_day).get(c) or []
                b = ticks_to_bars(t, S.BAR_SECONDS)
                if b:
                    out[c] = b[-1].close
    return out


def load_bars(codes, ymd=None, refresh=False):
    """返回 dict(bars=..., ticks=..., prev_close=...)，缓存键含日期"""
    import hashlib
    from src.tdx import TdxFeed

    key = hashlib.md5(",".join(sorted(codes)).encode()).hexdigest()[:8]
    tag = str(ymd) if ymd else "today"
    cache = os.path.join(ROOT, S.DATA_DIR, f"bars_{tag}_{key}.pkl")
    if os.path.exists(cache) and not refresh:
        with open(cache, "rb") as f:
            return pickle.load(f)

    feed = TdxFeed()
    try:
        ticks_by_code = _load_day(feed, codes, ymd)
        bars = {}
        for i, code in enumerate(codes, 1):
            bars[code] = ticks_to_bars(ticks_by_code.get(code, []), S.BAR_SECONDS)
            print(f"  {i}/{len(codes)} {code} ticks={len(ticks_by_code.get(code, []))}"
                  f" bars={len(bars[code])}")
        prev_close = _prev_close(feed, codes, ymd)
    finally:
        feed.close()

    payload = dict(bars=bars, ticks=ticks_by_code, prev_close=prev_close)
    with open(cache, "wb") as f:
        pickle.dump(payload, f)
    return payload


def vol_ratio_percentiles(bars_by_code):
    """量比分布：每根 K 线的成交量 / 前 N 根均量"""
    ratios = []
    for code, bars in bars_by_code.items():
        for i in range(S.VOL_MA_N + 1, len(bars)):
            base = sum(b.vol for b in bars[i - S.VOL_MA_N:i]) / S.VOL_MA_N
            if base > 0:
                ratios.append(bars[i].vol / base)
    ratios.sort()
    if not ratios:
        return {}

    def q(p):
        return ratios[min(len(ratios) - 1, int(len(ratios) * p))]

    return dict(n=len(ratios), p50=q(.5), p75=q(.75), p90=q(.9), p95=q(.95),
                p99=q(.99), max=ratios[-1])


def calibrate(codes=None, ymd=None):
    codes = list(codes or S.WATCH_CODES)
    if isinstance(ymd, str) and ymd.isdigit():
        ymd = int(ymd)
    payload = load_bars(codes, ymd)
    bars_by_code, prev_close = payload["bars"], payload["prev_close"]

    pct = vol_ratio_percentiles(bars_by_code)
    print(f"\n=== 3 秒量比分布（{ymd or '今日'}，全样本 {pct.get('n', 0)} 根）===")
    for k in ("p50", "p75", "p90", "p95", "p99", "max"):
        if k in pct:
            print(f"  {k:>4}: {pct[k]:.2f}x")

    from src.runner import simulate
    print("\n=== 网格搜索：不同爆量倍数下的表现 ===")
    print("  倍数   信号数  成交数  胜率    单笔均值   累计")
    old = S.VOL_MULT
    rows = []
    try:
        for k in GRID:
            S.VOL_MULT = k
            pf, signals = simulate(bars_by_code, prev_close, quiet=True)
            s = pf.summary()
            rows.append((k, len(signals), s["trades"], s["win_rate"], s["avg"], s["total"]))
            print(f"  {k:>4.1f}  {len(signals):>6d}  {s['trades']:>6d}  "
                  f"{s['win_rate'] * 100:>5.1f}%  {s['avg'] * 100:>+8.2f}%  "
                  f"{s['total'] * 100:>+8.2f}%")
    finally:
        S.VOL_MULT = old

    usable = [r for r in rows if r[2] >= 5]
    pick = max(usable, key=lambda r: r[4]) if usable else None
    print("\n样本 >=5 笔的倍数里，单笔均值最高的是:", pick[0] if pick else "样本不足")
    if pick:
        print(f"  建议起始值 VOL_MULT = {pick[0]}（信号 {pick[1]} 次，"
              f"胜率 {pick[3] * 100:.0f}%，单笔 {pick[4] * 100:+.2f}%）")
    print("\n提醒：单日样本不能定参数。用 tools/backtest_multi.py 做多日验证更可靠。")
    return rows


if __name__ == "__main__":
    calibrate(ymd=sys.argv[1] if len(sys.argv) > 1 else None)