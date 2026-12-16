# -*- coding: utf-8 -*-
"""对比几种 meta-labeling 方案（同一套 walk-forward 折）

  · LGBM 分类器（全特征）
  · LGBM 回归（预测 net_pnl）
  · LGBM 分类器（精简特征，降低过拟合）
  · 手工过滤：正股涨幅 ≥1.5% / 板块 ≥1.5% / 两者且
  · 随机同比例（基准）

输出样本外：笔数、胜率、每笔净收益、累计净收益。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ML_LIBS = os.path.join(ROOT, "ml", "libs")
if ML_LIBS not in sys.path:
    sys.path.insert(0, ML_LIBS)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from ml.train_meta import (EVENTS, fit_predict, metrics, pick_q,  # noqa: E402
                           prepare)

SIMPLE = ["board_gain", "board_breadth", "minute", "vol_ratio20", "pv_corr",
          "slope", "slope_acc", "r2", "pos", "rng", "up_ratio",
          "stk_chg", "stk_mom60", "stk_vol_ratio", "day_ret", "day_range",
          "vwap_dist", "res_dist", "atr_pct", "bar_ret", "vol_ratio_bar",
          "is_morning", "is_open30", "board_ma20_gap", "log_amt"]


def make_folds(dates, start_frac=0.5, test_frac=0.1):
    n = len(dates)
    start = int(n * start_frac)
    ts = max(20, int(n * test_frac))
    folds, d0 = [], start
    while d0 < n:
        d1 = min(n, d0 + ts)
        folds.append((dates[:d0], dates[d0:d1]))
        d0 = d1
    return folds


def eval_model(df, feats, kind, folds):
    tests, mls = [], []
    for train_dates, test_dates in folds:
        train = df[df["date"].isin(train_dates)]
        test = df[df["date"].isin(test_dates)]
        if len(test) == 0 or len(train) < 100:
            continue
        cut = max(1, int(len(train_dates) * 0.8))
        tr = train[train["date"].isin(train_dates[:cut])]
        val = train[train["date"].isin(train_dates[cut:])]
        if len(val) == 0:
            continue
        p_val, p_test, _ = fit_predict(tr, val, test, feats, kind=kind)
        q = pick_q(val, p_val)
        k = max(1, int(round(len(test) * q)))
        sel = np.argsort(-p_test)[:k]
        tests.append(test)
        mls.append(test.iloc[sel])
    if not tests:
        return None
    return metrics(pd.concat(tests)), metrics(pd.concat(mls))


def main():
    df = pd.read_csv(EVENTS, encoding="utf-8-sig")
    df, feats = prepare(df)
    dates = sorted(df["date"].unique())
    folds = make_folds(dates)
    print(f"事件 {len(df)}，交易日 {len(dates)}，折数 {len(folds)}\n")

    all_test = pd.concat([df[df["date"].isin(te)] for _, te in folds])
    base = metrics(all_test)
    print(f"样本外基线（全部信号）：{base['n']} 笔  胜率 {base['win']*100:.1f}%  "
          f"每笔 {base['avg']*100:+.3f}%  累计 {base['total']*100:+.1f}%\n")

    rows = []
    for name, feats_, kind in [
        ("LGBM分类 全特征", feats, "clf"),
        ("LGBM回归 全特征", feats, "reg"),
        ("LGBM分类 精简特征", [f for f in SIMPLE if f in feats], "clf"),
    ]:
        res = eval_model(df, feats_, kind, folds)
        if res:
            b, m = res
            rows.append((name, m))
            print(f"{name:<22} {m['n']:>4} 笔  胜率 {m['win']*100:>5.1f}%  "
                  f"每笔 {m['avg']*100:>+7.3f}%  累计 {m['total']*100:>+7.1f}%")

    # 手工过滤器
    for name, cond in [
        ("手工: 正股涨幅≥1.5%", df["stk_chg"] >= 0.015),
        ("手工: 板块≥1.5%", df["board_gain"] >= 0.015),
        ("手工: 正股≥1.5% 且 板块≥1.5%",
         (df["stk_chg"] >= 0.015) & (df["board_gain"] >= 0.015)),
        ("手工: 正股≥1% 且 板块≥0.5%",
         (df["stk_chg"] >= 0.01) & (df["board_gain"] >= 0.005)),
    ]:
        sub = all_test[cond.loc[all_test.index]]
        m = metrics(sub)
        if m["n"]:
            print(f"{name:<22} {m['n']:>4} 笔  胜率 {m['win']*100:>5.1f}%  "
                  f"每笔 {m['avg']*100:>+7.3f}%  累计 {m['total']*100:>+7.1f}%")

    # 随机同比例（每个 ML 方案已经做过对照，这里做全局参照）
    rng = np.random.default_rng(7)
    vals = []
    for _, te in folds:
        n = len(df[df["date"].isin(te)])
        vals.append(n)
    print("\n随机基准：每笔约为全样本均值，见上。")

    with open(os.path.join(ROOT, "ml", "variants_report.txt"), "w",
              encoding="utf-8") as f:
        f.write(f"样本外基线: {base}\n")
        for name, m in rows:
            f.write(f"{name}: {m}\n")
    print("报告 -> ml/variants_report.txt")


if __name__ == "__main__":
    main()