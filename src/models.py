from __future__ import annotations

from typing import Any, Literal, Optional
from pydantic import BaseModel, Field


class HoldingConfig(BaseModel):
    symbol: str
    name: str
    weight_pct: float
    currency: str = "USD"
    region: str = "US"
    fx_pair: Optional[str] = None
    fx_direction: int = 1  # +1 multiply by FX (e.g. EURUSD), -1 divide by FX (e.g. TWD=X)
    adr_symbol: Optional[str] = None


class ProxyConfig(BaseModel):
    symbol: str
    name: str
    weight_pct: float
    region: str = "US"
    currency: str = "USD"
    fx_pair: Optional[str] = None
    fx_direction: int = 1


class FundConfig(BaseModel):
    code: str
    fund_id: str
    name_th: str
    name_en: str
    amc: str = ""
    category: str = ""
    master_name: str
    master_isin: str = ""
    master_yahoo: str
    valuation_style: Literal["luxembourg_cet", "us_close", "asia_close"] = "luxembourg_cet"
    fx_currency: str = "USD"
    fx_pair: str = "THB=X"
    cutoff_time_bkk: str = "15:30"
    typical_nav_lag_days: int = 2
    front_end_fee_pct: float = 0.0
    ter_pct: float = 1.0
    equity_exposure_pct: float = 99.0
    cash_pct: float = 1.0
    holdings_as_of: str = ""
    futures_symbol: Optional[str] = "NQ=F"
    holdings: list[HoldingConfig] = Field(default_factory=list)
    proxy_basket: list[ProxyConfig] = Field(default_factory=list)


class DailyPoint(BaseModel):
    date: str
    official_nav: Optional[float] = None
    estimated_nav: float
    lower_ci: Optional[float] = None
    upper_ci: Optional[float] = None
    source_layer: Literal["official", "master_bridge", "holdings_nowcast", "intraday_futures"] = "official"
    master_nav: Optional[float] = None
    fx_rate: Optional[float] = None
    daily_return_pct: Optional[float] = None
    drawdown_pct: Optional[float] = None
    rsi_14: Optional[float] = None
    ema_20: Optional[float] = None
    ema_50: Optional[float] = None
    ema_200: Optional[float] = None
    bb_upper: Optional[float] = None
    bb_mid: Optional[float] = None
    bb_lower: Optional[float] = None
    zscore_60: Optional[float] = None
    buy_score: Optional[float] = None
    zone_label: Optional[str] = None


class HoldingAttribution(BaseModel):
    symbol: str
    name: str
    region: str
    currency: str
    weight_pct: float
    price_start: Optional[float] = None
    price_latest: Optional[float] = None
    latest_date: Optional[str] = None
    local_return_pct: float
    fx_return_pct: float
    usd_return_pct: float
    contribution_pct: float
    contribution_bps: float
    is_proxy: bool = False


class WaterfallStep(BaseModel):
    label: str
    sublabel: str = ""
    value_nav: float
    delta_pct: float
    delta_thb: float
    kind: Literal["base", "positive", "negative", "subtotal", "total"] = "positive"


class AttributionBridge(BaseModel):
    official_date: str
    official_nav: float
    master_date: str
    master_nav_at_official: Optional[float] = None
    master_nav_latest: Optional[float] = None
    master_bridge_return_pct: float
    fx_rate_at_official: Optional[float] = None
    fx_rate_at_master: Optional[float] = None
    fx_rate_latest: Optional[float] = None
    layer1_date: str
    layer1_nav: float
    layer1_return_pct: float
    layer1_master_contrib_pct: float
    layer1_fx_contrib_pct: float
    layer2_date: str
    layer2_bottom_up_return_pct: float
    layer2_clock_return_pct: float
    layer2_blended_master_return_pct: float
    layer2_fx_return_pct: float
    layer2_futures_return_pct: float = 0.0
    layer2_nav: float
    layer2_lower_ci: float
    layer2_upper_ci: float
    total_unannounced_return_pct: float
    total_unannounced_diff_thb: float
    unannounced_days: int
    has_layer1_bridge: bool = False
    has_layer2_nowcast: bool = False
    valuation_note_th: str = ""
    waterfall_steps: list[WaterfallStep] = Field(default_factory=list)


class ValidationRow(BaseModel):
    date: str
    actual_nav: float
    pred_nav: float
    actual_ret_pct: float
    pred_ret_pct: float
    error_pct: float


class ScatterPoint(BaseModel):
    date: str
    actual_ret_pct: float
    pred_ret_pct: float


class AccuracyMetrics(BaseModel):
    layer1_r2: float
    layer1_mae_pct: float
    layer1_rmse_pct: float
    layer1_directional_acc_pct: float
    implied_fx_hedge_pct: float
    beta_master: float
    beta_fx: float
    alpha_daily_bps: float
    layer2_1d_r2: float
    layer2_1d_mae_pct: float
    layer2_5d_corr: float
    layer2_5d_mae_pct: float
    sample_days: int
    model_health_status: str = "healthy"
    model_health_label_th: str = "แม่นยำปกติ"
    model_health_note_th: str = ""
    holdings_age_days: int | None = None
    scatter_points: list[ScatterPoint] = Field(default_factory=list)
    recent_validation_rows: list[ValidationRow] = Field(default_factory=list)


class ZoneSummary(BaseModel):
    score: float
    label_th: str
    label_en: str
    signal_color: Literal["emerald", "teal", "slate", "amber", "crimson"]
    official_score: float
    official_label_th: str
    information_gap_pct: float
    official_nav: float
    estimated_nav: float
    buy_zone_low: float
    buy_zone_high: float
    deep_value_price: float
    fair_value_price: float
    take_profit_price: float
    support_levels: list[float] = Field(default_factory=list)
    resistance_levels: list[float] = Field(default_factory=list)
    drawdown_from_52w_high_pct: float
    high_52w_nav: float
    low_52w_nav: float
    rsi_14: float
    zscore_60: float
    percentile_1y: float
    ema_20: float
    ema_50: float
    ema_200: float
    bb_upper: float
    bb_lower: float
    reasons_th: list[str] = Field(default_factory=list)


class FundAnalysis(BaseModel):
    fund: FundConfig
    generated_at: str
    latest_official_date: str
    latest_master_date: str
    latest_market_date: str
    aum_thb: Optional[float] = None
    attribution: AttributionBridge
    holdings_attribution: list[HoldingAttribution] = Field(default_factory=list)
    accuracy: AccuracyMetrics
    zone: ZoneSummary
    series: list[DailyPoint] = Field(default_factory=list)
    # Hidden/internal walk-forward estimated daily NAV map for backtesting (excluded from slim views if needed)
    walk_forward_nav: dict[str, float] = Field(default_factory=dict)


class BacktestTrade(BaseModel):
    date: str
    strategy: str
    action: Literal["BUY", "SELL"]
    score: float
    trigger_nav: float
    delayed_ref_nav: Optional[float] = None
    fill_nav: float
    amount_thb: float
    units: float
    advantage_bps: Optional[float] = None


class EquityPoint(BaseModel):
    date: str
    value: float
    invested: float
    nav: float


class StrategyMetrics(BaseModel):
    key: str
    name_th: str
    name_en: str
    total_invested_thb: float
    final_value_thb: float
    profit_thb: float
    return_on_invested_pct: float
    twr_pct: float
    cagr_pct: float
    max_drawdown_pct: float
    sharpe_ratio: float
    avg_cost_thb: float
    period_mean_nav_thb: float
    cost_vs_mean_pct: float
    num_trades: int
    equity_curve: list[EquityPoint] = Field(default_factory=list)


class BacktestResult(BaseModel):
    fund_code: str
    params: dict[str, Any]
    start_date: str
    end_date: str
    trading_days: int
    strategies: list[StrategyMetrics] = Field(default_factory=list)
    pre_nav_vs_delayed_return_diff_pct: float
    pre_nav_vs_delayed_cost_savings_bps: float
    pre_nav_vs_dca_cost_savings_bps: float
    trade_log: list[BacktestTrade] = Field(default_factory=list)


class SimulationRequest(BaseModel):
    us_tech_shock_pct: float = 0.0
    asia_semi_shock_pct: float = 0.0
    eu_tech_shock_pct: float = 0.0
    fx_shock_pct: float = 0.0
    usd_thb_override: Optional[float] = None


class SimulationResult(BaseModel):
    fund_code: str
    base_estimated_nav: float
    simulated_master_shock_pct: float
    simulated_fx_shock_pct: float
    simulated_nav_delta_pct: float
    simulated_nav: float
    simulated_score: float
    simulated_label_th: str
    simulated_label_en: str
    simulated_signal_color: str
    zone_changed: bool
    note_th: str


class CustomFundRequest(BaseModel):
    short_code: str
    fund_id: str
    master_yahoo: str
    master_name: Optional[str] = None
    valuation_style: Literal["luxembourg_cet", "us_close", "asia_close"] = "us_close"
    typical_nav_lag_days: int = 2
    front_end_fee_pct: float = 0.5
    futures_symbol: Optional[str] = "NQ=F"
