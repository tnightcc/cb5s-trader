# -*- coding: utf-8 -*-
"""加入现金约束后，重新测试持仓上限

之前 capacity_study.py 没有扣现金，6 个仓位 × 2 万 = 12 万 > 初始 10 万，结果失真。
本脚本真实模拟：
  cash 10 万；每笔本金不超过 min(ORDER_AMOUNT, 权益×MAX_POSITION_PCT, 可用现金)；
  开仓扣本金，平仓归还本金+净收益；逐日复利。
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


def sim(events, max_positions=2, order_amount=20000, init_cash=100_000.0):
    ev = events.copy()
    if "score" not in ev.columns:
        ev["score"] = 0.0
    ev = ev.sort_values(["date", "sec", "score"], ascending=[True, True, False])
    cash = float(init_cash)
    peak = cash
    max_dd = 0.0
    pos = {}
    cooldown = {}
    trades = 0
    sk_full = 0
    sk_cash = 0
    sk_other = 0
    concurrency_sum = 0
    concurrency_n = 0

    for date, group in ev.groupby("date", sort=True):
        for _, e in group.iterrows():
            sec = int(e["sec"])
            # 先平仓到期持仓
            for c in list(pos):
                p = pos[c]
                if p["exit_sec"] <= sec:
                    cash += p["principal"] * (1 + p["ret"])
                    trades += 1
                    if p["reason"] == "止损":
                        cooldown[c] = p["exit_sec"] + S.COOLDOWN_MINUTES * 60
                    del pos[c]
            if sec < cooldown.get(e["code"], -1):
                sk_other += 1
                continue
            if e["code"] in pos:
                sk_other += 1
                continue
            if len(pos) >= max_positions:
                sk_full += 1
                continue
            equity = cash + sum(p["principal"] for p in pos.values())
            budget = min(order_amount, equity * S.MAX_POSITION_PCT, cash)
            entry_px = float(e["entry"])
            qty = int(budget / (entry_px * S.LOT_SIZE)) * S.LOT_SIZE
            if qty < S.LOT_SIZE:
                sk_cash += 1
                continue
            principal = qty * entry_px
            cash -= principal
            pos[e["code"]] = dict(
                exit_sec=sec + int(e["hold_bars"]) * S.BAR_SECONDS,
                principal=principal, ret=float(e["net_pnl"]),
                reason=e.get("exit_reason", ""))
            concurrency_sum += len(pos)
            concurrency_n += 1
        # 日终强平
        for c, p in list(pos.items()):
            cash += p["principal"] * (1 + p["ret"])
            trades += 1
            del pos[c]
        peak = max(peak, cash)
        max_dd = min(max_dd, cash / peak - 1)

    return dict(final=cash, total=cash / init_cash - 1, max_dd=max_dd,
                trades=trades, skip_full=sk_full, skip_cash=sk_cash,
                skip_other=sk_other,
                avg_concurrency=(concurrency_sum / concurrency_n
                                 if concurrency_n else 0.0))


def main():
    df = pd.read_csv(EVENTS, encoding="utf-8-sig")
    df, _ = prepare(df)
    dates = sorted(df["date"].unique())
    folds = make_folds(dates)
    test_dates = [d for _, te in folds for d in te]
    ev = df[df["date"].isin(test_dates)]
    print(f"样本外事件 {len(ev)}（{len(test_dates)} 天），初始资金 100,000，每笔目标 20,000\n")

    print(f"{'持仓上限':>8}{'交易':>6}{'总收益':>10}{'最大回撤':>10}"
          f"{'满仓跳过':>9}{'现金不足':>9}{'平均持仓':>9}")
    for mp in (1, 2, 3, 4, 5, 6, 8, 10, 13):
        r = sim(ev, max_positions=mp)
        print(f"{mp:>8}{r['trades']:>6}{r['total']*100:>+9.2f}%"
              f"{r['max_dd']*100:>+9.2f}%{r['skip_full']:>9}{r['skip_cash']:>9}"
              f"{r['avg_concurrency']:>9.2f}")

    print("\n=== 提高上限时同时降低每笔金额（同资金分散）===")
    print(f"{'持仓':>5}{'每笔':>8}{'交易':>6}{'总收益':>10}{'最大回撤':>10}"
          f"{'满仓跳过':>9}{'现金不足':>9}")
    for mp, amt in ((2, 20000), (3, 15000), (4, 10000), (5, 8000),
                    (6, 6000), (8, 4000), (10, 3000)):
        r = sim(ev, max_positions=mp, order_amount=amt)
        print(f"{mp:>5}{amt:>8}{r['trades']:>6}{r['total']*100:>+9.2f}%"
              f"{r['max_dd']*100:>+9.2f}%{r['skip_full']:>9}{r['skip_cash']:>9}")


if __name__ == "__main__":
    main()