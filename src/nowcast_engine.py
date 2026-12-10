from __future__ import annotations

import datetime
import math
from typing import Any, Optional
import numpy as np

from src.data_fetcher import (
    fetch_finnomena_nav_history,
    fetch_many_yahoo,
    get_fund_config,
)
from src.models import (
    AccuracyMetrics,
    AttributionBridge,
    DailyPoint,
    FundAnalysis,
    FundConfig,
    HoldingAttribution,
    ScatterPoint,
    SimulationRequest,
    SimulationResult,
    ValidationRow,
    WaterfallStep,
)
from src.signal_analyzer import build_zone_summary, classify_zone, compute_score_from_indicators, enrich_series_indicators


def _fit_ridge(X: np.ndarray, y: np.ndarray, reg_lambda: float = 1e-4) -> np.ndarray:
    """Fits Ridge regression y = X @ beta without penalizing intercept column 0."""
    n, k = X.shape
    if n < k + 2:
        # Fallback minimal OLS/lstsq
        beta, *_ = np.linalg.lstsq(X, y, rcond=None)
        return beta
    pen = np.eye(k) * reg_lambda
    pen[0, 0] = 0.0
    xtx = X.T @ X + pen
    xty = X.T @ y
    try:
        return np.linalg.solve(xtx, xty)
    except np.linalg.LinAlgError:
        beta, *_ = np.linalg.lstsq(xtx, xty, rcond=None)
        return beta


def _price_on_or_before(bars: dict[str, dict[str, float]], target_date: str) -> Optional[tuple[str, float]]:
    if not bars:
        return None
    if target_date in bars:
        return target_date, float(bars[target_date]["close"])
    candidates = [d for d in bars.keys() if d <= target_date]
    if not candidates:
        return None
    best = max(candidates)
    return best, float(bars[best]["close"])


def _latest_bar(bars: dict[str, dict[str, float]]) -> Optional[tuple[str, dict[str, float]]]:
    if not bars:
        return None
    d = max(bars.keys())
    return d, bars[d]


def _cal_days(d0: str, d1: str) -> int:
    return (datetime.date.fromisoformat(d1) - datetime.date.fromisoformat(d0)).days


def _r2_mae_rmse(y_true: np.ndarray, y_pred: np.ndarray) -> tuple[float, float, float, float]:
    if len(y_true) < 2:
        return 0.0, 0.0, 0.0, 0.0
    ym = float(np.mean(y_true))
    sst = float(np.sum((y_true - ym) ** 2))
    ssr = float(np.sum((y_true - y_pred) ** 2))
    r2 = 1.0 - (ssr / sst) if sst > 1e-12 else 0.0
    mae = float(np.mean(np.abs(y_true - y_pred))) * 100.0
    rmse = float(math.sqrt(ssr / len(y_true))) * 100.0
    dir_acc = float(np.mean(np.sign(y_true) == np.sign(y_pred))) * 100.0
    return r2, mae, rmse, dir_acc


def _corr(xs: np.ndarray, ys: np.ndarray) -> float:
    if len(xs) < 3:
        return 0.0
    sx = float(np.std(xs))
    sy = float(np.std(ys))
    if sx < 1e-12 or sy < 1e-12:
        return 0.0
    return float(np.corrcoef(xs, ys)[0, 1])


def analyze_fund(
    fund_code: str,
    range_str: str = "3Y",
    force_refresh: bool = False,
    fund_override: Optional[FundConfig] = None,
) -> FundAnalysis:
    fund = fund_override or get_fund_config(fund_code)

    # 1. Fetch official Thai fund NAV history from Finnomena
    nav_payload = fetch_finnomena_nav_history(fund.fund_id, range_str=range_str, force_refresh=force_refresh)
    nav_map: dict[str, float] = nav_payload["nav_map"]
    if len(nav_map) < 30:
        raise RuntimeError(f"Insufficient official NAV data for {fund.code}: {len(nav_map)} days")

    official_dates = sorted(nav_map.keys())
    latest_official_date = official_dates[-1]
    latest_official_nav = float(nav_map[latest_official_date])

    # 2. Fetch Master Fund, FX pairs, Holdings, Proxies, and Futures in parallel
    symbols_needed = [fund.master_yahoo, fund.fx_pair]
    for h in fund.holdings:
        symbols_needed.append(h.symbol)
        if h.fx_pair:
            symbols_needed.append(h.fx_pair)
        if h.adr_symbol:
            symbols_needed.append(h.adr_symbol)
    for p in fund.proxy_basket:
        symbols_needed.append(p.symbol)
        if p.fx_pair:
            symbols_needed.append(p.fx_pair)
    if fund.futures_symbol:
        symbols_needed.append(fund.futures_symbol)

    fut_set = {fund.futures_symbol} if fund.futures_symbol else set()
    yahoo_data = fetch_many_yahoo(
        symbols_needed,
        range_str="3y" if range_str == "3Y" else "2y",
        force_refresh=force_refresh,
        futures_symbols=fut_set,
    )

    master_obj = yahoo_data.get(fund.master_yahoo)
    fx_obj = yahoo_data.get(fund.fx_pair)
    if not master_obj or not master_obj.get("bars"):
        raise RuntimeError(f"Failed to fetch Master Fund Yahoo series for {fund.master_yahoo}")
    if not fx_obj or not fx_obj.get("bars"):
        raise RuntimeError(f"Failed to fetch FX series for {fund.fx_pair}")

    master_bars: dict[str, dict[str, float]] = master_obj["bars"]
    fx_bars: dict[str, dict[str, float]] = fx_obj["bars"]

    master_dates = sorted(master_bars.keys())
    latest_master_date = master_dates[-1]

    # 3. Layer 1 Calibration & Walk-Forward Audit (Master + FX -> Thai Fund)
    common_dates = sorted(set(nav_map.keys()) & set(master_bars.keys()) & set(fx_bars.keys()))
    l1_rows: list[tuple[str, str, float, float, float, float, float]] = []
    for i in range(1, len(common_dates)):
        d0, d1 = common_dates[i - 1], common_dates[i]
        if _cal_days(d0, d1) > 10:
            continue
        r_fund = nav_map[d1] / nav_map[d0] - 1.0
        r_m = master_bars[d1]["close"] / master_bars[d0]["close"] - 1.0
        r_fx = fx_bars[d1]["close"] / fx_bars[d0]["close"] - 1.0
        l1_rows.append((d0, d1, r_fund, r_m, r_fx, nav_map[d0], nav_map[d1]))

    if len(l1_rows) < 25:
        raise RuntimeError(f"Too few aligned dates ({len(l1_rows)}) between {fund.code} and {fund.master_yahoo}")

    # Walk-forward strictly causal out-of-sample predictions
    min_train = min(60, max(20, len(l1_rows) // 3))
    wf_nav: dict[str, float] = {}
    wf_actual_rets: list[float] = []
    wf_pred_rets: list[float] = []
    wf_records: list[tuple[str, float, float, float, float]] = []

    for i in range(min_train, len(l1_rows)):
        train_slice = l1_rows[max(0, i - 120) : i]
        X_tr = np.array([[1.0, r[3], r[4]] for r in train_slice], dtype=float)
        y_tr = np.array([r[2] for r in train_slice], dtype=float)
        beta_i = _fit_ridge(X_tr, y_tr, reg_lambda=1e-4)

        _, d1, r_f, r_m, r_fx, nav0, nav1 = l1_rows[i]
        r_hat = float(beta_i[0] + beta_i[1] * r_m + beta_i[2] * r_fx)
        pred_nav = nav0 * (1.0 + r_hat)
        wf_nav[d1] = pred_nav
        wf_actual_rets.append(r_f)
        wf_pred_rets.append(r_hat)
        wf_records.append((d1, nav1, pred_nav, r_f * 100.0, r_hat * 100.0))

    # Trailing 120d live production Layer 1 parameters
    prod_slice = l1_rows[-120:] if len(l1_rows) >= 120 else l1_rows
    X_prod = np.array([[1.0, r[3], r[4]] for r in prod_slice], dtype=float)
    y_prod = np.array([r[2] for r in prod_slice], dtype=float)
    beta_l1 = _fit_ridge(X_prod, y_prod, reg_lambda=1e-4)
    alpha_l1 = float(beta_l1[0])
    beta_master = float(beta_l1[1])
    beta_fx = float(beta_l1[2])
    implied_fx_hedge_pct = float(max(0.0, min(100.0, (1.0 - beta_fx) * 100.0)))

    # Out-of-sample Layer 1 accuracy over last 200 walk-forward rows
    eval_n = min(200, len(wf_records))
    eval_actual = np.array(wf_actual_rets[-eval_n:], dtype=float)
    eval_pred = np.array(wf_pred_rets[-eval_n:], dtype=float)
    l1_r2, l1_mae_pct, l1_rmse_pct, l1_dir_acc = _r2_mae_rmse(eval_actual, eval_pred)
    sigma_l1 = max(l1_rmse_pct / 100.0, 0.0012)

    # Scatter sample (up to 150 points) & recent 15 rows
    eval_recs = wf_records[-eval_n:]
    step_sc = max(1, len(eval_recs) // 150)
    scatter_points = [
        ScatterPoint(date=r[0], actual_ret_pct=round(r[3], 3), pred_ret_pct=round(r[4], 3))
        for r in eval_recs[::step_sc]
    ]
    recent_validation_rows = [
        ValidationRow(
            date=r[0],
            actual_nav=round(r[1], 4),
            pred_nav=round(r[2], 4),
            actual_ret_pct=round(r[3], 3),
            pred_ret_pct=round(r[4], 3),
            error_pct=round(r[4] - r[3], 3),
        )
        for r in reversed(wf_records[-15:])
    ]

    # 4. Build Official Timeline Points
    points: list[DailyPoint] = []
    for d in official_dates:
        m_px = master_bars[d]["close"] if d in master_bars else None
        fx_px = fx_bars[d]["close"] if d in fx_bars else None
        nav_val = float(nav_map[d])
        points.append(
            DailyPoint(
                date=d,
                official_nav=round(nav_val, 4),
                estimated_nav=round(nav_val, 4),
                lower_ci=round(nav_val, 4),
                upper_ci=round(nav_val, 4),
                source_layer="official",
                master_nav=round(m_px, 4) if m_px is not None else None,
                fx_rate=round(fx_px, 4) if fx_px is not None else None,
            )
        )

    # 5. Layer 1 Bridge: Official NAV Date -> Latest Master Fund Date
    m_ref = _price_on_or_before(master_bars, latest_official_date)
    fx_ref = _price_on_or_before(fx_bars, latest_official_date)
    master_nav_at_official = m_ref[1] if m_ref else float(master_bars[latest_master_date]["close"])
    fx_at_official = fx_ref[1] if fx_ref else 34.0

    bridge_master_dates = [d for d in master_dates if d > latest_official_date]
    curr_nav = latest_official_nav
    prev_m_px = master_nav_at_official
    prev_fx_px = fx_at_official

    l1_master_cum_factor = 1.0
    l1_fx_cum_factor = 1.0
    unannounced_steps = 0

    for md in bridge_master_dates:
        unannounced_steps += 1
        m_px = float(master_bars[md]["close"])
        fx_res = _price_on_or_before(fx_bars, md)
        fx_px = fx_res[1] if fx_res else prev_fx_px

        r_m = (m_px / prev_m_px) - 1.0 if prev_m_px > 0 else 0.0
        r_fx = (fx_px / prev_fx_px) - 1.0 if prev_fx_px > 0 else 0.0
        r_step = alpha_l1 + beta_master * r_m + beta_fx * r_fx
        curr_nav = curr_nav * (1.0 + r_step)

        l1_master_cum_factor *= (1.0 + beta_master * r_m)
        l1_fx_cum_factor *= (1.0 + beta_fx * r_fx)

        band = 1.96 * sigma_l1 * math.sqrt(unannounced_steps)
        points.append(
            DailyPoint(
                date=md,
                official_nav=None,
                estimated_nav=round(curr_nav, 4),
                lower_ci=round(curr_nav * (1.0 - band), 4),
                upper_ci=round(curr_nav * (1.0 + band), 4),
                source_layer="master_bridge",
                master_nav=round(m_px, 4),
                fx_rate=round(fx_px, 4),
            )
        )
        wf_nav[md] = curr_nav
        prev_m_px = m_px
        prev_fx_px = fx_px

    layer1_date = bridge_master_dates[-1] if bridge_master_dates else latest_official_date
    layer1_nav = curr_nav
    layer1_return_pct = (layer1_nav / latest_official_nav - 1.0) * 100.0 if latest_official_nav > 0 else 0.0
    master_nav_latest = float(master_bars[latest_master_date]["close"])
    master_bridge_ret_pct = (master_nav_latest / master_nav_at_official - 1.0) * 100.0 if master_nav_at_official > 0 else 0.0
    fx_at_master_res = _price_on_or_before(fx_bars, latest_master_date)
    fx_at_master = fx_at_master_res[1] if fx_at_master_res else prev_fx_px

    # 6. Layer 2: Holdings Attribution + Valuation-Clock Model + Futures
    # Determine reference date for Holdings Attribution table:
    # For luxembourg_cet, measure from latest_master_date -> latest stock date (explains Layer 2 unannounced gap).
    # For us_close where Master ETF already matches latest stock close, measure from latest_official_date (or prev master day).
    latest_market_dates = [latest_master_date]
    for h in fund.holdings:
        obj = yahoo_data.get(h.symbol)
        if obj and obj.get("latest_date"):
            latest_market_dates.append(obj["latest_date"])
    for p in fund.proxy_basket:
        obj = yahoo_data.get(p.symbol)
        if obj and obj.get("latest_date"):
            latest_market_dates.append(obj["latest_date"])
    latest_market_date = max(latest_market_dates)

    attr_ref_date = latest_master_date
    if fund.valuation_style == "us_close":
        # If US holdings already have the exact same latest_date as master ETF, attribute from official_date (or 1 trading day prior)
        if latest_official_date < latest_master_date:
            attr_ref_date = latest_official_date
        elif len(master_dates) >= 2:
            attr_ref_date = master_dates[-2]

    holdings_attr: list[HoldingAttribution] = []
    bottom_up_master_ret = 0.0
    attr_table_ret = 0.0

    def _compute_item_move(
        symbol: str,
        name: str,
        region: str,
        currency: str,
        weight_pct: float,
        fx_pair: Optional[str],
        fx_direction: int,
        ref_d: str,
        is_proxy: bool,
    ) -> tuple[HoldingAttribution, float]:
        obj = yahoo_data.get(symbol)
        if not obj or not obj.get("bars"):
            ha = HoldingAttribution(
                symbol=symbol,
                name=name,
                region=region,
                currency=currency,
                weight_pct=weight_pct,
                local_return_pct=0.0,
                fx_return_pct=0.0,
                usd_return_pct=0.0,
                contribution_pct=0.0,
                contribution_bps=0.0,
                is_proxy=is_proxy,
            )
            return ha, 0.0
        bars = obj["bars"]
        start_res = _price_on_or_before(bars, ref_d)
        end_res = _latest_bar(bars)
        l2_start_res = _price_on_or_before(bars, latest_master_date)

        p1 = float(end_res[1]["close"])
        d1 = end_res[0]
        p0 = float(start_res[1]) if start_res else p1
        local_ret = (p1 / p0 - 1.0) if p0 > 0 else 0.0

        p0_l2 = float(l2_start_res[1]) if l2_start_res else p1
        local_ret_l2 = (p1 / p0_l2 - 1.0) if p0_l2 > 0 else 0.0

        fx_ret = 0.0
        fx_ret_l2 = 0.0
        if fx_pair and fx_pair in yahoo_data and yahoo_data[fx_pair].get("bars"):
            fbars = yahoo_data[fx_pair]["bars"]
            fs = _price_on_or_before(fbars, ref_d)
            fl2 = _price_on_or_before(fbars, latest_master_date)
            fe = _latest_bar(fbars)
            fe_px = float(fe[1]["close"]) if fe else 0.0
            if fs and fe_px > 0 and fs[1] > 0:
                mult = (fe_px / fs[1]) if fx_direction == 1 else (fs[1] / fe_px)
                fx_ret = mult - 1.0
            if fl2 and fe_px > 0 and fl2[1] > 0:
                mult_l2 = (fe_px / fl2[1]) if fx_direction == 1 else (fl2[1] / fe_px)
                fx_ret_l2 = mult_l2 - 1.0

        usd_ret = (1.0 + local_ret) * (1.0 + fx_ret) - 1.0
        usd_ret_l2 = (1.0 + local_ret_l2) * (1.0 + fx_ret_l2) - 1.0
        contrib = (weight_pct / 100.0) * usd_ret
        contrib_l2 = (weight_pct / 100.0) * usd_ret_l2

        ha = HoldingAttribution(
            symbol=symbol,
            name=name,
            region=region,
            currency=currency,
            weight_pct=round(weight_pct, 2),
            price_start=round(p0, 4),
            price_latest=round(p1, 4),
            latest_date=d1,
            local_return_pct=round(local_ret * 100.0, 3),
            fx_return_pct=round(fx_ret * 100.0, 3),
            usd_return_pct=round(usd_ret * 100.0, 3),
            contribution_pct=round(contrib * 100.0, 4),
            contribution_bps=round(contrib * 10000.0, 2),
            is_proxy=is_proxy,
        )
        return ha, contrib_l2

    for h in fund.holdings:
        ha, c_l2 = _compute_item_move(
            h.symbol, h.name, h.region, h.currency, h.weight_pct, h.fx_pair, h.fx_direction, attr_ref_date, False
        )
        holdings_attr.append(ha)
        bottom_up_master_ret += c_l2
        attr_table_ret += ha.contribution_pct / 100.0

    for p in fund.proxy_basket:
        ha, c_l2 = _compute_item_move(
            p.symbol, p.name, p.region, p.currency, p.weight_pct, p.fx_pair, p.fx_direction, attr_ref_date, True
        )
        holdings_attr.append(ha)
        bottom_up_master_ret += c_l2
        attr_table_ret += ha.contribution_pct / 100.0

    # Layer 2 Statistical Valuation-Clock Calibration & Validation
    l2_1d_r2, l2_1d_mae, l2_5d_corr, l2_5d_mae = _evaluate_and_fit_layer2(
        fund, master_bars, yahoo_data
    )

    clock_ret = bottom_up_master_ret
    if fund.valuation_style == "luxembourg_cet":
        clock_ret_est, sigma_l2 = _compute_clock_bridge(
            fund, master_bars, yahoo_data, latest_master_date, latest_market_date
        )
        if clock_ret_est is not None:
            clock_ret = clock_ret_est
        blended_master_l2_ret = 0.60 * bottom_up_master_ret + 0.40 * clock_ret
    else:
        sigma_l2 = max(l2_1d_mae / 100.0, 0.0025)
        blended_master_l2_ret = bottom_up_master_ret

    # Check overnight Futures move if newer than US cash close
    futures_ret = 0.0
    fut_obj = yahoo_data.get(fund.futures_symbol) if fund.futures_symbol else None
    if fut_obj:
        ov_ret = float(fut_obj.get("overnight_return_pct") or 0.0) / 100.0
        ov_ref = fut_obj.get("overnight_ref_date")
        if abs(ov_ret) > 1e-6 and ov_ref and ov_ref >= latest_master_date:
            futures_ret = ov_ret

    # Live FX change from latest_master_date -> latest FX date
    fx_latest_res = _latest_bar(fx_bars)
    fx_latest_px = fx_latest_res[1]["close"] if fx_latest_res else fx_at_master
    fx_latest_date = fx_latest_res[0] if fx_latest_res else latest_master_date
    l2_fx_ret = (fx_latest_px / fx_at_master - 1.0) if fx_at_master > 0 else 0.0

    # Check if there is any Layer 2 unannounced signal beyond latest_master_date
    has_l2_equity = latest_market_date > latest_master_date
    has_l2_futures = abs(futures_ret) > 1e-5
    has_l2_fx = abs(l2_fx_ret) > 1e-5 and fx_latest_date > latest_master_date
    has_layer2 = has_l2_equity or has_l2_futures or has_l2_fx

    total_master_l2_with_fut = (1.0 + blended_master_l2_ret) * (1.0 + 0.85 * futures_ret) - 1.0
    l2_thai_ret = beta_master * total_master_l2_with_fut + beta_fx * l2_fx_ret
    if has_layer2:
        l2_thai_ret += alpha_l1

    layer2_nav = layer1_nav * (1.0 + l2_thai_ret)
    fut_bkk_date = str((fut_obj or {}).get("overnight_bkk_date") or "")
    l2_date = max(latest_market_date, fx_latest_date, fut_bkk_date) if has_layer2 else layer1_date

    mid_market_dates: list[str] = []
    if has_layer2 and l2_date > latest_master_date:
        mid_market_dates = sorted(
            {
                d
                for sym in ([h.symbol for h in fund.holdings] + [p.symbol for p in fund.proxy_basket])
                for d in (yahoo_data.get(sym) or {}).get("bars", {}).keys()
                if latest_master_date < d < l2_date
            }
        )

    total_l2_steps = len(mid_market_dates) + (1 if has_layer2 else 0)
    total_sigma = math.sqrt((sigma_l1 * math.sqrt(max(1, unannounced_steps + total_l2_steps))) ** 2 + (sigma_l2 if has_layer2 else 0.0) ** 2)
    l2_band = 1.96 * total_sigma
    layer2_lower = layer2_nav * (1.0 - l2_band)
    layer2_upper = layer2_nav * (1.0 + l2_band)

    if has_layer2:
        # Break out intermediate Layer 2 trading days between latest_master_date and l2_date
        for mid_idx, d_mid in enumerate(mid_market_dates, start=1):
            if d_mid <= points[-1].date:
                continue
            mid_bottom_up = 0.0
            for item_cfg in list(fund.holdings) + list(fund.proxy_basket):
                obj_mid = yahoo_data.get(item_cfg.symbol)
                if not obj_mid or not obj_mid.get("bars"):
                    continue
                bars_mid = obj_mid["bars"]
                p0_res = _price_on_or_before(bars_mid, latest_master_date)
                p1_res = _price_on_or_before(bars_mid, d_mid)
                if not p0_res or not p1_res or p0_res[1] <= 0:
                    continue
                loc_r = (p1_res[1] / p0_res[1]) - 1.0
                fx_r_mid = 0.0
                if item_cfg.fx_pair and item_cfg.fx_pair in yahoo_data and yahoo_data[item_cfg.fx_pair].get("bars"):
                    fbars_mid = yahoo_data[item_cfg.fx_pair]["bars"]
                    fl2_res = _price_on_or_before(fbars_mid, latest_master_date)
                    fmid_res = _price_on_or_before(fbars_mid, d_mid)
                    if fl2_res and fmid_res and fl2_res[1] > 0 and fmid_res[1] > 0:
                        mult_mid = (fmid_res[1] / fl2_res[1]) if item_cfg.fx_direction == 1 else (fl2_res[1] / fmid_res[1])
                        fx_r_mid = mult_mid - 1.0
                usd_r_mid = (1.0 + loc_r) * (1.0 + fx_r_mid) - 1.0
                mid_bottom_up += (item_cfg.weight_pct / 100.0) * usd_r_mid

            if fund.valuation_style == "luxembourg_cet":
                mid_clock_ret, _ = _compute_clock_bridge(
                    fund, master_bars, yahoo_data, latest_master_date, d_mid
                )
                mid_master_blended = (
                    0.60 * mid_bottom_up + 0.40 * mid_clock_ret
                    if mid_clock_ret is not None
                    else mid_bottom_up
                )
            else:
                mid_master_blended = mid_bottom_up

            fx_mid_res = _price_on_or_before(fx_bars, d_mid)
            fx_mid_px = fx_mid_res[1] if fx_mid_res else fx_at_master
            mid_fx_ret = (fx_mid_px / fx_at_master - 1.0) if fx_at_master > 0 else 0.0
            mid_thai_ret = alpha_l1 + beta_master * mid_master_blended + beta_fx * mid_fx_ret
            mid_nav = layer1_nav * (1.0 + mid_thai_ret)

            mid_sigma = math.sqrt((sigma_l1 * math.sqrt(max(1, unannounced_steps + mid_idx))) ** 2 + sigma_l2 ** 2)
            mid_band = 1.96 * mid_sigma
            points.append(
                DailyPoint(
                    date=d_mid,
                    official_nav=None,
                    estimated_nav=round(mid_nav, 4),
                    lower_ci=round(mid_nav * (1.0 - mid_band), 4),
                    upper_ci=round(mid_nav * (1.0 + mid_band), 4),
                    source_layer="holdings_nowcast",
                    master_nav=round(master_nav_latest * (1.0 + mid_master_blended), 4),
                    fx_rate=round(fx_mid_px, 4),
                )
            )
            wf_nav[d_mid] = mid_nav

        # Avoid colliding with bridge date if FX updated same date
        pt_date = l2_date if l2_date > points[-1].date else points[-1].date
        layer_tag = "intraday_futures" if (has_l2_futures and not has_l2_equity) else "holdings_nowcast"
        if pt_date == points[-1].date and points[-1].official_nav is None:
            # Update latest unannounced point
            points[-1].estimated_nav = round(layer2_nav, 4)
            points[-1].lower_ci = round(layer2_lower, 4)
            points[-1].upper_ci = round(layer2_upper, 4)
            points[-1].source_layer = layer_tag
            points[-1].fx_rate = round(fx_latest_px, 4)
        else:
            points.append(
                DailyPoint(
                    date=pt_date,
                    official_nav=None,
                    estimated_nav=round(layer2_nav, 4),
                    lower_ci=round(layer2_lower, 4),
                    upper_ci=round(layer2_upper, 4),
                    source_layer=layer_tag,
                    master_nav=round(master_nav_latest * (1.0 + total_master_l2_with_fut), 4),
                    fx_rate=round(fx_latest_px, 4),
                )
            )
            wf_nav[pt_date] = layer2_nav

    # 7. Enrich timeline with technical indicators & Buy/Sell Zone Score
    enrich_series_indicators(points)
    zone = build_zone_summary(points, official_nav=latest_official_nav, official_date=latest_official_date)

    # 8. Build Waterfall Steps for Executive Attribution UI
    l1_master_nav_impact = latest_official_nav * (l1_master_cum_factor - 1.0)
    l1_fx_nav_impact = latest_official_nav * l1_master_cum_factor * (l1_fx_cum_factor - 1.0)
    l2_eq_nav_impact = layer1_nav * (beta_master * blended_master_l2_ret)
    l2_fut_nav_impact = layer1_nav * (beta_master * 0.85 * futures_ret)
    l2_fx_nav_impact = layer1_nav * (beta_fx * l2_fx_ret)

    waterfall = [
        WaterfallStep(
            label=f"Official NAV ({latest_official_date})",
            sublabel="ราคาประกาศทางการล่าสุด",
            value_nav=round(latest_official_nav, 4),
            delta_pct=0.0,
            delta_thb=0.0,
            kind="base",
        )
    ]
    if bridge_master_dates:
        waterfall.append(
            WaterfallStep(
                label=f"Layer 1: กองทุนหลัก ({latest_official_date}→{layer1_date})",
                sublabel=f"Master {master_bridge_ret_pct:+.2f}% × β={beta_master:.2f}",
                value_nav=round(latest_official_nav + l1_master_nav_impact, 4),
                delta_pct=round((l1_master_nav_impact / latest_official_nav) * 100.0, 3),
                delta_thb=round(l1_master_nav_impact, 4),
                kind="positive" if l1_master_nav_impact >= 0 else "negative",
            )
        )
        waterfall.append(
            WaterfallStep(
                label=f"Layer 1: ผลค่าเงิน THB/USD ({implied_fx_hedge_pct:.0f}% Hedged)",
                sublabel=f"FX β={beta_fx:.2f}",
                value_nav=round(layer1_nav, 4),
                delta_pct=round((l1_fx_nav_impact / latest_official_nav) * 100.0, 3),
                delta_thb=round(l1_fx_nav_impact, 4),
                kind="positive" if l1_fx_nav_impact >= 0 else "negative",
            )
        )
    if has_layer2:
        waterfall.append(
            WaterfallStep(
                label=f"Layer 2: หุ้น Top Holdings & Proxies ({latest_master_date}→{latest_market_date})",
                sublabel=f"Blended Master Est {blended_master_l2_ret*100:+.2f}%",
                value_nav=round(layer1_nav + l2_eq_nav_impact, 4),
                delta_pct=round((l2_eq_nav_impact / layer1_nav) * 100.0, 3),
                delta_thb=round(l2_eq_nav_impact, 4),
                kind="positive" if l2_eq_nav_impact >= 0 else "negative",
            )
        )
        if has_l2_futures:
            waterfall.append(
                WaterfallStep(
                    label=f"Layer 2+: Futures ล่าสุด ({fund.futures_symbol})",
                    sublabel=f"Overnight {futures_ret*100:+.2f}%",
                    value_nav=round(layer1_nav + l2_eq_nav_impact + l2_fut_nav_impact, 4),
                    delta_pct=round((l2_fut_nav_impact / layer1_nav) * 100.0, 3),
                    delta_thb=round(l2_fut_nav_impact, 4),
                    kind="positive" if l2_fut_nav_impact >= 0 else "negative",
                )
            )
        if has_l2_fx:
            waterfall.append(
                WaterfallStep(
                    label=f"Layer 2: ค่าเงิน USD/THB ล่าสุด ({fx_at_master:.2f}→{fx_latest_px:.2f})",
                    sublabel=f"THB/USD {l2_fx_ret*100:+.2f}%",
                    value_nav=round(layer2_nav, 4),
                    delta_pct=round((l2_fx_nav_impact / layer1_nav) * 100.0, 3),
                    delta_thb=round(l2_fx_nav_impact, 4),
                    kind="positive" if l2_fx_nav_impact >= 0 else "negative",
                )
            )
    waterfall.append(
        WaterfallStep(
            label=f"Estimated Pre-NAV ({points[-1].date})",
            sublabel="ราคาคาดการณ์ปัจจุบันก่อน Cut-off 15:30 น.",
            value_nav=round(points[-1].estimated_nav, 4),
            delta_pct=round((points[-1].estimated_nav / latest_official_nav - 1.0) * 100.0, 3),
            delta_thb=round(points[-1].estimated_nav - latest_official_nav, 4),
            kind="total",
        )
    )

    if fund.valuation_style == "luxembourg_cet":
        valuation_note = (
            "กองทุนหลักจดทะเบียนในลักเซมเบิร์ก ตัดยอดราคา ~16:00 CET (22:00 น. ไทย / ~10:00 น. นิวยอร์ก) "
            "ทำให้ราคาปิด US ช่วงบ่ายของวันเดียวกันจะถูกสะท้อนใน NAV วันถัดไป"
        )
    elif fund.valuation_style == "asia_close":
        valuation_note = (
            "กองทุนลงทุนในตลาดหุ้นเอเชีย/จีนเป็นหลักซึ่งปิดตลาดก่อนเวลา Cut-off 15:30 น. ไทย "
            "จึงใช้ราคาหุ้น Top 10 และดัชนี/ETF เอเชียปรับค่าเงินเป็น USD คำนวณ Pre-NAV ได้ตรงวัน"
        )
    else:
        valuation_note = (
            "กองทุนอ้างอิง ETF ตลาดสหรัฐฯ ตัดยอดราคาปิดตลาดนิวยอร์ก (16:00 ET) "
            "จึงเชื่อมราคา Master ETF โดยตรงและเสริมด้วย Futures ล่วงหน้าช่วงเช้าไทย"
        )

    attribution = AttributionBridge(
        official_date=latest_official_date,
        official_nav=round(latest_official_nav, 4),
        master_date=latest_master_date,
        master_nav_at_official=round(master_nav_at_official, 4),
        master_nav_latest=round(master_nav_latest, 4),
        master_bridge_return_pct=round(master_bridge_ret_pct, 3),
        fx_rate_at_official=round(fx_at_official, 4),
        fx_rate_at_master=round(fx_at_master, 4),
        fx_rate_latest=round(fx_latest_px, 4),
        layer1_date=layer1_date,
        layer1_nav=round(layer1_nav, 4),
        layer1_return_pct=round(layer1_return_pct, 3),
        layer1_master_contrib_pct=round((l1_master_cum_factor - 1.0) * 100.0, 3),
        layer1_fx_contrib_pct=round((l1_fx_cum_factor - 1.0) * 100.0, 3),
        layer2_date=points[-1].date,
        layer2_bottom_up_return_pct=round(bottom_up_master_ret * 100.0, 3),
        layer2_clock_return_pct=round(clock_ret * 100.0, 3),
        layer2_blended_master_return_pct=round(blended_master_l2_ret * 100.0, 3),
        layer2_fx_return_pct=round(l2_fx_ret * 100.0, 3),
        layer2_futures_return_pct=round(futures_ret * 100.0, 3),
        layer2_nav=round(points[-1].estimated_nav, 4),
        layer2_lower_ci=round(layer2_lower, 4),
        layer2_upper_ci=round(layer2_upper, 4),
        total_unannounced_return_pct=round((points[-1].estimated_nav / latest_official_nav - 1.0) * 100.0, 3),
        total_unannounced_diff_thb=round(points[-1].estimated_nav - latest_official_nav, 4),
        unannounced_days=len([p for p in points if p.official_nav is None]),
        has_layer1_bridge=len(bridge_master_dates) > 0,
        has_layer2_nowcast=has_layer2,
        valuation_note_th=valuation_note,
        waterfall_steps=waterfall,
    )

    holdings_age_days: Optional[int] = None
    if getattr(fund, "holdings_as_of", None):
        try:
            h_dt = datetime.date.fromisoformat(str(fund.holdings_as_of)[:10])
            holdings_age_days = max(0, (datetime.datetime.now(datetime.UTC).date() - h_dt).days)
        except ValueError:
            holdings_age_days = None

    age_txt = f" • พอร์ตอัปเดต {holdings_age_days} วันก่อน" if holdings_age_days is not None else ""
    if l2_5d_corr < 0.70 or l2_1d_mae > 1.25 or l1_r2 < 0.75:
        health_status = "drift"
        health_label_th = "พอร์ตอาจคลาดเคลื่อน (Drift)"
        health_note_th = f"สัญญาณ Drift สูง (L2 5D Corr {l2_5d_corr:.3f}, 1D MAE {l2_1d_mae:.2f}%, L1 R² {l1_r2:.3f}){age_txt}"
    elif l2_5d_corr < 0.85 or l2_1d_mae > 0.75 or (holdings_age_days is not None and holdings_age_days > 45):
        health_status = "warning"
        health_label_th = "เฝ้าระวัง Drift / ข้อมูลเริ่มเก่า"
        health_note_th = f"ติดตามความแม่นยำใกล้ชิด (L2 5D Corr {l2_5d_corr:.3f}, 1D MAE {l2_1d_mae:.2f}%){age_txt}"
    else:
        health_status = "healthy"
        health_label_th = "แม่นยำปกติ"
        health_note_th = f"L2 5D Corr {l2_5d_corr:.3f} • 1D MAE {l2_1d_mae:.2f}% • L1 R² {l1_r2:.3f}{age_txt}"

    accuracy = AccuracyMetrics(
        layer1_r2=round(l1_r2, 4),
        layer1_mae_pct=round(l1_mae_pct, 3),
        layer1_rmse_pct=round(l1_rmse_pct, 3),
        layer1_directional_acc_pct=round(l1_dir_acc, 1),
        implied_fx_hedge_pct=round(implied_fx_hedge_pct, 1),
        beta_master=round(beta_master, 4),
        beta_fx=round(beta_fx, 4),
        alpha_daily_bps=round(alpha_l1 * 10000.0, 2),
        layer2_1d_r2=round(l2_1d_r2, 4),
        layer2_1d_mae_pct=round(l2_1d_mae, 3),
        layer2_5d_corr=round(l2_5d_corr, 4),
        layer2_5d_mae_pct=round(l2_5d_mae, 3),
        sample_days=eval_n,
        model_health_status=health_status,
        model_health_label_th=health_label_th,
        model_health_note_th=health_note_th,
        holdings_age_days=holdings_age_days,
        scatter_points=scatter_points,
        recent_validation_rows=recent_validation_rows,
    )

    return FundAnalysis(
        fund=fund,
        generated_at=datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        latest_official_date=latest_official_date,
        latest_master_date=latest_master_date,
        latest_market_date=points[-1].date,
        aum_thb=nav_payload.get("aum_thb"),
        attribution=attribution,
        holdings_attribution=holdings_attr,
        accuracy=accuracy,
        zone=zone,
        series=points,
        walk_forward_nav=wf_nav,
    )


def _evaluate_and_fit_layer2(
    fund: FundConfig,
    master_bars: dict[str, dict[str, float]],
    yahoo_data: dict[str, dict[str, Any]],
) -> tuple[float, float, float, float]:
    """
    Evaluates historical Layer 2 accuracy (Holdings + Proxy + Valuation Clock -> Master Fund)
    on 1-day and 5-day rolling windows.
    """
    m_dates = sorted(master_bars.keys())
    if len(m_dates) < 40:
        return 0.0, 0.0, 0.0, 0.0

    # For us_close ETFs, Master Fund itself is an ETF so Layer 2 tracks holdings+proxy directly
    items: list[tuple[str, float, Optional[str], int, str]] = []
    for h in fund.holdings:
        if h.symbol in yahoo_data and yahoo_data[h.symbol].get("bars"):
            items.append((h.symbol, h.weight_pct / 100.0, h.fx_pair, h.fx_direction, h.region))
    for p in fund.proxy_basket:
        if p.symbol in yahoo_data and yahoo_data[p.symbol].get("bars"):
            items.append((p.symbol, p.weight_pct / 100.0, p.fx_pair, p.fx_direction, p.region))

    if not items:
        return 0.0, 0.0, 0.0, 0.0

    # 5-day rolling comparison (smooths Luxembourg 16:00 CET intraday timing jitter)
    m5, b5 = [], []
    for i in range(5, len(m_dates)):
        d0, d1 = m_dates[i - 5], m_dates[i]
        if _cal_days(d0, d1) > 14:
            continue
        mr = master_bars[d1]["close"] / master_bars[d0]["close"] - 1.0
        br = 0.0
        w_sum = 0.0
        for sym, w, fxp, fxdir, _ in items:
            bars = yahoo_data[sym]["bars"]
            p0 = _price_on_or_before(bars, d0)
            p1 = _price_on_or_before(bars, d1)
            if p0 and p1 and p0[1] > 0:
                lret = p1[1] / p0[1] - 1.0
                fx_mult = 1.0
                if fxp and fxp in yahoo_data and yahoo_data[fxp].get("bars"):
                    fb = yahoo_data[fxp]["bars"]
                    f0 = _price_on_or_before(fb, d0)
                    f1 = _price_on_or_before(fb, d1)
                    if f0 and f1 and f0[1] > 0 and f1[1] > 0:
                        fx_mult = (f1[1] / f0[1]) if fxdir == 1 else (f0[1] / f1[1])
                br += w * ((1.0 + lret) * fx_mult - 1.0)
                w_sum += w
        if w_sum > 0.5:
            m5.append(mr)
            b5.append(br / w_sum if w_sum < 0.99 else br)

    corr_5d = _corr(np.array(m5), np.array(b5)) if len(m5) > 10 else 0.0
    mae_5d = float(np.mean(np.abs(np.array(m5) - np.array(b5)))) * 100.0 if len(m5) > 10 else 0.0

    # 1-day Ridge valuation-clock model evaluation (last 180d walk-forward / out-of-sample split)
    rows_X, rows_y = [], []
    # Pick primary US tech proxy or first US holding for prev_intra / overnight / curr_intra split
    us_proxies = [x[0] for x in items if x[4] == "US"]
    eu_items = [x for x in items if x[4] == "EU"]
    asia_items = [x for x in items if x[4] == "Asia"]

    for i in range(2, len(m_dates)):
        d_prev, d0, d1 = m_dates[i - 2], m_dates[i - 1], m_dates[i]
        if _cal_days(d0, d1) > 7:
            continue
        mr = master_bars[d1]["close"] / master_bars[d0]["close"] - 1.0

        us_pi, us_ov, us_ci, us_w = 0.0, 0.0, 0.0, 0.0
        for sym, w, _, _, reg in items:
            if reg != "US":
                continue
            b = yahoo_data[sym]["bars"]
            if d0 in b and d1 in b and b[d0]["open"] > 0 and b[d0]["close"] > 0 and b[d1]["open"] > 0:
                us_pi += w * (b[d0]["close"] / b[d0]["open"] - 1.0)
                us_ov += w * (b[d1]["open"] / b[d0]["close"] - 1.0)
                us_ci += w * (b[d1]["close"] / b[d1]["open"] - 1.0)
                us_w += w
        if us_w > 0:
            us_pi /= us_w
            us_ov /= us_w
            us_ci /= us_w

        eu_r, eu_w = 0.0, 0.0
        for sym, w, fxp, fxdir, _ in eu_items:
            b = yahoo_data[sym]["bars"]
            p0 = _price_on_or_before(b, d0)
            p1 = _price_on_or_before(b, d1)
            if p0 and p1 and p0[1] > 0:
                lr = p1[1] / p0[1] - 1.0
                fx_m = 1.0
                if fxp and fxp in yahoo_data and yahoo_data[fxp].get("bars"):
                    fb = yahoo_data[fxp]["bars"]
                    f0 = _price_on_or_before(fb, d0)
                    f1 = _price_on_or_before(fb, d1)
                    if f0 and f1 and f0[1] > 0 and f1[1] > 0:
                        fx_m = (f1[1] / f0[1]) if fxdir == 1 else (f0[1] / f1[1])
                eu_r += w * ((1.0 + lr) * fx_m - 1.0)
                eu_w += w
        if eu_w > 0:
            eu_r /= eu_w

        as_r, as_w = 0.0, 0.0
        for sym, w, fxp, fxdir, _ in asia_items:
            b = yahoo_data[sym]["bars"]
            p0 = _price_on_or_before(b, d0)
            p1 = _price_on_or_before(b, d1)
            if p0 and p1 and p0[1] > 0:
                lr = p1[1] / p0[1] - 1.0
                fx_m = 1.0
                if fxp and fxp in yahoo_data and yahoo_data[fxp].get("bars"):
                    fb = yahoo_data[fxp]["bars"]
                    f0 = _price_on_or_before(fb, d0)
                    f1 = _price_on_or_before(fb, d1)
                    if f0 and f1 and f0[1] > 0 and f1[1] > 0:
                        fx_m = (f1[1] / f0[1]) if fxdir == 1 else (f0[1] / f1[1])
                as_r += w * ((1.0 + lr) * fx_m - 1.0)
                as_w += w
        if as_w > 0:
            as_r /= as_w

        if fund.valuation_style == "luxembourg_cet":
            rows_X.append([1.0, us_pi, us_ov, us_ci, eu_r, as_r])
        else:
            us_c2c = (1.0 + us_ov) * (1.0 + us_ci) - 1.0
            rows_X.append([1.0, us_c2c, eu_r, as_r])
        rows_y.append(mr)

    if len(rows_X) < 40:
        return 0.0, 0.0, corr_5d, mae_5d

    # Out-of-sample split: train on first 60% (or rolling), evaluate on last 120 days
    X_arr = np.array(rows_X, dtype=float)
    y_arr = np.array(rows_y, dtype=float)
    eval_start = max(30, len(X_arr) - 120)
    preds = []
    trues = []
    for idx in range(eval_start, len(X_arr)):
        tr_start = max(0, idx - 180)
        beta = _fit_ridge(X_arr[tr_start:idx], y_arr[tr_start:idx], reg_lambda=0.02)
        preds.append(float(X_arr[idx] @ beta))
        trues.append(float(y_arr[idx]))

    r2_1d, mae_1d, _, _ = _r2_mae_rmse(np.array(trues), np.array(preds))
    return r2_1d, mae_1d, corr_5d, mae_5d


def _compute_clock_bridge(
    fund: FundConfig,
    master_bars: dict[str, dict[str, float]],
    yahoo_data: dict[str, dict[str, Any]],
    latest_master_date: str,
    latest_market_date: str,
) -> tuple[Optional[float], float]:
    """
    Fits trailing 180d Luxembourg valuation-clock Ridge regression and bridges
    from latest_master_date -> latest_market_date day by day.
    """
    if latest_market_date <= latest_master_date:
        return 0.0, 0.004

    items: list[tuple[str, float, Optional[str], int, str]] = []
    for h in fund.holdings:
        if h.symbol in yahoo_data and yahoo_data[h.symbol].get("bars"):
            items.append((h.symbol, h.weight_pct / 100.0, h.fx_pair, h.fx_direction, h.region))
    for p in fund.proxy_basket:
        if p.symbol in yahoo_data and yahoo_data[p.symbol].get("bars"):
            items.append((p.symbol, p.weight_pct / 100.0, p.fx_pair, p.fx_direction, p.region))

    m_dates = sorted(master_bars.keys())
    us_items = [x for x in items if x[4] == "US"]
    eu_items = [x for x in items if x[4] == "EU"]
    asia_items = [x for x in items if x[4] == "Asia"]

    def _feat_for_pair(d0: str, d1: str) -> list[float]:
        us_pi, us_ov, us_ci, w_pi, w_ov, w_ci = 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
        for sym, w, _, _, _ in us_items:
            b = yahoo_data[sym]["bars"]
            if d0 in b and b[d0]["open"] > 0:
                us_pi += w * (b[d0]["close"] / b[d0]["open"] - 1.0)
                w_pi += w
            if d0 in b and d1 in b and b[d0]["close"] > 0 and b[d1]["open"] > 0:
                us_ov += w * (b[d1]["open"] / b[d0]["close"] - 1.0)
                us_ci += w * (b[d1]["close"] / b[d1]["open"] - 1.0)
                w_ov += w
                w_ci += w
        if w_pi > 0:
            us_pi /= w_pi
        if w_ov > 0:
            us_ov /= w_ov
        if w_ci > 0:
            us_ci /= w_ci

        def _reg_ret(reg_items: list[tuple[str, float, Optional[str], int, str]]) -> float:
            tot, wt = 0.0, 0.0
            for sym, w, fxp, fxdir, _ in reg_items:
                b = yahoo_data[sym]["bars"]
                if d1 in b:
                    p0 = _price_on_or_before(b, d0)
                    p1 = b[d1]["close"]
                    if p0 and p0[1] > 0:
                        lr = p1 / p0[1] - 1.0
                        fx_m = 1.0
                        if fxp and fxp in yahoo_data and yahoo_data[fxp].get("bars"):
                            fb = yahoo_data[fxp]["bars"]
                            f0 = _price_on_or_before(fb, d0)
                            f1 = _price_on_or_before(fb, d1)
                            if f0 and f1 and f0[1] > 0 and f1[1] > 0:
                                fx_m = (f1[1] / f0[1]) if fxdir == 1 else (f0[1] / f1[1])
                        tot += w * ((1.0 + lr) * fx_m - 1.0)
                        wt += w
            return tot / wt if wt > 0 else 0.0

        return [1.0, us_pi, us_ov, us_ci, _reg_ret(eu_items), _reg_ret(asia_items)]

    X_rows, y_rows = [], []
    for i in range(max(1, len(m_dates) - 180), len(m_dates)):
        d0, d1 = m_dates[i - 1], m_dates[i]
        if _cal_days(d0, d1) > 7:
            continue
        X_rows.append(_feat_for_pair(d0, d1))
        y_rows.append(master_bars[d1]["close"] / master_bars[d0]["close"] - 1.0)

    if len(X_rows) < 30:
        return None, 0.005

    X_arr = np.array(X_rows, dtype=float)
    y_arr = np.array(y_rows, dtype=float)
    beta = _fit_ridge(X_arr, y_arr, reg_lambda=0.02)
    resid = y_arr - (X_arr @ beta)
    sigma_l2 = float(np.std(resid))

    # Step through market dates strictly > latest_master_date up to latest_market_date
    all_dates = sorted(
        {
            d
            for sym, _, _, _, _ in items
            for d in yahoo_data[sym]["bars"].keys()
            if latest_master_date < d <= latest_market_date
        }
    )
    if not all_dates:
        return 0.0, sigma_l2

    cum_factor = 1.0
    prev_d = latest_master_date
    for d in all_dates:
        feat = np.array(_feat_for_pair(prev_d, d), dtype=float)
        # Do not accumulate intercept noise on sparse Asia-only morning bar unless US opened
        r_step = float(feat @ beta)
        cum_factor *= (1.0 + r_step)
        prev_d = d

    return cum_factor - 1.0, sigma_l2


def simulate_what_if(analysis: FundAnalysis, req: SimulationRequest) -> SimulationResult:
    """
    Recomputes projected Thai Fund NAV and Buy/Sell Zone Score under user-supplied
    regional market shocks and USD/THB overrides.
    """
    holdings = analysis.holdings_attribution
    us_w = sum(h.weight_pct for h in holdings if h.region == "US") / 100.0
    asia_w = sum(h.weight_pct for h in holdings if h.region == "Asia") / 100.0
    eu_w = sum(h.weight_pct for h in holdings if h.region == "EU") / 100.0
    tot_w = max(0.01, us_w + asia_w + eu_w)

    master_shock_pct = (
        (us_w * req.us_tech_shock_pct + asia_w * req.asia_semi_shock_pct + eu_w * req.eu_tech_shock_pct)
        / tot_w
    ) * (analysis.fund.equity_exposure_pct / 100.0)

    base_fx = analysis.attribution.fx_rate_latest or analysis.attribution.fx_rate_at_official or 34.0
    if req.usd_thb_override is not None and req.usd_thb_override > 0 and base_fx > 0:
        fx_shock_pct = ((req.usd_thb_override / base_fx) - 1.0) * 100.0
    else:
        fx_shock_pct = req.fx_shock_pct

    beta_m = analysis.accuracy.beta_master
    beta_fx = analysis.accuracy.beta_fx
    nav_delta_pct = beta_m * master_shock_pct + beta_fx * fx_shock_pct

    base_nav = analysis.zone.estimated_nav
    sim_nav = base_nav * (1.0 + nav_delta_pct / 100.0)

    # Re-evaluate Buy/Sell Score at simulated NAV (updating DD, Z-score, RSI approx, EMA50 distance)
    prices = [p.estimated_nav for p in analysis.series[-252:]]
    if len(prices) > 1:
        prices[-1] = sim_nav
    high_52 = max(prices) if prices else sim_nav
    dd = ((sim_nav / high_52) - 1.0) * 100.0 if high_52 > 0 else 0.0

    # Approximate RSI response to single-step shock using last 15 prices
    recent60 = [p.estimated_nav for p in analysis.series[-60:]]
    if recent60:
        recent60[-1] = sim_nav
    m60 = float(np.mean(recent60)) if recent60 else sim_nav
    s60 = float(np.std(recent60)) if len(recent60) > 1 else 1.0
    z60 = (sim_nav - m60) / s60 if s60 > 1e-9 else 0.0

    base_rsi = analysis.zone.rsi_14
    sim_rsi = max(5.0, min(95.0, base_rsi + nav_delta_pct * 2.2))

    sim_score = compute_score_from_indicators(
        price=sim_nav,
        drawdown_pct=dd,
        rsi_14=sim_rsi,
        zscore_60=z60,
        ema_50=analysis.zone.ema_50,
        ema_200=analysis.zone.ema_200,
    )
    lbl_th, lbl_en, sig_color = classify_zone(sim_score)
    zone_changed = lbl_en != analysis.zone.label_en

    note_th = (
        f"จำลองสถานการณ์: Master {master_shock_pct:+.2f}% และ FX {fx_shock_pct:+.2f}% → คาดการณ์ NAV {sim_nav:.4f} บาท ({nav_delta_pct:+.2f}%) | คะแนนโซนเปลี่ยนเป็น {sim_score:.1f}/100 ({lbl_th})"
    )

    return SimulationResult(
        fund_code=analysis.fund.code,
        base_estimated_nav=round(base_nav, 4),
        simulated_master_shock_pct=round(master_shock_pct, 3),
        simulated_fx_shock_pct=round(fx_shock_pct, 3),
        simulated_nav_delta_pct=round(nav_delta_pct, 3),
        simulated_nav=round(sim_nav, 4),
        simulated_score=sim_score,
        simulated_label_th=lbl_th,
        simulated_label_en=lbl_en,
        simulated_signal_color=sig_color,
        zone_changed=zone_changed,
        note_th=note_th,
    )
