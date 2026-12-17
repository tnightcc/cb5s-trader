# -*- coding: utf-8 -*-
"""持仓上限研究：满仓错过的信号到底有多少、值不值钱

用法：python ml/capacity_study.py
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
from ml.portfolio_sim import make_folds  # noqa: E402
from ml.train_meta import EVENTS, prepare  # noqa: E402


def sim(events, max_positions=2, order_amount=None, init_cash=100_000.0):
    order_amount = order_amount or S.ORDER_AMOUNT
    ev = events.copy()
    if "score" not in ev.columns:
        ev["score"] = 0.0
    ev = ev.sort_values(["date", "sec", "score"], ascending=[True, True, False])
    equity = init_cash
    peak = equity
    max_dd = 0.0
    pos = {}
    cooldown = {}
    trades = 0
    skipped_full = 0
    skipped_pnls = []
    taken_pnls = []

    for date, group in ev.groupby("date", sort=True):
        for _, e in group.iterrows():
            sec = int(e["sec"])
            for c in list(pos):
                p = pos[c]
                if p["exit_sec"] <= sec:
                    equity += p["pnl"]
                    trades += 1
                    taken_pnls.append(p["ret"])
                    if p["reason"] == "止损":
                        cooldown[c] = p["exit_sec"] + S.COOLDOWN_MINUTES * 60
                    del pos[c]
            if sec < cooldown.get(e["code"], -1):
                continue
            if e["code"] in pos:
                continue
            if len(pos) >= max_positions:
                skipped_full += 1
                skipped_pnls.append(float(e["net_pnl"]))
                continue
            entry_px = float(e["entry"])
            budget = min(order_amount, equity * S.MAX_POSITION_PCT)
            qty = int(budget / (entry_px * S.LOT_SIZE)) * S.LOT_SIZE
            if qty < S.LOT_SIZE:
                continue
            ret = float(e["net_pnl"])
            pnl = qty * entry_px * ret
            pos[e["code"]] = dict(
                exit_sec=sec + int(e["hold_bars"]) * S.BAR_SECONDS,
                qty=qty, pnl=pnl, reason=e.get("exit_reason", ""), ret=ret)
        for c in list(pos):
            p = pos[c]
            equity += p["pnl"]
            trades += 1
            taken_pnls.append(p["ret"])
            del pos[c]
        peak = max(peak, equity)
        max_dd = min(max_dd, equity / peak - 1)

    return dict(total_return=equity / init_cash - 1, max_dd=max_dd,
                trades=trades, final=equity,
                skipped_full=skipped_full,
                skipped_avg=(float(np.mean(skipped_pnls)) if skipped_pnls else 0.0),
                taken_avg=(float(np.mean(taken_pnls)) if taken_pnls else 0.0))


def main():
    df = pd.read_csv(EVENTS, encoding="utf-8-sig")
    df, _ = prepare(df)
    dates = sorted(df["date"].unique())
    folds = make_folds(dates)
    test_dates = [d for _, te in folds for d in te]
    ev = df[df["date"].isin(test_dates)]

    print(f"样本外事件 {len(ev)}（{len(test_dates)} 天）\n")
    print("=== 只改持仓上限（每笔 2 万，初始 10 万）===")
    print(f"{'持仓上限':>8}{'交易':>6}{'总收益':>10}{'最大回撤':>10}"
          f"{'满仓跳过':>9}{'跳过均值':>10}{'已做均值':>10}")
    for mp in (1, 2, 3, 4, 5, 6):
        r = sim(ev, max_positions=mp)
        print(f"{mp:>8}{r['trades']:>6}{r['total_return']*100:>+9.2f}%"
              f"{r['max_dd']*100:>+9.2f}%{r['skipped_full']:>9}"
              f"{r['skipped_avg']*100:>+9.3f}%{r['taken_avg']*100:>+9.3f}%")

    print("\n=== 持仓上限=4 时，改每笔金额 ===")
    print(f"{'每笔金额':>10}{'交易':>6}{'总收益':>10}{'最大回撤':>10}")
    for amt in (5000, 10000, 15000, 20000):
        r = sim(ev, max_positions=4, order_amount=amt)
        print(f"{amt:>10}{r['trades']:>6}{r['total_return']*100:>+9.2f}%"
              f"{r['max_dd']*100:>+9.2f}%")

    print("\n=== 持仓上限=2 时，改每笔金额（资金利用率对比）===")
    for amt in (10000, 20000, 30000, 40000):
        r = sim(ev, max_positions=2, order_amount=amt)
        print(f"每笔 {amt:>6}  交易 {r['trades']:>3}  "
              f"总收益 {r['total_return']*100:>+7.2f}%  "
              f"回撤 {r['max_dd']*100:>+7.2f}%")


if __name__ == "__main__":
    main()