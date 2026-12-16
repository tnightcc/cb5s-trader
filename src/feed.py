# -*- coding: utf-8 -*-
"""行情接入层：腾讯逐笔 / 快照，统一合成 5 秒 K 线。

为什么不用通达信本地/接口：
  通达信客户端不提供对外 API；它的行情服务器协议是私有且随版本变化，
  本机实测 pytdx 已连不上 2026 版服务器（能连 TCP，拿不到有效数据）。
  腾讯的成交明细是 3 秒一笔的真实撮合数据，合成 5 秒 K 线足够用，
  而且和你通达信里看到的成交是同一个交易所数据源。
"""
import json
import time
import urllib.request
from dataclasses import dataclass, field

SNAP_URL = "http://qt.gtimg.cn/q={codes}"
DETAIL_URL = (
    "http://stock.gtimg.cn/data/index.php?appn=detail&action=data&c={code}&p={page}"
)
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
    "Referer": "https://gu.qq.com/",
}

MORNING_END = 7200       # 09:30 → 11:30 共 7200 秒
DAY_END = 14400          # 含午休折算后的收盘秒数


@dataclass
class Bar:
    sec: int             # 从 09:30 起的秒数（午休已折算）
    t: str               # "HH:MM:SS"
    open: float
    high: float
    low: float
    close: float
    vol: float           # 手
    amt: float           # 元
    buy_amt: float = 0.0    # 主动买成交额（元）
    sell_amt: float = 0.0   # 主动卖成交额（元）

    def key(self):
        return self.sec


@dataclass
class Tick:
    idx: int
    t: str
    price: float
    vol: float           # 手
    amt: float           # 元
    side: str            # B/S/M
    sec: int = 0


def tx_symbol(code: str) -> str:
    """6 位代码 → 腾讯符号（沪 110/111/113/118，深 123/127/128）"""
    return ("sh" if code.startswith(("110", "111", "113", "118")) else "sz") + code


def hhmmss_to_sec(hhmmss: str) -> int:
    h, m, s = (int(x) for x in hhmmss.split(":"))
    total = h * 3600 + m * 60 + s
    if total < 12 * 3600:
        return max(0, total - (9 * 3600 + 30 * 60))
    return MORNING_END + max(0, total - 13 * 3600)


def sec_to_hhmmss(sec: int) -> str:
    sec = max(0, min(sec, DAY_END))
    if sec < MORNING_END:
        total = 9 * 3600 + 30 * 60 + sec
    else:
        total = 13 * 3600 + (sec - MORNING_END)
    return f"{total // 3600:02d}:{total % 3600 // 60:02d}:{total % 60:02d}"


def _http(url: str, timeout: float = 8.0) -> str:
    req = urllib.request.Request(url, headers=HEADERS)
    return urllib.request.urlopen(req, timeout=timeout).read().decode("gbk", "ignore")


# ---------------------------------------------------------------- 快照（实时）
def fetch_snapshots(codes) -> dict:
    """一次请求拿全部标的的最新快照：价格 / 累计量 / 累计额 / 昨收 / 时间"""
    out = {}
    if not codes:
        return out
    url = SNAP_URL.format(codes=",".join(tx_symbol(c) for c in codes))
    raw = _http(url)
    for line in raw.strip().split(";"):
        line = line.strip()
        if "=" not in line:
            continue
        body = line.split("=", 1)[1].strip().strip('"')
        f = body.split("~")
        if len(f) < 40:
            continue
        code = f[2]
        try:
            out[code] = {
                "name": f[1],
                "price": float(f[3]),
                "prev_close": float(f[4]),
                "open": float(f[5]),
                "vol": float(f[6]),          # 累计成交量（手）
                "time": f[30],
                "high": float(f[33]),
                "low": float(f[34]),
                "amount": float(f[37]) * 10000 if f[37] else 0.0,  # 万元 → 元
            }
        except (ValueError, IndexError):
            continue
    return out


class LiveBars:
    """把快照流增量拼成 5 秒 K 线（每只标的一份）"""

    def __init__(self, bar_seconds: int = 5):
        self.bs = bar_seconds
        self.bars = {}       # code -> [Bar]
        self._cur = {}       # code -> dict(bucket, o,h,l,c,vol,amt)
        self._last = {}      # code -> (cum_vol, cum_amt)

    def update(self, code: str, price: float, cum_vol: float, cum_amt: float,
               sec: int) -> list:
        """喂一个快照，返回新闭合的 Bar 列表（通常 0~1 根）"""
        closed = []
        if code not in self._last:
            self._last[code] = (cum_vol, cum_amt)
            self._cur[code] = dict(bucket=sec // self.bs, o=price, h=price,
                                   l=price, c=price, vol=0.0, amt=0.0)
            return closed

        last_vol, last_amt = self._last[code]
        dvol = max(0.0, cum_vol - last_vol)
        damt = max(0.0, cum_amt - last_amt)
        self._last[code] = (cum_vol, cum_amt)

        bucket = sec // self.bs
        cur = self._cur[code]
        if bucket > cur["bucket"]:
            closed.append(self._close_bar(code, cur))
            for missing in range(cur["bucket"] + 1, bucket):
                prev_close = closed[-1].close
                gap = dict(bucket=missing, o=prev_close, h=prev_close, l=prev_close,
                           c=prev_close, vol=0.0, amt=0.0)
                closed.append(self._close_bar(code, gap))
            self._cur[code] = dict(bucket=bucket, o=price, h=price, l=price,
                                   c=price, vol=dvol, amt=damt)
        else:
            cur["h"] = max(cur["h"], price)
            cur["l"] = min(cur["l"], price)
            cur["c"] = price
            cur["vol"] += dvol
            cur["amt"] += damt
        return closed

    def _close_bar(self, code: str, cur: dict) -> Bar:
        bar = Bar(sec=cur["bucket"] * self.bs,
                  t=sec_to_hhmmss(cur["bucket"] * self.bs),
                  open=cur["o"], high=cur["h"], low=cur["l"], close=cur["c"],
                  vol=round(cur["vol"], 2), amt=round(cur["amt"], 2))
        self.bars.setdefault(code, []).append(bar)
        return bar


# ---------------------------------------------------------------- 逐笔（历史/回放）
def fetch_ticks(code: str, max_pages: int = 60, page_size: int = 70,
                pause: float = 0.08, retries: int = 3) -> list:
    """抓当日全部逐笔（3 秒一笔），用于回放和参数校准

    注意：腾讯对连续请求有限流，抓第 5 只以后容易返回空页。
    所以每页之间加 pause，空页先重试，仍失败才认为当天没数据。
    """
    ticks = []
    for page in range(max_pages):
        raw = None
        for attempt in range(retries):
            try:
                raw = _http(DETAIL_URL.format(code=tx_symbol(code), page=page))
                if "=[" in raw:
                    break
            except Exception:
                raw = None
            time.sleep(0.4 * (attempt + 1))
        if not raw or "=[" not in raw:
            break
        body = raw.split("=[", 1)[1].rsplit("]", 1)[0].strip().strip('"')
        rows = [r for r in body.split("|") if r]
        if not rows:
            break
        for row in rows:
            p = row.split("/")
            if len(p) < 6:
                continue
            try:
                ticks.append(Tick(idx=int(p[0]), t=p[1], price=float(p[2]),
                                  vol=float(p[4]), amt=float(p[5]),
                                  side=p[6] if len(p) > 6 else "M",
                                  sec=hhmmss_to_sec(p[1])))
            except ValueError:
                continue
        if len(rows) < page_size:
            break
        if pause:
            time.sleep(pause)
    return ticks


def ticks_to_bars(ticks: list, bar_seconds: int = 5, *, closed_before=None) -> list:
    """逐笔 → 3 秒 K 线（缺成交的桶用前收补平，保证均线按时间对齐）

    Bar 上额外带 buy_amt / sell_amt（主动买、主动卖成交额），用于订单流特征。
    """
    if not ticks:
        return []
    buckets = {}
    for tk in ticks:
        if "11:30:00" <= tk.t < "13:00:00":
            # 午间尾报和下午首笔会映射到同一个交易秒，不能混入下午桶。
            continue
        b = tk.sec // bar_seconds
        cur = buckets.get(b)
        if cur is None:
            cur = buckets[b] = dict(o=tk.price, h=tk.price, l=tk.price, c=tk.price,
                                    vol=0.0, amt=0.0, buy=0.0, sell=0.0)
        cur["h"] = max(cur["h"], tk.price)
        cur["l"] = min(cur["l"], tk.price)
        cur["c"] = tk.price
        cur["vol"] += tk.vol
        cur["amt"] += tk.amt
        if tk.side == "B":
            cur["buy"] += tk.amt
        elif tk.side == "S":
            cur["sell"] += tk.amt
    if not buckets:
        return []
    bars = []
    lo, hi = min(buckets), max(buckets)
    if closed_before is not None:
        # 以同批行情的公共时钟补齐无成交桶，最后一个未闭合桶留给下一轮。
        hi = closed_before // bar_seconds - 1
    prev_close = None
    for b in range(lo, hi + 1):
        sec = b * bar_seconds
        cur = buckets.get(b)
        if cur is None:
            if prev_close is None:
                continue
            bar = Bar(sec=sec, t=sec_to_hhmmss(sec), open=prev_close, high=prev_close,
                      low=prev_close, close=prev_close, vol=0.0, amt=0.0)
        else:
            bar = Bar(sec=sec, t=sec_to_hhmmss(sec), open=cur["o"], high=cur["h"],
                      low=cur["l"], close=cur["c"], vol=round(cur["vol"], 2),
                      amt=round(cur["amt"], 2),
                      buy_amt=round(cur["buy"], 2), sell_amt=round(cur["sell"], 2))
        bars.append(bar)
        prev_close = bar.close
    return bars


