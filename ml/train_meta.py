# -*- coding: utf-8 -*-
"""Meta-labeling：用 LightGBM 给突破信号打分，过滤后再交易

流程：
  1. 读取 ml/events.csv（事件级特征 + 标签）
  2. 按时间做 expanding walk-forward：
       初始训练 = 前 50% 交易日
       之后每次用「此前全部数据」训练，预测接下来的 40 天，共 5 折
       每折从训练段末尾 20% 选过滤比例 q（只看训练/验证，不看测试）
  3. 对比：全部信号 vs ML 过滤 vs 随机同比例过滤
  4. 输出每折、汇总结果 + 特征重要性
"""
import os
import sys
import warnings

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ML_LIBS = os.path.join(ROOT, "ml", "libs")
if ML_LIBS not in sys.path:
    sys.path.insert(0, ML_LIBS)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import lightgbm as lgb  # noqa: E402

warnings.filterwarnings("ignore")

EVENTS = os.environ.get("ML_EVENTS", os.path.join(ROOT, "ml", "events.csv"))
REPORT = os.environ.get("ML_REPORT", os.path.join(ROOT, "ml", "meta_report.txt"))

DROP = {"date", "code", "idx", "t", "sec", "entry", "pnl_pct", "net_pnl",
        "win", "exit_reason", "hold_bars", "max_favorable", "exit_idx",
        "exit_price", "strict_pass"}
Q_GRID = [1.0, 0.8, 0.7, 0.6, 0.5, 0.4, 0.3, 0.2]


def prepare(df):
    df = df.copy()
    df["dow"] = pd.to_datetime(df["date"].astype(str), format="%Y%m%d").dt.dayofweek
    df["log_amt"] = np.log1p(df["amt"].clip(lower=0))
    feats = [c for c in df.columns if c not in DROP and df[c].dtype != object]
    return df, feats


def metrics(sub):
    if sub is None or len(sub) == 0:
        return dict(n=0, win=0.0, avg=0.0, total=0.0)
    return dict(n=len(sub),
                win=float((sub["net_pnl"] > 0).mean()),
                avg=float(sub["net_pnl"].mean()),
                total=float(sub["net_pnl"].sum()))


def pick_q(val_df, score, min_events=20):
    """在验证集上按 q 网格选过滤比例，目标 = 总净收益最大"""
    best = (1.0, -1e18)
    if len(val_df) == 0:
        return 1.0
    order = np.argsort(-score)
    for q in Q_GRID:
        k = max(min_events, int(round(len(val_df) * q)))
        k = min(k, len(val_df))
        idx = order[:k]
        tot = float(val_df["net_pnl"].iloc[idx].sum())
        if tot > best[1]:
            best = (q, tot)
    return best[0]


def fit_predict(train, val, test, feats, kind="clf"):
    params = dict(
        objective="binary" if kind == "clf" else "regression",
        learning_rate=0.03,
        num_leaves=15,
        min_child_samples=25,
        subsample=0.8,
        subsample_freq=1,
        colsample_bytree=0.8,
        reg_lambda=2.0,
        n_estimators=400,
        random_state=42,
        verbosity=-1,
    )
    if kind == "clf":
        y_tr = train["win"].astype(int).values
    else:
        y_tr = train["net_pnl"].values
    model = lgb.LGBMClassifier(**params) if kind == "clf" else lgb.LGBMRegressor(**params)
    model.fit(train[feats], y_tr,
              eval_set=[(val[feats], val["win"].astype(int).values
                         if kind == "clf" else val["net_pnl"].values)],
              eval_metric="binary_logloss" if kind == "clf" else "l2",
              callbacks=[lgb.early_stopping(40, verbose=False)])
    p_val = model.predict_proba(val[feats])[:, 1] if kind == "clf" else model.predict(val[feats])
    p_test = model.predict_proba(test[feats])[:, 1] if kind == "clf" else model.predict(test[feats])
    return p_val, p_test, model


def main():
    df = pd.read_csv(EVENTS, encoding="utf-8-sig")
    df, feats = prepare(df)
    dates = sorted(df["date"].unique())
    n_dates = len(dates)
    print(f"事件 {len(df)} 条，交易日 {n_dates} 天（{dates[0]} ~ {dates[-1]}）")
    print(f"特征 {len(feats)} 个: {feats}\n")

    baseline = metrics(df)
    print(f"全样本基线：{baseline['n']} 笔  胜率 {baseline['win']*100:.1f}%  "
          f"每笔 {baseline['avg']*100:+.3f}%  累计 {baseline['total']*100:+.1f}%")

    start = int(n_dates * 0.5)
    test_size = max(20, int(n_dates * 0.1))
    folds = []
    d0 = start
    while d0 < n_dates:
        d1 = min(n_dates, d0 + test_size)
        folds.append((dates[:d0], dates[d0:d1]))
        d0 = d1

    all_test = []
    all_ml = []
    all_rand = []
    fold_rows = []
    importances = []
    fold_rand = []

    for fi, (train_dates, test_dates) in enumerate(folds, 1):
        train = df[df["date"].isin(train_dates)]
        test = df[df["date"].isin(test_dates)]
        if len(test) == 0 or len(train) < 100:
            continue
        # 验证集：训练段最后 20% 日期
        n_tr_dates = len(train_dates)
        val_cut = max(1, int(n_tr_dates * 0.8))
        val_dates = train_dates[val_cut:]
        tr = train[train["date"].isin(train_dates[:val_cut])]
        val = train[train["date"].isin(val_dates)]
        if len(val) == 0:
            continue

        p_val, p_test, model = fit_predict(tr, val, test, feats, kind="clf")
        q = pick_q(val, p_val)
        score = p_test
        k = max(1, int(round(len(test) * q)))
        sel = np.argsort(-score)[:k]
        ml_test = test.iloc[sel]
        base = metrics(test)
        ml = metrics(ml_test)

        # 随机同比例：200 次（只用于本折对照）
        rng = np.random.default_rng(100 + fi)
        rnd_totals, rnd_avgs = [], []
        for _ in range(200):
            idx = rng.choice(len(test), size=k, replace=False)
            rnd_totals.append(float(test["net_pnl"].iloc[idx].sum()))
            rnd_avgs.append(float(test["net_pnl"].iloc[idx].mean()))
        rand = dict(n=k, avg=float(np.mean(rnd_avgs)),
                    total=float(np.mean(rnd_totals)))
        fold_rand.append((k, len(test), rnd_totals, rnd_avgs))

        fold_rows.append(dict(fold=fi, test_start=test_dates[0], test_end=test_dates[-1],
                              n_base=base["n"], base_win=base["win"],
                              base_avg=base["avg"], base_total=base["total"],
                              q=q, n_ml=ml["n"], ml_win=ml["win"],
                              ml_avg=ml["avg"], ml_total=ml["total"],
                              rand_avg=rand["avg"], rand_total=rand["total"]))
        all_test.append(test)
        all_ml.append(ml_test)
        all_rand.append((k, test, rng))
        imp = pd.Series(model.feature_importances_, index=feats)
        importances.append(imp)
        print(f"折 {fi} 测试 {test_dates[0]}~{test_dates[-1]}  "
              f"基线 {base['n']}笔 每笔 {base['avg']*100:+.3f}%  "
              f"| ML q={q:.1f} {ml['n']}笔 每笔 {ml['avg']*100:+.3f}%  胜率 {ml['win']*100:.0f}%  "
              f"| 随机每笔 {rand['avg']*100:+.3f}%")

    print("\n" + "=" * 78)
    base_all = metrics(pd.concat(all_test))
    ml_all = metrics(pd.concat(all_ml))
    print(f"样本外汇总：")
    print(f"  基线（全部信号） {base_all['n']} 笔  胜率 {base_all['win']*100:.1f}%  "
          f"每笔 {base_all['avg']*100:+.3f}%  累计 {base_all['total']*100:+.1f}%")
    print(f"  ML 过滤后        {ml_all['n']} 笔  胜率 {ml_all['win']*100:.1f}%  "
          f"每笔 {ml_all['avg']*100:+.3f}%  累计 {ml_all['total']*100:+.1f}%")
    # 随机同比例汇总：按每折的 k 加权
    rnd_total_sims = np.zeros(200)
    rnd_avg_sims = []
    total_k = 0
    for (k, n_test, rnd_totals, rnd_avgs) in fold_rand:
        rnd_total_sims += np.array(rnd_totals)
        total_k += k
    # 每笔均值分布：每折 k * avg 求和 / total_k
    rnd_avg_sims = []
    for j in range(200):
        ssum = 0.0
        for (k, _, _, rnd_avgs) in fold_rand:
            ssum += k * rnd_avgs[j]
        rnd_avg_sims.append(ssum / total_k)
    rnd_avg_sims = np.array(rnd_avg_sims)
    print(f"  随机同比例      每笔均值 {rnd_avg_sims.mean()*100:+.3f}%  "
          f"累计均值 {rnd_total_sims.mean()*100:+.1f}%  "
          f"(5%~95% {np.percentile(rnd_avg_sims,5)*100:+.3f}% ~ "
          f"{np.percentile(rnd_avg_sims,95)*100:+.3f}%)")
    print(f"  ML 每笔在随机分布的分位: "
          f"{(rnd_avg_sims < ml_all['avg']).mean()*100:.0f}%")

    avg_imp = pd.concat(importances, axis=1).mean(axis=1).sort_values(ascending=False)
    print("\n特征重要性（前 12）：")
    print(avg_imp.head(12).to_string())

    with open(REPORT, "w", encoding="utf-8") as f:
        f.write("Meta-labeling 报告\n")
        f.write(f"事件 {len(df)}，交易日 {n_dates}\n\n")
        f.write(f"全样本基线: {baseline}\n")
        f.write(f"样本外基线: {base_all}\n")
        f.write(f"样本外ML: {ml_all}\n")
        f.write(f"随机同比例每笔均值: {float(rnd_avg_sims.mean())}\n")
        f.write(f"随机同比例累计均值: {float(rnd_total_sims.mean())}\n")
        for row in fold_rows:
            f.write(str(row) + "\n")
        f.write("\n特征重要性:\n" + avg_imp.to_string() + "\n")
    print(f"\n报告 -> {REPORT}")


if __name__ == "__main__":
    main()


