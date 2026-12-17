# -*- coding: utf-8 -*-
"""全市场可转债初筛：从 269 只日线有数据的转债里挑出可进入 3 秒研究的候选

输出 ml/universe_screen.csv（全部 269 只，带各项指标和是否推荐）
"""
import csv
import os
import pickle

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ALL = os.path.join(ROOT, "..", "data", "cb_all.csv")
DAILY = os.path.join(ROOT, "data", "daily_all.pkl")
OUT = os.path.join(ROOT, "ml", "universe_screen.csv")

# 当前已覆盖 / 已抓取的标的（用于标记）
CURRENT = {
    "118035", "123257", "123193", "123237", "118036", "127104", "118013",
    "113678", "118059", "123268", "123286", "113708", "118065",
    "118071", "123267", "118061", "113702", "123284", "118076", "118072",
    "118060", "123263", "123261", "118070", "118007",
}


def main():
    d = pickle.load(open(DAILY, "rb"))
    bars = d["bars"]
    dates = sorted(d["dates"])
    last_date = dates[-1]
    recent = dates[-250:]
    recent_set = set(recent)
    rows_meta = {r["code"]: r for r in csv.DictReader(open(ALL, encoding="utf-8-sig"))}

    out = []
    for code, bd in bars.items():
        if not bd:
            continue
        meta = rows_meta.get(code, {})
        # 最近 250 个交易日内的数据
        seq = [(d, bd[d]) for d in recent if d in bd]
        if len(seq) < 180:
            continue
        closes = np.array([x[1]["c"] for x in seq], dtype=float)
        highs = np.array([x[1]["h"] for x in seq], dtype=float)
        lows = np.array([x[1]["l"] for x in seq], dtype=float)
        vols = np.array([x[1]["v"] for x in seq], dtype=float)
        last_d = seq[-1][0]
        turnover = float(np.mean(closes * vols)) if len(closes) else 0
        rets = closes[1:] / closes[:-1] - 1
        vol_std = float(np.std(rets)) * 100
        day_range = float(np.mean((highs - lows) / closes)) * 100
        last_close = float(closes[-1])
        # 价格/上市时间等
        price_meta = meta.get("price", "")
        premium = meta.get("premium", "")
        rating = meta.get("rating", "")
        industry = meta.get("industry", "") or "未分类"
        stock_name = meta.get("stock_name", "")
        name = meta.get("name", "")
        list_date = meta.get("list_date", "")
        st_flag = ("ST" in stock_name.upper()) or ("ST" in name.upper()) or ("退" in name)
        # 推荐条件
        reasons = []
        if last_d < dates[-5]:
            reasons.append("近5日无成交")
        if st_flag:
            reasons.append("ST/退市风险")
        if not (95 <= last_close <= 175):
            reasons.append(f"价格{last_close:.0f}超出95-175")
        if len(seq) < 220:
            reasons.append("近250日数据不足")
        if list_date and list_date > "2024-12-31":
            reasons.append("上市较晚")
        rec = len(reasons) == 0
        out.append(dict(
            code=code, name=name, stock_code=meta.get("stock_code", ""),
            stock_name=stock_name, industry=industry, rating=rating,
            premium=premium, list_date=list_date, last_date=last_d,
            last_close=round(last_close, 2), n_recent=len(seq),
            avg_turnover_yi=round(turnover / 1e8, 3),
            vol_std_pct=round(vol_std, 2), day_range_pct=round(day_range, 2),
            in_current=code in CURRENT, recommend=rec,
            reject_reason=";".join(reasons),
        ))

    df = pd.DataFrame(out).sort_values("avg_turnover_yi", ascending=False)
    df.to_csv(OUT, index=False, encoding="utf-8-sig")
    print(f"全部有日线转债 {len(bars)} 只，近 250 日数据>=180 天 {len(df)} 只")
    print(f"推荐 {int(df.recommend.sum())} 只\n")
    print("=== 成交额前 40（推荐）===")
    cols = ["code", "name", "industry", "last_close", "premium", "rating",
            "avg_turnover_yi", "vol_std_pct", "day_range_pct", "in_current"]
    print(df[df.recommend].head(40)[cols].to_string(index=False))
    print("\n=== 已覆盖标的状态 ===")
    print(df[df.in_current][["code", "name", "last_close", "avg_turnover_yi",
                             "recommend", "reject_reason"]].to_string(index=False))


if __name__ == "__main__":
    main()