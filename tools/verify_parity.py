"""用缓存行情核对全量回放和按交易时钟增量喂入的闭合桶、信号、委托与成交。"""
import sys
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import settings as S
from src.broker import PaperBroker
from src.engine import Engine, _cutoff
from src.store import Store
from tools.breakout_study import read_cache


def verify(day):
    files = sorted((ROOT / S.DATA_DIR / "tdx").glob("ticks_????????.pkl"))
    path = ROOT / S.DATA_DIR / "tdx" / f"ticks_{day}.pkl"
    index = files.index(path)
    if index == 0:
        raise ValueError("需要前一日缓存")
    previous = read_cache(files[index - 1])
    prev = {c: ticks[-1].price for c, ticks in previous.items() if ticks}
    raw = read_cache(path)
    codes = [c for c in S.WATCH_CODES if raw.get(c)]
    if not codes:
        raise ValueError("所选日期没有观察池行情")
    raw = {c: raw[c] for c in codes}
    end = _cutoff(raw)
    with closing(Store(":memory:")) as reference, closing(Store(":memory:")) as streaming:
        full = Engine(codes, PaperBroker(), reference, Mock(), quiet=True)
        live = Engine(codes, PaperBroker(), streaming, Mock(), quiet=True)
        full.run_replay(raw, prev)
        live.warmup({}, prev)
        last_fed = {}
        for n in range(1, 21):
            # 所有债使用同一个时钟。不同活跃度的标的按笔数等分会引入未来价格。
            batch = {c: [t for t in ticks if t.sec <= end * n // 20 or n == 20]
                     for c, ticks in raw.items()}
            live._ingest_batch(batch, last_fed)
        assert not live._ingest_batch(raw, last_fed), "重复行情触发二次处理"
        for code in codes:
            expected = [b for b in full.bars[code] if b.sec < end]
            assert live.bars[code] == expected, f"{code} 闭合 K 线不同"
        assert live.board.series == [(t, g) for t, g in full.board.series if t < end]
        counts = {}
        for table in ("signals", "orders", "trades"):
            query = f"SELECT * FROM {table} ORDER BY rowid"
            expected = reference.conn.execute(query).fetchall()
            assert streaming.conn.execute(query).fetchall() == expected, f"{table} 不同"
            counts[table] = len(expected)
        assert full.broker.cash() == live.broker.cash()
        assert full.broker.positions() == live.broker.positions()
        print(f"{day} 验证通过，{len(codes)} 只，{counts}，现金 {full.broker.cash():,.2f}")


if __name__ == "__main__":
    verify(sys.argv[1] if len(sys.argv) > 1 else "20261210")
