from __future__ import annotations

import math
from typing import Optional
import numpy as np

from src.models import DailyPoint, ZoneSummary


def _interp_piecewise(x: float, points: list[tuple[float, float]]) -> float:
    """Piecewise linear interpolation over sorted (x_i, y_i) points with clamping."""
    if x <= points[0][0]:
        return points[0][1]
    if x >= points[-1][0]:
        return points[-1][1]
    for i in range(1, len(points)):
        x0, y0 = points[i - 1]
        x1, y1 = points[i]
        if x0 <= x <= x1:
            t = (x - x0) / (x1 - x0) if x1 != x0 else 0.0
            return y0 + t * (y1 - y0)
    return points[-1][1]


def classify_zone(score: float) -> tuple[str, str, str]:
    """Return (label_th, label_en, signal_color)."""
    if score >= 75.0:
        return "โซนน่าซื้อมาก (Strong Buy)", "Strong Buy", "emerald"
    if score >= 60.0:
        return "โซนทยอยสะสม (Accumulate)", "Accumulate", "teal"
    if score >= 40.0:
        return "โซนกลาง / รอดูจังหวะ (Neutral)", "Neutral", "slate"
    if score >= 25.0:
        return "เริ่มตึงตัว / ชะลอซื้อ (Caution)", "Caution", "amber"
    return "โซนขายทำกำไร (Take Profit)", "Take Profit", "crimson"


def compute_ema(values: np.ndarray, period: int) -> np.ndarray:
    n = len(values)
    out = np.zeros(n, dtype=float)
    if n == 0:
        return out
    alpha = 2.0 / (period + 1.0)
    out[0] = values[0]
    for i in range(1, n):
        out[i] = alpha * values[i] + (1.0 - alpha) * out[i - 1]
    return out


def compute_rsi(values: np.ndarray, period: int = 14) -> np.ndarray:
    n = len(values)
    rsi = np.full(n, 50.0, dtype=float)
    if n <= period:
        return rsi
    deltas = np.diff(values)
    gains = np.maximum(deltas, 0.0)
    losses = np.maximum(-deltas, 0.0)

    avg_gain = float(np.mean(gains[:period]))
    avg_loss = float(np.mean(losses[:period]))
    for i in range(period, n):
        if i > period:
            g = float(gains[i - 1])
            l = float(losses[i - 1])
            avg_gain = (avg_gain * (period - 1) + g) / period
            avg_loss = (avg_loss * (period - 1) + l) / period
        if avg_loss == 0.0:
            rsi[i] = 100.0 if avg_gain > 0 else 50.0
        else:
            rs = avg_gain / avg_loss
            rsi[i] = 100.0 - (100.0 / (1.0 + rs))
    return rsi


def compute_bollinger(values: np.ndarray, period: int = 20, num_std: float = 2.0) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    n = len(values)
    mid = np.copy(values)
    upper = np.copy(values)
    lower = np.copy(values)
    for i in range(n):
        w = values[max(0, i - period + 1) : i + 1]
        m = float(np.mean(w))
        s = float(np.std(w, ddof=0)) if len(w) > 1 else 0.0
        mid[i] = m
        upper[i] = m + num_std * s
        lower[i] = m - num_std * s
    return mid, upper, lower


def compute_zscore(values: np.ndarray, period: int = 60) -> np.ndarray:
    n = len(values)
    z = np.zeros(n, dtype=float)
    for i in range(n):
        w = values[max(0, i - period + 1) : i + 1]
        if len(w) < 5:
            z[i] = 0.0
            continue
        m = float(np.mean(w))
        s = float(np.std(w, ddof=0))
        z[i] = (values[i] - m) / s if s > 1e-9 else 0.0
    return z


def compute_drawdown(values: np.ndarray, window: int = 252) -> np.ndarray:
    n = len(values)
    dd = np.zeros(n, dtype=float)
    for i in range(n):
        peak = float(np.max(values[max(0, i - window + 1) : i + 1]))
        dd[i] = ((values[i] / peak) - 1.0) * 100.0 if peak > 0 else 0.0
    return dd


def compute_score_from_indicators(
    price: float,
    drawdown_pct: float,
    rsi_14: float,
    zscore_60: float,
    ema_50: float,
    ema_200: float,
) -> float:
    # 1) Drawdown sub-score (30%)
    dd_s = _interp_piecewise(
        drawdown_pct,
        [(-20.0, 100.0), (-15.0, 96.0), (-10.0, 82.0), (-5.0, 58.0), (-2.0, 42.0), (0.0, 22.0)],
    )
    # 2) RSI(14) sub-score (25%)
    rsi_s = _interp_piecewise(
        rsi_14,
        [(20.0, 100.0), (30.0, 92.0), (40.0, 74.0), (50.0, 50.0), (60.0, 30.0), (70.0, 12.0), (80.0, 5.0)],
    )
    # 3) 60-day Z-score sub-score (25%)
    z_s = _interp_piecewise(
        zscore_60,
        [(-2.5, 100.0), (-2.0, 95.0), (-1.0, 76.0), (0.0, 50.0), (1.0, 26.0), (2.0, 8.0), (2.5, 4.0)],
    )
    # 4) Trend Pullback vs EMA50/EMA200 (20%)
    dist_50 = ((price / ema_50) - 1.0) * 100.0 if ema_50 > 0 else 0.0
    trend_s = _interp_piecewise(
        dist_50,
        [(-10.0, 96.0), (-5.0, 82.0), (-2.0, 66.0), (0.0, 50.0), (3.0, 34.0), (6.0, 18.0), (10.0, 6.0)],
    )
    if ema_200 > 0 and price > ema_200 and dist_50 < -1.5:
        trend_s = min(100.0, trend_s + 6.0)

    total = 0.30 * dd_s + 0.25 * rsi_s + 0.25 * z_s + 0.20 * trend_s
    return round(float(max(0.0, min(100.0, total))), 2)


def enrich_series_indicators(points: list[DailyPoint]) -> list[DailyPoint]:
    """Computes technical indicators and Buy/Sell Zone Score along the entire timeline."""
    if not points:
        return points

    prices = np.array([p.estimated_nav for p in points], dtype=float)
    ema20 = compute_ema(prices, 20)
    ema50 = compute_ema(prices, 50)
    ema200 = compute_ema(prices, 200)
    rsi14 = compute_rsi(prices, 14)
    bb_mid, bb_upper, bb_lower = compute_bollinger(prices, 20, 2.0)
    z60 = compute_zscore(prices, 60)
    dd252 = compute_drawdown(prices, 252)

    for i, pt in enumerate(points):
        prev_p = prices[i - 1] if i > 0 else prices[i]
        ret = ((prices[i] / prev_p) - 1.0) * 100.0 if (i > 0 and prev_p > 0) else 0.0
        score = compute_score_from_indicators(
            price=float(prices[i]),
            drawdown_pct=float(dd252[i]),
            rsi_14=float(rsi14[i]),
            zscore_60=float(z60[i]),
            ema_50=float(ema50[i]),
            ema_200=float(ema200[i]),
        )
        lbl_th, _, _ = classify_zone(score)
        pt.daily_return_pct = round(ret, 4)
        pt.drawdown_pct = round(float(dd252[i]), 3)
        pt.rsi_14 = round(float(rsi14[i]), 2)
        pt.ema_20 = round(float(ema20[i]), 4)
        pt.ema_50 = round(float(ema50[i]), 4)
        pt.ema_200 = round(float(ema200[i]), 4)
        pt.bb_mid = round(float(bb_mid[i]), 4)
        pt.bb_upper = round(float(bb_upper[i]), 4)
        pt.bb_lower = round(float(bb_lower[i]), 4)
        pt.zscore_60 = round(float(z60[i]), 3)
        pt.buy_score = score
        pt.zone_label = lbl_th
    return points


def build_zone_summary(points: list[DailyPoint], official_nav: float, official_date: str) -> ZoneSummary:
    if not points:
        raise ValueError("Cannot build ZoneSummary from empty series")

    latest = points[-1]
    official_pts = [p for p in points if p.official_nav is not None]
    last_off_pt = official_pts[-1] if official_pts else latest

    est_nav = float(latest.estimated_nav)
    score = float(latest.buy_score or 50.0)
    lbl_th, lbl_en, sig_color = classify_zone(score)

    off_score = float(last_off_pt.buy_score or score)
    off_lbl_th, _, _ = classify_zone(off_score)

    info_gap_pct = ((est_nav / official_nav) - 1.0) * 100.0 if official_nav > 0 else 0.0

    # Rolling 52-week (~252 trading days) window
    win = points[-252:] if len(points) >= 252 else points
    win_prices = np.array([p.estimated_nav for p in win], dtype=float)
    high_52w = float(np.max(win_prices))
    low_52w = float(np.min(win_prices))
    percentile_1y = float(np.mean(win_prices <= est_nav) * 100.0)

    ema20 = float(latest.ema_20 or est_nav)
    ema50 = float(latest.ema_50 or est_nav)
    ema200 = float(latest.ema_200 or est_nav)
    bb_up = float(latest.bb_upper or est_nav * 1.03)
    bb_lo = float(latest.bb_lower or est_nav * 0.97)
    rsi = float(latest.rsi_14 or 50.0)
    zscore = float(latest.zscore_60 or 0.0)
    dd = float(latest.drawdown_pct or 0.0)

    # Concrete price zone ladder in THB
    deep_value = min(high_52w * 0.89, bb_lo * 0.988, ema50 * 0.925)
    buy_low = min(high_52w * 0.93, bb_lo * 1.005, ema50 * 0.96)
    buy_high = min(high_52w * 0.965, ema50 * 0.992)
    fair_val = max(ema50, buy_high * 1.005)
    take_profit = max(bb_up, high_52w * 0.992, fair_val * 1.025)

    # Ensure strictly sensible ordering
    buy_low = max(buy_low, deep_value * 1.01)
    buy_high = max(buy_high, buy_low * 1.012)
    fair_val = max(fair_val, buy_high * 1.005)
    take_profit = max(take_profit, fair_val * 1.015)

    # Support & Resistance levels relative to current estimated NAV
    cand_levels = sorted(
        {
            round(low_52w, 4),
            round(high_52w * 0.88, 4),
            round(ema200, 4),
            round(bb_lo, 4),
            round(ema50, 4),
            round(ema20, 4),
            round(bb_up, 4),
            round(high_52w, 4),
        }
    )
    supports = sorted([lv for lv in cand_levels if lv < est_nav * 0.996], reverse=True)[:3]
    resistances = sorted([lv for lv in cand_levels if lv > est_nav * 1.004])[:3]

    # Thai human-readable rationale bullets
    reasons: list[str] = []
    if abs(info_gap_pct) >= 0.35:
        direction_word = "ลดลงต่ำกว่า" if info_gap_pct < 0 else "ปรับขึ้นสูงกว่า"
        reasons.append(
            f"ราคาคาดการณ์ล่วงหน้า ({est_nav:.4f} บาท) {direction_word} NAV ทางการล่าสุด ณ {official_date} ({official_nav:.4f} บาท) อยู่ {info_gap_pct:+.2f}%"
        )
    else:
        reasons.append(
            f"ราคาคาดการณ์ล่วงหน้า ({est_nav:.4f} บาท) เคลื่อนไหวใกล้เคียง NAV ทางการ ({official_nav:.4f} บาท) ที่ {info_gap_pct:+.2f}%"
        )

    if dd <= -8.0:
        reasons.append(f"ราคาย่อตัวจากจุดสูงสุดรอบ 52 สัปดาห์ ({high_52w:.4f} บาท) มาแล้ว {dd:.2f}% เข้าเขตส่วนลดน่าสะสม")
    elif dd <= -3.0:
        reasons.append(f"ราคาพักฐานจากจุดสูงสุด 52 สัปดาห์ ({high_52w:.4f} บาท) อยู่ {dd:.2f}% ใกล้โซนทยอยสะสม ({buy_low:.2f}–{buy_high:.2f} บาท)")
    else:
        reasons.append(f"ราคาอยู่ใกล้จุดสูงสุด 52 สัปดาห์ ({high_52w:.4f} บาท) โดย Drawdown อยู่ที่ {dd:.2f}% เท่านั้น")

    if rsi <= 38.0:
        reasons.append(f"RSI(14) ลงมาที่ {rsi:.1f} (เข้าเขต Oversold / แรงขายชะลอตัว) และ Z-Score 60 วันอยู่ที่ {zscore:+.2f}σ")
    elif rsi >= 65.0:
        reasons.append(f"RSI(14) อยู่ที่ {rsi:.1f} (ค่อนข้างร้อนแรง) และ Z-Score 60 วันอยู่ที่ {zscore:+.2f}σ ควรระวังการไล่ราคา")
    else:
        reasons.append(f"RSI(14) อยู่ที่ {rsi:.1f} และ Z-Score 60 วันอยู่ที่ {zscore:+.2f}σ (ระดับเปอร์เซ็นไทล์ {percentile_1y:.0f}% ในรอบ 1 ปี)")

    trend_pos = "เหนือเส้นค่าเฉลี่ย EMA50 และ EMA200 (แนวโน้มหลักยังแข็งแกร่ง)" if (est_nav >= ema50 and est_nav >= ema200) else (
        "ต่ำกว่า EMA50 แต่ยังยืนเหนือ EMA200 (จังหวะย่อตัวในขาขึ้น)" if est_nav >= ema200 else "ต่ำกว่าเส้น EMA50 และ EMA200 (เน้นแบ่งไม้รอโซนลึก)"
    )
    reasons.append(f"โครงสร้างแนวโน้ม: ราคาอยู่{trend_pos}")

    return ZoneSummary(
        score=score,
        label_th=lbl_th,
        label_en=lbl_en,
        signal_color=sig_color,
        official_score=off_score,
        official_label_th=off_lbl_th,
        information_gap_pct=round(info_gap_pct, 3),
        official_nav=round(official_nav, 4),
        estimated_nav=round(est_nav, 4),
        buy_zone_low=round(buy_low, 4),
        buy_zone_high=round(buy_high, 4),
        deep_value_price=round(deep_value, 4),
        fair_value_price=round(fair_val, 4),
        take_profit_price=round(take_profit, 4),
        support_levels=supports,
        resistance_levels=resistances,
        drawdown_from_52w_high_pct=round(dd, 3),
        high_52w_nav=round(high_52w, 4),
        low_52w_nav=round(low_52w, 4),
        rsi_14=round(rsi, 2),
        zscore_60=round(zscore, 3),
        percentile_1y=round(percentile_1y, 1),
        ema_20=round(ema20, 4),
        ema_50=round(ema50, 4),
        ema_200=round(ema200, 4),
        bb_upper=round(bb_up, 4),
        bb_lower=round(bb_lo, 4),
        reasons_th=reasons,
    )
