# -*- coding: utf-8 -*-
"""二维扫描：正股涨幅门槛 × 板块门槛

用于找"平台"而不是"针尖"——如果只有某一格好，说明是巧合。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from tools.combo import load_days, run


def main():
    n_days = int(sys.argv[1]) if len(sys.argv) > 1 else 120
    days = load_days(n_days)
    print(f"样本 {len(days)} 天（{days[0][0]} ~ {days[-1][0]}）\n")

    stocks = [0.0, 0.005, 0.010, 0.015, 0.020]
    boards = [0.000, 0.003, 0.005, 0.008, 0.010, 0.015]

    print("每笔净收益（%），行=正股涨幅门槛，列=板块涨幅门槛")
    head = " stock\\board" + "".join(f"{b*100:>8.1f}%" for b in boards)
    print(head)
    grid = {}
    for s in stocks:
        line = f"{s*100:>10.1f}% " if s else f"{'  无':>10} "
        for b in boards:
            cfg = dict(board_min=b)
            if s:
                cfg["stock_chg"] = s
            r = run(days, cfg)
            per = r["total"] / r["trades"] * 100 if r["trades"] else 0
            grid[(s, b)] = (r["trades"], r["total"], per)
            line += f"{per:>+8.3f} "
        print(line)

    print("\n累计收益（%）")
    print(head)
    for s in stocks:
        line = f"{s*100:>10.1f}% " if s else f"{'  无':>10} "
        for b in boards:
            n, tot, per = grid[(s, b)]
            line += f"{tot*100:>+8.2f} "
        print(line)

    print("\n笔数")
    print(head)
    for s in stocks:
        line = f"{s*100:>10.1f}% " if s else f"{'  无':>10} "
        for b in boards:
            n, tot, per = grid[(s, b)]
            line += f"{n:>9}"
        print(line)

    best = max(grid.items(), key=lambda kv: kv[1][1])
    (s, b), (n, tot, per) = best
    print(f"\n最好：正股 {s*100:.1f}% + 板块 {b*100:.1f}% -> {tot*100:+.2f}%"
          f"（{n} 笔，每笔 {per:+.3f}%）")
    print("对照：随机入场均值 +1.11%，95% 分位 +24.8%")


if __name__ == "__main__":
    main()