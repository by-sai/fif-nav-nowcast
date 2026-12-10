#!/usr/bin/env python3
"""
Weekly Holdings & Allocation Auto-Sync for FIF Pre-NAV Nowcast.

Fetches live Top Holdings and asset allocation (stockPosition / cashPosition)
from Yahoo Finance quoteSummary, normalizes international ticker suffixes,
validates OHLC history & unadjusted split spikes, proportionally rescales
proxy_basket weights, and enforces an Accuracy Guardrail before writing updates
to config/funds.json.
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from pathlib import Path
from typing import Any, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.data_fetcher import CONFIG_PATH, fetch_yahoo_ohlc, fetch_yahoo_top_holdings
from src.models import AccuracyMetrics, FundConfig
from src.nowcast_engine import analyze_fund

# Suffix -> (currency, region, fx_pair, fx_direction)
SUFFIX_META: dict[str, tuple[str, str, Optional[str], int]] = {
    ".TW": ("TWD", "Asia", "TWD=X", -1),
    ".TWO": ("TWD", "Asia", "TWD=X", -1),
    ".KS": ("KRW", "Asia", "KRW=X", -1),
    ".KQ": ("KRW", "Asia", "KRW=X", -1),
    ".T": ("JPY", "Asia", "JPY=X", -1),
    ".HK": ("HKD", "Asia", "HKD=X", -1),
    ".SS": ("CNY", "Asia", "CNY=X", -1),
    ".SZ": ("CNY", "Asia", "CNY=X", -1),
    ".AS": ("EUR", "EU", "EURUSD=X", 1),
    ".DE": ("EUR", "EU", "EURUSD=X", 1),
    ".PA": ("EUR", "EU", "EURUSD=X", 1),
    ".MC": ("EUR", "EU", "EURUSD=X", 1),
    ".MI": ("EUR", "EU", "EURUSD=X", 1),
    ".BR": ("EUR", "EU", "EURUSD=X", 1),
    ".HE": ("EUR", "EU", "EURUSD=X", 1),
    ".VI": ("EUR", "EU", "EURUSD=X", 1),
    ".L": ("GBP", "EU", "GBPUSD=X", 1),
    ".SW": ("CHF", "EU", "CHF=X", -1),
    ".ST": ("SEK", "EU", "SEK=X", -1),
    ".CO": ("DKK", "EU", "DKK=X", -1),
    ".TO": ("CAD", "US", "CAD=X", -1),
}

KNOWN_ADR_MAP: dict[str, str] = {
    "2330.TW": "TSM",
    "ASML.AS": "ASML",
    "9988.HK": "BABA",
    "9999.HK": "NTES",
    "9618.HK": "JD",
    "9888.HK": "BIDU",
    "3690.HK": "MPNGY",
    "0700.HK": "TCEHY",
}


def normalize_holding_candidates(raw_symbol: str, default_region: str = "US") -> list[str]:
    """
    Generate prioritized Yahoo Finance OHLC ticker candidates from a raw holding symbol.
    Handles:
      - Korean .KQ mega-caps misclassified from .KS (005930.KQ -> 005930.KS first)
      - 5-digit zero-padded HK codes (03968 -> 3968.HK)
      - 6-digit China A-shares (600xxx -> .SS, 300xxx/002xxx -> .SZ)
      - US share classes with dots (BRK.B -> BRK-B)
    """
    sym = str(raw_symbol or "").strip().upper()
    if not sym:
        return []

    cands: list[str] = []

    if sym.endswith(".KQ"):
        base = sym[:-3]
        cands.extend([f"{base}.KS", sym])
    elif sym.endswith(".KS"):
        base = sym[:-3]
        cands.extend([sym, f"{base}.KQ"])
    elif re.fullmatch(r"0\d{4}", sym):
        cands.append(re.sub(r"^0(\d{4})$", r"\1.HK", sym))
        cands.append(f"{int(sym)}.HK")
    elif re.fullmatch(r"\d{4}", sym):
        cands.append(f"{sym}.HK")
    elif re.fullmatch(r"\d{6}", sym):
        if sym.startswith("6"):
            cands.extend([f"{sym}.SS", f"{sym}.SZ"])
        elif default_region == "Asia":
            cands.extend([f"{sym}.SZ", f"{sym}.KS", f"{sym}.SS"])
        else:
            cands.extend([f"{sym}.SZ", f"{sym}.SS"])
    else:
        m = re.fullmatch(r"([A-Z]{1,5})\.([ABC])", sym)
        if m:
            cands.extend([f"{m.group(1)}-{m.group(2)}", sym])
        else:
            cands.append(sym)

    return list(dict.fromkeys(cands))


def validate_holding_bars(
    symbol: str,
    bars: dict[str, dict[str, float]],
    min_bars: int = 120,
    max_1d_abs_ret: float = 0.80,
) -> tuple[bool, str]:
    """Ensure OHLC bars have sufficient trading days and no unadjusted stock-split spikes."""
    if not bars or len(bars) < min_bars:
        return False, f"{symbol}: insufficient bars ({len(bars) if bars else 0} < {min_bars})"

    dates = sorted(bars.keys())
    prev_c: Optional[float] = None
    for d in dates:
        c = float(bars[d].get("close") or 0.0)
        if c <= 0:
            return False, f"{symbol}: non-positive close on {d}"
        if prev_c is not None:
            ret = abs(c / prev_c - 1.0)
            if ret >= max_1d_abs_ret:
                return False, f"{symbol}: abnormal 1D jump {ret * 100:.1f}% on {d}"
        prev_c = c
    return True, "ok"


def infer_holding_meta(
    symbol: str,
    raw_name: str,
    existing_meta: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Infer currency, region, fx_pair, fx_direction, and preserve ADR metadata."""
    prev = existing_meta.get(symbol, {})
    currency, region, fx_pair, fx_dir = "USD", "US", None, 1
    for sfx, meta in SUFFIX_META.items():
        if symbol.endswith(sfx):
            currency, region, fx_pair, fx_dir = meta
            break

    clean_name = prev.get("name") or raw_name or symbol
    adr_sym = prev.get("adr_symbol") if symbol in existing_meta else KNOWN_ADR_MAP.get(symbol)
    return {
        "name": clean_name,
        "currency": currency,
        "region": region,
        "fx_pair": fx_pair,
        "fx_direction": fx_dir,
        "adr_symbol": adr_sym,
    }


def rescale_proxy_basket(
    holdings_weight_sum: float,
    equity_exposure_pct: float,
    existing_proxies: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """
    Proportionally rescale proxy_basket weights so that:
        sum(holdings.weight_pct) + sum(proxy_basket.weight_pct) == equity_exposure_pct
    """
    target_proxy = max(0.0, round(equity_exposure_pct - holdings_weight_sum, 2))
    proxies = [copy.deepcopy(p) for p in existing_proxies]
    if not proxies:
        return []

    old_sum = sum(float(p.get("weight_pct") or 0.0) for p in proxies)
    if old_sum <= 0:
        per_w = round(target_proxy / len(proxies), 2)
        for p in proxies:
            p["weight_pct"] = per_w
    else:
        scale = target_proxy / old_sum
        for p in proxies:
            p["weight_pct"] = round(max(0.0, float(p.get("weight_pct") or 0.0) * scale), 2)

    # Absorb any 0.01 rounding residual on the largest proxy weight
    actual_sum = sum(float(p["weight_pct"]) for p in proxies)
    diff = round(target_proxy - actual_sum, 2)
    if abs(diff) >= 0.01 and proxies:
        max_idx = max(range(len(proxies)), key=lambda i: float(proxies[i]["weight_pct"]))
        proxies[max_idx]["weight_pct"] = round(max(0.0, float(proxies[max_idx]["weight_pct"]) + diff), 2)

    return proxies


def passes_accuracy_guardrail(
    before_acc: AccuracyMetrics,
    after_acc: AccuracyMetrics,
    min_corr_floor: float = 0.70,
    max_corr_drop: float = 0.03,
    max_mae_increase_pct: float = 0.15,
) -> tuple[bool, str]:
    """
    Reject live holdings update if Layer 2 out-of-sample accuracy degrades noticeably
    or breaches minimum quality floor.
    """
    if after_acc.layer2_5d_corr < min_corr_floor:
        return (
            False,
            f"L2 5D Corr {after_acc.layer2_5d_corr:.3f} < floor {min_corr_floor:.2f}",
        )
    if after_acc.layer2_5d_corr < before_acc.layer2_5d_corr - max_corr_drop:
        return (
            False,
            f"L2 5D Corr dropped {before_acc.layer2_5d_corr:.3f} -> {after_acc.layer2_5d_corr:.3f}",
        )
    if after_acc.layer2_1d_mae_pct > before_acc.layer2_1d_mae_pct + max_mae_increase_pct:
        return (
            False,
            f"L2 1D MAE degraded {before_acc.layer2_1d_mae_pct:.3f}% -> {after_acc.layer2_1d_mae_pct:.3f}%",
        )
    return True, "guardrail passed"


def _resolve_holding_symbol(
    raw_symbol: str,
    default_region: str,
    ohlc_cache: dict[str, Optional[dict[str, Any]]],
    force_refresh: bool = False,
) -> tuple[Optional[str], str]:
    candidates = normalize_holding_candidates(raw_symbol, default_region=default_region)
    if not candidates:
        return None, "empty symbol"

    reasons: list[str] = []
    for cand in candidates:
        if cand not in ohlc_cache:
            try:
                ohlc_cache[cand] = fetch_yahoo_ohlc(cand, range_str="3y", force_refresh=force_refresh)
            except Exception as exc:
                ohlc_cache[cand] = None
                reasons.append(f"{cand}: fetch err ({exc})")
                continue
        obj = ohlc_cache[cand]
        if not obj or not obj.get("bars"):
            reasons.append(f"{cand}: no bars")
            continue
        ok, msg = validate_holding_bars(cand, obj["bars"])
        if ok:
            return cand, "ok"
        reasons.append(msg)
    return None, "; ".join(reasons)


def build_candidate_fund_dict(
    fund_dict: dict[str, Any],
    live_top: dict[str, Any],
    ohlc_cache: dict[str, Optional[dict[str, Any]]],
    force_refresh: bool = False,
) -> tuple[dict[str, Any], list[str]]:
    """Construct candidate updated fund dictionary from Yahoo topHoldings payload."""
    cand_dict = copy.deepcopy(fund_dict)
    default_region = "Asia" if fund_dict.get("valuation_style") == "asia_close" else "US"
    existing_meta = {h["symbol"]: h for h in fund_dict.get("holdings", [])}

    stock_pos = live_top.get("stock_position")
    cash_pos = live_top.get("cash_position")
    old_eq = float(fund_dict.get("equity_exposure_pct") or 98.0)
    if stock_pos is not None and 0.50 <= float(stock_pos) <= 1.05:
        new_eq = round(min(100.0, float(stock_pos) * 100.0), 2)
    else:
        new_eq = old_eq

    if cash_pos is not None and 0.0 <= float(cash_pos) <= 0.50:
        new_cash = round(float(cash_pos) * 100.0, 2)
    else:
        new_cash = max(0.0, round(100.0 - new_eq, 2))

    new_holdings: list[dict[str, Any]] = []
    seen_syms: set[str] = set()
    notes: list[str] = []

    for h in live_top.get("holdings", []):
        raw_sym = str(h.get("symbol") or "").strip()
        raw_name = str(h.get("name") or raw_sym).strip()
        w_pct = round(float(h.get("weight_pct") or 0.0), 2)
        if w_pct <= 0:
            continue

        resolved_sym, msg = _resolve_holding_symbol(
            raw_sym, default_region=default_region, ohlc_cache=ohlc_cache, force_refresh=force_refresh
        )
        if not resolved_sym:
            notes.append(f"skip holding '{raw_sym}' ({w_pct:.2f}%): {msg}")
            continue
        if resolved_sym in seen_syms:
            # Merge duplicate symbol entries if any
            for nh in new_holdings:
                if nh["symbol"] == resolved_sym:
                    nh["weight_pct"] = round(nh["weight_pct"] + w_pct, 2)
                    break
            continue

        seen_syms.add(resolved_sym)
        meta = infer_holding_meta(resolved_sym, raw_name, existing_meta)
        new_holdings.append(
            {
                "symbol": resolved_sym,
                "name": meta["name"],
                "weight_pct": w_pct,
                "currency": meta["currency"],
                "region": meta["region"],
                "fx_pair": meta["fx_pair"],
                "fx_direction": meta["fx_direction"],
                "adr_symbol": meta["adr_symbol"],
            }
        )

    if len(new_holdings) < 3:
        raise RuntimeError(
            f"Too few valid holdings resolved for {fund_dict['code']} ({len(new_holdings)}); notes={notes}"
        )

    h_sum = round(sum(float(x["weight_pct"]) for x in new_holdings), 2)
    if h_sum > new_eq:
        new_eq = round(min(100.0, h_sum), 2)

    new_proxies = rescale_proxy_basket(h_sum, new_eq, fund_dict.get("proxy_basket", []))
    cand_dict["holdings"] = new_holdings
    cand_dict["proxy_basket"] = new_proxies
    cand_dict["equity_exposure_pct"] = new_eq
    cand_dict["cash_pct"] = new_cash
    cand_dict["holdings_as_of"] = str(live_top.get("fetched_at") or fund_dict.get("holdings_as_of") or "")
    return cand_dict, notes


def sync_all_funds(
    apply: bool = False,
    target_fund: Optional[str] = None,
    force_refresh: bool = False,
) -> int:
    raw_cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    funds_list: list[dict[str, Any]] = raw_cfg.get("funds", [])

    holdings_cache: dict[str, dict[str, Any]] = {}
    ohlc_cache: dict[str, Optional[dict[str, Any]]] = {}

    updated_count = 0
    passed_count = 0
    skipped_count = 0
    error_count = 0

    print(
        f"{'Fund':<14} | {'Master':<11} | {'Eq% B->A':<14} | {'H':<5} | {'5D Corr B->A':<15} | {'1D MAE B->A':<16} | Decision",
        flush=True,
    )
    print("-" * 108, flush=True)

    for idx, fund_dict in enumerate(funds_list):
        code = fund_dict["code"]
        if target_fund and code != target_fund:
            continue

        master_sym = fund_dict["master_yahoo"]
        try:
            if master_sym not in holdings_cache:
                holdings_cache[master_sym] = fetch_yahoo_top_holdings(
                    master_sym, force_refresh=force_refresh
                )
            live_top = holdings_cache[master_sym]

            cand_dict, notes = build_candidate_fund_dict(
                fund_dict, live_top, ohlc_cache, force_refresh=force_refresh
            )
            cand_cfg = FundConfig(**cand_dict)

            before_an = analyze_fund(code, range_str="3Y", force_refresh=False)
            after_an = analyze_fund(
                code, range_str="3Y", force_refresh=False, fund_override=cand_cfg
            )
            ok, reason = passes_accuracy_guardrail(before_an.accuracy, after_an.accuracy)

            eq_str = f"{fund_dict['equity_exposure_pct']:.1f}->{cand_dict['equity_exposure_pct']:.1f}"
            h_str = f"{len(fund_dict['holdings'])}->{len(cand_dict['holdings'])}"
            corr_str = f"{before_an.accuracy.layer2_5d_corr:.3f}->{after_an.accuracy.layer2_5d_corr:.3f}"
            mae_str = f"{before_an.accuracy.layer2_1d_mae_pct:.2f}%->{after_an.accuracy.layer2_1d_mae_pct:.2f}%"

            if ok:
                passed_count += 1
                decision = "APPLY" if apply else "PASS (dry-run)"
                if apply:
                    funds_list[idx] = cand_dict
                    updated_count += 1
            else:
                skipped_count += 1
                decision = f"SKIP ({reason})"

            print(
                f"{code:<14} | {master_sym:<11} | {eq_str:<14} | {h_str:<5} | {corr_str:<15} | {mae_str:<16} | {decision}",
                flush=True,
            )
            for note in notes:
                print(f"   note[{code}]: {note}", flush=True)

        except Exception as exc:
            error_count += 1
            print(f"{code:<14} | {master_sym:<11} | {'ERROR':<14} | {'-':<5} | {'-':<15} | {'-':<16} | ERROR ({exc})", flush=True)

    if apply and updated_count > 0:
        raw_cfg["funds"] = funds_list
        CONFIG_PATH.write_text(
            json.dumps(raw_cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"\nSaved {updated_count} updated fund config(s) to {CONFIG_PATH} (guardrail skipped: {skipped_count}, errors: {error_count}).", flush=True)
    elif apply:
        print(f"\nNo fund configs modified (guardrail skipped: {skipped_count}, errors: {error_count}).", flush=True)

    if error_count > 0 and (updated_count == 0 if apply else passed_count == 0):
        return 1
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Sync Top Holdings & Proxy weights from Yahoo Finance")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", action="store_true", help="Evaluate without modifying config/funds.json (default)")
    group.add_argument("--apply", action="store_true", help="Write validated updates into config/funds.json")
    parser.add_argument("--fund", type=str, default=None, help="Sync only a single fund code")
    parser.add_argument("--force-refresh", action="store_true", help="Bypass SQLite cache when fetching Yahoo data")
    args = parser.parse_args()

    raise SystemExit(
        sync_all_funds(
            apply=bool(args.apply),
            target_fund=args.fund,
            force_refresh=bool(args.force_refresh),
        )
    )


if __name__ == "__main__":
    main()
