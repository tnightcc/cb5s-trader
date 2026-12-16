# -*- coding: utf-8 -*-
"""归因：某个配置的收益，是不是靠少数几天？

用法：python tools/attrib.py 120 [stock_chg] [board_min]
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, ROOT)

from tools.combo import load_days, run


def show(days, cfg, label):
    r = run(days, cfg)
    per_day = r["per_day"]
    rows = sorted(zip([d[0] for d in days], per_day), key=lambda x: -x[1])
    active = [(d, p) for d, p in zip([d[0] for d in days], per_day) if abs(p) > 1e-9]
    total = r["total"]
    top1 = rows[0][1] if rows else 0
    top3 = sum(x[1] for x in rows[:3])

    print(f"\n=== {label} ===")
    print(f"  总收益 {total*100:+.2f}%   笔数 {r['trades']}   "
          f"有交易的天数 {len(active)}/{len(days)}")
    print(f"  最好一天 {rows[0][0]} {top1*100:+.2f}%   "
          f"前三天合计 {top3*100:+.2f}%")
    if total != 0:
        print(f"  剔除前三天后：{(total-top3)*100:+.2f}%")
    print("  收益最高的 5 天：")
    for d, p in rows[:5]:
        print(f"    {d}  {p*100:+.2f}%")
    print("  亏损最大的 5 天：")
    for d, p in rows[-5:]:
        print(f"    {d}  {p*100:+.2f}%")
    return r


def main():
    n_days = int(sys.argv[1]) if len(sys.argv) > 1 else 120
    stock = float(sys.argv[2]) / 100 if len(sys.argv) > 2 else None
    board = float(sys.argv[3]) / 100 if len(sys.argv) > 3 else 0.0
    days = load_days(n_days)
    cfg = dict(board_min=board)
    if stock:
        cfg["stock_chg"] = stock
    show(days, cfg, f"正股 {stock} + 板块 {board*100:.1f}%")
    # 顺便看纯板块 1.5%
    show(days, dict(board_min=0.015), "只看板块 1.5%（不要求正股）")
    show(days, dict(board_min=0.010), "只看板块 1.0%（不要求正股）")
    show(days, dict(board_min=0.008), "只看板块 0.8%（不要求正股）")


if __name__ == "__main__":
    main()
