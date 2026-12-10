from __future__ import annotations

import argparse
import sys
from pathlib import Path

import uvicorn

from src.backtester import run_backtest
from src.data_fetcher import PROJECT_ROOT
from src.nowcast_engine import analyze_fund
from src.report_exporter import (
    DEFAULT_DRIVE_FOLDER_ID,
    export_csv,
    export_markdown_report,
    upload_to_drive,
)


def cmd_analyze(code: str, refresh: bool = False) -> None:
    res = analyze_fund(code, force_refresh=refresh)
    a = res.attribution
    z = res.zone
    acc = res.accuracy
    print(f"\n=== {res.fund.code} | {res.fund.name_th} ===")
    print(f"Master Fund : {res.fund.master_name} ({res.fund.master_yahoo})")
    print(f"Official NAV: {a.official_nav:.4f} THB  (as of {a.official_date})")
    print(f"Layer 1 Est : {a.layer1_nav:.4f} THB  (as of {a.layer1_date}, {a.layer1_return_pct:+.2f}%)")
    print(
        f"Layer 2 Live: {a.layer2_nav:.4f} THB  (as of {a.layer2_date}, total {a.total_unannounced_return_pct:+.2f}%, "
        f"95% CI [{a.layer2_lower_ci:.4f}, {a.layer2_upper_ci:.4f}])"
    )
    print(f"Zone Score  : {z.score:.1f}/100 -> {z.label_th} (vs Official Score {z.official_score:.1f})")
    print(
        f"Price Ladder: Deep <= {z.deep_value_price:.4f} | Buy {z.buy_zone_low:.4f}-{z.buy_zone_high:.4f} "
        f"| Fair {z.fair_value_price:.4f} | TP >= {z.take_profit_price:.4f}"
    )
    print(
        f"Accuracy L1 : R2={acc.layer1_r2:.4f} MAE={acc.layer1_mae_pct:.3f}% "
        f"DirAcc={acc.layer1_directional_acc_pct:.1f}% Implied Hedge={acc.implied_fx_hedge_pct:.1f}%"
    )
    print(
        f"Accuracy L2 : 1D R2={acc.layer2_1d_r2:.4f} MAE={acc.layer2_1d_mae_pct:.3f}% "
        f"| 5D Corr={acc.layer2_5d_corr:.4f}"
    )
    print("Reasons:")
    for r in z.reasons_th:
        print(f"  - {r}")


def cmd_backtest(code: str, years: float, lag: int, buy_threshold: float, fee: float, mode: str) -> None:
    res = analyze_fund(code)
    bt = run_backtest(
        res,
        years=years,
        nav_lag_days=lag,
        buy_score_threshold=buy_threshold,
        front_end_fee_pct=fee,
        mode=mode,  # type: ignore[arg-type]
    )
    print(f"\n=== Backtest: {bt.fund_code} ({bt.start_date} -> {bt.end_date}, lag T+{lag}, mode={mode}) ===")
    print(
        f"Pre-NAV vs Delayed Official: Cost Savings = {bt.pre_nav_vs_delayed_cost_savings_bps:+.1f} bps | "
        f"ROI Edge = {bt.pre_nav_vs_delayed_return_diff_pct:+.2f}%"
    )
    for s in bt.strategies:
        print(
            f"  {s.name_en:<28s} | Invested {s.total_invested_thb:>9,.0f} | Final {s.final_value_thb:>9,.0f} | "
            f"ROI {s.return_on_invested_pct:+6.2f}% | AvgCost {s.avg_cost_thb:.4f} | MaxDD {s.max_drawdown_pct:6.2f}% | Trades {s.num_trades}"
        )


def cmd_report(code: str, upload: bool = False, folder_id: str = DEFAULT_DRIVE_FOLDER_ID) -> None:
    res = analyze_fund(code)
    bt = run_backtest(res, years=2.0, nav_lag_days=res.fund.typical_nav_lag_days, front_end_fee_pct=0.0)
    safe_code = code.replace("/", "_")
    reports_dir = PROJECT_ROOT / "reports"
    md_path = export_markdown_report(res, bt, reports_dir / f"{safe_code}_report.md")
    csv_path = export_csv(res, reports_dir / f"{safe_code}_series.csv")
    print(f"Exported Markdown: {md_path}")
    print(f"Exported CSV     : {csv_path}")
    if upload:
        print(f"Uploading to Google Drive folder {folder_id}...")
        print(upload_to_drive(md_path, folder_id=folder_id))
        print(upload_to_drive(csv_path, folder_id=folder_id))


def main() -> int:
    parser = argparse.ArgumentParser(description="Thai FIF Pre-NAV Nowcasting & Buy/Sell Zone CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_an = sub.add_parser("analyze", help="Analyze Pre-NAV and Buy/Sell Zones")
    p_an.add_argument("code", nargs="?", default="B-INNOTECH")
    p_an.add_argument("--refresh", action="store_true")

    p_bt = sub.add_parser("backtest", help="Run Pre-NAV vs Delayed Official vs DCA backtest")
    p_bt.add_argument("code", nargs="?", default="B-INNOTECH")
    p_bt.add_argument("--years", type=float, default=2.0)
    p_bt.add_argument("--lag", type=int, default=2)
    p_bt.add_argument("--buy-threshold", type=float, default=60.0)
    p_bt.add_argument("--fee", type=float, default=0.0)
    p_bt.add_argument("--mode", choices=["accumulate", "swing"], default="accumulate")

    p_rep = sub.add_parser("report", help="Export Markdown and CSV reports to reports/")
    p_rep.add_argument("code", nargs="?", default="B-INNOTECH")

    p_drv = sub.add_parser("export-drive", help="Export and upload reports to Google Drive Fund/ folder")
    p_drv.add_argument("code", nargs="?", default="B-INNOTECH")
    p_drv.add_argument("--folder-id", default=DEFAULT_DRIVE_FOLDER_ID)

    p_srv = sub.add_parser("serve", help="Run FastAPI Dashboard server")
    p_srv.add_argument("--host", default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=8000)

    args = parser.parse_args()
    if args.cmd == "analyze":
        cmd_analyze(args.code, refresh=args.refresh)
    elif args.cmd == "backtest":
        cmd_backtest(args.code, args.years, args.lag, args.buy_threshold, args.fee, args.mode)
    elif args.cmd == "report":
        cmd_report(args.code, upload=False)
    elif args.cmd == "export-drive":
        cmd_report(args.code, upload=True, folder_id=args.folder_id)
    elif args.cmd == "serve":
        uvicorn.run("src.api:app", host=args.host, port=args.port, reload=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
