from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from src.backtester import run_backtest
from src.data_fetcher import load_fund_configs
from src.nowcast_engine import analyze_fund


def _r(v: float | None, d: int = 3) -> float | None:
    return round(float(v), d) if v is not None else None


def build_bundle(force_refresh: bool = False) -> dict:
    configs = load_fund_configs()
    now_utc = dt.datetime.now(dt.timezone.utc)
    now_bkk = now_utc + dt.timedelta(hours=7)
    generated_utc = now_utc.strftime("%Y-%m-%d %H:%M UTC")
    generated_bkk = now_bkk.strftime("%Y-%m-%d %H:%M น. (เวลาไทย)")
    bundle: dict = {
        "generated_at_utc": generated_utc,
        "generated_at_bkk": generated_bkk,
        "repo": "by-sai/fif-nav-nowcast",
        "workflow_file": "daily-pages.yml",
        "funds": [],
        "by_code": {},
    }
    if force_refresh:
        from src.data_fetcher import _cache

        with _cache._lock:
            _cache._conn.execute("UPDATE api_cache SET fetched_at = 0")
            _cache._conn.commit()

    for cfg in configs:
        an = analyze_fund(cfg.code, range_str="3Y", force_refresh=False)
        bt = run_backtest(
            an,
            years=2.0,
            nav_lag_days=cfg.typical_nav_lag_days,
            buy_score_threshold=60.0,
            front_end_fee_pct=0.0,
            mode="accumulate",
        )
        bundle["funds"].append(
            {
                "code": cfg.code,
                "name_th": cfg.name_th,
                "amc": cfg.amc,
                "master_name": cfg.master_name,
                "master_yahoo": cfg.master_yahoo,
                "valuation_style": cfg.valuation_style,
                "cutoff_time_bkk": cfg.cutoff_time_bkk,
                "typical_nav_lag_days": cfg.typical_nav_lag_days,
                "equity_exposure_pct": cfg.equity_exposure_pct,
                "holdings_as_of": cfg.holdings_as_of,
            }
        )

        # Retain full daily 1Y resolution (~260 pts) for 1W/2W/1M/3M/6M/1Y zoom
        chosen = an.series[-260:]

        layer_idx = {
            "official": 0,
            "master_bridge": 1,
            "holdings_nowcast": 2,
            "intraday_futures": 3,
        }
        series_compact = [
            [
                pt.date,
                _r(pt.official_nav, 4),
                _r(pt.estimated_nav, 4),
                _r(pt.lower_ci, 3) if pt.official_nav is None else None,
                _r(pt.upper_ci, 3) if pt.official_nav is None else None,
                layer_idx.get(pt.source_layer, 0),
                _r(pt.daily_return_pct, 2),
                _r(pt.drawdown_pct, 1),
                _r(pt.rsi_14, 1),
                _r(pt.ema_50, 2),
                _r(pt.bb_upper, 2),
                _r(pt.bb_lower, 2),
                _r(pt.buy_score, 1),
                _r(pt.fx_rate, 2),
            ]
            for pt in chosen
        ]

        bt_dump = bt.model_dump()
        for s in bt_dump["strategies"]:
            ec = s["equity_curve"]
            step = max(1, len(ec) // 28)
            sampled = [[pt["date"], round(pt["value"])] for pt in ec[::step]]
            if ec and sampled[-1][0] != ec[-1]["date"]:
                sampled.append([ec[-1]["date"], round(ec[-1]["value"])])
            s["equity_curve"] = sampled
        bt_dump["trade_log"] = []

        acc_dump = an.accuracy.model_dump()
        sc = acc_dump["scatter_points"]
        sc_step = max(1, len(sc) // 35)
        acc_dump["scatter_points"] = [
            [round(p["actual_ret_pct"], 2), round(p["pred_ret_pct"], 2)]
            for p in sc[::sc_step]
        ]
        acc_dump["recent_validation_rows"] = acc_dump["recent_validation_rows"][:6]

        bundle["by_code"][cfg.code] = {
            "aum_thb": round(an.aum_thb) if an.aum_thb else None,
            "attribution": an.attribution.model_dump(),
            "holdings_attribution": [
                {
                    "symbol": h.symbol,
                    "name": h.name,
                    "region": h.region,
                    "currency": h.currency,
                    "weight_pct": h.weight_pct,
                    "price_start": h.price_start,
                    "price_latest": h.price_latest,
                    "usd_return_pct": h.usd_return_pct,
                    "contribution_bps": h.contribution_bps,
                    "is_proxy": h.is_proxy,
                }
                for h in an.holdings_attribution
            ],
            "accuracy": acc_dump,
            "zone": an.zone.model_dump(),
            "series": series_compact,
            "backtest": bt_dump,
        }

    return bundle


HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="th">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>FIF Pre-NAV Nowcast Dashboard — Portable Standalone Edition</title>
  <link rel="icon" href="data:," />
  <script>
    (() => {
      try {
        const pref = localStorage.getItem("fif_theme");
        const dark = pref ? pref === "dark" : window.matchMedia("(prefers-color-scheme: dark)").matches;
        document.documentElement.dataset.theme = dark ? "dark" : "light";
      } catch (e) {
        document.documentElement.dataset.theme = "light";
      }
    })();
  </script>
  <style>
    :root {
      --bg: #f4f6f9;
      --card: #ffffff;
      --content: #f8fafc;
      --fg: #0f172a;
      --muted: #64748b;
      --border: #cbd5e1;
      --card-border: #e2e8f0;
      --primary: #1d4ed8;
      --primary-fg: #ffffff;
      --success: #047857;
      --warning: #d97706;
      --error: #be123c;
      --c1: #1d4ed8;
      --c2: #d97706;
      --c3: #047857;
      --c4: #64748b;
    }
    [data-theme="dark"] {
      --bg: #0b1120;
      --card: #111827;
      --content: #1e293b;
      --fg: #f1f5f9;
      --muted: #94a3b8;
      --border: #334155;
      --card-border: #1e293b;
      --primary: #3b82f6;
      --primary-fg: #ffffff;
      --success: #10b981;
      --warning: #f59e0b;
      --error: #f43f5e;
      --c1: #60a5fa;
      --c2: #fbbf24;
      --c3: #34d399;
      --c4: #94a3b8;
    }
    *, *::before, *::after { box-sizing: border-box; }
    body {
      margin: 0;
      padding: 16px;
      background: var(--bg);
      color: var(--fg);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans Thai", Roboto, sans-serif;
      font-size: 14px;
      line-height: 1.5;
      -webkit-font-smoothing: antialiased;
    }
    .wrap { max-width: 1200px; margin: 0 auto; display: flex; flex-direction: column; gap: 16px; }
    .card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 16px;
      min-width: 0;
    }
    .header {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
    }
    .title-area { min-width: 0; flex: 1 1 240px; max-width: 100%; }
    h1 { margin: 0; font-size: 18px; font-weight: 700; letter-spacing: -0.01em; }
    h2 { margin: 0; font-size: 15px; font-weight: 700; }
    h3 { margin: 0 0 8px 0; font-size: 14px; font-weight: 700; }
    .subtitle { margin: 4px 0 0 0; font-size: 12px; color: var(--muted); word-break: break-word; }
    .header-actions {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
      min-width: 0;
      max-width: 100%;
    }
    .fund-tabs {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 6px;
      min-width: 0;
      max-width: 100%;
    }
    button {
      font-family: inherit;
      cursor: pointer;
      border-radius: 8px;
      font-size: 12px;
      font-weight: 600;
      padding: 6px 12px;
      border: 1px solid var(--border);
      background: var(--content);
      color: var(--fg);
      transition: background 0.15s, border-color 0.15s, color 0.15s;
    }
    button.active {
      background: var(--primary);
      border-color: var(--primary);
      color: var(--primary-fg);
    }
    .mono { font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; font-variant-numeric: tabular-nums; }
    .kpi-grid {
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 12px;
    }
    .kpi-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      font-size: 12px;
      color: var(--muted);
      font-weight: 600;
    }
    .pill {
      padding: 2px 7px;
      border-radius: 6px;
      background: var(--content);
      border: 1px solid var(--card-border);
      font-size: 12px;
      white-space: nowrap;
    }
    .kpi-val { font-size: 22px; font-weight: 700; margin-top: 8px; }
    .kpi-sub { font-size: 12px; color: var(--muted); margin-top: 6px; }
    .bar-track {
      width: 100%;
      height: 8px;
      border-radius: 999px;
      background: var(--content);
      border: 1px solid var(--card-border);
      margin-top: 8px;
      overflow: hidden;
    }
    .bar-fill { height: 100%; border-radius: 999px; transition: width 0.2s; }
    .ladder { margin-top: 8px; display: flex; flex-direction: column; gap: 4px; font-size: 12px; }
    .ladder-row { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
    .chart-head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      padding-bottom: 12px;
      border-bottom: 1px solid var(--card-border);
    }
    .chart-controls { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; font-size: 12px; }
    .btn-group {
      display: inline-flex;
      border: 1px solid var(--border);
      border-radius: 8px;
      overflow: hidden;
    }
    .btn-group button { border: none; border-radius: 0; border-right: 1px solid var(--border); padding: 5px 10px; }
    .btn-group button:last-child { border-right: none; }
    label.chk { display: inline-flex; align-items: center; gap: 5px; cursor: pointer; font-size: 12px; }
    input[type="checkbox"], input[type="range"] { accent-color: var(--primary); }
    .canvas-box { position: relative; width: 100%; height: 320px; margin-top: 12px; }
    .canvas-box-sm { position: relative; width: 100%; height: 260px; }
    canvas { width: 100%; height: 100%; display: block; }
    .tooltip {
      position: absolute;
      pointer-events: none;
      background: var(--card);
      color: var(--fg);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 8px 10px;
      font-size: 12px;
      box-shadow: 0 8px 20px rgba(0,0,0,0.16);
      z-index: 10;
      min-width: 195px;
    }
    .hidden { display: none !important; }
    .reasons-grid {
      margin-top: 12px;
      padding-top: 12px;
      border-top: 1px solid var(--card-border);
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 8px;
      font-size: 12px;
      color: var(--muted);
    }
    .reason-item {
      display: flex;
      align-items: flex-start;
      gap: 8px;
      background: var(--content);
      border: 1px solid var(--card-border);
      border-radius: 8px;
      padding: 8px 10px;
    }
    .tab-strip {
      display: flex;
      flex-wrap: wrap;
      gap: 4px;
      border-bottom: 1px solid var(--card-border);
    }
    .panel-tab {
      background: transparent;
      border: none;
      border-bottom: 2px solid transparent;
      border-radius: 0;
      padding: 10px 14px;
      color: var(--muted);
      font-size: 13px;
    }
    .panel-tab.active {
      background: transparent;
      color: var(--primary);
      border-bottom-color: var(--primary);
    }
    .panel-body { padding-top: 16px; display: flex; flex-direction: column; gap: 18px; }
    .two-col { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }
    .wf-list { display: flex; flex-direction: column; gap: 8px; }
    .wf-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      padding: 10px 12px;
      border-radius: 8px;
      background: var(--content);
      border: 1px solid var(--card-border);
    }
    .sim-card {
      background: var(--content);
      border: 1px solid var(--card-border);
      border-radius: 10px;
      padding: 14px;
      display: flex;
      flex-direction: column;
      gap: 12px;
    }
    .sim-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; }
    .sim-presets { display: flex; flex-wrap: wrap; gap: 6px; }
    .sim-slider-lbl { display: flex; justify-content: space-between; font-size: 12px; font-weight: 600; margin-bottom: 3px; }
    input[type="range"] { width: 100%; }
    .sim-out {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 12px;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
    }
    .tbl-wrap {
      width: 100%;
      overflow-x: auto;
      border: 1px solid var(--card-border);
      border-radius: 8px;
    }
    table { width: 100%; border-collapse: collapse; font-size: 12px; text-align: left; }
    th, td { padding: 8px 10px; border-bottom: 1px solid var(--card-border); }
    th { background: var(--content); color: var(--muted); font-weight: 600; white-space: nowrap; }
    tr:last-child td { border-bottom: none; }
    .right { text-align: right; }
    .banner {
      padding: 12px;
      border-radius: 8px;
      background: var(--content);
      border: 1px solid var(--card-border);
      font-size: 13px;
    }
    .acc-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
    .stat-box { background: var(--content); border: 1px solid var(--card-border); border-radius: 8px; padding: 12px; }
    .footer {
      text-align: center;
      font-size: 12px;
      color: var(--muted);
      padding: 6px 0 12px 0;
    }
    .btn-upd {
      background: var(--primary);
      border-color: var(--primary);
      color: var(--primary-fg);
    }
    .fresh-bar {
      margin: 4px 0 0 0;
      font-size: 12px;
      color: var(--muted);
    }
    .modal-backdrop {
      position: fixed;
      inset: 0;
      background: rgba(2, 6, 23, 0.62);
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 14px;
      z-index: 50;
    }
    .modal-box {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 14px;
      max-width: 540px;
      width: 100%;
      padding: 18px;
      max-height: 90vh;
      overflow-y: auto;
      display: flex;
      flex-direction: column;
      gap: 12px;
    }
    .modal-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
    }
    .info-box {
      background: var(--content);
      border: 1px solid var(--card-border);
      border-radius: 10px;
      padding: 10px 12px;
      font-size: 12px;
      display: flex;
      flex-direction: column;
      gap: 4px;
    }
    .btn-row { display: flex; flex-wrap: wrap; gap: 8px; }
    .link-btn {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      text-decoration: none;
      border-radius: 8px;
      font-size: 12px;
      font-weight: 600;
      padding: 7px 12px;
      border: 1px solid var(--border);
      background: var(--content);
      color: var(--fg);
    }
    .pat-input {
      width: 100%;
      padding: 8px 10px;
      border-radius: 8px;
      border: 1px solid var(--border);
      background: var(--card);
      color: var(--fg);
      font-size: 12px;
    }
    .health-pill {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      padding: 2px 8px;
      border-radius: 999px;
      font-size: 11px;
      font-weight: 700;
      border: 1px solid transparent;
      vertical-align: middle;
    }
    .health-healthy { background: rgba(4, 120, 87, 0.14); color: var(--success); border-color: rgba(4, 120, 87, 0.25); }
    .health-warning { background: rgba(217, 119, 6, 0.15); color: var(--warning); border-color: rgba(217, 119, 6, 0.3); }
    .health-drift { background: rgba(220, 38, 38, 0.14); color: var(--error); border-color: rgba(220, 38, 38, 0.3); }
    .gap-table th, .gap-table td { padding: 7px 10px; font-size: 12px; }
    @media (max-width: 960px) {
      .kpi-grid, .acc-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
      .two-col, .reasons-grid { grid-template-columns: 1fr; }
    }
    @media (max-width: 600px) {
      body { padding: 10px; }
      .card { padding: 12px; }
      .header-actions, .fund-tabs { width: 100%; }
      .fund-tabs button { padding: 6px 10px; }
      .btn-group { flex-wrap: wrap; max-width: 100%; }
      .kpi-grid, .acc-grid { grid-template-columns: 1fr; }
      .canvas-box { height: 260px; }
    }
  </style>
</head>
<body>
  <div class="wrap">
    <header class="card header">
      <div class="title-area">
        <h1>FIF Pre-NAV Nowcast Dashboard</h1>
        <p id="subTitle" class="subtitle">กำลังโหลดข้อมูล...</p>
        <p class="fresh-bar">ข้อมูลล่าสุด: <span id="snapBkk" class="mono">-</span> · <span id="healthBadge" class="health-pill">-</span> · อัปเดตอัตโนมัติ จ.–ศ. 09:30 / 14:30 / 15:00 น.</p>
      </div>
      <div class="header-actions">
        <div id="fundTabs" class="fund-tabs"></div>
        <button id="updBtn" type="button" class="btn-upd">↻ อัปเดตราคา</button>
        <button id="themeBtn" type="button">Theme</button>
      </div>
    </header>

    <section class="kpi-grid">
      <article class="card">
        <div class="kpi-head">
          <span>Official NAV (ทางการ)</span>
          <span id="kOffDate" class="pill mono">-</span>
        </div>
        <div id="kOffVal" class="kpi-val mono">-</div>
        <div id="kOffSub" class="kpi-sub">-</div>
      </article>

      <article class="card">
        <div class="kpi-head">
          <span>Live Pre-NAV (คาดการณ์)</span>
          <span id="kEstDate" class="pill mono" style="color:var(--warning)">-</span>
        </div>
        <div id="kEstVal" class="kpi-val mono">-</div>
        <div id="kEstSub" class="kpi-sub mono">-</div>
      </article>

      <article class="card">
        <div class="kpi-head">
          <span>Buy/Sell Zone Score</span>
          <span id="kZoneTag" class="pill">-</span>
        </div>
        <div style="display:flex;align-items:baseline;gap:6px;margin-top:8px">
          <span id="kScore" class="kpi-val mono" style="margin-top:0">-</span>
          <span style="font-size:12px;color:var(--muted)">/ 100</span>
        </div>
        <div class="bar-track"><div id="kScoreFill" class="bar-fill" style="width:50%;background:var(--primary)"></div></div>
        <div id="kScoreSub" class="kpi-sub">-</div>
      </article>

      <article class="card">
        <div class="kpi-head">
          <span>ระดับราคาเป้าหมาย (THB)</span>
          <span id="kDd" class="mono" style="color:var(--primary)">-</span>
        </div>
        <div id="kLadder" class="ladder"></div>
      </article>
    </section>

    <section id="gapSection" class="card">
      <div class="chart-head" style="padding-bottom:10px">
        <h2>ตารางไล่เรียง Pre-NAV รายวัน (ช่องว่าง Official NAV → วันล่าสุด)</h2>
        <span id="gapSub" class="pill mono">-</span>
      </div>
      <div class="tbl-wrap" style="margin-top:10px">
        <table class="gap-table">
          <thead>
            <tr>
              <th>วันที่</th>
              <th>ชั้นข้อมูล (Layer)</th>
              <th class="right">Pre-NAV (฿)</th>
              <th class="right">เปลี่ยนแปลงรายวัน</th>
              <th class="right">สะสมจาก Official</th>
              <th class="right">95% CI / ค่าเงิน</th>
            </tr>
          </thead>
          <tbody id="gapBody"></tbody>
        </table>
      </div>
    </section>

    <section class="card">
      <div class="chart-head">
        <h2>กราฟ NAV ทางการ + Pre-NAV Bridge &amp; โซนซื้อขาย (ก่อน Cut-off 15:30 น.)</h2>
        <div class="chart-controls">
          <div id="tfBtns" class="btn-group">
            <button type="button" data-tf="7">1W</button>
            <button type="button" data-tf="14">2W</button>
            <button type="button" data-tf="23">1M</button>
            <button type="button" data-tf="65">3M</button>
            <button type="button" data-tf="130">6M</button>
            <button type="button" data-tf="999" class="active">1Y</button>
          </div>
          <label class="chk"><input id="tEma50" type="checkbox" checked /> EMA50</label>
          <label class="chk"><input id="tBb" type="checkbox" checked /> Bollinger</label>
          <label class="chk"><input id="tZone" type="checkbox" checked /> โซนซื้อ/ขาย</label>
        </div>
      </div>

      <div class="canvas-box">
        <canvas id="cMain"></canvas>
        <div id="tipMain" class="tooltip hidden"></div>
      </div>

      <div id="reasonsGrid" class="reasons-grid"></div>
    </section>

    <section class="card">
      <div class="tab-strip">
        <button type="button" data-panel="attr" class="panel-tab active">1. 3-Layer &amp; Holdings (What-If)</button>
        <button type="button" data-panel="bt" class="panel-tab">2. Backtest (Pre-NAV vs T+lag)</button>
        <button type="button" data-panel="acc" class="panel-tab">3. ความแม่นยำ &amp; FX Hedge</button>
      </div>

      <div id="panel-attr" class="panel-body">
        <div class="two-col">
          <div>
            <h3>3-Layer Attribution Waterfall</h3>
            <p id="valNote" class="subtitle" style="margin-bottom:10px"></p>
            <div id="wfBox" class="wf-list"></div>
          </div>

          <div class="sim-card">
            <div class="sim-head">
              <h3 style="margin:0">What-If Simulator (จำลองตลาด &amp; ค่าเงิน)</h3>
              <div class="sim-presets">
                <button type="button" class="sim-btn" data-us="-3" data-as="-2.5" data-eu="-2" data-fx="0">Tech -3%</button>
                <button type="button" class="sim-btn" data-us="0" data-as="0" data-eu="0" data-fx="-2">บาทแข็ง -2%</button>
                <button type="button" class="sim-btn" data-us="3" data-as="2.5" data-eu="2" data-fx="0">Rally +3%</button>
                <button type="button" class="sim-btn" data-us="0" data-as="0" data-eu="0" data-fx="0">รีเซ็ต</button>
              </div>
            </div>
            <div>
              <div class="sim-slider-lbl"><span>US Tech &amp; Proxies</span><span id="sUsLbl" class="mono">0.00%</span></div>
              <input id="sUs" type="range" min="-10" max="10" step="0.25" value="0" />
            </div>
            <div>
              <div class="sim-slider-lbl"><span>Asia (TSMC / Samsung / China / Japan Tech)</span><span id="sAsLbl" class="mono">0.00%</span></div>
              <input id="sAs" type="range" min="-10" max="10" step="0.25" value="0" />
            </div>
            <div>
              <div class="sim-slider-lbl"><span>Europe (ASML)</span><span id="sEuLbl" class="mono">0.00%</span></div>
              <input id="sEu" type="range" min="-10" max="10" step="0.25" value="0" />
            </div>
            <div>
              <div class="sim-slider-lbl"><span>USD/THB เปลี่ยนแปลง (%)</span><span id="sFxLbl" class="mono">0.00%</span></div>
              <input id="sFx" type="range" min="-5" max="5" step="0.1" value="0" />
            </div>
            <div class="sim-out">
              <div>
                <div style="font-size:12px;color:var(--muted)">Simulated Pre-NAV</div>
                <div id="sOutNav" class="mono" style="font-size:17px;font-weight:700">-</div>
              </div>
              <div style="text-align:right">
                <div style="font-size:12px;color:var(--muted)">Simulated Zone Score</div>
                <div id="sOutScore" class="mono" style="font-size:15px;font-weight:700">-</div>
              </div>
            </div>
          </div>
        </div>

        <div>
          <h3>Top Holdings &amp; Proxy Basket Attribution</h3>
          <div class="tbl-wrap">
            <table>
              <thead>
                <tr>
                  <th>Ticker</th>
                  <th>สินทรัพย์</th>
                  <th>ภูมิภาค</th>
                  <th class="right">น้ำหนัก</th>
                  <th class="right">ราคาฐาน</th>
                  <th class="right">ราคาล่าสุด</th>
                  <th class="right">USD (%)</th>
                  <th class="right">ผลกระทบ (bps)</th>
                </tr>
              </thead>
              <tbody id="hBody"></tbody>
            </table>
          </div>
        </div>
      </div>

      <div id="panel-bt" class="panel-body hidden">
        <div id="btBanner" class="banner"></div>
        <div class="canvas-box-sm" style="background:var(--content);border:1px solid var(--card-border);border-radius:8px;padding:8px">
          <canvas id="cBt"></canvas>
        </div>
        <div class="tbl-wrap">
          <table>
            <thead>
              <tr>
                <th>กลยุทธ์</th>
                <th class="right">เงินลงทุน (฿)</th>
                <th class="right">มูลค่าปลายงวด (฿)</th>
                <th class="right">ROI (%)</th>
                <th class="right">CAGR (%)</th>
                <th class="right">ต้นทุนเฉลี่ย</th>
                <th class="right">Max DD</th>
                <th class="right">Sharpe</th>
                <th class="right">ไม้ซื้อ</th>
              </tr>
            </thead>
            <tbody id="btBody"></tbody>
          </table>
        </div>
      </div>

      <div id="panel-acc" class="panel-body hidden">
        <div id="accHealthBanner" class="banner" style="display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px"></div>
        <div id="accStats" class="acc-grid"></div>
        <div class="two-col">
          <div>
            <h3>Out-of-Sample Scatter: Predicted vs Actual Daily Return (%)</h3>
            <div class="canvas-box-sm" style="background:var(--content);border:1px solid var(--card-border);border-radius:8px;padding:8px">
              <canvas id="cSc"></canvas>
            </div>
          </div>
          <div>
            <h3>การทดสอบย้อนหลังล่าสุด (Walk-Forward Audit)</h3>
            <div class="tbl-wrap">
              <table>
                <thead>
                  <tr>
                    <th>วันที่</th>
                    <th class="right">Official NAV</th>
                    <th class="right">Pred NAV</th>
                    <th class="right">Actual %</th>
                    <th class="right">Pred %</th>
                    <th class="right">Error %</th>
                  </tr>
                </thead>
                <tbody id="accBody"></tbody>
              </table>
            </div>
          </div>
        </div>
      </div>
    </section>

    <footer id="footInfo" class="footer"></footer>
  </div>

  <div id="updModal" class="modal-backdrop hidden">
    <div class="modal-box" role="dialog" aria-modal="true" aria-labelledby="updModalTitle">
      <div class="modal-head">
        <h3 id="updModalTitle" style="margin:0;font-size:15px">จัดการ &amp; บังคับอัปเดตราคา (GitHub Pages)</h3>
        <button id="btnCloseUpd" type="button">ปิด</button>
      </div>
      <div class="info-box">
        <div><strong>รอบอัปเดตอัตโนมัติ:</strong> จันทร์–ศุกร์ 09:30 / 14:30 / 15:00 น. (เวลาไทย)</div>
        <div><strong>ข้อมูลบนหน้าเว็บนี้ (Snapshot):</strong> <span id="mSnap" class="mono">-</span></div>
        <div><strong>สถานะรันล่าสุดบน GitHub:</strong> <span id="mRunStatus" class="mono">กำลังตรวจสอบ...</span></div>
        <div id="mRunLinkWrap" class="hidden"><a id="mRunLink" href="https://github.com/by-sai/fif-nav-nowcast/actions/workflows/daily-pages.yml" target="_blank" rel="noopener" style="color:var(--primary);font-size:12px">ดูรายละเอียด Workflow Run บน GitHub ↗</a></div>
      </div>
      <div class="btn-row">
        <button id="btnDispatchNow" type="button" class="btn-upd">⚡ บังคับอัปเดตทันที (1 คลิก)</button>
        <a id="lnkActions" class="link-btn" href="https://github.com/by-sai/fif-nav-nowcast/actions/workflows/daily-pages.yml" target="_blank" rel="noopener">เปิดหน้า GitHub Actions (กด Run workflow)</a>
        <button id="btnHardReload" type="button">🔄 รีโหลดหน้าเว็บ (ล้างแคช)</button>
      </div>
      <div id="mActionMsg" style="font-size:12px;color:var(--muted)"></div>
      <details id="patDetails" class="info-box">
        <summary style="cursor:pointer;font-weight:700">ตั้งค่าปุ่มบังคับอัปเดต 1 คลิกจากหน้านี้ (Optional GitHub Token)</summary>
        <p style="margin:6px 0 4px 0;color:var(--muted)">สร้าง Fine-Grained PAT ที่ GitHub (จำกัดสิทธิ์เฉพาะ Repo <code>by-sai/fif-nav-nowcast</code> → Permissions → <strong>Actions: Read and write</strong>) ระบบจะเก็บไว้ใน <code>localStorage</code> ของเบราว์เซอร์เครื่องนี้เท่านั้น</p>
        <input id="patInput" type="password" class="pat-input" placeholder="วาง GitHub Fine-Grained PAT (github_pat_...)" autocomplete="off" />
        <div class="btn-row" style="margin-top:6px">
          <button id="btnSavePat" type="button" class="btn-upd">บันทึก Token</button>
          <button id="btnClearPat" type="button">ล้าง Token</button>
        </div>
        <div id="patStatus" style="font-size:12px;color:var(--muted);margin-top:4px"></div>
      </details>
    </div>
  </div>

  <script>
  const BUNDLE = __BUNDLE_JSON__;
  (() => {
    const $ = (id) => document.getElementById(id);
    const fmt = (n, d = 2) => (n == null || Number.isNaN(n) ? "-" : Number(n).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d }));
    const fmtS = (n, d = 2, s = "%") => (n == null || Number.isNaN(n) ? "-" : `${n >= 0 ? "+" : ""}${fmt(n, d)}${s}`);
    const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

    const state = {
      code: BUNDLE.funds[0].code,
      tf: 999,
      tab: "attr",
      hoverIdx: -1,
    };

    function tok() {
      const cs = getComputedStyle(document.documentElement);
      const g = (k, fb) => cs.getPropertyValue(k).trim() || fb;
      return {
        card: g("--card", "#ffffff"),
        border: g("--border", "#cbd5e1"),
        cardBorder: g("--card-border", "#e2e8f0"),
        fg: g("--fg", "#0f172a"),
        muted: g("--muted", "#64748b"),
        primary: g("--primary", "#1d4ed8"),
        success: g("--success", "#047857"),
        warning: g("--warning", "#d97706"),
        error: g("--error", "#be123c"),
        c1: g("--c1", "#1d4ed8"),
        c2: g("--c2", "#d97706"),
        c3: g("--c3", "#047857"),
        c4: g("--c4", "#64748b"),
      };
    }

    function zoneCol(sc) {
      if (sc >= 75) return "var(--success)";
      if (sc >= 58) return "var(--primary)";
      if (sc >= 40) return "var(--muted)";
      if (sc >= 24) return "var(--warning)";
      return "var(--error)";
    }

    function zoneLbl(sc) {
      if (sc >= 75) return "โซนน่าซื้อมาก (Strong Buy)";
      if (sc >= 58) return "โซนทยอยสะสม (Accumulate)";
      if (sc >= 40) return "โซนกลาง (Neutral / Wait)";
      if (sc >= 24) return "โซนเริ่มแพง (Caution)";
      return "โซนแบ่งขายทำกำไร (Take Profit)";
    }

    const curMeta = () => BUNDLE.funds.find((f) => f.code === state.code) || BUNDLE.funds[0];
    const curData = () => BUNDLE.by_code[state.code];
    const filtSeries = () => {
      const ser = curData().series || [];
      return state.tf >= ser.length ? ser : ser.slice(-state.tf);
    };

    function setupCanvas(canvas) {
      const rect = canvas.getBoundingClientRect();
      const dpr = Math.max(1, window.devicePixelRatio || 1);
      const w = Math.max(240, rect.width || canvas.parentElement.clientWidth || 320);
      const h = Math.max(160, rect.height || canvas.parentElement.clientHeight || 240);
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
      const ctx = canvas.getContext("2d");
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      return { ctx, w, h };
    }

    function syncThemeBtn() {
      const isDark = document.documentElement.dataset.theme === "dark";
      $("themeBtn").textContent = isDark ? "Light Mode" : "Dark Mode";
    }

    function renderFundTabs() {
      const box = $("fundTabs");
      box.innerHTML = BUNDLE.funds
        .map((f) => `<button type="button" data-code="${esc(f.code)}" class="fund-tab ${f.code === state.code ? "active" : ""}">${esc(f.code)}</button>`)
        .join("");
      box.querySelectorAll(".fund-tab").forEach((b) => {
        b.addEventListener("click", () => {
          state.code = b.dataset.code;
          state.hoverIdx = -1;
          resetSliders();
          renderAll();
        });
      });
    }

    function renderKpis() {
      const meta = curMeta();
      const d = curData();
      const a = d.attribution;
      const z = d.zone;
      const clk =
        meta.valuation_style === "luxembourg_cet"
          ? "Luxembourg ~16:00 CET"
          : meta.valuation_style === "asia_close"
          ? "Asia Close (~15:00 BKK)"
          : "US Close 16:00 ET";
      $("subTitle").textContent = `${meta.name_th} (${meta.amc}) · Master: ${meta.master_name} · Clock: ${clk} · Holdings ณ ${meta.holdings_as_of}`;

      $("kOffDate").textContent = a.official_date;
      $("kOffVal").textContent = `${fmt(a.official_nav, 4)} ฿`;
      $("kOffSub").textContent = `AUM ฿${((d.aum_thb || 0) / 1e9).toFixed(2)}B · Official Score ${fmt(z.official_score, 1)}/100`;

      $("kEstDate").textContent = `${a.layer2_date} (T+${a.unannounced_days})`;
      $("kEstVal").textContent = `${fmt(a.layer2_nav, 4)} ฿`;
      const col = a.total_unannounced_return_pct >= 0 ? "var(--success)" : "var(--error)";
      $("kEstSub").innerHTML = `<span style="color:${col};font-weight:700">${fmtS(a.total_unannounced_return_pct, 2)} (${fmtS(a.total_unannounced_diff_thb, 4, " ฿")})</span> · 95% CI [${fmt(a.layer2_lower_ci, 2)}, ${fmt(a.layer2_upper_ci, 2)}]`;

      const zc = zoneCol(z.score);
      $("kZoneTag").textContent = z.label_en;
      $("kZoneTag").style.color = zc;
      $("kZoneTag").style.borderColor = zc;
      $("kScore").textContent = fmt(z.score, 1);
      $("kScore").style.color = zc;
      $("kScoreFill").style.width = `${Math.max(4, Math.min(100, z.score))}%`;
      $("kScoreFill").style.background = zc;
      $("kScoreSub").textContent = `${z.label_th} · RSI ${fmt(z.rsi_14, 1)} · Z ${fmtS(z.zscore_60, 2, "σ")}`;

      $("kDd").textContent = `DD ${fmt(z.drawdown_from_52w_high_pct, 2)}% (P${Math.round(z.percentile_1y)})`;
      $("kLadder").innerHTML = [
        ["Deep Value", z.deep_value_price, "var(--success)"],
        ["Buy Zone", `${fmt(z.buy_zone_low, 2)} – ${fmt(z.buy_zone_high, 2)}`, "var(--primary)"],
        ["Fair (EMA50)", z.fair_value_price, "var(--fg)"],
        ["Take Profit", z.take_profit_price, "var(--error)"],
      ]
        .map(([lbl, val, c]) => `<div class="ladder-row"><span style="color:var(--muted)">${lbl}</span><span class="mono" style="color:${c};font-weight:700">${typeof val === "number" ? fmt(val, 4) : val}</span></div>`)
        .join("");

      $("reasonsGrid").innerHTML = (z.reasons_th || [])
        .map((r) => `<div class="reason-item"><span style="color:var(--primary);font-weight:700">•</span><span>${esc(r)}</span></div>`)
        .join("");

      const bkkTxt = BUNDLE.generated_at_bkk || BUNDLE.generated_at_utc || "-";
      $("snapBkk").textContent = bkkTxt;
      if ($("mSnap")) $("mSnap").textContent = bkkTxt;
      $("footInfo").textContent = `FIF Pre-NAV Nowcast Portable Dashboard · อัปเดตล่าสุด: ${bkkTxt} (${BUNDLE.generated_at_utc}) · รอบอัตโนมัติ จ.–ศ. 09:30 / 14:30 / 15:00 น. · แหล่งข้อมูล: Finnomena API & Yahoo Finance`;
    }

    function renderAttr() {
      const d = curData();
      const a = d.attribution;
      $("valNote").textContent = a.valuation_note_th || "";
      $("wfBox").innerHTML = (a.waterfall_steps || [])
        .map((s) => {
          const tone = s.kind === "positive" ? "var(--success)" : s.kind === "negative" ? "var(--error)" : s.kind === "total" ? "var(--warning)" : "var(--primary)";
          const deltaTxt = s.kind === "base" ? "-" : `${fmtS(s.delta_pct, 2)} (${fmtS(s.delta_thb, 4, " ฿")})`;
          return `<div class="wf-row"><div style="min-width:0"><div style="font-weight:600;font-size:12px">${esc(s.label)}</div><div style="font-size:12px;color:var(--muted)">${esc(s.sublabel)}</div></div><div class="mono" style="text-align:right;flex-shrink:0"><div style="font-weight:700;font-size:12px">${fmt(s.value_nav, 4)} ฿</div><div style="font-size:12px;font-weight:600;color:${tone}">${deltaTxt}</div></div></div>`;
        })
        .join("");

      $("hBody").innerHTML = (d.holdings_attribution || [])
        .map((h) => {
          const rc = h.usd_return_pct >= 0 ? "var(--success)" : "var(--error)";
          return `<tr><td class="mono" style="font-weight:700">${esc(h.symbol)}${h.is_proxy ? ' <span style="color:var(--primary)">[Proxy]</span>' : ""}</td><td>${esc(h.name)}</td><td style="color:var(--muted)">${esc(h.region)} (${esc(h.currency)})</td><td class="right mono">${fmt(h.weight_pct, 1)}%</td><td class="right mono">${fmt(h.price_start, 2)}</td><td class="right mono">${fmt(h.price_latest, 2)}</td><td class="right mono" style="color:${rc};font-weight:600">${fmtS(h.usd_return_pct, 2)}</td><td class="right mono" style="color:${rc};font-weight:600">${fmtS(h.contribution_bps, 2, " bps")}</td></tr>`;
        })
        .join("");
    }

    function updateSim() {
      const d = curData();
      const a = d.attribution;
      const z = d.zone;
      const acc = d.accuracy;

      const us = parseFloat($("sUs").value) || 0;
      const as = parseFloat($("sAs").value) || 0;
      const eu = parseFloat($("sEu").value) || 0;
      const fx = parseFloat($("sFx").value) || 0;
      $("sUsLbl").textContent = fmtS(us, 2);
      $("sAsLbl").textContent = fmtS(as, 2);
      $("sEuLbl").textContent = fmtS(eu, 2);
      $("sFxLbl").textContent = fmtS(fx, 2);

      let simNav = a.layer2_nav;
      let simScore = z.score;
      if (us !== 0 || as !== 0 || eu !== 0 || fx !== 0) {
        const eqShock = (d.holdings_attribution || []).reduce((sum, h) => {
          const r = h.region === "Asia" ? as : h.region === "EU" ? eu : us;
          return sum + (h.weight_pct / 100) * r;
        }, 0);
        const netRetPct = eqShock * (acc.beta_master || 1.0) + fx * (acc.beta_fx || 0.2);
        simNav = a.layer2_nav * (1 + netRetPct / 100);
        const shockVsBasePct = (simNav / a.layer2_nav - 1) * 100;
        simScore = Math.max(0, Math.min(100, z.score - shockVsBasePct * 4.2));
      }
      const chgOff = (simNav / a.official_nav - 1) * 100;
      const nc = chgOff >= 0 ? "var(--success)" : "var(--error)";
      $("sOutNav").innerHTML = `${fmt(simNav, 4)} ฿ <span style="font-size:12px;color:${nc}">(${fmtS(chgOff, 2)} vs Official)</span>`;
      $("sOutScore").innerHTML = `<span style="color:${zoneCol(simScore)}">${fmt(simScore, 1)} / 100</span> <span style="font-size:12px;color:var(--muted);font-family:sans-serif">· ${zoneLbl(simScore)}</span>`;
    }

    function resetSliders() {
      $("sUs").value = "0";
      $("sAs").value = "0";
      $("sEu").value = "0";
      $("sFx").value = "0";
    }

    function renderBt() {
      const bt = curData().backtest;
      if (!bt || !bt.strategies) return;
      const lag = bt.params?.nav_lag_days ?? 2;
      $("btBanner").innerHTML = `<strong>ผล Backtest ย้อนหลัง (${esc(bt.start_date)} → ${esc(bt.end_date)}, ${bt.trading_days} วันทำการ, NAV Lag T+${lag}):</strong> Pre-NAV Tactical สร้างส่วนต่างผลตอบแทน <span class="mono" style="font-weight:700;color:var(--success)">${fmtS(bt.pre_nav_vs_delayed_return_diff_pct, 2)}</span> และประหยัดต้นทุน <span class="mono" style="font-weight:700;color:var(--primary)">${fmt(bt.pre_nav_vs_delayed_cost_savings_bps, 1)} bps</span> เทียบกับการรอ NAV ทางการ T+${lag} (เทียบ DCA: <span class="mono" style="font-weight:700;color:var(--success)">+${fmt(bt.pre_nav_vs_dca_cost_savings_bps, 1)} bps</span>)`;
      $("btBody").innerHTML = bt.strategies
        .map((s) => {
          const rc = s.return_on_invested_pct >= 0 ? "var(--success)" : "var(--error)";
          return `<tr><td style="font-weight:700">${esc(s.name_th)}</td><td class="right mono">${fmt(s.total_invested_thb, 0)}</td><td class="right mono" style="font-weight:700">${fmt(s.final_value_thb, 0)}</td><td class="right mono" style="font-weight:700;color:${rc}">${fmtS(s.return_on_invested_pct, 2)}</td><td class="right mono">${fmtS(s.cagr_pct, 2)}</td><td class="right mono">${fmt(s.avg_cost_thb, 4)}</td><td class="right mono" style="color:var(--error)">${fmt(s.max_drawdown_pct, 2)}%</td><td class="right mono">${fmt(s.sharpe_ratio, 2)}</td><td class="right mono">${s.num_trades}</td></tr>`;
        })
        .join("");
    }

    function renderHealthBadge() {
      const acc = curData().accuracy || {};
      const st = acc.model_health_status || "healthy";
      const lbl = acc.model_health_label_th || "แม่นยำปกติ";
      const note = acc.model_health_note_th || "";
      const badge = $("healthBadge");
      if (badge) {
        badge.className = `health-pill health-${st}`;
        badge.textContent = (st === "healthy" ? "✓ " : "⚠ ") + lbl;
        badge.title = note;
      }
    }

    const GAP_LAYERS = [
      { lbl: "Official (ประกาศแล้ว)", bg: "rgba(37,99,235,0.12)", fg: "var(--primary)" },
      { lbl: "Layer 1 (กองทุนหลัก+FX)", bg: "rgba(100,116,139,0.14)", fg: "var(--fg)" },
      { lbl: "Layer 2 (Top Holdings)", bg: "rgba(217,119,6,0.14)", fg: "var(--warning)" },
      { lbl: "Layer 2+ (Overnight Futures)", bg: "rgba(217,119,6,0.22)", fg: "var(--warning)" },
    ];

    function renderGapTable() {
      const d = curData();
      const a = d.attribution;
      const ser = d.series || [];
      let lastOffIdx = -1;
      for (let i = ser.length - 1; i >= 0; i--) {
        if (ser[i][1] != null) { lastOffIdx = i; break; }
      }
      if (lastOffIdx < 0) lastOffIdx = Math.max(0, ser.length - 1);
      const rows = ser.slice(lastOffIdx);
      const baseNav = a.official_nav || (rows[0] ? rows[0][2] : 1);
      $("gapSub").textContent = a.unannounced_days > 0
        ? `รอประกาศ ${a.unannounced_days} วันทำการ (${a.official_date} → ${a.layer2_date})`
        : `อัปเดตถึงวันประกาศล่าสุด (${a.official_date})`;
      $("gapBody").innerHTML = rows.map((p, idx) => {
        const isLast = idx === rows.length - 1 && p[1] == null;
        const prev = idx > 0 ? rows[idx - 1] : (lastOffIdx > 0 ? ser[lastOffIdx - 1] : null);
        const dayRet = p[6] != null ? p[6] : (prev && prev[2] > 0 ? (p[2] / prev[2] - 1) * 100 : null);
        const dayThb = prev ? (p[2] - prev[2]) : null;
        const cumPct = baseNav > 0 ? (p[2] / baseNav - 1) * 100 : 0;
        const cumThb = p[2] - baseNav;
        const dc = dayRet == null ? "var(--muted)" : dayRet >= 0 ? "var(--success)" : "var(--error)";
        const cc = cumPct >= 0 ? "var(--success)" : "var(--error)";
        const lm = GAP_LAYERS[p[5]] || GAP_LAYERS[2];
        const dayTxt = idx === 0
          ? (dayRet != null ? `<span style="color:${dc}">${fmtS(dayRet, 2)}</span>` : "-")
          : `<span style="color:${dc};font-weight:700">${fmtS(dayRet, 2)}</span> <span style="color:var(--muted)">(${fmtS(dayThb, 4, " ฿")})</span>`;
        const cumTxt = idx === 0
          ? `<span style="color:var(--muted)">ฐานเปรียบเทียบ (T+0)</span>`
          : `<span style="color:${cc};font-weight:700">${fmtS(cumPct, 2)}</span> <span style="color:var(--muted)">(${fmtS(cumThb, 4, " ฿")})</span>`;
        const ciTxt = (p[1] == null && p[3] != null)
          ? `${fmt(p[3], 2)}–${fmt(p[4], 2)}` + (p[13] != null ? ` <span style="color:var(--muted)">· FX ${fmt(p[13], 2)}</span>` : "")
          : (p[13] != null ? `<span style="color:var(--muted)">FX ${fmt(p[13], 2)}</span>` : "-");
        return `<tr${isLast ? ' style="background:rgba(217,119,6,0.08)"' : ""}><td class="mono" style="font-weight:${isLast ? 700 : 600}">${esc(p[0])}</td><td><span class="pill" style="background:${lm.bg};color:${lm.fg};border-color:transparent">${esc(lm.lbl)}</span></td><td class="right mono" style="font-weight:${isLast ? 700 : 600}">${fmt(p[2], 4)}</td><td class="right mono">${dayTxt}</td><td class="right mono">${cumTxt}</td><td class="right mono">${ciTxt}</td></tr>`;
      }).join("");
    }

    function renderAcc() {
      const meta = curMeta();
      const acc = curData().accuracy;
      const st = acc.model_health_status || "healthy";
      const lbl = acc.model_health_label_th || "แม่นยำปกติ";
      const hb = $("accHealthBanner");
      if (hb) {
        hb.innerHTML = `<div><strong>Model Health &amp; Drift Monitor:</strong> <span class="health-pill health-${st}">${esc((st === "healthy" ? "✓ " : "⚠ ") + lbl)}</span> <span style="margin-left:6px;color:var(--muted)">${esc(acc.model_health_note_th || "")}</span></div><div class="mono" style="font-size:12px;color:var(--muted)">Holdings ณ ${esc(meta.holdings_as_of)}</div>`;
      }
      const cards = [
        ["Layer 1 Out-of-Sample R²", fmt(acc.layer1_r2, 4), `MAE ${fmt(acc.layer1_mae_pct, 3)}% · ${acc.sample_days} วัน`],
        ["Directional Accuracy", `${fmt(acc.layer1_directional_acc_pct, 1)}%`, `RMSE ${fmt(acc.layer1_rmse_pct, 3)}%`],
        ["Implied FX Hedge", `${fmt(acc.implied_fx_hedge_pct, 1)}%`, `β Master ${fmt(acc.beta_master, 3)} · β FX ${fmt(acc.beta_fx, 3)}`],
        ["Layer 2 Multi-Day Corr (5D)", fmt(acc.layer2_5d_corr, 4), `1D R² ${fmt(acc.layer2_1d_r2, 4)} · Alpha ${fmt(acc.alpha_daily_bps, 2)} bps`],
      ];
      $("accStats").innerHTML = cards
        .map(([l, v, s]) => `<div class="stat-box"><div style="font-size:12px;color:var(--muted)">${l}</div><div class="mono" style="font-size:18px;font-weight:700;margin-top:4px">${v}</div><div style="font-size:12px;color:var(--muted);margin-top:2px">${s}</div></div>`)
        .join("");
      $("accBody").innerHTML = (acc.recent_validation_rows || [])
        .map((r) => {
          const ec = Math.abs(r.error_pct) < 0.25 ? "var(--success)" : "var(--warning)";
          return `<tr><td class="mono">${esc(r.date)}</td><td class="right mono">${fmt(r.actual_nav, 4)}</td><td class="right mono">${fmt(r.pred_nav, 4)}</td><td class="right mono">${fmtS(r.actual_ret_pct, 3)}</td><td class="right mono">${fmtS(r.pred_ret_pct, 3)}</td><td class="right mono" style="font-weight:700;color:${ec}">${fmtS(r.error_pct, 3)}</td></tr>`;
        })
        .join("");
    }

    const TH_MO = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."];
    function fmtThaiShort(iso) {
      const m = parseInt(iso.slice(5, 7), 10) - 1;
      const d = parseInt(iso.slice(8, 10), 10);
      return `${d} ${TH_MO[m] || iso.slice(5, 7)}`;
    }

    function drawMain() {
      const T = tok();
      const d = curData();
      const z = d.zone;
      const pts = filtSeries();
      if (!pts.length) return;
      const { ctx, w, h } = setupCanvas($("cMain"));
      const pad = { l: 58, r: 30, t: 22, b: 30 };
      const cw = w - pad.l - pad.r;
      const ch = h - pad.t - pad.b;

      const isDetailed = pts.length <= 15;
      const showEma = $("tEma50").checked && pts.length > 15;
      const showBb = $("tBb").checked && pts.length > 15;
      const showZone = $("tZone").checked;

      const vals = [];
      pts.forEach((p) => {
        if (p[1] != null) vals.push(p[1]);
        if (p[2] != null) vals.push(p[2]);
        if (p[3] != null) vals.push(p[3]);
        if (p[4] != null) vals.push(p[4]);
        if (showBb && p[10] != null) vals.push(p[10], p[11]);
        if (showEma && p[9] != null) vals.push(p[9]);
      });

      let minV = Math.min(...vals);
      let maxV = Math.max(...vals);
      const sp = maxV - minV || 0.01;
      minV -= sp * 0.08;
      maxV += sp * 0.11;
      const yDec = sp < 0.8 ? 3 : 2;
      const xOf = (i) => pad.l + (i / Math.max(1, pts.length - 1)) * cw;
      const yOf = (v) => pad.t + ((maxV - v) / (maxV - minV)) * ch;

      ctx.clearRect(0, 0, w, h);

      if (showZone) {
        const yBt = Math.max(pad.t, yOf(z.buy_zone_high));
        const yBb = Math.min(pad.t + ch, yOf(z.buy_zone_low));
        if (yBb > yBt && yBt < pad.t + ch && yBb > pad.t) {
          ctx.save(); ctx.globalAlpha = 0.1; ctx.fillStyle = T.success;
          ctx.fillRect(pad.l, yBt, cw, yBb - yBt); ctx.restore();
        }
        const yTb = Math.min(pad.t + ch, yOf(z.take_profit_price));
        if (yTb > pad.t) {
          ctx.save(); ctx.globalAlpha = 0.08; ctx.fillStyle = T.error;
          ctx.fillRect(pad.l, pad.t, cw, yTb - pad.t); ctx.restore();
        }
      }

      ctx.strokeStyle = T.cardBorder;
      ctx.lineWidth = 1;
      ctx.fillStyle = T.muted;
      ctx.font = "12px ui-monospace, monospace";
      ctx.textAlign = "right";
      for (let g = 0; g <= 4; g++) {
        const v = minV + ((maxV - minV) * g) / 4;
        const y = yOf(v);
        ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(w - pad.r, y); ctx.stroke();
        ctx.fillText(v.toFixed(yDec), pad.l - 6, y + 4);
      }

      ctx.font = isDetailed ? "11px sans-serif" : "12px ui-monospace, monospace";
      if (isDetailed) {
        const stepX = cw < 420 && pts.length > 8 ? 2 : 1;
        pts.forEach((p, idx) => {
          if (idx === 0 || idx === pts.length - 1 || idx % stepX === 0) {
            ctx.textAlign = idx === 0 ? "left" : idx === pts.length - 1 ? "right" : "center";
            ctx.fillText(fmtThaiShort(p[0]), xOf(idx), h - 8);
          }
        });
      } else {
        const xTicks = Math.min(5, pts.length);
        for (let k = 0; k < xTicks; k++) {
          const idx = Math.floor((k * (pts.length - 1)) / Math.max(1, xTicks - 1));
          ctx.textAlign = k === 0 ? "left" : k === xTicks - 1 ? "right" : "center";
          ctx.fillText(pts.length <= 35 ? fmtThaiShort(pts[idx][0]) : pts[idx][0].slice(2), xOf(idx), h - 8);
        }
      }

      if (showBb) {
        ctx.beginPath();
        pts.forEach((p, i) => (i === 0 ? ctx.moveTo(xOf(i), yOf(p[10])) : ctx.lineTo(xOf(i), yOf(p[10]))));
        for (let i = pts.length - 1; i >= 0; i--) ctx.lineTo(xOf(i), yOf(pts[i][11]));
        ctx.closePath();
        ctx.save(); ctx.globalAlpha = 0.12; ctx.fillStyle = T.muted; ctx.fill(); ctx.restore();
      }

      if (showEma) {
        ctx.beginPath();
        pts.forEach((p, i) => (i === 0 ? ctx.moveTo(xOf(i), yOf(p[9])) : ctx.lineTo(xOf(i), yOf(p[9]))));
        ctx.strokeStyle = T.muted; ctx.lineWidth = 1.4; ctx.setLineDash([4, 3]); ctx.stroke(); ctx.setLineDash([]);
      }

      let lastOff = -1;
      ctx.beginPath();
      let started = false;
      pts.forEach((p, i) => {
        if (p[1] != null) {
          lastOff = i;
          if (!started) { ctx.moveTo(xOf(i), yOf(p[1])); started = true; }
          else ctx.lineTo(xOf(i), yOf(p[1]));
        }
      });
      ctx.strokeStyle = T.primary; ctx.lineWidth = 2.4; ctx.stroke();

      if (lastOff >= 0 && lastOff < pts.length - 1) {
        ctx.beginPath();
        for (let i = lastOff; i < pts.length; i++) {
          const yUp = yOf(pts[i][4] ?? pts[i][2]);
          i === lastOff ? ctx.moveTo(xOf(i), yUp) : ctx.lineTo(xOf(i), yUp);
        }
        for (let i = pts.length - 1; i >= lastOff; i--) ctx.lineTo(xOf(i), yOf(pts[i][3] ?? pts[i][2]));
        ctx.closePath();
        ctx.save(); ctx.globalAlpha = 0.22; ctx.fillStyle = T.warning; ctx.fill(); ctx.restore();

        ctx.beginPath(); ctx.setLineDash([5, 4]);
        for (let i = lastOff; i < pts.length; i++) i === lastOff ? ctx.moveTo(xOf(i), yOf(pts[i][2])) : ctx.lineTo(xOf(i), yOf(pts[i][2]));
        ctx.strokeStyle = T.warning; ctx.lineWidth = 2.5; ctx.stroke(); ctx.setLineDash([]);
      }

      if (isDetailed) {
        const lblStep = cw < 420 && pts.length > 8 ? 2 : 1;
        pts.forEach((p, idx) => {
          const cx = xOf(idx), cy = yOf(p[2]);
          const isEst = p[1] == null;
          ctx.beginPath();
          ctx.arc(cx, cy, isEst ? 4.5 : 3.8, 0, Math.PI * 2);
          ctx.fillStyle = isEst ? T.warning : T.primary;
          ctx.fill();
          ctx.strokeStyle = T.card; ctx.lineWidth = 1.5; ctx.stroke();

          if (idx === 0 || idx === pts.length - 1 || idx % lblStep === 0) {
            ctx.fillStyle = isEst ? T.warning : T.fg;
            ctx.font = "600 10px ui-monospace, monospace";
            ctx.textAlign = idx === 0 ? "left" : idx === pts.length - 1 ? "right" : "center";
            const ty = cy - 9 < pad.t + 10 ? cy + 16 : cy - 8;
            ctx.fillText(p[2].toFixed(yDec === 3 ? 3 : 2), cx, ty);
          }
        });
      } else if (lastOff >= 0 && lastOff < pts.length - 1) {
        pts.slice(lastOff).forEach((p, k) => {
          const idx = lastOff + k;
          ctx.beginPath();
          ctx.arc(xOf(idx), yOf(p[2]), k === 0 ? 4 : 4.5, 0, Math.PI * 2);
          ctx.fillStyle = k === 0 ? T.primary : T.warning;
          ctx.fill();
          ctx.strokeStyle = T.card; ctx.lineWidth = 1.5; ctx.stroke();
        });
      }

      if (state.hoverIdx >= 0 && state.hoverIdx < pts.length) {
        const i = state.hoverIdx;
        const p = pts[i];
        const hx = xOf(i), hy = yOf(p[2]);
        ctx.strokeStyle = T.muted; ctx.setLineDash([3, 3]);
        ctx.beginPath(); ctx.moveTo(hx, pad.t); ctx.lineTo(hx, pad.t + ch); ctx.stroke();
        ctx.setLineDash([]);
        ctx.beginPath(); ctx.arc(hx, hy, 5, 0, Math.PI * 2);
        ctx.fillStyle = p[1] != null ? T.primary : T.warning; ctx.fill();
        ctx.strokeStyle = T.card; ctx.lineWidth = 2; ctx.stroke();
      }
    }

    function drawBt() {
      if (state.tab !== "bt") return;
      const bt = curData().backtest;
      if (!bt || !bt.strategies || !bt.strategies.length) return;
      const T = tok();
      const { ctx, w, h } = setupCanvas($("cBt"));
      const pad = { l: 68, r: 38, t: 22, b: 28 };
      const cw = w - pad.l - pad.r;
      const ch = h - pad.t - pad.b;
      const cmap = { pre_nav: T.c1, delayed_official: T.c2, dca: T.c3, buy_hold: T.c4 };

      const allV = [];
      bt.strategies.forEach((s) => s.equity_curve.forEach((pt) => allV.push(pt[1])));
      let minV = Math.min(...allV), maxV = Math.max(...allV);
      const sp = maxV - minV || 1;
      minV -= sp * 0.04; maxV += sp * 0.04;

      const curve0 = bt.strategies[0].equity_curve;
      const n = curve0.length;
      const xOf = (i) => pad.l + (i / Math.max(1, n - 1)) * cw;
      const yOf = (v) => pad.t + ((maxV - v) / (maxV - minV)) * ch;

      ctx.clearRect(0, 0, w, h);
      ctx.strokeStyle = T.cardBorder; ctx.fillStyle = T.muted;
      ctx.font = "12px ui-monospace, monospace"; ctx.textAlign = "right";
      for (let g = 0; g <= 4; g++) {
        const v = minV + ((maxV - minV) * g) / 4;
        const y = yOf(v);
        ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(w - pad.r, y); ctx.stroke();
        ctx.fillText(Math.round(v).toLocaleString("en-US"), pad.l - 6, y + 4);
      }
      for (let k = 0; k < 5; k++) {
        const idx = Math.floor((k * (n - 1)) / 4);
        ctx.textAlign = k === 0 ? "left" : k === 4 ? "right" : "center";
        ctx.fillText(curve0[idx][0].slice(2), xOf(idx), h - 8);
      }
      bt.strategies.forEach((s) => {
        ctx.beginPath();
        s.equity_curve.forEach((pt, i) => (i === 0 ? ctx.moveTo(xOf(i), yOf(pt[1])) : ctx.lineTo(xOf(i), yOf(pt[1]))));
        ctx.strokeStyle = cmap[s.key] || T.fg;
        ctx.lineWidth = s.key === "pre_nav" ? 2.5 : 1.8;
        ctx.stroke();
      });
      let lx = pad.l + 8;
      bt.strategies.forEach((s) => {
        const lbl = s.key === "pre_nav" ? "Pre-NAV" : s.key === "delayed_official" ? "Delayed" : s.key === "dca" ? "DCA" : "B&H";
        ctx.fillStyle = cmap[s.key] || T.fg; ctx.fillRect(lx, pad.t - 10, 12, 4);
        ctx.fillStyle = T.fg; ctx.textAlign = "left"; ctx.font = "12px sans-serif";
        ctx.fillText(lbl, lx + 16, pad.t - 4);
        lx += ctx.measureText(lbl).width + 28;
      });
    }

    function drawSc() {
      if (state.tab !== "acc") return;
      const pts = curData().accuracy?.scatter_points || [];
      if (!pts.length) return;
      const T = tok();
      const { ctx, w, h } = setupCanvas($("cSc"));
      const pad = { l: 48, r: 22, t: 18, b: 32 };
      const cw = w - pad.l - pad.r;
      const ch = h - pad.t - pad.b;
      const absMax = Math.max(2.5, ...pts.map((p) => Math.max(Math.abs(p[0]), Math.abs(p[1]))));
      const lim = Math.ceil(absMax * 1.1);
      const xOf = (v) => pad.l + ((v + lim) / (2 * lim)) * cw;
      const yOf = (v) => pad.t + ((lim - v) / (2 * lim)) * ch;

      ctx.clearRect(0, 0, w, h);
      ctx.strokeStyle = T.border; ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(pad.l, yOf(0)); ctx.lineTo(w - pad.r, yOf(0));
      ctx.moveTo(xOf(0), pad.t); ctx.lineTo(xOf(0), pad.t + ch);
      ctx.stroke();

      ctx.beginPath(); ctx.setLineDash([4, 4]); ctx.strokeStyle = T.warning;
      ctx.moveTo(xOf(-lim), yOf(-lim)); ctx.lineTo(xOf(lim), yOf(lim)); ctx.stroke();
      ctx.setLineDash([]);

      pts.forEach((p) => {
        ctx.beginPath(); ctx.arc(xOf(p[0]), yOf(p[1]), 4, 0, Math.PI * 2);
        ctx.fillStyle = T.primary; ctx.fill();
      });

      ctx.fillStyle = T.muted; ctx.font = "12px ui-monospace, monospace"; ctx.textAlign = "right";
      ctx.fillText(`${lim}%`, pad.l - 6, pad.t + 10);
      ctx.fillText(`-${lim}%`, pad.l - 6, pad.t + ch);
      ctx.textAlign = "center";
      ctx.fillText("Actual Daily Return % vs Predicted %", pad.l + cw / 2, h - 8);
    }

    function drawAll() { drawMain(); drawBt(); drawSc(); }

    function renderAll() {
      syncThemeBtn();
      renderFundTabs();
      renderKpis();
      renderAttr();
      updateSim();
      renderGapTable();
      renderHealthBadge();
      renderBt();
      renderAcc();
      requestAnimationFrame(drawAll);
    }

    const cMain = $("cMain"), tip = $("tipMain");
    const layerNames = ["Official NAV", "Layer 1 (Master+FX)", "Layer 2 (Holdings)", "Layer 2+ (Futures)"];
    function showTipAtClientX(clientX) {
      const pts = filtSeries();
      if (!pts.length) return;
      const rect = cMain.getBoundingClientRect();
      const x = clientX - rect.left;
      const ratio = Math.max(0, Math.min(1, (x - 56) / Math.max(1, rect.width - 94)));
      const idx = Math.round(ratio * (pts.length - 1));
      state.hoverIdx = idx;
      drawMain();
      const p = pts[idx];
      tip.classList.remove("hidden");
      tip.innerHTML = `<div class="mono" style="font-weight:700;margin-bottom:3px">${esc(p[0])} (${layerNames[p[5]] || "Est"})</div><div>NAV: <strong class="mono">${fmt(p[2], 4)} ฿</strong> ${p[6] != null ? `(${fmtS(p[6], 2)})` : ""}</div>${p[1] == null && p[3] != null ? `<div style="color:var(--warning)">95% CI: ${fmt(p[3], 2)} – ${fmt(p[4], 2)}</div>` : ""}${p[13] != null ? `<div>FX USD/THB: <span class="mono">${fmt(p[13], 2)}</span></div>` : ""}<div>DD: <span class="mono">${p[7] != null ? p[7].toFixed(1) + "%" : "-"}</span> · RSI: <span class="mono">${p[8] != null ? p[8].toFixed(1) : "-"}</span></div><div>Zone Score: <strong class="mono">${p[12] != null ? p[12].toFixed(1) : "-"}/100</strong></div>`;
      const leftPos = x + 16 + 205 > rect.width ? x - 215 : x + 16;
      tip.style.left = `${Math.max(8, leftPos)}px`;
      tip.style.top = "12px";
    }
    cMain.addEventListener("mousemove", (e) => showTipAtClientX(e.clientX));
    cMain.addEventListener("touchstart", (e) => {
      if (e.touches && e.touches[0]) showTipAtClientX(e.touches[0].clientX);
    }, { passive: true });
    cMain.addEventListener("touchmove", (e) => {
      if (e.touches && e.touches[0]) showTipAtClientX(e.touches[0].clientX);
    }, { passive: true });
    cMain.addEventListener("mouseleave", () => {
      state.hoverIdx = -1;
      tip.classList.add("hidden");
      drawMain();
    });

    $("tfBtns").querySelectorAll("button").forEach((b) => {
      b.addEventListener("click", () => {
        state.tf = parseInt(b.dataset.tf, 10);
        state.hoverIdx = -1;
        tip.classList.add("hidden");
        $("tfBtns").querySelectorAll("button").forEach((x) => x.classList.toggle("active", x === b));
        drawMain();
      });
    });
    ["tEma50", "tBb", "tZone"].forEach((id) => $(id).addEventListener("change", drawMain));

    document.querySelectorAll(".panel-tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.tab = btn.dataset.panel;
        document.querySelectorAll(".panel-tab").forEach((x) => x.classList.toggle("active", x === btn));
        document.querySelectorAll(".panel-body").forEach((p) => p.classList.toggle("hidden", p.id !== `panel-${state.tab}`));
        requestAnimationFrame(drawAll);
      });
    });

    ["sUs", "sAs", "sEu", "sFx"].forEach((id) => $(id).addEventListener("input", updateSim));
    document.querySelectorAll(".sim-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        $("sUs").value = btn.dataset.us;
        $("sAs").value = btn.dataset.as;
        $("sEu").value = btn.dataset.eu;
        $("sFx").value = btn.dataset.fx;
        updateSim();
      });
    });

    $("themeBtn").addEventListener("click", () => {
      const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
      document.documentElement.dataset.theme = next;
      try { localStorage.setItem("fif_theme", next); } catch (e) {}
      syncThemeBtn();
      drawAll();
    });

    const GH_REPO = BUNDLE.repo || "by-sai/fif-nav-nowcast";
    const WF_FILE = BUNDLE.workflow_file || "daily-pages.yml";
    const PAT_KEY = "fif_gh_pat";

    function fmtBkkIso(iso) {
      if (!iso) return "-";
      try {
        const dt = new Date(iso);
        const s = dt.toLocaleString("sv-SE", { timeZone: "Asia/Bangkok", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false });
        return s.slice(0, 16) + " น.";
      } catch (e) {
        return iso;
      }
    }

    function getPat() {
      try { return (localStorage.getItem(PAT_KEY) || "").trim(); } catch (e) { return ""; }
    }

    function syncPatUi() {
      const p = getPat();
      $("patStatus").textContent = p ? "สถานะ: บันทึก Token ไว้ในเบราว์เซอร์นี้แล้ว (พร้อมกดอัปเดต 1 คลิก)" : "สถานะ: ยังไม่ได้บันทึก Token";
    }

    async function fetchLatestRun(cacheBust = false) {
      const qs = cacheBust ? `?_t=${Date.now()}` : "";
      const url = `https://api.github.com/repos/${GH_REPO}/actions/workflows/${WF_FILE}/runs?per_page=1${cacheBust ? "&_t=" + Date.now() : ""}`;
      try {
        const hdrs = { Accept: "application/vnd.github+json" };
        const pat = getPat();
        if (pat && cacheBust) hdrs.Authorization = `Bearer ${pat}`;
        const res = await fetch(url, { headers: hdrs, cache: cacheBust ? "no-store" : "default" });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        const run = (data.workflow_runs || [])[0];
        if (!run) {
          $("mRunStatus").textContent = "ยังไม่มีประวัติรันบน Actions";
          return null;
        }
        const st = run.status === "completed" ? (run.conclusion === "success" ? "สำเร็จ ✓" : `ล้มเหลว (${run.conclusion})`) : `กำลังทำงาน (${run.status})...`;
        $("mRunStatus").textContent = `${st} · ${fmtBkkIso(run.updated_at || run.created_at)}`;
        $("mRunLink").href = run.html_url || `https://github.com/${GH_REPO}/actions/workflows/${WF_FILE}`;
        $("mRunLinkWrap").classList.remove("hidden");
        return run;
      } catch (err) {
        $("mRunStatus").textContent = `เช็กสถานะอัตโนมัติไม่สำเร็จ (${err.message})`;
        return null;
      }
    }

    function hardReloadPage() {
      try {
        if (window.location.protocol && window.location.protocol.startsWith("http")) {
          const u = new URL(window.location.href);
          u.searchParams.set("_ts", String(Date.now()));
          window.location.replace(u.toString());
          return;
        }
      } catch (e) {}
      window.location.reload();
    }

    $("updBtn").addEventListener("click", () => {
      syncPatUi();
      $("mActionMsg").textContent = "";
      $("updModal").classList.remove("hidden");
      if (typeof fetch === "function") fetchLatestRun(false);
    });
    $("btnCloseUpd").addEventListener("click", () => $("updModal").classList.add("hidden"));
    $("updModal").addEventListener("click", (e) => {
      if (e.target === $("updModal")) $("updModal").classList.add("hidden");
    });
    if (typeof document.addEventListener === "function") {
      document.addEventListener("keydown", (e) => {
        if (e.key === "Escape") $("updModal").classList.add("hidden");
      });
    }

    $("btnHardReload").addEventListener("click", hardReloadPage);

    $("btnSavePat").addEventListener("click", () => {
      const val = ($("patInput").value || "").trim();
      if (!val) {
        $("patStatus").textContent = "กรุณาวาง Token ก่อนกดบันทึก";
        return;
      }
      try { localStorage.setItem(PAT_KEY, val); } catch (e) {}
      $("patInput").value = "";
      syncPatUi();
      $("mActionMsg").style.color = "var(--success)";
      $("mActionMsg").textContent = "บันทึก Token เรียบร้อยแล้ว สามารถกดปุ่ม '⚡ บังคับอัปเดตทันที (1 คลิก)' ด้านบนได้เลย";
    });

    $("btnClearPat").addEventListener("click", () => {
      try { localStorage.removeItem(PAT_KEY); } catch (e) {}
      $("patInput").value = "";
      syncPatUi();
      $("mActionMsg").style.color = "var(--muted)";
      $("mActionMsg").textContent = "ล้าง Token จากเบราว์เซอร์นี้แล้ว";
    });

    $("btnDispatchNow").addEventListener("click", async () => {
      const pat = getPat();
      if (!pat) {
        $("patDetails").open = true;
        $("mActionMsg").style.color = "var(--warning)";
        $("mActionMsg").textContent = "ยังไม่มี Token ในเบราว์เซอร์นี้ — กดปุ่ม 'เปิดหน้า GitHub Actions' เพื่อสั่ง Run workflow ได้ทันที หรือวาง Fine-Grained Token ด้านล่างสำหรับโหมด 1 คลิก";
        return;
      }
      const btn = $("btnDispatchNow");
      btn.disabled = true;
      $("mActionMsg").style.color = "var(--primary)";
      $("mActionMsg").textContent = "กำลังส่งคำสั่งอัปเดตไปยัง GitHub Actions...";
      const triggerTimeMs = Date.now() - 10000;
      try {
        const res = await fetch(`https://api.github.com/repos/${GH_REPO}/actions/workflows/${WF_FILE}/dispatches`, {
          method: "POST",
          headers: {
            Accept: "application/vnd.github+json",
            Authorization: `Bearer ${pat}`,
            "Content-Type": "application/json",
          },
          body: JSON.stringify({ ref: "main" }),
        });
        if (res.status !== 204 && !res.ok) {
          throw new Error(`HTTP ${res.status} (ตรวจสิทธิ์ Actions: Read & write ของ Token)`);
        }
        $("mActionMsg").textContent = "ส่งคำสั่งสำเร็จแล้ว! กำลังรอ GitHub Actions ดึงราคาล่าสุดและ Deploy (ปกติ ~40–60 วินาที)...";
        await new Promise((r) => setTimeout(r, 4000));
        for (let attempt = 0; attempt < 24; attempt++) {
          const run = await fetchLatestRun(true);
          if (run && new Date(run.created_at).getTime() >= triggerTimeMs) {
            if (run.status === "completed") {
              if (run.conclusion === "success") {
                $("mActionMsg").style.color = "var(--success)";
                $("mActionMsg").textContent = "อัปเดตราคาและ Deploy สำเร็จ ✓ กำลังรีโหลดหน้าเว็บ...";
                setTimeout(hardReloadPage, 2000);
                return;
              }
              throw new Error(`Workflow จบด้วยสถานะ ${run.conclusion}`);
            }
          }
          await new Promise((r) => setTimeout(r, 8000));
        }
        $("mActionMsg").style.color = "var(--warning)";
        $("mActionMsg").textContent = "Actions ยังประมวลผลอยู่ — รอสักครู่แล้วกด '🔄 รีโหลดหน้าเว็บ (ล้างแคช)' เพื่อดูข้อมูลใหม่";
      } catch (err) {
        $("mActionMsg").style.color = "var(--error)";
        $("mActionMsg").textContent = `สั่งอัปเดตไม่สำเร็จ: ${err.message}`;
      } finally {
        btn.disabled = false;
      }
    });

    window.addEventListener("resize", drawAll);
    renderAll();
  })();
  </script>
</body>
</html>
"""


def render_static_html(out_path: Path, force_refresh: bool = False) -> Path:
    bundle = build_bundle(force_refresh=force_refresh)
    bundle_json = json.dumps(bundle, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    html = HTML_TEMPLATE.replace("__BUNDLE_JSON__", bundle_json)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html, encoding="utf-8")
    return out_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Build zero-dependency portable static FIF Pre-NAV Dashboard HTML")
    parser.add_argument("--output", default=str(PROJECT_DIR / "docs" / "index.html"))
    parser.add_argument("--refresh", action="store_true", help="Fetch latest prices from APIs instead of cache")
    args = parser.parse_args()
    out = Path(args.output)
    render_static_html(out, force_refresh=args.refresh)
    print(f"Built portable static dashboard: {out} ({out.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
