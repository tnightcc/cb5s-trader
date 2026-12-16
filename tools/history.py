# -*- coding: utf-8 -*-
"""历史分钟 K（通达信数据源）

用途：给 tools/backtest_days.py 做多日 1 分钟粒度的回测。

历史说明：
  早期这里用腾讯的 kline 接口（mkline），一次 640 根、按时间游标往前翻。
  现在统一走通达信（src/tdx.py 的 minute_bars_paged），不再依赖腾讯。
  注意：3 秒级历史仍然只能靠每日 record 归档，通达信逐笔也只保留有限天数。
"""
import hashlib
import os
import pickle
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.feed import Bar, hhmmss_to_sec, sec_to_hhmmss  # noqa: E402

DATA = os.path.join(ROOT, "data")


def to_bars(rows) -> dict:
    """通达信 SecurityBar 列表 -> {yyyymmdd: [Bar]}"""
    days = {}
    for b in rows:
        try:
            hhmmss = f"{int(b.hour):02d}:{int(b.minute):02d}:00"
            sec = hhmmss_to_sec(hhmmss)
            bar = Bar(sec=sec, t=sec_to_hhmmss(sec),
                      open=float(b.open), high=float(b.high),
                      low=float(b.low), close=float(b.close),
                      vol=float(getattr(b, "vol", 0) or 0),
                      amt=float(getattr(b, "amount", 0) or 0))
        except (TypeError, ValueError):
            continue
        key = f"{int(b.year):04d}{int(b.month):02d}{int(b.day):02d}"
        days.setdefault(key, []).append(bar)
    for k in days:
        days[k].sort(key=lambda x: x.sec)
    return days


def load_history(codes, period="m1", days=6, refresh=False):
    """返回 {code: {yyyymmdd: [Bar]}}，按 codes+days 缓存"""
    key = hashlib.md5(",".join(sorted(codes)).encode()).hexdigest()[:8]
    cache = os.path.join(DATA, f"hist_{period}_{days}_{key}_tdx.pkl")
    if os.path.exists(cache) and not refresh:
        with open(cache, "rb") as f:
            return pickle.load(f)

    from src.tdx import TdxFeed
    feed = TdxFeed()
    out = {}
    try:
        for i, code in enumerate(codes, 1):
            rows = feed.minute_bars_paged(code, days=days)
            out[code] = to_bars(rows)
            print(f"  {i}/{len(codes)} {code} {period} {len(rows)} 根 / "
                  f"{len(out[code])} 天")
    finally:
        feed.close()

    with open(cache, "wb") as f:
        pickle.dump(out, f)
    return out


if __name__ == "__main__":
    import settings as S
    hist = load_history(S.WATCH_CODES, "m1", 6, refresh=True)
    for code, days in list(hist.items())[:2]:
        print(code, sorted(days))
        d = sorted(days)[-1]
        print("  最后一根:", days[d][-1])