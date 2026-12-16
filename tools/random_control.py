# -*- coding: utf-8 -*-
"""随机入场对照组：检验"突破+爆量"到底有没有 alpha

做法：
  1. 取同样的交易日、同样的标的、同样的持有规则（+3%/-2%/移动止盈/90分钟）
  2. 但入场时点**随机**（仍限制在交易时段、价格区间内）
  3. 每天随机取的笔数 = 实际策略当天的笔数，保证可比
  4. 重复 N_SHUF 次，得到"随机入场"的收益分布
  5. 看实际收益落在分布的哪个位置

判读：
  随机组允许持仓重叠，用作粗略入场对照。分位只表达样本内相对位置。
"""
import os
import random
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import config as C
import settings as S
from src.broker import fill_price, net_return, order_quantity
from tools.backtest_multi import build_days, run, trading_days

N_SHUF = 300


def exit_pnl(bars, i, entry_px):
    """从第 i 根之后按同样规则持有，返回收益率"""
    target = entry_px * (1 + S.TAKE_PROFIT)
    stop = entry_px * (1 + S.STOP_LOSS)
    peak = entry_px
    armed = False
    end = min(len(bars), i + 1 + S.MAX_HOLD_BARS)
    for j in range(i + 1, end):
        b = bars[j]
        peak = max(peak, b.high)
        if peak >= entry_px * (1 + S.TRAIL_ARM):
            armed = True
        if b.close >= target:
            break
        if b.close <= stop:
            break
        if S.USE_TRAILING and armed and b.close <= peak * (1 - S.TRAIL_DRAWDOWN):
            break
    else:
        b = bars[end - 1]
    qty = max(S.LOT_SIZE, order_quantity(bars[i].close, S.ORDER_AMOUNT))
    return net_return(entry_px, fill_price(b.close, "SELL"), qty)


def candidates(bars_by_code):
    """所有合法的入场点（时段内、价格区间内）"""
    out = []
    for code, bars in bars_by_code.items():
        for i in range(20, len(bars) - 1):
            b = bars[i]
            if not (C.PRICE_MIN <= b.close <= C.PRICE_MAX):
                continue
            if not any(s <= b.t <= e for s, e in C.TRADE_WINDOWS):
                continue
            out.append((code, i))
    return out


def main():
    from src.tdx import TdxFeed
    feed = TdxFeed()
    codes = list(S.WATCH_CODES)
    n_days = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    print(f"加载数据（最近 {n_days} 个交易日）...")
    days = trading_days(feed, n_days)
    days_data = build_days(feed, codes, days)
    feed.close()
    if not days_data:
        print("无数据")
        return

    # 实际策略
    rows, n_real, pnl_real = run(days_data)
    print(f"\n实际策略：{n_real} 笔，累计 {pnl_real * 100:+.2f}%")
    per_day = {r[0]: r[2] for r in rows}

    # 预计算候选池
    pools = {}
    for ymd, bars, prev in days_data:
        pools[ymd] = candidates(bars)

    random.seed(42)
    totals = []
    for it in range(N_SHUF):
        tot = 0.0
        for ymd, bars, prev in days_data:
            k = per_day.get(ymd, 0)
            if k <= 0:
                continue
            pool = pools[ymd]
            if not pool:
                continue
            picks = random.sample(pool, min(k, len(pool)))
            for code, i in picks:
                px = fill_price(bars[code][i].close, "BUY")
                tot += exit_pnl(bars[code], i, px)
        totals.append(tot)

    totals.sort()
    mean = sum(totals) / len(totals)
    lo = totals[int(len(totals) * 0.05)]
    hi = totals[int(len(totals) * 0.95)]
    percentile = sum(t < pnl_real for t in totals) / len(totals)

    print(f"\n随机入场（{N_SHUF} 次模拟，独立抽取，允许重叠持仓）：")
    print(f"  均值      {mean * 100:+.2f}%")
    print(f"  5% 分位   {lo * 100:+.2f}%")
    print(f"  95% 分位  {hi * 100:+.2f}%")
    print(f"  最好      {totals[-1] * 100:+.2f}%")
    print(f"  最差      {totals[0] * 100:+.2f}%")
    print(f"\n实际 {pnl_real * 100:+.2f}% 严格超过 {percentile:.1%} 的随机样本")

    # 剔除最好一天后再看
    if rows:
        best = max(rows, key=lambda r: r[5])
        rest = pnl_real - best[5]
        print(f"\n剔除最好的一天（{best[0]}，{best[5] * 100:+.2f}%）后："
              f"{rest * 100:+.2f}%")


if __name__ == "__main__":
    main()

