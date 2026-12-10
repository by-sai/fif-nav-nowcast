from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.api import app
from src.backtester import run_backtest
from src.data_fetcher import load_fund_configs, parse_yahoo_chart_payload
from src.models import SimulationRequest
from src.nowcast_engine import analyze_fund, simulate_what_if


def test_parse_yahoo_handles_none_close_and_regular_market_price():
    raw = {
        "chart": {
            "result": [
                {
                    "meta": {
                        "symbol": "TEST",
                        "currency": "USD",
                        "gmtoffset": -18000,
                        "regularMarketPrice": 105.5,
                        "regularMarketTime": 1796850000,  # 2026-12-09 16:00 NY
                    },
                    "timestamp": [1796740200, 1796826600],
                    "indicators": {
                        "quote": [
                            {
                                "open": [100.0, 102.0],
                                "high": [103.0, 106.0],
                                "low": [99.0, 101.0],
                                "close": [101.0, None],
                            }
                        ]
                    },
                }
            ]
        }
    }
    parsed = parse_yahoo_chart_payload(raw, is_futures=False)
    assert parsed["latest_close"] == pytest.approx(105.5)
    assert len(parsed["bars"]) == 2


def test_config_presets_loaded():
    funds = load_fund_configs()
    codes = {f.code for f in funds}
    assert {
        "B-INNOTECH",
        "B-INNOTECHRMF",
        "K-USXNDQ-A(A)",
        "SCBS&P500",
        "K-ATECH",
        "K-CHINA-A(D)",
    }.issubset(codes)


def test_b_innotech_3layer_nowcast_and_accuracy():
    res = analyze_fund("B-INNOTECH")
    assert res.accuracy.layer1_r2 > 0.94
    assert res.accuracy.layer1_mae_pct < 0.35
    assert 40.0 <= res.accuracy.implied_fx_hedge_pct <= 95.0
    assert len(res.holdings_attribution) >= 10
    assert res.attribution.layer2_nav > 0
    assert res.attribution.layer2_lower_ci <= res.attribution.layer2_nav <= res.attribution.layer2_upper_ci

    z = res.zone
    assert 0.0 <= z.score <= 100.0
    assert 0.0 <= z.rsi_14 <= 100.0
    assert z.drawdown_from_52w_high_pct <= 0.0
    assert z.deep_value_price <= z.buy_zone_low <= z.buy_zone_high <= z.fair_value_price <= z.take_profit_price


def test_other_funds_calibration():
    ndq = analyze_fund("K-USXNDQ-A(A)")
    assert ndq.accuracy.layer1_r2 > 0.95

    sp = analyze_fund("SCBS&P500")
    assert sp.accuracy.layer1_mae_pct < 0.30
    assert sp.accuracy.layer1_directional_acc_pct > 90.0
    assert 0.0 <= sp.accuracy.implied_fx_hedge_pct <= 100.0

    atech = analyze_fund("K-ATECH")
    assert atech.accuracy.layer1_r2 > 0.95
    assert atech.accuracy.layer2_5d_corr > 0.85
    assert atech.attribution.layer2_nav > 0

    china = analyze_fund("K-CHINA-A(D)")
    assert china.accuracy.layer1_r2 > 0.95
    assert china.accuracy.layer2_5d_corr > 0.85
    assert china.attribution.layer2_nav > 0


def test_backtest_causal_strategies():
    res = analyze_fund("B-INNOTECH")
    bt = run_backtest(res, years=2.0, nav_lag_days=2, buy_score_threshold=60.0, front_end_fee_pct=0.0)
    assert len(bt.strategies) == 4
    keys = {s.key for s in bt.strategies}
    assert keys == {"pre_nav", "delayed_official", "dca", "buy_hold"}
    for s in bt.strategies:
        assert s.final_value_thb > 0
        assert len(s.equity_curve) == bt.trading_days
    assert len(bt.trade_log) > 0


def test_what_if_simulator():
    res = analyze_fund("B-INNOTECH")
    sim_down = simulate_what_if(res, SimulationRequest(us_tech_shock_pct=-4.0, asia_semi_shock_pct=-3.0))
    assert sim_down.simulated_nav < sim_down.base_estimated_nav
    assert sim_down.simulated_score >= res.zone.score


def test_fastapi_endpoints():
    client = TestClient(app)
    r_idx = client.get("/")
    assert r_idx.status_code == 200

    r_funds = client.get("/api/funds")
    assert r_funds.status_code == 200
    assert len(r_funds.json()["funds"]) >= 4

    r_an = client.get("/api/funds/B-INNOTECH/analysis?range=1Y")
    assert r_an.status_code == 200
    body = r_an.json()
    assert "attribution" in body and "zone" in body and "series" in body

    r_bt = client.get("/api/funds/B-INNOTECH/backtest?years=2&lag=2")
    assert r_bt.status_code == 200
    assert len(r_bt.json()["strategies"]) == 4

    r_sim = client.post("/api/funds/B-INNOTECH/simulate", json={"us_tech_shock_pct": -2.5})
    assert r_sim.status_code == 200
    assert r_sim.json()["simulated_nav"] < r_sim.json()["base_estimated_nav"]

    r_csv = client.get("/api/export/B-INNOTECH?format=csv")
    assert r_csv.status_code == 200
    assert "estimated_nav" in r_csv.text
