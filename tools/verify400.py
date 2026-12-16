# -*- coding: utf-8 -*-
"""400 天验证：核心问题不是"赚多少"，而是"利润是不是还集中在少数几天"

输出每个配置：笔数、总收益、每笔、有交易天数、最好一天占比、剔除前三天后。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from tools.combo import load_days, run

CONFIGS = [
    ("基线（无正股/板块0）", dict()),
    ("正股1%", dict(stock_chg=0.01)),
    ("正股1.5%", dict(stock_chg=0.015)),
    ("正股1%+板块0.3", dict(stock_chg=0.01, board_min=0.003)),
    ("正股1%+板块0.5", dict(stock_chg=0.01, board_min=0.005)),
    ("正股1.5%+板块0.5", dict(stock_chg=0.015, board_min=0.005)),
    ("板块0.5%", dict(board_min=0.005)),
    ("板块1.0%", dict(board_min=0.010)),
    ("板块1.5%", dict(board_min=0.015)),
]


def main():
    n_days = int(sys.argv[1]) if len(sys.argv) > 1 else 400
    days = load_days(n_days)
    print(f"样本：{len(days)} 天（{days[0][0]} ~ {days[-1][0]}）\n")
    labels = [d[0] for d in days]

    print(f"{'配置':<22}{'笔数':>6}{'胜率':>6}{'总收益':>9}{'每笔':>8}"
          f"{'交易天':>7}{'最好一天':>9}{'剔前3天':>9}")
    for name, cfg in CONFIGS:
        r = run(days, cfg)
        per_day = r["per_day"]
        pairs = sorted(zip(labels, per_day), key=lambda x: -x[1])
        top3 = sum(p for _, p in pairs[:3])
        active = sum(1 for p in per_day if abs(p) > 1e-9)
        per = r["total"] / r["trades"] * 100 if r["trades"] else 0
        print(f"{name:<22}{r['trades']:>6}{r['win']*100:>5.0f}%"
              f"{r['total']*100:>+8.2f}%{per:>+7.3f}%"
              f"{active:>6}/{len(days)}"
              f"{(pairs[0][1]*100 if pairs else 0):>+8.2f}%"
              f"{(r['total']-top3)*100:>+8.2f}%")

    print("\n判读：如果『剔前3天』仍然为正，才说明不是靠个别大行情。")


if __name__ == "__main__":
    main()