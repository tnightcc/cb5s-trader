# -*- coding: utf-8 -*-
"""队列实验：满仓时把信号排队，等仓位空出且价格仍有效再进

对比：
  · threshold：只用 ML 阈值过滤，先到先得
  · queue：在 threshold 基础上，满仓时把信号放入队列；
           槽位空出后，按分数从高到低、且仍满足价格区间的信号才入场

需要按 3 秒 K 线模拟，因为要判断“槽位空出时的当前价格”。
"""
import bisect
import os
import pickle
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
from ml.build_events import label_event  # noqa: E402
from src.feed import ticks_to_bars  # noqa: E402

SCORED = os.environ.get("ML_SCORED", os.path.join(ROOT, "ml", "events_scored.csv"))
TICKS = os.path.join(ROOT, "data", "tdx")


def load_bars(ymd, codes):
    with open(os.path.join(TICKS, f"ticks_{ymd}.pkl"), "rb") as f:
        raw = pickle.load(f)
    out = {}
    for c in codes:
        bs = ticks_to_bars(raw.get(c, []), S.BAR_SECONDS)
        if bs:
            out[c] = bs
    return out


def simulate(events, queue_seconds=0, price_lo=-0.005, price_hi=0.01,
             max_positions=2, order_amount=20000, init_cash=100000.0,
             use_threshold=True, rank=False, reserve=False):
    ev = events.copy()
    ev["code"] = ev["code"].astype(str)   # CSV 里 code 被读成整数，统一成字符串
    if rank:
        ev = ev.sort_values(["date", "sec", "score"], ascending=[True, True, False])
    else:
        ev = ev.sort_values(["date", "sec"], ascending=[True, True])
    cash = float(init_cash)
    peak = cash
    max_dd = 0.0
    trades = 0
    queue_entries = 0
    queue_taken = 0
    sk_full = 0
    sk_queue_invalid = 0
    avg_conc_sum = avg_conc_n = 0

    for date, group in ev.groupby("date", sort=True):
        ymd = int(date)
        codes = sorted(group["code"].unique())
        bars = load_bars(ymd, codes)
        # code -> sec -> idx
        sec_idx = {}
        for c, bs in bars.items():
            sec_idx[c] = {b.sec: i for i, b in enumerate(bs)}
        all_secs = sorted({b.sec for bs in bars.values() for b in bs})
        events_by_sec = {}
        for _, e in group.iterrows():
            events_by_sec.setdefault(int(e["sec"]), []).append(e)

        pos = {}
        cooldown = {}
        queue = []

        def close_due(sec):
            nonlocal cash, trades
            for c in list(pos):
                p = pos[c]
                if p["exit_sec"] <= sec:
                    cash += p["principal"] * (1 + p["ret"])
                    trades += 1
                    if p["reason"] == "止损":
                        cooldown[c] = p["exit_sec"] + S.COOLDOWN_MINUTES * 60
                    del pos[c]

        def open_pos(e, sec, entry_px, label):
            nonlocal cash, avg_conc_sum, avg_conc_n
            principal_budget = min(order_amount,
                                   (cash + sum(x["principal"] for x in pos.values()))
                                   * S.MAX_POSITION_PCT, cash)
            qty = int(principal_budget / (entry_px * S.LOT_SIZE)) * S.LOT_SIZE
            if qty < S.LOT_SIZE:
                return False
            principal = qty * entry_px
            cash -= principal
            pos[e["code"]] = dict(
                exit_sec=sec + int(label["hold_bars"]) * S.BAR_SECONDS,
                principal=principal, ret=float(label["net_pnl"]),
                reason=label.get("exit_reason", ""))
            avg_conc_sum += len(pos)
            avg_conc_n += 1
            return True

        for sec in all_secs:
            close_due(sec)
            # 新事件
            for e in events_by_sec.get(sec, []):
                if use_threshold and float(e["score"]) < float(e["threshold"]):
                    continue
                if reserve and len(pos) >= 1 and float(e["score"]) < float(e["threshold"]):
                    continue
                if int(e["sec"]) != sec:
                    continue
                if e["code"] in pos or sec < cooldown.get(e["code"], -1):
                    continue
                if len(pos) < max_positions:
                    if open_pos(e, sec, float(e["entry"]), e):
                        continue
                    else:
                        continue
                # 满仓：入队
                sk_full += 1
                if queue_seconds > 0:
                    queue.append(dict(e=e, entry_sec=sec))
                    queue_entries += 1
            # 队列：槽位空出后尝试入场
            if queue and queue_seconds > 0:
                queue = [q for q in queue if sec - q["entry_sec"] <= queue_seconds]
                queue.sort(key=lambda q: -float(q["e"]["score"]))
                while queue and len(pos) < max_positions:
                    q = queue[0]
                    e = q["e"]
                    c = e["code"]
                    if c in pos or sec < cooldown.get(c, -1):
                        queue.pop(0)
                        continue
                    bs = bars.get(c)
                    ci = sec_idx.get(c, {})
                    idx = ci.get(sec)
                    if idx is None or idx >= len(bs):
                        queue.pop(0)
                        continue
                    cur_px = bs[idx].close
                    orig = float(e["entry"])
                    if not (orig * (1 + price_lo) <= cur_px <= orig * (1 + price_hi)):
                        sk_queue_invalid += 1
                        queue.pop(0)
                        continue
                    label = label_event(bs, idx, cur_px)
                    if open_pos(e, sec, cur_px, label):
                        queue_taken += 1
                    queue.pop(0)

        close_due(10 ** 9)
        peak = max(peak, cash)
        max_dd = min(max_dd, cash / peak - 1)

    return dict(final=cash, total=cash / init_cash - 1, max_dd=max_dd,
                trades=trades, queue_entries=queue_entries,
                queue_taken=queue_taken,
                sk_queue_invalid=sk_queue_invalid, sk_full=sk_full,
                avg_concurrency=(avg_conc_sum / avg_conc_n
                                 if avg_conc_n else 0.0))


def main():
    ev = pd.read_csv(SCORED, encoding="utf-8-sig")
    print(f"样本外事件 {len(ev)}，交易日 {ev['date'].nunique()}\n")
    cases = [
        ("baseline", dict(use_threshold=False)),
        ("rank", dict(use_threshold=False, rank=True)),
        ("threshold", dict(use_threshold=True)),
        ("reserve", dict(use_threshold=False, reserve=True)),
        ("threshold+queue60", dict(use_threshold=True, queue_seconds=60)),
        ("threshold+queue300", dict(use_threshold=True, queue_seconds=300)),
        ("threshold+queue900", dict(use_threshold=True, queue_seconds=900)),
    ]
    for name, kw in cases:
        r = simulate(ev, **kw)
        print(f"{name:<22} trades={r['trades']:>3} total={r['total']*100:>+7.2f}% "
              f"dd={r['max_dd']*100:>+7.2f}% qin={r['queue_entries']:>3} "
              f"qtaken={r['queue_taken']:>3} invalid={r['sk_queue_invalid']:>3}")


if __name__ == "__main__":
    main()


