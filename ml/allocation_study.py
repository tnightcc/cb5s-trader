# -*- coding: utf-8 -*-
"""分配机制实验：排序 / 强度门槛 / 保留仓位

使用 ml/events_scored.csv（walk-forward 样本外事件 + ML 分数 + 每折阈值）。
所有方案共用：初始 10 万、每笔 2 万、持仓上限 2、现金约束、逐日复利。

  baseline  先到先得（不排序、不设门槛）
  rank      同一秒内按 ML 分数从高到低
  threshold 全部信号中只做 score ≥ 阈值
  reserve   第一个仓位照常；第二个仓位只留给 score ≥ 阈值
  reserve3  同上，但允许最多 3 个仓位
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

SCORED = os.environ.get("ML_SCORED", os.path.join(ROOT, "ml", "events_scored.csv"))


def simulate(events, max_positions=2, order_amount=20000, init_cash=100000.0,
             rank=False, use_threshold=False, reserve=False):
    ev = events.copy()
    sort_cols = ["date", "sec"] + (["score"] if rank else [])
    asc = [True, True] + ([False] if rank else [])
    ev = ev.sort_values(sort_cols, ascending=asc)

    cash = float(init_cash)
    peak = cash
    max_dd = 0.0
    pos = {}
    cooldown = {}
    trades = 0
    sk_full = sk_cash = sk_rule = 0
    conc_sum = conc_n = 0

    for date, group in ev.groupby("date", sort=True):
        for _, e in group.iterrows():
            sec = int(e["sec"])
            for c in list(pos):
                p = pos[c]
                if p["exit_sec"] <= sec:
                    cash += p["principal"] * (1 + p["ret"])
                    trades += 1
                    if p["reason"] == "止损":
                        cooldown[c] = p["exit_sec"] + S.COOLDOWN_MINUTES * 60
                    del pos[c]

            if sec < cooldown.get(e["code"], -1):
                sk_rule += 1
                continue
            if e["code"] in pos:
                sk_rule += 1
                continue
            if len(pos) >= max_positions:
                sk_full += 1
                continue

            th = e.get("threshold", 0.5)
            if use_threshold and float(e["score"]) < float(th):
                sk_rule += 1
                continue
            if reserve and len(pos) >= 1 and float(e["score"]) < float(th):
                sk_rule += 1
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
            conc_sum += len(pos)
            conc_n += 1

        for c, p in list(pos.items()):
            cash += p["principal"] * (1 + p["ret"])
            trades += 1
            del pos[c]
        peak = max(peak, cash)
        max_dd = min(max_dd, cash / peak - 1)

    return dict(final=cash, total=cash / init_cash - 1, max_dd=max_dd,
                trades=trades, skip_full=sk_full, skip_cash=sk_cash,
                skip_rule=sk_rule,
                avg_concurrency=(conc_sum / conc_n if conc_n else 0.0))


def main():
    ev = pd.read_csv(SCORED, encoding="utf-8-sig")
    print(f"样本外事件 {len(ev)}，交易日 {ev['date'].nunique()}，"
          f"初始 100,000，每笔 20,000\n")

    cases = [
        ("baseline 先到先得", dict()),
        ("rank 按分数排序", dict(rank=True)),
        ("threshold 强度门槛", dict(use_threshold=True)),
        ("reserve 留一个强信号位", dict(reserve=True)),
        ("rank+reserve", dict(rank=True, reserve=True)),
        ("threshold+rank", dict(use_threshold=True, rank=True)),
        ("threshold 最多3仓", dict(use_threshold=True, max_positions=3)),
        ("threshold 最多3仓+rank", dict(use_threshold=True, max_positions=3, rank=True)),
        ("reserve 最多3仓", dict(reserve=True, max_positions=3)),
        ("rank 最多3仓", dict(rank=True, max_positions=3)),
    ]
    print(f"{'方案':<26}{'交易':>5}{'总收益':>10}{'最大回撤':>10}"
          f"{'满仓跳过':>8}{'规则跳过':>8}{'平均持仓':>8}")
    for name, kw in cases:
        r = simulate(ev, **kw)
        print(f"{name:<26}{r['trades']:>5}{r['total']*100:>+9.2f}%"
              f"{r['max_dd']*100:>+9.2f}%{r['skip_full']:>8}"
              f"{r['skip_rule']:>8}{r['avg_concurrency']:>8.2f}")

    # 强度门槛/保留阈值敏感性：换几个分位数阈值
    print("\n=== 阈值/保留阈值敏感性 ===")
    for q in (0.5, 0.6, 0.7, 0.8):
        th = ev["score"].quantile(q)
        sub = ev.copy()
        sub["threshold"] = th
        for name, kw in [("threshold", dict(use_threshold=True, max_positions=2)),
                         ("reserve", dict(reserve=True, max_positions=2))]:
            r = simulate(sub, **kw)
            print(f"  q={q:.1f} score>={th:.3f} {name:<9} "
                  f"trade={r['trades']:>3} total={r['total']*100:>+7.2f}% "
                  f"dd={r['max_dd']*100:>+7.2f}% skipRule={r['skip_rule']}")

    print("\n说明：阈值用全样本分位只用于敏感性展示；正式评估应使用每折验证集阈值。")


if __name__ == "__main__":
    main()

