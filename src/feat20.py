# -*- coding: utf-8 -*-
"""20 根 K 线特征：全向量化实现（比逐根循环快 100 倍以上）

对每只债的整天 3 秒序列，一次算出所有 bar 上的 20 根窗口指标。
"""
import numpy as np

N = 20


def rolling_slope(c, w):
    """滚动 OLS 斜率（每根 K 的百分比变化），长度同 c，前 w-1 个为 nan"""
    n = len(c)
    out = np.full(n, np.nan)
    if n < w:
        return out
    sw = np.lib.stride_tricks.sliding_window_view(c, w)      # (n-w+1, w)
    x = np.arange(w)
    xm = x.mean()
    den = ((x - xm) ** 2).sum()
    ym = sw.mean(axis=1)
    num = ((sw - ym[:, None]) * (x - xm)).sum(axis=1)
    slope = num / den
    out[w - 1:] = np.where(ym > 0, slope / ym * 100, np.nan)
    return out


def rolling_r2(c, w):
    n = len(c)
    out = np.full(n, np.nan)
    if n < w:
        return out
    sw = np.lib.stride_tricks.sliding_window_view(c, w)
    x = np.arange(w)
    xm = x.mean()
    sxx = ((x - xm) ** 2).sum()
    ym = sw.mean(axis=1)
    sxy = ((sw - ym[:, None]) * (x - xm)).sum(axis=1)
    syy = ((sw - ym[:, None]) ** 2).sum(axis=1)
    r2 = np.where(syy > 0, sxy ** 2 / (sxx * syy), 0.0)
    out[w - 1:] = r2
    return out


def rolling_max(a, w):
    n = len(a)
    out = np.full(n, np.nan)
    if n < w:
        return out
    out[w - 1:] = np.lib.stride_tricks.sliding_window_view(a, w).max(axis=1)
    return out


def rolling_min(a, w):
    n = len(a)
    out = np.full(n, np.nan)
    if n < w:
        return out
    out[w - 1:] = np.lib.stride_tricks.sliding_window_view(a, w).min(axis=1)
    return out


def rolling_mean(a, w):
    c = np.concatenate(([0.0], np.cumsum(a)))
    n = len(a)
    out = np.full(n, np.nan)
    if n >= w:
        out[w - 1:] = (c[w:] - c[:-w]) / w
    return out


def features(closes, vols, highs, lows):
    """一次算全：slope20 / slope5 / slope_acc / r2 / pos / rng / vol_ratio"""
    c = np.asarray(closes, dtype=float)
    v = np.asarray(vols, dtype=float)
    h = np.asarray(highs, dtype=float)
    lo = np.asarray(lows, dtype=float)
    n = len(c)
    if n < N + 2:
        return None

    slope20 = rolling_slope(c, N)
    slope5 = rolling_slope(c, 5)
    slope15 = rolling_slope(c, 15)
    slope_acc = slope5 - slope15
    r2 = rolling_r2(c, N)

    hh = rolling_max(h, N)
    ll = rolling_min(lo, N)
    rng = np.where(hh > ll, (hh - ll) / c * 100, 0.0)
    pos = np.where(hh > ll, (c - ll) / (hh - ll), 0.5)

    vtail = rolling_mean(v, 5)
    vhead = rolling_mean(v, 15)
    # 后 5 根均量 / 前 15 根均量（前 15 根是 [i-19, i-5]）
    vhead_shift = np.full(n, np.nan)
    vhead_shift[N - 1:] = vhead[N - 6:n - 5] if n - 5 > N - 6 else 0
    vol_ratio = np.where((vhead_shift > 0), vtail / vhead_shift, 0.0)

    up = np.zeros(n)
    du = (np.diff(c) > 0).astype(float)
    cu = np.concatenate(([0.0], np.cumsum(du)))
    if n >= N:
        up[N - 1:] = (cu[N - 1:] - cu[:n - N + 1]) / (N - 1)

    return dict(slope=slope20, slope5=slope5, slope_acc=slope_acc, r2=r2,
                rng=rng, pos=pos, vol_ratio=vol_ratio, up=up,
                close=c, high=hh, low=ll)


def bars_features(bars):
    """从 Bar 列表直接算"""
    if len(bars) < N + 2:
        return None
    return features([b.close for b in bars], [b.vol for b in bars],
                    [b.high for b in bars], [b.low for b in bars])