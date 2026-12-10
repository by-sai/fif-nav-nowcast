from __future__ import annotations

import csv
import os
import subprocess
from pathlib import Path
from typing import Optional

from src.models import BacktestResult, FundAnalysis


DEFAULT_DRIVE_FOLDER_ID = os.environ.get("FIF_DRIVE_FOLDER_ID", "")


def export_csv(analysis: FundAnalysis, out_path: Path) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "date",
        "official_nav",
        "estimated_nav",
        "lower_ci",
        "upper_ci",
        "source_layer",
        "master_nav",
        "fx_rate",
        "daily_return_pct",
        "drawdown_pct",
        "rsi_14",
        "ema_20",
        "ema_50",
        "ema_200",
        "bb_upper",
        "bb_lower",
        "zscore_60",
        "buy_score",
        "zone_label",
    ]
    with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for pt in analysis.series:
            writer.writerow({k: getattr(pt, k) for k in fieldnames})
    return out_path


def export_markdown_report(
    analysis: FundAnalysis,
    backtest: Optional[BacktestResult],
    out_path: Path,
) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    f = analysis.fund
    a = analysis.attribution
    z = analysis.zone
    acc = analysis.accuracy

    lines: list[str] = [
        f"# รายงานวิเคราะห์ราคากองทุนล่วงหน้า (Pre-NAV Nowcast): {f.code}",
        f"**{f.name_th}** ({f.name_en})  ",
        f"บลจ.: `{f.amc}` | กองทุนหลัก: `{f.master_name}` (`{f.master_yahoo}`) | Cut-off: `{f.cutoff_time_bkk} น.`  ",
        f"เวลาคำนวณ (UTC): `{analysis.generated_at}`",
        "",
        "## 1. สรุปราคา NAV ล่วงหน้า & โซนเข้าซื้อ/ขาย",
        "| รายการ | ค่า | วันที่อ้างอิง | หมายเหตุ |",
        "|---|---:|---|---|",
        f"| Official NAV (ทางการล่าสุด) | **{a.official_nav:.4f} บาท** | {a.official_date} | ประกาศทางการจาก บลจ. |",
        f"| Layer 1: Master Fund Bridge | **{a.layer1_nav:.4f} บาท** ({a.layer1_return_pct:+.2f}%) | {a.layer1_date} | จากกองทุนหลัก + ค่าเงิน (Hedged ~{acc.implied_fx_hedge_pct:.1f}%) |",
        f"| Layer 2: Live Estimated Pre-NAV | **{a.layer2_nav:.4f} บาท** ({a.total_unannounced_return_pct:+.2f}%) | {a.layer2_date} | ช่วงเชื่อมั่น 95%: {a.layer2_lower_ci:.4f} – {a.layer2_upper_ci:.4f} |",
        f"| คะแนนโซนราคา (Pre-NAV Score) | **{z.score:.1f} / 100** | {a.layer2_date} | **{z.label_th}** (เทียบ Official Score: {z.official_score:.1f}) |",
        "",
        "### เหตุผลเชิงเทคนิคและพื้นฐานปัจจุบัน",
    ]
    for r in z.reasons_th:
        lines.append(f"- {r}")

    lines.extend(
        [
            "",
            "### ระดับราคาเป้าหมาย (Target Price Ladder)",
            f"- **โซนน่าซื้อมาก (Deep Value / Strong Buy):** `<= {z.deep_value_price:.4f} บาท`",
            f"- **โซนทยอยสะสม (Accumulate Zone):** `{z.buy_zone_low:.4f} – {z.buy_zone_high:.4f} บาท`",
            f"- **ราคายุติธรรมกลาง (Fair Value / EMA50):** `{z.fair_value_price:.4f} บาท`",
            f"- **โซนขายทำกำไร / ระวังแรงขาย (Take Profit):** `>= {z.take_profit_price:.4f} บาท`",
            f"- แนวรับสำคัญ: `{', '.join(f'{x:.4f}' for x in z.support_levels) or '-'}` | แนวต้านสำคัญ: `{', '.join(f'{x:.4f}' for x in z.resistance_levels) or '-'}`",
            "",
            "## 2. การไล่เรียงผลตอบแทน 3 ชั้น (3-Layer Attribution Waterfall)",
            "| ขั้นตอน | มูลค่า NAV (บาท) | เปลี่ยนแปลง (%) | เปลี่ยนแปลง (บาท) | รายละเอียด |",
            "|---|---:|---:|---:|---|",
        ]
    )
    for w in a.waterfall_steps:
        lines.append(f"| {w.label} | {w.value_nav:.4f} | {w.delta_pct:+.3f}% | {w.delta_thb:+.4f} | {w.sublabel} |")

    lines.extend(
        [
            "",
            f"## 3. สัดส่วนและผลกระทบจาก Top Holdings & Proxy Basket (ณ {f.holdings_as_of})",
            "| สินทรัพย์ | ชื่อ | ภูมิภาค | สกุลเงิน | น้ำหนัก (%) | ราคาอ้างอิง | ราคาล่าสุด | ผลตอบแทน USD (%) | ผลกระทบ (bps) |",
            "|---|---|---|---|---:|---:|---:|---:|---:|",
        ]
    )
    for h in analysis.holdings_attribution:
        ps = f"{h.price_start:.2f}" if h.price_start is not None else "-"
        pl = f"{h.price_latest:.2f}" if h.price_latest is not None else "-"
        lines.append(
            f"| `{h.symbol}` | {h.name} | {h.region} | {h.currency} | {h.weight_pct:.1f}% | {ps} | {pl} | {h.usd_return_pct:+.2f}% | {h.contribution_bps:+.1f} |"
        )

    lines.extend(
        [
            "",
            "## 4. ความแม่นยำของโมเดลย้อนหลัง (Out-of-Sample Audit)",
            f"- **Layer 1 (Master + FX → กองทุนไทย, {acc.sample_days} วันทำการ):** `R² = {acc.layer1_r2:.4f}`, `MAE = {acc.layer1_mae_pct:.3f}%`, `RMSE = {acc.layer1_rmse_pct:.3f}%`, ทายทิศทางถูก **{acc.layer1_directional_acc_pct:.1f}%**",
            f"- **สัดส่วนป้องกันความเสี่ยงค่าเงินที่ตรวจพบอัตโนมัติ:** **~{acc.implied_fx_hedge_pct:.1f}% Hedged** (`beta_master = {acc.beta_master:.4f}`, `beta_fx = {acc.beta_fx:.4f}`)",
            f"- **Layer 2 (Holdings & Valuation Clock → กองทุนหลัก):** 1-Day `R² = {acc.layer2_1d_r2:.4f}` (`MAE = {acc.layer2_1d_mae_pct:.3f}%`), 5-Day Rolling Corr = **{acc.layer2_5d_corr:.4f}** (`MAE = {acc.layer2_5d_mae_pct:.3f}%`)",
        ]
    )

    if backtest:
        lines.extend(
            [
                "",
                f"## 5. ผลทดสอบย้อนหลัง Backtest ({backtest.start_date} ถึง {backtest.end_date}, Delay T+{backtest.params['nav_lag_days']})",
                f"- **ส่วนต่างต้นทุนเฉลี่ย Pre-NAV vs รอ NAV ทางการ:** ประหยัดต้นทุน **{backtest.pre_nav_vs_delayed_cost_savings_bps:+.1f} bps** (ผลตอบแทนเงินลงทุนต่างกัน **{backtest.pre_nav_vs_delayed_return_diff_pct:+.2f}%**)",
                "",
                "| กลยุทธ์ | เงินลงทุนจริง (บาท) | มูลค่าปลายงวด (บาท) | กำไร (บาท) | ROI (%) | TWR (%) | ต้นทุนเฉลี่ย/หน่วย | Max DD (%) | จำนวนไม้ |",
                "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for s in backtest.strategies:
            lines.append(
                f"| {s.name_th} | {s.total_invested_thb:,.0f} | {s.final_value_thb:,.0f} | {s.profit_thb:+,.0f} | {s.return_on_invested_pct:+.2f}% | {s.twr_pct:+.2f}% | {s.avg_cost_thb:.4f} | {s.max_drawdown_pct:.2f}% | {s.num_trades} |"
            )

    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path


def upload_to_drive(file_path: Path, folder_id: str = DEFAULT_DRIVE_FOLDER_ID) -> str:
    """Uploads an exported file to Google Drive using the gdrive CLI (explicit user request only)."""
    if not folder_id:
        raise ValueError("Google Drive folder_id is required (pass --folder-id or set FIF_DRIVE_FOLDER_ID).")
    cmd = ["gdrive", "mutate", "upload", str(file_path), "--parent", folder_id]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"gdrive upload failed: {proc.stderr or proc.stdout}")
    return proc.stdout.strip()
