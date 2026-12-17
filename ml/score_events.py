# -*- coding: utf-8 -*-
"""给样本外事件打上 walk-forward LightGBM 分数和每折阈值

输出 ml/events_scored.csv：
  - 只包含样本外（测试段）事件
  - score = 分类器预测的"该笔净收益为正"的概率
  - threshold = 该折在验证集上选出的概率阈值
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

from ml.portfolio_sim import make_folds  # noqa: E402
from ml.train_meta import (EVENTS, fit_predict, pick_q, prepare)  # noqa: E402

OUT = os.environ.get("ML_SCORED", os.path.join(ROOT, "ml", "events_scored.csv"))


def main():
    df = pd.read_csv(EVENTS, encoding="utf-8-sig")
    df, feats = prepare(df)
    dates = sorted(df["date"].unique())
    folds = make_folds(dates)
    scored = []
    for fi, (train_dates, test_dates) in enumerate(folds, 1):
        train = df[df["date"].isin(train_dates)]
        test = df[df["date"].isin(test_dates)]
        if len(test) == 0 or len(train) < 100:
            continue
        cut = max(1, int(len(train_dates) * 0.8))
        tr = train[train["date"].isin(train_dates[:cut])]
        val = train[train["date"].isin(train_dates[cut:])]
        p_val, p_test, _ = fit_predict(tr, val, test, feats, kind="clf")
        q = pick_q(val, p_val)
        pv = np.sort(p_val)
        k = max(1, int(round(len(pv) * q)))
        th = pv[-k]
        t = test.assign(score=p_test, threshold=th, fold=fi, q=q)
        scored.append(t)
        print(f"折{fi} {test_dates[0]}~{test_dates[-1]} test={len(test)} "
              f"q={q:.1f} th={th:.3f}")
    out = pd.concat(scored)
    out.to_csv(OUT, index=False, encoding="utf-8-sig")
    print(f"\n样本外事件 {len(out)} -> {OUT}")


if __name__ == "__main__":
    main()
