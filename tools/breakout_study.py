"""python run.py research [--days N] [--after YYYYMMDD] [--workers N]。只使用本地行情。"""
import argparse
import csv
import json
import math
import os
import pickle
import sqlite3
import tempfile
from bisect import bisect_left
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing, nullcontext
from datetime import datetime
from pathlib import Path

import config as C
import settings as S
from src.breakout import ARM, LEVEL_BAND, MAX_WAIT, RULES, STEP, STOP, TRAIL, Tape, candidates
from src.feed import Tick, sec_to_hhmmss, ticks_to_bars

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / S.DATA_DIR

SCHEMA = """
CREATE TABLE settings (name TEXT PRIMARY KEY, value TEXT);
CREATE TABLE days (day TEXT PRIMARY KEY, bonds INTEGER, stocks INTEGER, ranked INTEGER,
                   selected INTEGER, covered INTEGER);
CREATE TABLE watchlist (day TEXT, code TEXT, rank INTEGER, amount REAL, amplitude REAL,
                        mean_amount REAL, covered INTEGER, PRIMARY KEY(day, code));
CREATE TABLE events (
    id INTEGER PRIMARY KEY, day TEXT, code TEXT, sec INTEGER, signal_time TEXT,
    price REAL, level REAL, kind TEXT, first_sec INTEGER, touches INTEGER, touch_span INTEGER,
    width_180 REAL, overshoot REAL, amount REAL, volume_ratio REAL, volume_15 REAL,
    active_60 INTEGER, buy_share REAL, efficiency REAL, vwap REAL,
    stock_day REAL, stock_60 REAL, stock_ratio REAL, peer_gain REAL, breadth REAL, peer_count INTEGER,
    prior_60 REAL, prior_180 REAL, prior_300 REAL, prior_600 REAL, score INTEGER,
    stock_code TEXT, in_pool INTEGER, entry_sec INTEGER, entry_ref REAL, buy REAL, qty INTEGER,
    net_15 REAL, net_30 REAL, net_60 REAL, net_180 REAL, net_300 REAL,
    mfe REAL, mae REAL, peak_seconds INTEGER, UNIQUE(day,code,sec)
);
CREATE TABLE exits (
    event_id INTEGER REFERENCES events(id), rule TEXT, trigger_sec INTEGER, exit_sec INTEGER,
    reason TEXT, exit_ref REAL, sell REAL, gross REAL, net REAL, PRIMARY KEY(event_id,rule)
);
CREATE TABLE decisions (
    event_id INTEGER REFERENCES events(id), rule TEXT, status TEXT, PRIMARY KEY(event_id,rule)
);
CREATE INDEX by_kind ON events(kind,day);
CREATE INDEX by_rule ON exits(rule,event_id);
"""


class CacheReader(pickle.Unpickler):
    def find_class(self, module, name):
        if (module, name) == ("src.feed", "Tick"):
            return Tick
        raise pickle.UnpicklingError(f"不支持的缓存类型 {module}.{name}")


def read_cache(path):
    with path.open("rb") as stream:
        return CacheReader(stream).load()


def watchlist(daily, day):
    """用严格早于交易日的完整五日数据筛选，日成交额按收盘价近似。"""
    dates = daily["dates"]
    index = bisect_left(dates, day)
    if index < 6 or index == len(dates) or dates[index] != day:
        return [], 0
    history = dates[index - 6:index]
    rows = []
    for code, series in daily["bars"].items():
        if not all(d in series for d in history):
            continue
        previous, last = series[history[-2]], series[history[-1]]
        if previous["c"] <= 0 or last["c"] <= 0 or last["v"] <= 0:
            continue
        amounts = [series[d]["v"] * S.LOT_SIZE * series[d]["c"] for d in history[1:]]
        amplitude = (last["h"] - last["l"]) / previous["c"]
        rows.append((amounts[-1], code, amplitude, sum(amounts) / 5, last["c"]))
    ranked = sorted(rows, key=lambda r: (-r[0], r[1]))[:math.ceil(len(rows) * 0.30)]
    picked = [(code, rank, amount, amp, mean)
              for rank, (amount, code, amp, mean, close) in enumerate(ranked, 1)
              if 100 <= close <= 200 and amp >= 0.03 and mean >= 50_000_000]
    return picked[:40], len(rows)


def study_day(job):
    day, path, prev, stock_map, picks, ranked = job
    ticks = read_cache(path)
    stock_path = DATA / "stock3s" / f"stock_{day}.pkl"
    stocks = read_cache(stock_path) if stock_path.exists() else {}
    universe = {}
    for code, records in ticks.items():
        # 丢弃盘前竞价和 11:30 后的尾部快照，避免压缩午休后覆盖 13:00。
        regular = [t for t in records if t.price > 0 and
                   ("09:30:00" <= t.t < "11:30:00" or "13:00:00" <= t.t < "15:00:00")]
        if regular:
            universe[code] = ticks_to_bars(sorted(regular, key=lambda t: t.sec), STEP)
    pool = {row[0] for row in picks}
    events = []
    for code in sorted(universe):
        stock_code = stock_map.get(code)
        tape = Tape(universe[code])
        for event in candidates(day, code, universe, prev, stocks.get(stock_code)):
            event.update(stock_code=stock_code, in_pool=int(code in pool) if ranked else None)
            labels, exits = tape.measure(event)
            event.update(labels)
            events.append((event, exits))
    summary = (day, len(universe), len(stocks), ranked, len(pool), len(pool & universe.keys()))
    watched = [(day, *row, int(row[0] in universe)) for row in picks]
    return summary, watched, events


def day_jobs(files, daily, mapping, start):
    for i in range(start, len(files)):
        day = files[i].stem[-8:]
        picks, ranked = watchlist(daily, day)
        prev = {}
        if i:
            raw = read_cache(files[i - 1])
            prev = {c: ts[-1].price for c, ts in raw.items() if ts and ts[-1].price > 0}
        yield day, files[i], prev, mapping, picks, ranked


def decisions(rows, rule):
    """按决策时刻回放 A/B。待成交占用名额，退出后才释放。"""
    busy = {}
    levels = defaultdict(list)
    cooldown = {}
    ordered = sorted(rows, key=lambda row: (row[1]["sec"], -row[1]["amount"], row[1]["code"]))
    for event_id, event, exits in ordered:
        now = event["sec"] + STEP
        code, level = event["code"], event["level"]
        busy = {c: t for c, t in busy.items() if t > now}
        if event["kind"] not in ("A", "B"):
            status = "observe"
        elif not 100 <= event["price"] <= 200:
            status = "price"
        elif code in busy:
            status = "occupied"
        elif now < cooldown.get(code, -1):
            status = "cooldown"
        elif len(levels[code]) >= 2:
            status = "daily_limit"
        elif any(abs(level / old - 1) <= LEVEL_BAND for old in levels[code]):
            status = "same_level"
        elif len(busy) >= S.MAX_POSITIONS:
            status = "full"
        elif "entry_sec" not in event:
            busy[code] = now + MAX_WAIT + STEP
            status = "unfilled"
        else:
            levels[code].append(level)
            outcome = exits.get(rule)
            if outcome is None:
                busy[code] = 14401
                status = "unresolved"
            else:
                busy[code] = outcome["exit_sec"]
                if outcome["reason"] in ("failure", "hard"):
                    cooldown[code] = outcome["exit_sec"] + C.COOLDOWN_MINUTES * 60
                status = "traded"
        yield event_id, rule, status


def write_day(db, result):
    summary, watched, events = result
    db.execute("INSERT INTO days VALUES (?,?,?,?,?,?)", summary)
    db.executemany("INSERT INTO watchlist VALUES (?,?,?,?,?,?,?)", watched)
    rows = []
    for event, exits in events:
        columns = ",".join(event)
        values = ",".join("?" for _ in event)
        row = db.execute(f"INSERT INTO events ({columns}) VALUES ({values})", tuple(event.values()))
        event_id = row.lastrowid
        db.executemany("""INSERT INTO exits VALUES
                       (:event_id,:rule,:trigger_sec,:exit_sec,:reason,:exit_ref,:sell,:gross,:net)""",
                       (dict(outcome, event_id=event_id) for outcome in exits))
        rows.append((event_id, event, {out["rule"]: out for out in exits}))
    for rule in RULES:
        db.executemany("INSERT INTO decisions VALUES (?,?,?)", decisions(rows, rule.name))


def build(db, files, start, workers):
    daily_file = DATA / "daily_all.pkl"
    daily = read_cache(daily_file) if daily_file.exists() else dict(dates=[], bars={}, meta={})
    mapping = {c: info["stock_code"] for c, info in daily["meta"].items() if info.get("stock_code")}
    pool_file = ROOT.parent / "data" / "cb_all.csv"
    if pool_file.exists():
        with pool_file.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                if row.get("stock_code"):
                    mapping.setdefault(row["code"], row["stock_code"])
    db.executescript(SCHEMA)
    parameters = {name: getattr(S, name) for name in (
        "SLIPPAGE", "COMMISSION_RATE", "MIN_COMMISSION", "ORDER_AMOUNT", "LOT_SIZE",
        "MAX_POSITIONS", "TRADE_WINDOWS", "VOL_MULT", "MIN_BASE_VOL", "MIN_BAR_AMOUNT",
        "VOL_MA_N", "BREAK_BUFFER", "PIVOT_LOOKBACK", "PIVOT_LEG", "PIVOT_MIN_MOVE",
        "RESISTANCE_FROM", "COOLDOWN_MINUTES")}
    parameters.update(STEP=STEP, MAX_WAIT=MAX_WAIT, LEVEL_BAND=LEVEL_BAND, STOP=STOP,
                      TRAIL=TRAIL, ARM=ARM, RULES=[vars(rule) for rule in RULES])
    db.executemany("INSERT INTO settings VALUES (?,?)",
                   ((k, json.dumps(v)) for k, v in parameters.items()))
    jobs = day_jobs(files, daily, mapping, start)
    total = len(files) - start
    executor = nullcontext() if workers == 1 else ProcessPoolExecutor(max_workers=workers)
    with executor as pool:
        results = map(study_day, jobs) if pool is None else pool.map(study_day, jobs)
        for i, result in enumerate(results, 1):
            write_day(db, result)
            if i % 50 == 0 or i == total:
                print(f"已处理 {i}/{total} 个交易日", flush=True)
    db.commit()


def inspect_day(path, day, code):
    """读取已有的 3 分钟全规则决策，不重算、不写数据库。"""
    reasons = {"observe": "仅观察", "price": "价格范围外", "occupied": "已占仓",
               "cooldown": "冷却", "daily_limit": "次数已满", "same_level": "重复压力位",
               "full": "仓位已满", "unfilled": "未成交", "unresolved": "缺离场行情",
               "failure": "跌回压力位", "hard": "硬止损", "time": "到时", "trail": "移动止盈"}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("""
            SELECT e.*,d.status,x.reason,x.sell,x.net,x.exit_sec
            FROM events e JOIN decisions d ON d.event_id=e.id
            LEFT JOIN exits x ON x.event_id=e.id AND x.rule=d.rule
            WHERE e.day=? AND d.rule='dynamic3' AND (? IS NULL OR e.code=?)
            ORDER BY e.sec,e.amount DESC,e.code
        """, (day, code, code)).fetchall()
        if not db.execute("SELECT 1 FROM days WHERE day=?", (day,)).fetchone():
            print(f"事件库未覆盖 {day}")
            return
    print(f"{day} 共 {len(rows)} 次候选，按 3 分钟全规则复盘")
    for row in rows:
        detail = (f"{row['signal_time']} {row['code']} {row['kind']} "
                  f"压力 {row['level']:.3f} 信号 {row['price']:.3f} "
                  f"量比 {row['volume_ratio']:.1f}x 评分 {row['score'] if row['score'] is not None else '—'}")
        if row["status"] == "traded":
            print(detail, f"买 {sec_to_hhmmss(row['entry_sec'])} {row['buy']:.3f} "
                  f"卖 {sec_to_hhmmss(row['exit_sec'])} {row['sell']:.3f} "
                  f"{reasons[row['reason']]} 净 {row['net']:+.3%}")
        else:
            print(detail, reasons[row["status"]])


def main(argv=None):
    from tools.breakout_report import report

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, help="最近 N 个缓存日，默认全部")
    parser.add_argument("--after", help="仅评估指定日期之后的缓存，格式 YYYYMMDD")
    parser.add_argument("--workers", type=int, default=min(4, os.cpu_count() or 1))
    parser.add_argument("--inspect", metavar="YYYYMMDD", help="从已有事件库查询一天的决策")
    parser.add_argument("--code", help="配合 --inspect 筛选转债代码")
    args = parser.parse_args(argv)
    if args.code and not args.inspect:
        parser.error("--code 需要配合 --inspect")
    if args.workers < 1 or (args.days is not None and args.days < 1):
        parser.error("天数和进程数必须为正数")
    # record 在 data 根目录归档；同一天优先使用通达信历史缓存，避免重复计数。
    archives = {p.name: p for p in DATA.glob("ticks_????????.pkl")}
    archives.update({p.name: p for p in (DATA / "tdx").glob("ticks_????????.pkl")})
    files = [archives[name] for name in sorted(archives)]
    start = max(0, len(files) - args.days) if args.days else 0
    suffix = f"_{args.days}d" if args.days else ""
    if args.after:
        cutoff = datetime.strptime(args.after, "%Y%m%d").strftime("%Y%m%d")
        start = max(start, sum(p.stem[-8:] <= cutoff for p in files))
        suffix += f"_after_{cutoff}"
    path = DATA / f"breakout_events{suffix}.db"
    if args.inspect:
        if not path.is_file():
            parser.error(f"请先生成 {path.name}")
        return inspect_day(path, args.inspect, args.code)
    if start >= len(files):
        parser.error("所选日期没有可用缓存")
    if C.BAR_SECONDS != STEP or C.PIVOT_LOOKBACK < 60:
        parser.error("研究窗口要求 3 秒周期且回看至少 60 根")
    target = ROOT / "docs" / f"突破爆量事件研究{suffix}.md"
    target.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=DATA) as temp:
        working = Path(temp) / path.name
        with closing(sqlite3.connect(working)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            build(db, files, start, args.workers)
            content = report(db, path.name)
        draft = Path(temp) / target.name
        draft.write_text(content, encoding="utf-8")
        working.replace(path)
        draft.replace(target)
    print(path, target, sep="\n")
