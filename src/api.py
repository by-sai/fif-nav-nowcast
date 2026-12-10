from __future__ import annotations

import datetime
import time
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

from src.backtester import run_backtest
from src.data_fetcher import (
    PROJECT_ROOT,
    fetch_finnomena_fund_meta,
    get_fund_config,
    load_fund_configs,
    save_custom_fund,
    search_finnomena_funds,
)
from src.models import (
    CustomFundRequest,
    FundAnalysis,
    FundConfig,
    HoldingConfig,
    ProxyConfig,
    SimulationRequest,
)
from src.nowcast_engine import analyze_fund, simulate_what_if
from src.report_exporter import export_csv, export_markdown_report

WEB_DIR = PROJECT_ROOT / "web"

app = FastAPI(
    title="FIF Pre-NAV Nowcasting & Buy/Sell Zone API",
    version="1.0.0",
    description="3-Layer Pre-NAV Nowcasting, Holdings Attribution, Buy/Sell Zone Analyzer & Causal Backtester for Thai Offshore Mutual Funds.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

if WEB_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")

# Lightweight in-memory memoization (120s) for instant tab switches / backtests / simulations
_MEMO: dict[str, tuple[float, FundAnalysis]] = {}


def _get_analysis(code: str, refresh: bool = False) -> FundAnalysis:
    key = code.strip().upper()
    now = time.monotonic()
    if not refresh and key in _MEMO:
        ts, cached = _MEMO[key]
        if (now - ts) < 120.0:
            return cached
    try:
        res = analyze_fund(code, range_str="3Y", force_refresh=refresh)
        _MEMO[key] = (now, res)
        return res
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Failed to analyze {code}: {e}")


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    idx = WEB_DIR / "index.html"
    if not idx.exists():
        raise HTTPException(status_code=404, detail="web/index.html not built yet")
    return FileResponse(str(idx))


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> Response:
    return Response(status_code=204)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "time_utc": datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")}


@app.get("/api/funds")
def list_funds() -> dict[str, Any]:
    configs = load_fund_configs()
    return {
        "funds": [
            {
                "code": f.code,
                "fund_id": f.fund_id,
                "name_th": f.name_th,
                "name_en": f.name_en,
                "amc": f.amc,
                "category": f.category,
                "master_name": f.master_name,
                "master_yahoo": f.master_yahoo,
                "valuation_style": f.valuation_style,
                "cutoff_time_bkk": f.cutoff_time_bkk,
                "typical_nav_lag_days": f.typical_nav_lag_days,
                "front_end_fee_pct": f.front_end_fee_pct,
                "ter_pct": f.ter_pct,
            }
            for f in configs
        ]
    }


@app.get("/api/funds/{code}/analysis")
def get_fund_analysis(
    code: str,
    range: str = Query("1Y", pattern="^(1W|2W|1M|3M|6M|1Y|2Y|3Y)$"),
    refresh: bool = False,
) -> dict[str, Any]:
    full = _get_analysis(code, refresh=refresh)
    range_days = {"1W": 7, "2W": 14, "1M": 23, "3M": 65, "6M": 130, "1Y": 265, "2Y": 520, "3Y": 1000}.get(range, 265)
    sliced_series = full.series[-range_days:] if len(full.series) > range_days else full.series

    payload = full.model_dump(exclude={"walk_forward_nav"})
    payload["series"] = [pt.model_dump() for pt in sliced_series]
    payload["range"] = range
    return payload


@app.get("/api/funds/{code}/backtest")
def get_fund_backtest(
    code: str,
    years: float = Query(2.0, ge=0.5, le=3.0),
    lag: int = Query(2, ge=1, le=5),
    buy_threshold: float = Query(60.0, ge=40.0, le=85.0),
    sell_threshold: float = Query(24.0, ge=5.0, le=45.0),
    monthly_budget: float = Query(10000.0, ge=500.0, le=1000000.0),
    fee: float = Query(0.0, ge=0.0, le=3.0),
    mode: Literal["accumulate", "swing"] = "accumulate",
) -> dict[str, Any]:
    analysis = _get_analysis(code, refresh=False)
    bt = run_backtest(
        analysis,
        years=years,
        nav_lag_days=lag,
        buy_score_threshold=buy_threshold,
        sell_score_threshold=sell_threshold,
        monthly_budget=monthly_budget,
        front_end_fee_pct=fee,
        mode=mode,
    )
    return bt.model_dump()


@app.post("/api/funds/{code}/simulate")
def post_simulate(code: str, req: SimulationRequest) -> dict[str, Any]:
    analysis = _get_analysis(code, refresh=False)
    sim = simulate_what_if(analysis, req)
    return sim.model_dump()


@app.get("/api/search-funds")
def api_search_funds(q: str = Query("", min_length=0)) -> dict[str, Any]:
    try:
        items = search_finnomena_funds(q, limit=25)
        return {
            "results": [
                {
                    "fund_id": x.get("fund_id"),
                    "short_code": x.get("short_code"),
                    "name_th": x.get("name_th"),
                    "short_desc": x.get("short_desc", ""),
                }
                for x in items
            ]
        }
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Finnomena directory search failed: {e}")


@app.post("/api/funds/custom")
def api_add_custom_fund(req: CustomFundRequest) -> dict[str, Any]:
    try:
        meta = fetch_finnomena_fund_meta(req.fund_id)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid Finnomena fund_id '{req.fund_id}': {e}")

    master_name = req.master_name or meta.get("main_feeder_fund") or req.master_yahoo
    new_cfg = FundConfig(
        code=req.short_code.strip().upper(),
        fund_id=req.fund_id.strip(),
        name_th=meta.get("name_th") or req.short_code,
        name_en=meta.get("name_en") or req.short_code,
        amc=meta.get("amc_name_en") or "Custom",
        category=meta.get("aimc_category_name_en") or "Offshore Equity",
        master_name=master_name,
        master_yahoo=req.master_yahoo.strip(),
        valuation_style=req.valuation_style,
        typical_nav_lag_days=req.typical_nav_lag_days,
        front_end_fee_pct=req.front_end_fee_pct,
        ter_pct=float(meta.get("net_expense_ratio") or 1.0),
        futures_symbol=req.futures_symbol,
        holdings=[],
        proxy_basket=[
            ProxyConfig(symbol=req.master_yahoo.strip(), name=f"{master_name} (Master Proxy)", weight_pct=100.0, region="US")
        ],
    )
    save_custom_fund(new_cfg)
    _MEMO.pop(new_cfg.code, None)
    return {"status": "saved", "fund": new_cfg.model_dump()}


@app.get("/api/export/{code}")
def api_export(
    code: str,
    format: Literal["csv", "md"] = "csv",
) -> Response:
    analysis = _get_analysis(code, refresh=False)
    safe = code.replace("/", "_")
    reports_dir = PROJECT_ROOT / "reports"
    if format == "csv":
        out = export_csv(analysis, reports_dir / f"{safe}_series.csv")
        content = out.read_text(encoding="utf-8-sig")
        return Response(
            content=content.encode("utf-8-sig"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{safe}_pre_nav.csv"'},
        )
    bt = run_backtest(analysis, years=2.0, nav_lag_days=analysis.fund.typical_nav_lag_days, front_end_fee_pct=0.0)
    out = export_markdown_report(analysis, bt, reports_dir / f"{safe}_report.md")
    content = out.read_text(encoding="utf-8")
    return PlainTextResponse(
        content=content,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{safe}_report.md"'},
    )
