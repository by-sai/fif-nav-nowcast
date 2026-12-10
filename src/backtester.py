from __future__ import annotations

import math
from typing import Literal, Optional
import numpy as np

from src.models import (
    BacktestResult,
    BacktestTrade,
    EquityPoint,
    FundAnalysis,
    StrategyMetrics,
)
from src.signal_analyzer import compute_score_from_indicators


def _calc_curve_stats(equity: list[float], trading_days: int) -> tuple[float, float, float]:
    """Returns (cagr_pct, max_drawdown_pct, sharpe_ratio)."""
    if len(equity) < 2 or equity[0] <= 0:
        return 0.0, 0.0, 0.0
    arr = np.array(equity, dtype=float)
    peak = np.maximum.accumulate(arr)
    dd = (arr / peak - 1.0) * 100.0
    max_dd = float(np.min(dd))

    years = max(0.1, trading_days / 252.0)
    total_mult = arr[-1] / arr[0]
    cagr = ((total_mult ** (1.0 / years)) - 1.0) * 100.0 if total_mult > 0 else -100.0

    rets = np.diff(arr) / arr[:-1]
    std = float(np.std(rets, ddof=1)) if len(rets) > 1 else 0.0
    mean = float(np.mean(rets)) if len(rets) > 0 else 0.0
    sharpe = (mean / std) * math.sqrt(252.0) if std > 1e-12 else 0.0
    return round(cagr, 2), round(max_dd, 2), round(sharpe, 2)


def _compute_causal_pre_nav_scores(
    dates: list[str],
    official_navs: list[float],
    wf_nav: dict[str, float],
) -> tuple[list[float], list[float], list[float]]:
    """
    Strictly causal day-t score using ONLY official_nav[0..t-1] plus causal walk-forward
    predicted NAV[t] (never peeking at official_nav[t]).
    Returns (pre_scores, official_scores, causal_prices).
    """
    n = len(dates)
    pre_scores = [50.0] * n
    off_scores = [50.0] * n
    causal_prices = list(official_navs)

    if n == 0:
        return pre_scores, off_scores, causal_prices

    alpha20 = 2.0 / 21.0
    alpha50 = 2.0 / 51.0
    alpha200 = 2.0 / 201.0

    ema20 = official_navs[0]
    ema50 = official_navs[0]
    ema200 = official_navs[0]
    avg_gain = 0.0
    avg_loss = 0.0

    for t in range(1, n):
        d_t = dates[t]
        prev_p = official_navs[t - 1]

        # 1) Tentative causal prediction on day t BEFORE official NAV[t] is known
        est_t = float(wf_nav.get(d_t, prev_p))
        causal_prices[t] = est_t

        t_ema50 = alpha50 * est_t + (1.0 - alpha50) * ema50
        t_ema200 = alpha200 * est_t + (1.0 - alpha200) * ema200

        delta_t = est_t - prev_p
        g_t = max(delta_t, 0.0)
        l_t = max(-delta_t, 0.0)
        if t <= 14:
            hist_slice = official_navs[:t] + [est_t]
            diffs = np.diff(hist_slice)
            t_avg_gain = float(np.mean(np.maximum(diffs, 0.0))) if len(diffs) > 0 else 0.0
            t_avg_loss = float(np.mean(np.maximum(-diffs, 0.0))) if len(diffs) > 0 else 0.0
        else:
            t_avg_gain = (avg_gain * 13.0 + g_t) / 14.0
            t_avg_loss = (avg_loss * 13.0 + l_t) / 14.0

        t_rsi = 100.0 if t_avg_loss == 0 and t_avg_gain > 0 else (50.0 if t_avg_loss == 0 else 100.0 - 100.0 / (1.0 + t_avg_gain / t_avg_loss))

        win252 = official_navs[max(0, t - 251) : t] + [est_t]
        peak252 = max(win252)
        t_dd = (est_t / peak252 - 1.0) * 100.0 if peak252 > 0 else 0.0

        win60 = official_navs[max(0, t - 59) : t] + [est_t]
        if len(win60) >= 5:
            m60 = float(np.mean(win60))
            s60 = float(np.std(win60, ddof=0))
            t_z60 = (est_t - m60) / s60 if s60 > 1e-9 else 0.0
        else:
            t_z60 = 0.0

        pre_scores[t] = compute_score_from_indicators(
            price=est_t,
            drawdown_pct=t_dd,
            rsi_14=t_rsi,
            zscore_60=t_z60,
            ema_50=t_ema50,
            ema_200=t_ema200,
        )

        # 2) Update official state after day t's official NAV is published
        act_t = official_navs[t]
        ema20 = alpha20 * act_t + (1.0 - alpha20) * ema20
        ema50 = alpha50 * act_t + (1.0 - alpha50) * ema50
        ema200 = alpha200 * act_t + (1.0 - alpha200) * ema200

        d_act = act_t - prev_p
        ga = max(d_act, 0.0)
        lo = max(-d_act, 0.0)
        if t < 14:
            diffs_o = np.diff(official_navs[: t + 1])
            avg_gain = float(np.mean(np.maximum(diffs_o, 0.0))) if len(diffs_o) > 0 else 0.0
            avg_loss = float(np.mean(np.maximum(-diffs_o, 0.0))) if len(diffs_o) > 0 else 0.0
        elif t == 14:
            diffs_o = np.diff(official_navs[:15])
            avg_gain = float(np.mean(np.maximum(diffs_o, 0.0)))
            avg_loss = float(np.mean(np.maximum(-diffs_o, 0.0)))
        else:
            avg_gain = (avg_gain * 13.0 + ga) / 14.0
            avg_loss = (avg_loss * 13.0 + lo) / 14.0

        o_rsi = 100.0 if avg_loss == 0 and avg_gain > 0 else (50.0 if avg_loss == 0 else 100.0 - 100.0 / (1.0 + avg_gain / avg_loss))
        owin252 = official_navs[max(0, t - 251) : t + 1]
        o_dd = (act_t / max(owin252) - 1.0) * 100.0
        owin60 = official_navs[max(0, t - 59) : t + 1]
        if len(owin60) >= 5:
            om60 = float(np.mean(owin60))
            os60 = float(np.std(owin60, ddof=0))
            o_z60 = (act_t - om60) / os60 if os60 > 1e-9 else 0.0
        else:
            o_z60 = 0.0

        off_scores[t] = compute_score_from_indicators(
            price=act_t,
            drawdown_pct=o_dd,
            rsi_14=o_rsi,
            zscore_60=o_z60,
            ema_50=ema50,
            ema_200=ema200,
        )

    return pre_scores, off_scores, causal_prices


def run_backtest(
    analysis: FundAnalysis,
    years: float = 2.0,
    nav_lag_days: int = 2,
    buy_score_threshold: float = 60.0,
    sell_score_threshold: float = 24.0,
    monthly_budget: float = 10000.0,
    front_end_fee_pct: Optional[float] = None,
    mode: Literal["accumulate", "swing"] = "accumulate",
) -> BacktestResult:
    """
    Backtests 4 strategies over identical starting capital pool:
      1) Pre-NAV Tactical Dip-Buy (causal Master+FX+Holdings forecast before 15:30 cut-off)
      2) Delayed Official NAV Dip-Buy (exact same rules evaluated on T - lag official NAV)
      3) Monthly DCA (equal monthly deployment on first trading day of month)
      4) Lump-Sum Buy & Hold
    """
    official_pts = [p for p in analysis.series if p.official_nav is not None]
    if len(official_pts) < 60:
        raise ValueError(f"Insufficient official points for backtest: {len(official_pts)}")

    dates = [p.date for p in official_pts]
    navs = [float(p.official_nav) for p in official_pts]

    target_days = int(round(years * 252))
    start_idx = max(30, len(dates) - target_days)
    eval_days = len(dates) - start_idx
    if eval_days < 30:
        start_idx = max(10, len(dates) - 60)
        eval_days = len(dates) - start_idx

    fee_rate = (analysis.fund.front_end_fee_pct if front_end_fee_pct is None else front_end_fee_pct) / 100.0
    pre_scores, off_scores, causal_prices = _compute_causal_pre_nav_scores(
        dates, navs, analysis.walk_forward_nav
    )

    months_in_win = len({d[:7] for d in dates[start_idx:]})
    pool_thb = max(1, months_in_win) * monthly_budget
    period_mean_nav = float(np.mean(navs[start_idx:]))

    def _simulate_signal_strategy(
        key: str,
        name_th: str,
        name_en: str,
        use_pre_nav: bool,
    ) -> tuple[StrategyMetrics, list[BacktestTrade]]:
        cash = pool_thb
        units = 0.0
        total_bought_thb = 0.0
        total_units_bought = 0.0
        last_buy_idx = -999
        last_sell_idx = -999
        trades: list[BacktestTrade] = []
        eq_curve: list[EquityPoint] = []
        eq_vals: list[float] = []

        for t in range(start_idx, len(dates)):
            d = dates[t]
            px = navs[t]
            if use_pre_nav:
                sig_score = pre_scores[t]
                trig_nav = causal_prices[t]
            else:
                ref_idx = max(0, t - nav_lag_days)
                sig_score = off_scores[ref_idx]
                trig_nav = navs[ref_idx]

            # Primary dip-buy trigger + gentle staleness fallback if cash idle > 35 trading days & mild pullback
            is_dip_buy = sig_score >= buy_score_threshold and (t - last_buy_idx >= 5)
            is_mild_fallback = (
                not is_dip_buy
                and (t - last_buy_idx >= 35)
                and sig_score >= max(46.0, buy_score_threshold - 14.0)
            )

            if (is_dip_buy or is_mild_fallback) and cash >= 500.0:
                mult = 2.0 if sig_score >= 74.0 else (1.0 if is_dip_buy else 0.75)
                amt = min(cash, monthly_budget * mult)
                net_amt = amt / (1.0 + fee_rate)
                bought_u = net_amt / px
                cash -= amt
                units += bought_u
                total_bought_thb += amt
                total_units_bought += bought_u
                last_buy_idx = t

                del_idx = min(len(dates) - 1, t + nav_lag_days)
                delayed_px = navs[del_idx]
                adv_bps = ((delayed_px / px) - 1.0) * 10000.0 if px > 0 else 0.0

                trades.append(
                    BacktestTrade(
                        date=d,
                        strategy=key,
                        action="BUY",
                        score=round(sig_score, 1),
                        trigger_nav=round(trig_nav, 4),
                        delayed_ref_nav=round(delayed_px, 4),
                        fill_nav=round(px, 4),
                        amount_thb=round(amt, 2),
                        units=round(bought_u, 4),
                        advantage_bps=round(adv_bps, 1),
                    )
                )
            elif mode == "swing" and sig_score <= sell_score_threshold and units > 0 and (t - last_sell_idx >= 12):
                sell_u = units * 0.30
                proceeds = sell_u * px
                units -= sell_u
                cash += proceeds
                last_sell_idx = t
                del_idx = min(len(dates) - 1, t + nav_lag_days)
                delayed_px = navs[del_idx]
                adv_bps = ((px / delayed_px) - 1.0) * 10000.0 if delayed_px > 0 else 0.0
                trades.append(
                    BacktestTrade(
                        date=d,
                        strategy=key,
                        action="SELL",
                        score=round(sig_score, 1),
                        trigger_nav=round(trig_nav, 4),
                        delayed_ref_nav=round(delayed_px, 4),
                        fill_nav=round(px, 4),
                        amount_thb=round(proceeds, 2),
                        units=round(sell_u, 4),
                        advantage_bps=round(adv_bps, 1),
                    )
                )

            val = cash + units * px
            eq_vals.append(val)
            eq_curve.append(
                EquityPoint(
                    date=d,
                    value=round(val, 2),
                    invested=round(total_bought_thb, 2),
                    nav=round(px, 4),
                )
            )

        end_val = eq_vals[-1]
        profit = end_val - pool_thb
        twr_pct = (end_val / pool_thb - 1.0) * 100.0
        roi_pct = ((units * navs[-1] + (cash - (pool_thb - total_bought_thb)) if mode == "swing" else units * navs[-1]) / total_bought_thb - 1.0) * 100.0 if total_bought_thb > 0 else 0.0
        cagr, max_dd, sharpe = _calc_curve_stats(eq_vals, eval_days)
        avg_cost = (total_bought_thb / total_units_bought) if total_units_bought > 0 else period_mean_nav
        cost_vs_mean = ((avg_cost / period_mean_nav) - 1.0) * 100.0

        metrics = StrategyMetrics(
            key=key,
            name_th=name_th,
            name_en=name_en,
            total_invested_thb=round(total_bought_thb, 2),
            final_value_thb=round(end_val, 2),
            profit_thb=round(profit, 2),
            return_on_invested_pct=round(roi_pct, 2),
            twr_pct=round(twr_pct, 2),
            cagr_pct=cagr,
            max_drawdown_pct=max_dd,
            sharpe_ratio=sharpe,
            avg_cost_thb=round(avg_cost, 4),
            period_mean_nav_thb=round(period_mean_nav, 4),
            cost_vs_mean_pct=round(cost_vs_mean, 2),
            num_trades=len(trades),
            equity_curve=eq_curve,
        )
        return metrics, trades

    def _simulate_dca() -> StrategyMetrics:
        cash = pool_thb
        units = 0.0
        total_bought = 0.0
        total_units = 0.0
        seen_months: set[str] = set()
        num_trades = 0
        eq_vals: list[float] = []
        eq_curve: list[EquityPoint] = []

        for t in range(start_idx, len(dates)):
            d = dates[t]
            px = navs[t]
            ym = d[:7]
            if ym not in seen_months and cash >= 100.0:
                seen_months.add(ym)
                amt = min(cash, monthly_budget)
                u = (amt / (1.0 + fee_rate)) / px
                cash -= amt
                units += u
                total_bought += amt
                total_units += u
                num_trades += 1
            val = cash + units * px
            eq_vals.append(val)
            eq_curve.append(EquityPoint(date=d, value=round(val, 2), invested=round(total_bought, 2), nav=round(px, 4)))

        end_val = eq_vals[-1]
        cagr, max_dd, sharpe = _calc_curve_stats(eq_vals, eval_days)
        avg_cost = (total_bought / total_units) if total_units > 0 else period_mean_nav
        return StrategyMetrics(
            key="dca",
            name_th="DCA รายเดือน (ต้นเดือน)",
            name_en="Monthly DCA",
            total_invested_thb=round(total_bought, 2),
            final_value_thb=round(end_val, 2),
            profit_thb=round(end_val - pool_thb, 2),
            return_on_invested_pct=round(((units * navs[-1]) / total_bought - 1.0) * 100.0, 2) if total_bought > 0 else 0.0,
            twr_pct=round((end_val / pool_thb - 1.0) * 100.0, 2),
            cagr_pct=cagr,
            max_drawdown_pct=max_dd,
            sharpe_ratio=sharpe,
            avg_cost_thb=round(avg_cost, 4),
            period_mean_nav_thb=round(period_mean_nav, 4),
            cost_vs_mean_pct=round(((avg_cost / period_mean_nav) - 1.0) * 100.0, 2),
            num_trades=num_trades,
            equity_curve=eq_curve,
        )

    def _simulate_buy_hold() -> StrategyMetrics:
        amt = pool_thb
        entry_px = navs[start_idx]
        units = (amt / (1.0 + fee_rate)) / entry_px
        eq_vals: list[float] = []
        eq_curve: list[EquityPoint] = []
        for t in range(start_idx, len(dates)):
            val = units * navs[t]
            eq_vals.append(val)
            eq_curve.append(EquityPoint(date=dates[t], value=round(val, 2), invested=round(amt, 2), nav=round(navs[t], 4)))
        end_val = eq_vals[-1]
        cagr, max_dd, sharpe = _calc_curve_stats(eq_vals, eval_days)
        avg_cost = amt / units
        return StrategyMetrics(
            key="buy_hold",
            name_th="Buy & Hold (ซื้อก้อนเดียววันแรก)",
            name_en="Lump-Sum Buy & Hold",
            total_invested_thb=round(amt, 2),
            final_value_thb=round(end_val, 2),
            profit_thb=round(end_val - amt, 2),
            return_on_invested_pct=round((end_val / amt - 1.0) * 100.0, 2),
            twr_pct=round((end_val / amt - 1.0) * 100.0, 2),
            cagr_pct=cagr,
            max_drawdown_pct=max_dd,
            sharpe_ratio=sharpe,
            avg_cost_thb=round(avg_cost, 4),
            period_mean_nav_thb=round(period_mean_nav, 4),
            cost_vs_mean_pct=round(((avg_cost / period_mean_nav) - 1.0) * 100.0, 2),
            num_trades=1,
            equity_curve=eq_curve,
        )

    pre_m, pre_trades = _simulate_signal_strategy(
        "pre_nav",
        "Pre-NAV Tactical (คาดการณ์ล่วงหน้า)",
        "Pre-NAV Tactical Dip-Buy",
        use_pre_nav=True,
    )
    del_m, del_trades = _simulate_signal_strategy(
        "delayed_official",
        f"รอ NAV ทางการ (ล่าช้า T+{nav_lag_days})",
        f"Delayed Official (T+{nav_lag_days})",
        use_pre_nav=False,
    )
    dca_m = _simulate_dca()
    bh_m = _simulate_buy_hold()

    ret_diff = pre_m.return_on_invested_pct - del_m.return_on_invested_pct
    cost_sav_delayed = ((del_m.avg_cost_thb / pre_m.avg_cost_thb) - 1.0) * 10000.0 if pre_m.avg_cost_thb > 0 else 0.0
    cost_sav_dca = ((dca_m.avg_cost_thb / pre_m.avg_cost_thb) - 1.0) * 10000.0 if pre_m.avg_cost_thb > 0 else 0.0

    combined_trades = sorted(pre_trades + del_trades, key=lambda x: x.date, reverse=True)[:60]

    return BacktestResult(
        fund_code=analysis.fund.code,
        params={
            "years": years,
            "nav_lag_days": nav_lag_days,
            "buy_score_threshold": buy_score_threshold,
            "sell_score_threshold": sell_score_threshold,
            "monthly_budget": monthly_budget,
            "pool_thb": pool_thb,
            "front_end_fee_pct": round(fee_rate * 100.0, 3),
            "mode": mode,
        },
        start_date=dates[start_idx],
        end_date=dates[-1],
        trading_days=eval_days,
        strategies=[pre_m, del_m, dca_m, bh_m],
        pre_nav_vs_delayed_return_diff_pct=round(ret_diff, 2),
        pre_nav_vs_delayed_cost_savings_bps=round(cost_sav_delayed, 1),
        pre_nav_vs_dca_cost_savings_bps=round(cost_sav_dca, 1),
        trade_log=combined_trades,
    )
