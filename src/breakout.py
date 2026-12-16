"""突破爆量研究。候选只读已闭合行情，成交与未来标签在独立步骤中计算。"""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass

import config as C
import settings as S
from src.broker import fill_price, net_return, order_quantity
from src.feed import MORNING_END, DAY_END, sec_to_hhmmss
from src.orderflow import tib
from src.strategy import burst_ratio, in_window, resistance_level

STEP = 3
HORIZONS = (15, 30, 60, 180, 300)
MAX_WAIT = 9
STOP = 0.007
ARM = 0.008
TRAIL = 0.003
LEVEL_BAND = 0.001


def change(price, base):
    return price / base - 1 if price and base else None


def price_at(bars, sec):
    """等距网格上取不晚于 sec 的价格。未开市的标的不参与横截面。"""
    if not bars or sec < bars[0].sec:
        return None
    return bars[min((sec - bars[0].sec) // STEP, len(bars) - 1)].close


def stock_features(stock, sec):
    if not stock or not stock["secs"]:
        return None, None, None
    times = stock["secs"]
    i = bisect_right(times, sec) - 1
    if i < 0 or times[i] != sec:
        return None, None, None
    closes = stock["close"]
    daily = change(closes[i], stock.get("prev_close"))
    j = bisect_left(times, sec - 60)
    if times[j] != sec - 60:
        return daily, None, None
    vol = stock["vol"]
    baseline = sum(vol[j:i])
    ratio = vol[i] * (i - j) / baseline if baseline else None
    return daily, change(closes[i], closes[j]), ratio


def peer_features(code, universe, prev, sec):
    gains = []
    for other, bars in universe.items():
        if other == code:
            continue
        gain = change(price_at(bars, sec), prev.get(other))
        if gain is not None:
            gains.append(gain)
    if not gains:
        return None, None, 0
    return sum(gains) / len(gains), sum(g > 0 for g in gains) / len(gains), len(gains)


def crosses(previous, current, level):
    if not level:
        return False
    threshold = level * (1 + C.BREAK_BUFFER)
    return previous <= threshold < current


def retest_level(bars, i, prior):
    """首次爆量上穿后回踩原位，再次爆量上穿同一条线。"""
    for first, level in reversed(prior):
        if i - first > 100:
            break
        if i - first < 10 or not crosses(bars[i - 1].close, bars[i].close, level):
            continue
        pullback = [b.close for b in bars[first + 1:i] if b.vol > 0]
        if pullback and level * 0.997 <= min(pullback) <= level * (1 + LEVEL_BAND):
            return level, bars[first].sec
    return None, None


def structure(window, level, retest):
    touches = []
    for b in window:
        if b.vol and abs(b.close / level - 1) <= LEVEL_BAND:
            if not touches or b.sec - touches[-1] >= 30:
                touches.append(b.sec)
    span = touches[-1] - touches[0] if touches else 0
    prices = [b.close for b in window[-60:]]
    width = (max(prices) - min(prices)) / level
    narrowing = max(prices[-30:]) - min(prices[-30:]) < max(prices[:30]) - min(prices[:30])
    if retest:
        kind = "B"
    elif len(touches) >= 2 and width <= 0.006 and narrowing:
        kind = "A"
    elif prices[-1] / prices[-11] - 1 >= 0.003 and prices[-11] > prices[-21]:
        kind = "C"
    else:
        kind = "other"
    return kind, len(touches), span, width


def quality(e):
    """先验分项，仅用于事后分组。正股或同池数据不齐时不打总分。"""
    if e["stock_60"] is None or e["peer_gain"] is None:
        return None
    structure_score = 10 * (e["touches"] >= 2) + 10 * (e["kind"] in ("A", "B"))
    structure_score += 5 * (e["overshoot"] <= LEVEL_BAND)
    volume_score = 10 * (e["volume_ratio"] >= 5) + 5 * ((e["volume_15"] or 0) >= 2)
    volume_score += 10 * ((e["buy_share"] or 0) >= 0.6)
    stock_score = 10 * (e["stock_60"] > 0) + 10 * ((e["stock_ratio"] or 0) >= 2)
    sector_score = 5 * (e["peer_gain"] > 0) + 5 * (e["breadth"] >= 0.5)
    momentum = 5 * (e["price"] > e["vwap"]) + 5 * (e["prior_60"] > 0)
    activity = 5 * (e["active_60"] >= 15) + 5 * (e["amount"] >= 100000)
    return structure_score + volume_score + stock_score + sector_score + momentum + activity


def candidates(day, code, universe, prev, stock):
    """枚举时段内所有达标上穿。仓位、冷却、价格偏好、板块方向均不截断样本。"""
    bars = universe[code]
    prior = []
    amount = volume = 0.0
    start = 0
    for i, bar in enumerate(bars):
        if i and bars[i - 1].sec < MORNING_END <= bar.sec:
            start = i
            prior.clear()
        amount += bar.amt
        volume += bar.vol
        if i - start < max(60, C.VOL_MA_N, C.PIVOT_LOOKBACK // 2):
            continue
        ratio = burst_ratio(bars, i)
        if ratio is None or not in_window(bar.t, C.TRADE_WINDOWS):
            continue
        window = bars[max(start, i - C.PIVOT_LOOKBACK):i]
        level, first_sec = retest_level(bars, i, prior)
        if level is None:
            level = resistance_level(window)
            if not crosses(bars[i - 1].close, bar.close, level):
                continue
            prior.append((i, level))
        kind, touches, span, width = structure(window, level, first_sec is not None)
        daily, stock_gain, stock_ratio = stock_features(stock, bar.sec)
        peers, breadth, count = peer_features(code, universe, prev, bar.sec)
        recent = bars[i - 20:i]
        base = sum(b.vol for b in bars[i - 25:i - 5])
        volume_15 = 4 * sum(b.vol for b in recent[-5:]) / base if base else None
        event = dict(day=day, code=code, sec=bar.sec, signal_time=sec_to_hhmmss(bar.sec + STEP),
                     price=bar.close, level=level, kind=kind, first_sec=first_sec,
                     touches=touches, touch_span=span, width_180=width, overshoot=bar.close / level - 1,
                     amount=bar.amt, volume_ratio=ratio, volume_15=volume_15,
                     active_60=sum(b.vol > 0 for b in recent), buy_share=tib(bars[i - 9:i + 1]),
                     efficiency=(bar.close / bars[i - 1].close - 1) / (bar.amt / 100000),
                     vwap=amount / (volume * S.LOT_SIZE), stock_day=daily, stock_60=stock_gain,
                     stock_ratio=stock_ratio, peer_gain=peers, breadth=breadth, peer_count=count)
        for seconds in (60, 180, 300, 600):
            offset = seconds // STEP
            event[f"prior_{seconds}"] = (bars[i - 1].close / bars[i - 1 - offset].close - 1
                                         if i - start > offset else None)
        event["score"] = quality(event)
        yield event


@dataclass(frozen=True)
class ExitRule:
    name: str
    seconds: int
    failure: bool = False
    trailing: bool = False
    hard: bool = True


RULES = (
    ExitRule("time3", 180, hard=False),
    ExitRule("hard3", 180),
    ExitRule("fail3", 180, failure=True),
    ExitRule("trail3", 180, trailing=True),
    ExitRule("dynamic3", 180, failure=True, trailing=True),
    ExitRule("dynamic5", 300, failure=True, trailing=True),
)


class Tape:
    """只用有量的桶估算成交，永不穿越午休。sec 是桶起点，收盘后才能发出指令。"""

    def __init__(self, bars):
        self.trades = [b for b in bars if b.vol > 0 and b.open > 0]
        self.times = [b.sec for b in self.trades]

    def measure(self, event):
        signal = event["sec"] + STEP
        end = MORNING_END if signal < MORNING_END else DAY_END
        first = bisect_left(self.times, signal)
        last = bisect_left(self.times, end)
        if first >= last or self.times[first] - signal > MAX_WAIT:
            return {}, []
        entry = self.trades[first]
        qty = order_quantity(entry.open, S.ORDER_AMOUNT)
        if not qty:
            return {}, []
        buy = fill_price(entry.open, "BUY")
        labels = dict(entry_sec=entry.sec, entry_ref=entry.open, buy=buy, qty=qty)
        for seconds in HORIZONS:
            deadline = entry.sec + seconds
            j = bisect_left(self.times, deadline)
            if j < last and self.times[j] - deadline <= MAX_WAIT:
                sale = fill_price(self.trades[j].open, "SELL")
                labels[f"net_{seconds}"] = net_return(buy, sale, qty)
        until = bisect_left(self.times, entry.sec + 300)
        path = self.trades[first:min(last, until)]
        if "net_300" in labels:
            best = max(path, key=lambda b: b.close)
            labels.update(mfe=max(0, best.close / entry.open - 1),
                          mae=min(0, min(b.close for b in path) / entry.open - 1),
                          peak_seconds=best.sec + STEP - entry.sec if best.close > entry.open else 0)
        outcomes = []
        for rule in RULES:
            at, reason = exit_trigger(path, event["level"], rule)
            j = bisect_left(self.times, at)
            if j >= last:
                continue
            sale = self.trades[j]
            sell = fill_price(sale.open, "SELL")
            outcomes.append(dict(rule=rule.name, trigger_sec=at, exit_sec=sale.sec, reason=reason,
                                 exit_ref=sale.open, sell=sell, gross=sale.open / entry.open - 1,
                                 net=net_return(buy, sell, qty)))
        return labels, outcomes


def exit_trigger(path, level, rule):
    entry = path[0]
    deadline = entry.sec + rule.seconds
    peak = entry.open
    previous = None
    for b in path:
        if b.sec >= deadline:
            break
        at = b.sec + STEP
        peak = max(peak, b.close)
        if rule.hard and b.close <= entry.open * (1 - STOP):
            return at, "hard"
        if (rule.failure and previous and b.sec == previous.sec + STEP
                and max(previous.close, b.close) < level):
            return at, "failure"
        if rule.trailing and peak >= entry.open * (1 + ARM) and b.close <= peak * (1 - TRAIL):
            return at, "trail"
        previous = b
    return deadline, "time"
