# -*- coding: utf-8 -*-
"""日频轮动回测：去弱留强

规则（每天收盘决策，持有到下一天收盘）：
  1. 候选：当天有行情、价格在区间内、有一定成交量
  2. 排序：动量（近 k 日涨幅）
  3. 选前 N 只，可加"单板块上限"
  4. 换手：每天全换 / 跌出前 M 名才换
  5. 成本：换手比例 × 0.22%

对照组：
  - 全市场等权
  - 随机选 N 只（多次模拟）
  - 事后最强（理论上限，用于判断策略天花板）
"""
import os
import pickle
import bisect
import random
import statistics as st
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

COST = 0.0022           # 往返成本
CACHE = os.path.join(ROOT, "data", "daily_all.pkl")


def load():
    with open(CACHE, "rb") as f:
        d = pickle.load(f)
    return d["bars"], d["meta"], d["dates"]


def valid_on(bars, code, day, price_lo=100.0, price_hi=180.0):
    b = bars[code].get(day)
    if not b:
        return None
    if not (price_lo <= b["c"] <= price_hi):
        return None
    if b["v"] <= 0:
        return None
    return b


def momentum(bars, code, day, dates, days):
    """近 days 个交易日涨幅；数据不足返回 None"""
    b = bars[code].get(day)
    if not b:
        return None
    i = bisect.bisect_left(dates, day)
    if i != len(dates) and dates[i] == day:
        pass
    else:
        return None
    if i - days < 0:
        return None
    prev = dates[i - days]
    pb = bars[code].get(prev)
    if not pb or pb["c"] <= 0:
        return None
    return b["c"] / pb["c"] - 1


def run_rotation(bars, meta, dates, lookback=20, top_n=3, hold_rank=8,
                 sector_cap=None, tech_only=False, price_lo=100.0, price_hi=180.0,
                 mode="threshold", reverse=False, by_price=False,
                 rebalance_every=1):
    """返回 (每日收益列表, 统计)"""
    idx = {d: i for i, d in enumerate(dates)}
    rets = []
    turnover_sum = 0.0
    holds = []          # 当前持仓
    n_days_cash = 0

    for i in range(lookback + 1, len(dates) - 1):
        today, nxt = dates[i], dates[i + 1]

        # ---- 非调仓日：保持原持仓 ----
        if rebalance_every > 1 and i % rebalance_every != 0 and holds:
            r = 0.0
            cnt = 0
            for c in holds:
                b0 = bars[c].get(today)
                b1 = bars[c].get(nxt)
                if b0 and b1 and b0["c"] > 0:
                    r += b1["c"] / b0["c"] - 1
                    cnt += 1
            rets.append(r / cnt if cnt else 0.0)
            continue

        # ---- 候选与排序 ----
        cands = []
        for code in bars:
            if tech_only and meta[code]["sector"] != "科技":
                continue
            if valid_on(bars, code, today, price_lo, price_hi) is None:
                continue
            m = momentum(bars, code, today, dates, lookback)
            if m is None:
                continue
            cands.append((m, code))
        if by_price:
            # 按价格升序（买最便宜的）
            cands = [(valid_on(bars, c, today, price_lo, price_hi)["c"], c) for _, c in cands]
            cands.sort()
        else:
            cands.sort(reverse=not reverse)   # reverse=True 表示买最弱的

        # 板块上限筛选
        picked = []
        sec_count = {}
        for m, code in cands:
            if sector_cap:
                s = meta[code]["sector"]
                if sec_count.get(s, 0) >= sector_cap:
                    continue
            picked.append(code)
            sec_count[meta[code]["sector"]] = sec_count.get(meta[code]["sector"], 0) + 1
            if len(picked) >= top_n:
                break

        # 把"仍在强势区"的旧持仓保留下来（阈值换手）
        if mode == "threshold" and holds:
            rank = {c: r for r, (m, c) in enumerate(cands)}
            keep = [c for c in holds if rank.get(c, 9999) < hold_rank
                    and valid_on(bars, c, today, price_lo, price_hi) is not None]
            merged = []
            for c in keep:
                if c not in merged:
                    merged.append(c)
            for c in picked:
                if len(merged) >= top_n:
                    break
                if c not in merged:
                    merged.append(c)
            new_holds = merged[:top_n]
        else:
            new_holds = picked

        changed = len(set(new_holds) ^ set(holds)) / max(1, 2 * max(len(new_holds), 1))
        turnover_sum += changed

        if not new_holds:
            n_days_cash += 1
            holds = []
            rets.append(0.0)
            continue

        # ---- 次日收益 ----
        r = 0.0
        cnt = 0
        for c in new_holds:
            b0 = bars[c].get(today)
            b1 = bars[c].get(nxt)
            if not b0 or not b1 or b0["c"] <= 0:
                continue
            r += b1["c"] / b0["c"] - 1
            cnt += 1
        r = r / cnt if cnt else 0.0
        r -= changed * COST
        rets.append(r)
        holds = new_holds

    return rets, dict(turnover=turnover_sum, cash_days=n_days_cash)


def stats(rets, label=""):
    if not rets:
        return {}
    eq = 1.0
    curve = []
    peak = 1.0
    dd = 0.0
    for r in rets:
        eq *= (1 + r)
        curve.append(eq)
        peak = max(peak, eq)
        dd = min(dd, eq / peak - 1)
    n = len(rets)
    total = eq - 1
    years = n / 244
    cagr = (eq ** (1 / years) - 1) if years > 0 and eq > 0 else 0
    mu = sum(rets) / n
    sd = st.pstdev(rets) if n > 1 else 0
    sharpe = (mu / sd * (244 ** 0.5)) if sd > 0 else 0

    # 分年
    return dict(label=label, total=total, cagr=cagr, dd=dd, sharpe=sharpe,
                days=n, mu=mu, sd=sd, eq=eq)


def show(s, turnover=None):
    print(f"{s['label']:<26}{s['total']*100:>9.1f}%{s['cagr']*100:>9.1f}%"
          f"{s['dd']*100:>9.1f}%{s['sharpe']:>8.2f}"
          + (f"{turnover*100:>10.0f}%" if turnover is not None else ""))


def main():
    bars, meta, dates = load()
    print(f"数据：{len(bars)} 只债，{len(dates)} 个交易日 "
          f"({dates[0]} ~ {dates[-1]})\n")

    print(f"{'策略':<26}{'总收益':>10}{'年化':>9}{'最大回撤':>9}{'夏普':>8}{'年换手':>10}")
    print("-" * 74)

    results = []

    # 对照组 1：全市场等权
    ew = []
    for i in range(1, len(dates)):
        t, n = dates[i - 1], dates[i]
        rs = [bars[c][n]["c"] / bars[c][t]["c"] - 1
              for c in bars if bars[c].get(t) and bars[c].get(n)
              and bars[c][t]["c"] > 0]
        ew.append(sum(rs) / len(rs) if rs else 0.0)
    s = stats(ew, "全市场等权")
    show(s)

    # 主策略
    for lookback in (5, 10, 20):
        r, info = run_rotation(bars, meta, dates, lookback=lookback, top_n=3,
                               sector_cap=None)
        s = stats(r, f"动量{lookback}日 前3 无板块限制")
        s["turnover"] = info["turnover"]
        results.append(s)
        show(s, info["turnover"] / max(1, len(dates)) * 244)

    # 单板块上限
    r, info = run_rotation(bars, meta, dates, lookback=10, top_n=3, sector_cap=1)
    s = stats(r, "动量10日 前3 单板块≤1")
    s["turnover"] = info["turnover"]
    results.append(s)
    show(s, info["turnover"] / max(1, len(dates)) * 244)

    # 只做科技
    r, info = run_rotation(bars, meta, dates, lookback=10, top_n=3, tech_only=True)
    s = stats(r, "动量10日 前3 仅科技")
    s["turnover"] = info["turnover"]
    results.append(s)
    show(s, info["turnover"] / max(1, len(dates)) * 244)

    # 每天全换
    r, info = run_rotation(bars, meta, dates, lookback=10, top_n=3, mode="daily")
    s = stats(r, "动量10日 前3 每天全换")
    s["turnover"] = info["turnover"]
    results.append(s)
    show(s, info["turnover"] / max(1, len(dates)) * 244)

    # ---- 反方向：买最弱 / 买最便宜 ----
    r, info = run_rotation(bars, meta, dates, lookback=10, top_n=3, reverse=True)
    s = stats(r, "反转10日 买最弱3只")
    s["turnover"] = info["turnover"]
    results.append(s)
    show(s, info["turnover"] / max(1, len(dates)) * 244)

    r, info = run_rotation(bars, meta, dates, lookback=5, top_n=3, reverse=True)
    s = stats(r, "反转5日 买最弱3只")
    s["turnover"] = info["turnover"]
    results.append(s)
    show(s, info["turnover"] / max(1, len(dates)) * 244)

    # ---- 降换手：周频 / 更宽容的保留阈值 / 仅科技 ----
    r, info = run_rotation(bars, meta, dates, lookback=5, top_n=3, reverse=True,
                           rebalance_every=5)
    s = stats(r, "反转5日 周频调仓")
    write = s; s["turnover"] = info["turnover"]; results.append(s)
    show(s, info["turnover"] / max(1, len(dates)) * 244)

    r, info = run_rotation(bars, meta, dates, lookback=5, top_n=3, reverse=True,
                           hold_rank=20)
    s = stats(r, "反转5日 跌出前20才换")
    s["turnover"] = info["turnover"]; results.append(s)
    show(s, info["turnover"] / max(1, len(dates)) * 244)

    r, info = run_rotation(bars, meta, dates, lookback=5, top_n=3, reverse=True,
                           tech_only=True)
    s = stats(r, "反转5日 仅科技")
    s["turnover"] = info["turnover"]; results.append(s)
    show(s, info["turnover"] / max(1, len(dates)) * 244)

    r, info = run_rotation(bars, meta, dates, lookback=5, top_n=5, reverse=True,
                           rebalance_every=5)
    s = stats(r, "反转5日 周频 持5只")
    s["turnover"] = info["turnover"]; results.append(s)
    show(s, info["turnover"] / max(1, len(dates)) * 244)

    r, info = run_rotation(bars, meta, dates, lookback=5, top_n=3, reverse=True,
                           rebalance_every=5, price_hi=140)
    s = stats(r, "反转5日 周频 只做<140")
    s["turnover"] = info["turnover"]; results.append(s)
    show(s, info["turnover"] / max(1, len(dates)) * 244)

    r, info = run_rotation(bars, meta, dates, top_n=3, by_price=True)
    s = stats(r, "低价3只（100~180区间）")
    s["turnover"] = info["turnover"]
    results.append(s)
    show(s, info["turnover"] / max(1, len(dates)) * 244)

    r, info = run_rotation(bars, meta, dates, top_n=3, by_price=True,
                           price_lo=100, price_hi=115)
    s = stats(r, "低价3只（100~115）")
    s["turnover"] = info["turnover"]
    results.append(s)
    show(s, info["turnover"] / max(1, len(dates)) * 244)

    # 对照组 2：随机 3 只（200 次）
    random.seed(0)
    idx = {d: i for i, d in enumerate(dates)}
    rand_totals = []
    for _ in range(200):
        rets = []
        for i in range(21, len(dates) - 1):
            t, n = dates[i], dates[i + 1]
            pool_ = [c for c in bars if valid_on(bars, c, t) and momentum(bars, c, t, dates, 20) is not None]
            if not pool_:
                rets.append(0.0)
                continue
            pick = random.sample(pool_, min(3, len(pool_)))
            rr = [bars[c][n]["c"] / bars[c][t]["c"] - 1 for c in pick if bars[c].get(n)]
            rets.append(sum(rr) / len(rr) if rr else 0.0)
        rand_totals.append((stats(rets, "r")["total"], stats(rets, "r")["cagr"]))
    rt = [x[0] for x in rand_totals]
    print(f"{'随机选3只（200次均值）':<26}{sum(rt)/len(rt)*100:>9.1f}%"
          f"{sum(x[1] for x in rand_totals)/len(rand_totals)*100:>9.1f}%"
          f"{'--':>9}{'--':>8}{'--':>10}")
    print(f"{'  （随机分布 5%~95%）':<26}{min(rt)*100:>9.1f}% ~ {max(rt)*100:.1f}%")

    # 对照组 3：事后最强（理论上限）
    oracle = []
    for i in range(21, len(dates) - 1):
        t, n = dates[i], dates[i + 1]
        rs = [(bars[c][n]["c"] / bars[c][t]["c"] - 1, c) for c in bars
              if bars[c].get(t) and bars[c].get(n) and bars[c][t]["c"] > 0]
        rs.sort(reverse=True)
        oracle.append(sum(x[0] for x in rs[:3]) / 3 if len(rs) >= 3 else 0.0)
    s = stats(oracle, "事后最强3只（上限）")
    show(s)


if __name__ == "__main__":
    main()


