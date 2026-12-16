# -*- coding: utf-8 -*-
"""通达信数据层（基于 pytdxdata，2026 年重写的协议实现）

相比原来只用腾讯成交明细，这里多了三样东西：
  1. 五档盘口（买卖各 5 档价量）—— 算订单流不平衡的前提
  2. 逐笔成交带买卖方向（bs_flag: 1=买 2=卖 0=中性）
  3. 逐笔历史（可回溯到 2024 年），解决了"3 秒数据只有当天"的死结

为什么当初没用通达信：
  第一版用的 pytdx 是 2020 年的实现，2026 版服务器协议变了，取回的是空/乱码。
  pytdxdata 重写了协议层并做坏节点探测，实测可取。

线程模型：pytdxdata 是纯 asyncio，这里跑一个后台线程持有事件循环，
对外提供同步接口，调用方（策略/回测）不用改写成 async。
"""
import asyncio
import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIBS = os.path.join(ROOT, "libs")
if LIBS not in sys.path:
    sys.path.insert(0, LIBS)

from pytdxdata import KlinePeriod, Market, TdxData  # noqa: E402

from src.feed import Tick, hhmmss_to_sec  # noqa: E402

# 买卖方向：经腾讯逐笔 + 涨跌方向双重交叉验证，
# 实际含义是 0=主动买 1=主动卖 2=中性（pytdxdata 注释写反了，别照抄）
BS_BUY, BS_SELL, BS_NEUTRAL = 0, 1, 2

# pytdxdata 默认给报价 5 秒、当日逐笔 60 秒缓存，对 3 秒策略太粗。
# 这里把这两类缓存改为几乎不缓存（调用间隔本身 ≥1 秒）。
def _patch_ttl():
    try:
        from pytdxdata.cache import manager as _mgr
        from pytdxdata.cache import ttl as _ttl

        original = _ttl.ttl_for

        def fast_ttl(category, **kw):
            if category in ("quote", "board_members", "index_members"):
                return 0.05
            if category == "transaction":
                return 0.05
            return original(category, **kw)

        _mgr.ttl_for = fast_ttl
        _ttl.ttl_for = fast_ttl
    except Exception:
        pass


_patch_ttl()


# 可转债：沪 110/111/113/118、深 123/127/128
# 股票：沪 60x/68x、深 00x/30x
# 指数：000xxx 上证系列（沪）、399xxx（深）
CB_SH = ("110", "111", "113", "118")
CB_SZ = ("123", "127", "128")
STK_SH = ("600", "601", "603", "605", "688", "689")
STK_SZ = ("000", "001", "002", "003", "300", "301")
IDX_SZ = ("399",)


def split_symbol(code: str):
    """返回 (market, 6位代码)。支持 "sh000001" 这种显式前缀。"""
    s = str(code).strip().lower()
    if s.startswith("sh"):
        return Market.SH, s[2:]
    if s.startswith("sz"):
        return Market.SZ, s[2:]
    c = s
    if c.startswith(CB_SH) or c.startswith(STK_SH):
        return Market.SH, c
    if c.startswith(CB_SZ) or c.startswith(STK_SZ) or c.startswith(IDX_SZ):
        return Market.SZ, c
    # 000xxx 指数默认按沪市（上证系列），股票 000xxx 请用 sz 前缀
    if c.startswith("000"):
        return Market.SH, c
    return Market.SZ, c


def sym_of(code: str) -> str:
    mk, c = split_symbol(code)
    return ("sh" if mk == Market.SH else "sz") + c


def market_of(code: str) -> int:
    return split_symbol(code)[0]


class _Loop:
    """后台线程 + 私有事件循环，把 async 转成 sync"""

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def call(self, coro, timeout=30):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    def stop(self):
        self.loop.call_soon_threadsafe(self.loop.stop)


class TdxFeed:
    def __init__(self, retries: int = 2):
        self._loop = _Loop()
        self._api = self._loop.call(self._make(), 30)
        self.retries = retries

    async def _make(self):
        return TdxData()

    # ------------------------------------------------------------ 五档快照
    def quotes(self, codes) -> dict:
        """一次拿多只：最新价、昨收、五档买卖盘、累计量额"""
        syms = [sym_of(c) for c in codes]
        out = {}
        for attempt in range(self.retries + 1):
            try:
                rows = self._loop.call(self._api.get_quotes(syms), 30) or []
                break
            except Exception:
                if attempt >= self.retries:
                    return {}
                rows = []
        for r in rows:
            code = str(getattr(r, "code", "") or "")
            if not code:
                continue
            bid = [(float(p), float(v)) for p, v in (getattr(r, "bid", None) or [])]
            ask = [(float(p), float(v)) for p, v in (getattr(r, "ask", None) or [])]
            out[code] = {
                "price": float(getattr(r, "price", 0) or 0),
                "pre_close": float(getattr(r, "pre_close", 0) or 0),
                "open": float(getattr(r, "open", 0) or 0),
                "high": float(getattr(r, "high", 0) or 0),
                "low": float(getattr(r, "low", 0) or 0),
                "vol": float(getattr(r, "vol", 0) or 0),        # 累计手
                "amount": float(getattr(r, "amount", 0) or 0),  # 累计元
                "bid": bid,
                "ask": ask,
                "bid1": bid[0][0] if bid else 0.0,
                "ask1": ask[0][0] if ask else 0.0,
                "bid1_vol": bid[0][1] if bid else 0.0,
                "ask1_vol": ask[0][1] if ask else 0.0,
            }
        return out

    # ------------------------------------------------------------ 逐笔
    @staticmethod
    def _convert(rows) -> list:
        out = []
        for i, r in enumerate(rows or []):
            t = str(getattr(r, "time", ""))
            if len(t) != 8:
                continue
            flag = int(getattr(r, "bs_flag", 0) or 0)
            side = "B" if flag == BS_BUY else ("S" if flag == BS_SELL else "M")
            price = float(getattr(r, "price", 0) or 0)
            vol = float(getattr(r, "vol", 0) or 0)
            out.append(Tick(idx=i, t=t, price=price, vol=vol,
                            amt=price * vol * 10,  # 手 -> 张
                            side=side, sec=hhmmss_to_sec(t)))
        return out

    def ticks(self, code: str, ymd: int = 0, retries: int = 2) -> list:
        """当日逐笔（ymd=0）或历史某日逐笔（ymd=20261208），失败会重试"""
        rows = None
        for attempt in range(retries + 1):
            try:
                rows = self._loop.call(
                    self._api.get_goods_transaction_all(market_of(code), code, ymd=ymd), 60)
                if rows:
                    break
            except Exception:
                rows = None
            if attempt < retries:
                time.sleep(0.5 * (attempt + 1))
        return self._convert(rows)

    def ticks_many(self, codes, ymd: int = 0, timeout: float = 40) -> dict:
        """并发抓多只**当天全部**逐笔——预热用，13 只约 5 秒"""
        syms = list(codes)

        async def gather_all():
            tasks = [self._api.get_goods_transaction_all(market_of(c), c, ymd=ymd)
                     for c in syms]
            return await asyncio.gather(*tasks, return_exceptions=True)

        try:
            results = self._loop.call(gather_all(), timeout)
        except Exception:
            return {}
        out = {}
        for code, rows in zip(syms, results):
            if isinstance(rows, Exception) or rows is None:
                out[code] = []
            else:
                out[code] = self._convert(rows)
        return out

    def ticks_recent(self, codes, count: int = 120, timeout: float = 15) -> dict:
        """并发抓每只**最近 count 笔**——实盘增量轮询用，13 只约 0.1~0.3 秒

        只翻一页，不扫全天，这是轮询能做到 1 秒级的关键。
        """
        syms = list(codes)

        async def gather_recent():
            tasks = [self._api.get_goods_transaction(market_of(c), c, count=count)
                     for c in syms]
            return await asyncio.gather(*tasks, return_exceptions=True)

        try:
            results = self._loop.call(gather_recent(), timeout)
        except Exception:
            return {}
        out = {}
        for code, rows in zip(syms, results):
            if isinstance(rows, Exception) or rows is None:
                out[code] = []
            else:
                # 接口返回是倒序（最新在前），转成按时间升序
                out[code] = sorted(self._convert(rows), key=lambda t: t.sec)
        return out

    def minute_bars_paged(self, code: str, days: int = 8, per_page: int = 800) -> list:
        """往前翻页取多日 1 分钟 K（TDX 单次上限约 800 根，需分页）"""
        seen = {}
        start = 0
        for _ in range(days * 2 + 4):
            try:
                rows = self._loop.call(
                    self._api.get_bars([sym_of(code)], KlinePeriod.MIN_1,
                                       start=start, count=per_page), 30) or []
            except Exception:
                break
            if not rows:
                break
            before = len(seen)
            for b in rows:
                key = (b.year, b.month, b.day, b.hour, b.minute)
                seen[key] = b
            if len(seen) == before:
                break
            got_days = len({k[:3] for k in seen})
            if got_days >= days:
                break
            start += per_page
        return [seen[k] for k in sorted(seen)]

    def daily_bars_many(self, codes, count: int = 600, timeout: float = 120) -> dict:
        """并发拉多只日线——日频轮动回测用（309 只约 20~40 秒）"""
        syms = list(codes)

        async def gather_all():
            tasks = [self._api.get_bars([sym_of(c)], KlinePeriod.DAY, count=count)
                     for c in syms]
            return await asyncio.gather(*tasks, return_exceptions=True)

        try:
            results = self._loop.call(gather_all(), timeout)
        except Exception:
            return {}
        out = {}
        for code, rows in zip(syms, results):
            out[code] = [] if isinstance(rows, Exception) or rows is None else rows
        return out

    def daily_days(self, code: str, count: int = 30) -> list:
        """最近 count 个交易日（yyyymmdd 字符串，升序）"""
        try:
            rows = self._loop.call(
                self._api.get_bars([sym_of(code)], KlinePeriod.DAY, count=count), 30) or []
        except Exception:
            return []
        return sorted({f"{b.year:04d}{b.month:02d}{b.day:02d}" for b in rows})

    # ------------------------------------------------------------ 分钟K
    def minute_bars(self, code: str, count: int = 240, period=None):
        try:
            return self._loop.call(
                self._api.get_bars([sym_of(code)], period or KlinePeriod.MIN_1,
                                   count=count), 30) or []
        except Exception:
            return []

    def close(self):
        try:
            self._loop.call(self._api.close(), 10)
        except Exception:
            pass
        self._loop.stop()



