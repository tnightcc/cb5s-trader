# -*- coding: utf-8 -*-
"""组合级模拟：把事件级信号放进"带约束的账户"里看资金曲线

与事件级评估的区别：
  · 有资金、按金额下单（settings.ORDER_AMOUNT）
  · 最多同时持有 MAX_POSITIONS=2 只
  · 同一时刻多个信号按分数从高到低优先
  · 止损后 COOLDOWN_MINUTES 冷却
  · 逐日复利，计算总收益/最大回撤/胜率
  · 对比：基线全部信号 vs ML 过滤 vs 随机同数量 vs 手工板块≥1.5%

做法：使用事件表里已经算好的入场价、出场时间（hold_bars）和净收益；
      用事件流模拟组合，不需要重新扫描 K 线。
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

import settings as S  # noqa: E402
from ml.train_meta import (EVENTS, fit_predict, pick_q, prepare)  # noqa: E402


def simulate_portfolio(events: pd.DataFrame, init_cash=100_000.0,
                       order_amount=None, max_positions=None,
                       cooldown_minutes=None):
    """事件流组合模拟；返回逐日权益和统计"""
    if events is None or len(events) == 0:
        return None
    order_amount = order_amount or S.ORDER_AMOUNT
    max_positions = max_positions or S.MAX_POSITIONS
    cooldown_sec = (cooldown_minutes or S.COOLDOWN_MINUTES) * 60

    ev = events.copy()
    if "score" not in ev.columns:
        ev["score"] = 0.0
    ev = ev.sort_values(["date", "sec", "score"], ascending=[True, True, False])

    equity = float(init_cash)
    peak = equity
    max_dd = 0.0
    daily = []
    trades = []
    pos = {}          # code -> dict(exit_sec, qty, pnl, reason, entry)
    cooldown = {}     # code -> until_sec

    for date, group in ev.groupby("date", sort=True):
        day_start_eq = equity
        for _, e in group.iterrows():
            sec = int(e["sec"])
            # 先处理已到出场时间的持仓
            for c in list(pos.keys()):
                p = pos[c]
                if p["exit_sec"] <= sec:
                    equity += p["pnl"]
                    trades.append(dict(date=date, code=c, entry=p["entry"],
                                       exit_reason=p["reason"],
                                       pnl=p["pnl"], ret=p["ret"]))
                    if p["reason"] == "止损":
                        cooldown[c] = p["exit_sec"] + cooldown_sec
                    del pos[c]
            if sec < cooldown.get(e["code"], -1):
                continue
            if e["code"] in pos:
                continue
            if len(pos) >= max_positions:
                continue
            entry_px = float(e["entry"])
            budget = min(order_amount, equity * S.MAX_POSITION_PCT)
            qty = int(budget / (entry_px * S.LOT_SIZE)) * S.LOT_SIZE
            if qty < S.LOT_SIZE:
                continue
            ret = float(e["net_pnl"])
            pnl = qty * entry_px * ret
            exit_sec = sec + int(e["hold_bars"]) * S.BAR_SECONDS
            pos[e["code"]] = dict(exit_sec=exit_sec, qty=qty, pnl=pnl,
                                  reason=e.get("exit_reason", ""), entry=entry_px,
                                  ret=ret)
        # 日终强平（事件标签本来就是当日收盘/超时出场）
        for c, p in list(pos.items()):
            equity += p["pnl"]
            trades.append(dict(date=date, code=c, entry=p["entry"],
                               exit_reason=p["reason"], pnl=p["pnl"], ret=p["ret"]))
            del pos[c]
        daily.append((date, equity))
        peak = max(peak, equity)
        max_dd = min(max_dd, equity / peak - 1)

    if not daily:
        return None
    final = daily[-1][1]
    n = len(trades)
    wins = sum(1 for t in trades if t["pnl"] > 0)
    return dict(final=final, total_return=final / init_cash - 1,
                max_dd=max_dd, trades=n, win_rate=wins / n if n else 0,
                avg_trade=(wins and sum(t["ret"] for t in trades) / n) or 0,
                daily=daily, trade_list=trades)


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


def main():
    df = pd.read_csv(EVENTS, encoding="utf-8-sig")
    df, feats = prepare(df)
    dates = sorted(df["date"].unique())
    folds = make_folds(dates)
    print(f"事件 {len(df)}，交易日 {len(dates)}，折数 {len(folds)}")

    all_test_events = []
    ml_events = []
    hand_board_events = []
    fold_counts = []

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
        # 用验证集分数确定概率阈值（不用测试集分布）
        pv = np.sort(p_val)
        kth = max(1, int(round(len(pv) * q)))
        th = pv[-kth]
        sel = test.assign(score=p_test)
        sel_ml = sel[sel["score"] >= th]
        all_test_events.append(test)
        ml_events.append(sel_ml)
        hand_board_events.append(test[test["board_gain"] >= 0.015])
        fold_counts.append(len(sel_ml))
        print(f"折{fi} {test_dates[0]}~{test_dates[-1]}  "
              f"测试 {len(test)} 笔  q={q:.1f}  阈值={th:.3f}  "
              f"ML选中 {len(sel_ml)} 笔  板块选中 {sum(test.board_gain>=0.015)} 笔")

    base_events = pd.concat(all_test_events) if all_test_events else None
    ml_all = pd.concat(ml_events) if ml_events else None
    board_all = pd.concat(hand_board_events) if hand_board_events else None

    print("\n=== 组合级模拟（初始资金 10 万，最多持仓 2 只，按金额下单）===")
    for name, ev in [("基线（全部信号）", base_events),
                     ("ML 过滤", ml_all),
                     ("手工：板块≥1.5%", board_all)]:
        r = simulate_portfolio(ev)
        if r:
            print(f"{name:<18} 交易 {r['trades']:>3} 笔  胜率 {r['win_rate']*100:>5.1f}%  "
                  f"总收益 {r['total_return']*100:>+8.2f}%  最大回撤 {r['max_dd']*100:>+8.2f}%  "
                  f"期末 {r['final']:>12,.0f}")

    # 随机同数量（每折取与 ML 相同数量的事件）
    rng = np.random.default_rng(2026)
    if ml_all is not None and base_events is not None:
        rnd_totals, rnd_trades = [], []
        for _ in range(200):
            picks = []
            for fi, (_, test_dates) in enumerate(folds):
                if fi >= len(fold_counts):
                    continue
                test = df[df["date"].isin(test_dates)]
                k = min(fold_counts[fi], len(test))
                if k > 0:
                    idx = rng.choice(len(test), size=k, replace=False)
                    picks.append(test.iloc[idx])
            if not picks:
                continue
            r = simulate_portfolio(pd.concat(picks))
            if r:
                rnd_totals.append(r["total_return"])
                rnd_trades.append(r["trades"])
        if rnd_totals:
            print(f"\n随机同数量（200 次）：总收益均值 {np.mean(rnd_totals)*100:+.2f}%  "
                  f"5%~95% [{np.percentile(rnd_totals,5)*100:+.2f}%, "
                  f"{np.percentile(rnd_totals,95)*100:+.2f}%]  "
                  f"交易数均值 {np.mean(rnd_trades):.0f}")

    # 基准：把 ML 过滤后的组合权益曲线与基线比较，输出每日
    for name, ev in [("base", base_events), ("ml", ml_all)]:
        r = simulate_portfolio(ev)
        if r:
            with open(os.path.join(ROOT, "ml", f"equity_{name}.csv"), "w",
                      encoding="utf-8-sig") as f:
                f.write("date,equity\n")
                for d, e in r["daily"]:
                    f.write(f"{d},{e:.2f}\n")


if __name__ == "__main__":
    main()