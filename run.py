# -*- coding: utf-8 -*-
"""命令行入口

  python run.py live              实盘/纸面轮询（默认 paper 券商，安全）
  python run.py replay            回放当日行情（用纸面账户记账，输出成交与净值）
  python run.py replay 118035     只回放指定标的
  python run.py status            查看数据库里的当日统计
  python run.py record            收盘后归档逐笔 + 回放 + 追加到每日记录
  python run.py calibrate         爆量倍数校准
  python run.py compare           周期对比（3/15/30/60 秒）
  python run.py diag              过滤漏斗诊断
  python run.py research          本地缓存生成突破爆量事件库和研究报告
"""
import os
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def cmd_live(args):
    from src.engine import Engine
    Engine(codes=args or None).run_live()


def cmd_replay(args):
    import settings as S
    from src.broker import PaperBroker
    from src.engine import Engine
    from src.store import Store

    codes = list(args or S.WATCH_CODES)
    print(f"[回放] {len(codes)} 只，抓取当日逐笔（通达信）...")

    # 数据源：通达信（与实盘、多日回测完全同源）；失败才回落腾讯
    prev_close, names, ticks = {}, {}, {}
    try:
        from src.tdx import TdxFeed
        feed = TdxFeed()
        try:
            q = feed.quotes(codes)
            prev_close = {c: v["pre_close"] for c, v in q.items() if c in codes}
            names = {c: c for c in codes}
            ticks = feed.ticks_many(codes)
        finally:
            feed.close()
        if not any(ticks.values()):
            raise RuntimeError("通达信返回空逐笔")
        print("  数据源：通达信")
    except Exception as e:
        print(f"  [提示] 通达信不可用，回落腾讯：{e}")
        from src.feed import fetch_snapshots, fetch_ticks
        snaps = fetch_snapshots(codes)
        prev_close = {c: snaps[c]["prev_close"] for c in snaps if c in codes}
        names = {c: snaps[c]["name"] for c in snaps if c in codes}
        ticks = {c: fetch_ticks(c) for c in codes}

    for i, code in enumerate(codes, 1):
        print(f"  {i}/{len(codes)} {code} {names.get(code, ''):<10} 逐笔 {len(ticks.get(code, []))}")

    db = os.path.join(ROOT, S.DATA_DIR, "replay.db")
    if os.path.exists(db):
        os.remove(db)
    eng = Engine(codes=codes, broker=PaperBroker(), store=Store(db))
    eng.run_replay(ticks, prev_close, names)

    trades = eng.store.today_trades()
    print("\n" + "=" * 62)
    print(f"成交 {len(trades)} 笔，净值 {eng.risk.equity(eng.marks):,.2f}（初始 {S.INIT_CASH:,.0f}）")
    for t in trades:
        print(f"  {t[0]}  {t[1]:.3f} -> {t[2]:.3f}  {t[3]}张  "
              f"{t[5] * 100:+.2f}%  {t[6]}")
    print("=" * 62)
    eng.store.close()


def cmd_status(args):
    import settings as S
    from src.store import Store
    st = Store()
    s = st.stats()
    print(f"今日成交 {s['n']} 笔，胜率 {s['win'] * 100:.1f}%，已实现 {s['pnl']:+.2f} 元")
    rows = st.conn.execute(
        "SELECT day, COUNT(*), ROUND(SUM(pnl),2) FROM trades GROUP BY day ORDER BY day DESC LIMIT 10"
    ).fetchall()
    print("最近交易日：")
    for r in rows:
        print(f"  {r[0]}  {r[1]} 笔  {r[2]:+.2f} 元")
    st.close()


def cmd_record(args):
    from tools.daily_record import main as rec
    rec(args or None)


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "replay"
    args = sys.argv[2:]
    table = {
        "live": cmd_live,
        "replay": cmd_replay,
        "status": cmd_status,
        "record": cmd_record,
    }
    if cmd in table:
        table[cmd](args)
        return
    if cmd == "research":
        from tools.breakout_study import main as research
        research(args)
    elif cmd == "calibrate":
        from tools.calibrate import calibrate
        calibrate(args or None)
    elif cmd == "compare":
        from tools.compare import main as cmp
        cmp()
    elif cmd == "diag":
        import runpy
        runpy.run_path(os.path.join(ROOT, "tools", "diag.py"), run_name="__main__")
    else:
        print(__doc__)


if __name__ == "__main__":
    main()



