# -*- coding: utf-8 -*-
"""买点②：突破 → 高位整理 → 再次转强 才买入

老师笔记里的第二个买点：
  "价格先拉升突破前高，在较高位置短暂停顿并略有回落，之后再次向上。"

实现（每只债一个状态机）：
  1. 出现标准突破（价格上穿阻力 + 放量）→ 不买，记为"已突破"，记录阻力位
  2. 之后 grace 根 K 内，价格维持在某区间（回调不超过 a%，也不冲高超过 b%）
  3. 出现一根收盘价创"整理期新高"且放量（倍数可低一些）→ 买入
  4. 整理失败（跌破阻力 -a%）或超时 → 放弃

对照组：买点①（突破当根直接买），用同样的正股/板块过滤。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, ROOT)

import config as C
import settings as S
from src.risk import PaperPortfolio
from src.strategy import Board, atr, breadth, in_window, resistance_level, vwap
from tools.combo import load_days


def base_breakout(bar, bars, board, cfg):
    """标准突破+爆量判定"""
    if len(bars) < max(C.VOL_MA_N + 2, C.PIVOT_LOOKBACK // 2):
        return None
    if not in_window(bar.t, C.TRADE_WINDOWS):
        return None
    if not (C.PRICE_MIN <= bar.close <= C.PRICE_MAX):
        return None
    if bar.amt < C.MIN_BAR_AMOUNT:
        return None
    bg = board.series[-1][1] if board.series else 0.0
    if bg < cfg.get("board_min", C.BOARD_MIN_GAIN):
        return None
    if not board.strong():
        return None
    if C.VWAP_FILTER:
        vw = vwap(bars)
        if vw is None or bar.close < vw:
            return None
    res = resistance_level(bars)
    if res is None:
        return None
    need = res * (1 + cfg.get("break_buf", C.BREAK_BUFFER)) + \
        C.ATR_BUFFER_MULT * atr(bars)
    if not (bars[-2].close <= need < bar.close):
        return None
    vols = [b.vol for b in bars[-(C.VOL_MA_N + 1):-1]]
    base = sum(vols) / len(vols) if vols else 0.0
    if base < C.MIN_BASE_VOL:
        return None
    if bar.vol / base < cfg.get("vol_mult", C.VOL_MULT):
        return None
    return res


def run(days, cfg, mode="immediate"):
    """mode: immediate=买点①, consol=买点②"""
    grace = cfg.get("grace", 10)          # 整理最多等多少根（30 秒）
    drop = cfg.get("drop", 0.004)         # 允许回调 0.4%
    up_cap = cfg.get("up_cap", 0.010)     # 突破后已冲高超过 1% 就不算"整理"
    rebreak_vol = cfg.get("rebreak_vol", 1.5)

    trades = wins = 0
    total = 0.0
    per_day = []

    for ymd, bars_by_code, prev_close, stk_map in days:
        board = Board(prev_close)
        pf = PaperPortfolio()
        seen = {c: [] for c in bars_by_code}
        fired = {c: 0 for c in bars_by_code}
        state = {}        # code -> dict(res, sec, consol_high)
        last_close = {}
        by_sec = {}
        for c, bs in bars_by_code.items():
            for b in bs:
                by_sec.setdefault(b.sec, []).append((c, b))

        for sec in sorted(by_sec):
            for c, b in by_sec[sec]:
                seen[c].append(b)
                last_close[c] = b.close
            board.update(sec, last_close)
            board.set_breadth(breadth(last_close, prev_close))

            for c, b in by_sec[sec]:
                pf.on_bar(c, b)

            for c, b in by_sec[sec]:
                if not pf.can_open() or c in pf.positions:
                    state.pop(c, None)
                    continue
                if pf.cooldown.get(c, -1) > sec:
                    continue
                hist = seen[c]
                if len(hist) < 2:
                    continue

                # ---- 已有"待确认"状态：检查整理后是否转强 ----
                st = state.get(c)
                if st:
                    if sec - st["sec"] > grace * S.BAR_SECONDS:
                        state.pop(c, None)
                    elif b.close < st["res"] * (1 - drop):
                        state.pop(c, None)          # 跌破阻力，失败
                    elif b.close > st["res"] * (1 + up_cap):
                        state.pop(c, None)          # 已冲太远，不是整理
                    else:
                        if b.close > st["consol_high"]:
                            vols = [x.vol for x in hist[-(C.VOL_MA_N + 1):-1]]
                            base = sum(vols) / len(vols) if vols else 0.0
                            if base > 0 and b.vol / base >= rebreak_vol:
                                sig = dict(code=c, side="BUY_BREAK", sec=b.sec,
                                           t=b.t, price=b.close, reason="consol")
                                fired[c] += 1
                                pf.buy(type("Z", (), sig), sig["price"])
                                state.pop(c, None)
                                continue
                        st["consol_high"] = max(st["consol_high"], b.close)

                # ---- 新突破 ----
                if fired.get(c, 0) >= C.MAX_SIGNALS_PER_DAY:
                    continue
                res = base_breakout(b, hist, board, cfg)
                if res is None:
                    continue

                # 正股确认
                sc = cfg.get("stock_chg")
                if sc is not None:
                    stk = stk_map.get(c)
                    ch = stk.chg(b.sec) if stk else None
                    if ch is None or ch < sc:
                        continue

                if mode == "immediate":
                    sig = dict(code=c, side="BUY_BREAK", sec=b.sec, t=b.t,
                               price=b.close, reason="immediate")
                    fired[c] = fired.get(c, 0) + 1
                    pf.buy(type("Z", (), sig), sig["price"])
                else:
                    state[c] = dict(res=res, sec=sec, consol_high=b.close)

        for c in list(pf.positions):
            bs = bars_by_code.get(c) or []
            if bs:
                pf.close(c, bs[-1], bs[-1].close, "收盘平仓")
        s = pf.summary()
        total += s["total"]
        trades += s["trades"]
        wins += round(s["win_rate"] * s["trades"])
        per_day.append(s["total"])

    return dict(trades=trades, total=total,
                win=wins / trades if trades else 0, per_day=per_day)


def main():
    n_days = int(sys.argv[1]) if len(sys.argv) > 1 else 399
    days = load_days(n_days)
    print(f"样本 {len(days)} 天（{days[0][0]} ~ {days[-1][0]}）\n")
    labels = [d[0] for d in days]

    cases = [
        ("买点① 直接追（基线）", dict(), "immediate"),
        ("买点② 整理后转强", dict(), "consol"),
        ("①+正股1%+板块0.5", dict(stock_chg=0.01, board_min=0.005), "immediate"),
        ("②+正股1%+板块0.5", dict(stock_chg=0.01, board_min=0.005), "consol"),
        ("②+正股1%+板块1.0", dict(stock_chg=0.01, board_min=0.010), "consol"),
        ("②+板块1.5", dict(board_min=0.015), "consol"),
    ]

    print(f"{'方案':<22}{'笔数':>6}{'胜率':>6}{'总收益':>10}{'每笔':>8}"
          f"{'交易天':>8}{'剔前3天':>9}")
    for name, cfg, mode in cases:
        r = run(days, cfg, mode)
        pairs = sorted(zip(labels, r["per_day"]), key=lambda x: -x[1])
        top3 = sum(p for _, p in pairs[:3])
        active = sum(1 for p in r["per_day"] if abs(p) > 1e-9)
        per = r["total"] / r["trades"] * 100 if r["trades"] else 0
        print(f"{name:<22}{r['trades']:>6}{r['win']*100:>5.0f}%"
              f"{r['total']*100:>+9.2f}%{per:>+7.3f}%"
              f"{active:>7}/{len(days)}{(r['total']-top3)*100:>+8.2f}%")


if __name__ == "__main__":
    main()