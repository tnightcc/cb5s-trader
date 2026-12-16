# -*- coding: utf-8 -*-
"""20 根 3 秒 K 线（= 1 分钟）的"观察指标"与"状态机"

老师强调"把这 20 根 K 线研究透"。这里把 60 秒窗口拆成 8 个可观测量，
再归纳成 4 个状态，供起爆信号和斜率止损使用。

八个可观测量（都在最近 20 根上算）：
  1. slope      价格回归斜率（每根 K 的百分比变化）
  2. r2         回归拟合度（趋势是否清晰，0~1）
  3. slope_acc  加速度：最近 5 根的斜率 / 前 15 根的斜率 - 1
  4. pos        当前价在 20 根区间的位置（0=最低，1=最高）
  5. rng        20 根的真实波幅（(高-低)/收）
  6. vol_ratio  后 5 根均量 / 前 15 根均量
  7. up_ratio   上涨根占比
  8. pv_corr    价格变化与成交量的相关系数（量价是否同步）

四个状态：
  休眠 SLEEP   斜率≈0、波幅小
  蓄势 COIL    波幅收窄、价格靠近上沿、量能温和
  起爆 IGNITE  斜率快速转正 + 量能放大 + 价格在高位
  衰减 FADE    斜率转负或明显下降

用法：
    from src.window20 import features, classify
"""
import math

N20 = 20


def features(bars, n=N20):
    """对 bars 的最后 n 根算观察指标；数据不足返回 None"""
    if len(bars) < n:
        return None
    seg = bars[-n:]
    closes = [b.close for b in seg]
    vols = [b.vol for b in seg]
    highs = [b.high for b in seg]
    lows = [b.low for b in seg]

    mean_c = sum(closes) / n
    if mean_c <= 0:
        return None

    # ---- 1/2. 斜率与 R²（对 x=0..n-1 做最小二乘）----
    sx = n * (n - 1) / 2
    sxx = (n - 1) * n * (2 * n - 1) / 6
    sxy = sum(i * c for i, c in enumerate(closes))
    sy = sum(closes)
    denom = n * sxx - sx * sx
    slope_abs = (n * sxy - sx * sy) / denom if denom else 0.0
    slope = slope_abs / mean_c * 100          # 每根 K 的百分比变化
    intercept = (sy - slope_abs * sx) / n
    ss_tot = sum((c - mean_c) ** 2 for c in closes)
    ss_res = sum((c - (intercept + slope_abs * i)) ** 2
                 for i, c in enumerate(closes))
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 else 0.0

    # ---- 3. 加速度：后 5 根 vs 前 15 根 ----
    head, tail = closes[:n - 5], closes[n - 5:]
    def _slope(v):
        m = len(v)
        if m < 2:
            return 0.0
        mx = (m - 1) / 2
        my = sum(v) / m
        num = sum((i - mx) * (y - my) for i, y in enumerate(v))
        den = sum((i - mx) ** 2 for i in range(m))
        return (num / den / my * 100) if den and my else 0.0

    s_head, s_tail = _slope(head), _slope(tail)
    slope_acc = (s_tail - s_head)

    # ---- 4. 位置 ----
    hi, lo = max(highs), min(lows)
    pos = (closes[-1] - lo) / (hi - lo) if hi > lo else 0.5

    # ---- 5. 波幅 ----
    rng = (hi - lo) / mean_c * 100

    # ---- 6. 量能比 ----
    v_head = sum(vols[:n - 5]) / (n - 5)
    v_tail = sum(vols[n - 5:]) / 5
    vol_ratio = (v_tail / v_head) if v_head > 0 else 0.0

    # ---- 7. 上涨根占比 ----
    up = sum(1 for i in range(1, n) if closes[i] > closes[i - 1])
    up_ratio = up / (n - 1)

    # ---- 8. 量价相关 ----
    rets = [(closes[i] / closes[i - 1] - 1) for i in range(1, n)]
    vs = vols[1:]
    mr = sum(rets) / len(rets)
    mv = sum(vs) / len(vs)
    cov = sum((r - mr) * (v - mv) for r, v in zip(rets, vs))
    sr = math.sqrt(sum((r - mr) ** 2 for r in rets))
    sv = math.sqrt(sum((v - mv) ** 2 for v in vs))
    pv_corr = cov / (sr * sv) if sr > 0 and sv > 0 else 0.0

    return dict(slope=slope, r2=r2, slope_acc=slope_acc, pos=pos, rng=rng,
                vol_ratio=vol_ratio, up_ratio=up_ratio, pv_corr=pv_corr,
                close=closes[-1], high=hi, low=lo, mean=mean_c,
                reg_end=intercept + slope_abs * (n - 1))


def classify(f, cfg=None):
    """把观察指标映射成状态"""
    c = cfg or {}
    if f is None:
        return "NA"
    sleep_rng = c.get("sleep_rng", 0.05)      # 波幅 <0.05% 视为休眠
    coil_rng = c.get("coil_rng", 0.12)        # 蓄势波幅上限
    ign_slope = c.get("ign_slope", 0.010)     # 起爆斜率门槛（每根 0.01%）
    ign_acc = c.get("ign_acc", 0.010)
    ign_vol = c.get("ign_vol", 1.5)
    fade_slope = c.get("fade_slope", -0.005)

    if f["slope"] <= fade_slope:
        return "FADE"
    if f["slope"] >= ign_slope and f["slope_acc"] >= ign_acc and f["vol_ratio"] >= ign_vol:
        return "IGNITE"
    if f["rng"] <= sleep_rng:
        return "SLEEP"
    if f["rng"] <= coil_rng and f["pos"] >= 0.6:
        return "COIL"
    return "NORMAL"


def describe(f):
    if not f:
        return "数据不足"
    return (f"斜率{f['slope']:+.3f}%/根 R²{f['r2']:.2f} "
            f"加速{f['slope_acc']:+.3f} 位置{f['pos']:.0%} "
            f"波幅{f['rng']:.2f}% 量比{f['vol_ratio']:.1f} "
            f"上涨{f['up_ratio']:.0%} 量价相关{f['pv_corr']:+.2f}")