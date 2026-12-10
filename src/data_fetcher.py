from __future__ import annotations

import datetime
import http.cookiejar
import json
import os
import sqlite3
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Optional

from src.models import FundConfig

# Force IPv4 to avoid IPv6 unreachable hangs (Errno 101) in container networks
_orig_getaddrinfo = socket.getaddrinfo


def _ipv4_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    return _orig_getaddrinfo(host, port, socket.AF_INET, type, proto, flags)


socket.getaddrinfo = _ipv4_getaddrinfo

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = PROJECT_ROOT / "config" / "funds.json"
CACHE_DB_PATH = PROJECT_ROOT / "data" / "cache.db"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Accept": "application/json,text/plain,*/*",
    "Accept-Language": "en-US,en;q=0.9",
}

HIST_TTL_SEC = 6 * 3600       # 6 hours for historical charts/NAV series
LIVE_TTL_SEC = 15 * 60        # 15 minutes for latest quotes
FUND_LIST_TTL_SEC = 24 * 3600 # 24 hours for Finnomena public fund directory


class SQLiteCache:
    """Thread-safe local SQLite JSON response cache."""

    def __init__(self, db_path: Path = CACHE_DB_PATH) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        with self._lock:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS api_cache (
                    cache_key TEXT PRIMARY KEY,
                    fetched_at REAL NOT NULL,
                    payload_json TEXT NOT NULL
                )
                """
            )
            self._conn.commit()

    def get(self, key: str, ttl_sec: float) -> Optional[Any]:
        now = time.time()
        with self._lock:
            row = self._conn.execute(
                "SELECT fetched_at, payload_json FROM api_cache WHERE cache_key = ?",
                (key,),
            ).fetchone()
        if not row:
            return None
        fetched_at, payload_json = row
        if (now - fetched_at) > ttl_sec:
            return None
        try:
            return json.loads(payload_json)
        except Exception:
            return None

    def get_stale(self, key: str) -> Optional[Any]:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload_json FROM api_cache WHERE cache_key = ?",
                (key,),
            ).fetchone()
        if not row:
            return None
        try:
            return json.loads(row[0])
        except Exception:
            return None

    def set(self, key: str, payload: Any) -> None:
        now = time.time()
        serialized = json.dumps(payload, ensure_ascii=False)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO api_cache (cache_key, fetched_at, payload_json)
                VALUES (?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    fetched_at = excluded.fetched_at,
                    payload_json = excluded.payload_json
                """,
                (key, now, serialized),
            )
            self._conn.commit()


_cache = SQLiteCache()
_yahoo_rate_lock = threading.Lock()
_last_yahoo_ts = 0.0
_cookie_jar = http.cookiejar.CookieJar()
_yahoo_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(_cookie_jar))
_yahoo_opener.addheaders = list(HEADERS.items())
_yahoo_cookie_ready = False


def _ensure_yahoo_cookie(force: bool = False) -> None:
    global _yahoo_cookie_ready
    if _yahoo_cookie_ready and not force:
        return
    try:
        _yahoo_opener.open("https://fc.yahoo.com", timeout=5.0)
    except Exception:
        # fc.yahoo.com intentionally returns 404 while setting session cookies
        pass
    _yahoo_cookie_ready = True


def _http_get_json(url: str, timeout: float = 10.0, retries: int = 3) -> Any:
    global _last_yahoo_ts
    last_err: Optional[Exception] = None
    is_yahoo = "finance.yahoo.com" in url
    for attempt in range(retries + 1):
        try:
            target_url = url
            if is_yahoo and attempt % 2 == 1:
                target_url = (
                    url.replace("query1.finance.yahoo.com", "query2.finance.yahoo.com")
                    if "query1" in url
                    else url.replace("query2.finance.yahoo.com", "query1.finance.yahoo.com")
                )
            if is_yahoo:
                with _yahoo_rate_lock:
                    _ensure_yahoo_cookie(force=(attempt > 0))
                    now = time.monotonic()
                    wait = 0.22 - (now - _last_yahoo_ts)
                    if wait > 0:
                        time.sleep(wait)
                    _last_yahoo_ts = time.monotonic()
                with _yahoo_opener.open(target_url, timeout=timeout) as resp:
                    raw = resp.read().decode("utf-8")
                    return json.loads(raw)
            else:
                req = urllib.request.Request(target_url, headers=HEADERS)
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    raw = resp.read().decode("utf-8")
                    return json.loads(raw)
        except urllib.error.HTTPError as err:
            last_err = err
            if attempt < retries:
                sleep_s = (1.5 * (attempt + 1)) if err.code == 429 else (0.4 * (attempt + 1))
                time.sleep(sleep_s)
        except Exception as err:
            last_err = err
            if attempt < retries:
                time.sleep(0.4 * (attempt + 1))
    raise RuntimeError(f"HTTP GET failed for {url}: {last_err}")


def load_fund_configs(config_path: Path = CONFIG_PATH) -> list[FundConfig]:
    with open(config_path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    return [FundConfig(**item) for item in raw.get("funds", [])]


def get_fund_config(code: str, config_path: Path = CONFIG_PATH) -> FundConfig:
    funds = load_fund_configs(config_path)
    code_u = code.strip().upper()
    for f in funds:
        if f.code.upper() == code_u:
            return f
    raise KeyError(f"Fund '{code}' not found in {config_path}")


def save_custom_fund(fund: FundConfig, config_path: Path = CONFIG_PATH) -> list[FundConfig]:
    with open(config_path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    funds = raw.get("funds", [])
    funds = [x for x in funds if str(x.get("code", "")).upper() != fund.code.upper()]
    funds.append(fund.model_dump())
    raw["funds"] = funds
    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(raw, f, indent=2, ensure_ascii=False)
    return load_fund_configs(config_path)


def fetch_finnomena_directory(force_refresh: bool = False) -> list[dict[str, Any]]:
    cache_key = "finnomena:directory"
    if not force_refresh:
        cached = _cache.get(cache_key, FUND_LIST_TTL_SEC)
        if cached is not None:
            return cached
    try:
        res = _http_get_json("https://www.finnomena.com/fn3/api/fund/v2/public/funds", timeout=15.0)
        data = res.get("data", []) if isinstance(res, dict) else []
        _cache.set(cache_key, data)
        return data
    except Exception:
        stale = _cache.get_stale(cache_key)
        if stale is not None:
            return stale
        raise


def search_finnomena_funds(query: str, limit: int = 20) -> list[dict[str, Any]]:
    q = query.strip().upper()
    directory = fetch_finnomena_directory()
    if not q:
        return directory[:limit]
    exact = []
    prefix = []
    contains = []
    for item in directory:
        sc = str(item.get("short_code", "")).upper()
        name = str(item.get("name_th", "")).upper()
        if sc == q:
            exact.append(item)
        elif sc.startswith(q):
            prefix.append(item)
        elif q in sc or q in name:
            contains.append(item)
    return (exact + prefix + contains)[:limit]


def fetch_finnomena_fund_meta(fund_id: str, force_refresh: bool = False) -> dict[str, Any]:
    cache_key = f"finnomena:meta:{fund_id}"
    if not force_refresh:
        cached = _cache.get(cache_key, FUND_LIST_TTL_SEC)
        if cached is not None:
            return cached
    try:
        res = _http_get_json(f"https://www.finnomena.com/fn3/api/fund/v2/public/funds/{fund_id}")
        data = res.get("data", {})
        _cache.set(cache_key, data)
        return data
    except Exception:
        stale = _cache.get_stale(cache_key)
        if stale is not None:
            return stale
        raise


def fetch_finnomena_nav_history(
    fund_id: str, range_str: str = "3Y", force_refresh: bool = False
) -> dict[str, Any]:
    """
    Returns {
      "nav_map": {YYYY-MM-DD: float},
      "aum_thb": float | None,
      "latest_date": YYYY-MM-DD,
      "latest_nav": float
    }
    """
    cache_key = f"finnomena:nav:{fund_id}:{range_str}"
    ttl = LIVE_TTL_SEC if range_str in ("1M", "3M") else HIST_TTL_SEC
    if not force_refresh:
        cached = _cache.get(cache_key, ttl)
        if cached is not None:
            return cached

    try:
        res = _http_get_json(
            f"https://www.finnomena.com/fn3/api/fund/v2/public/funds/{fund_id}/nav/q?range={range_str}",
            timeout=15.0,
        )
        navs = res.get("data", {}).get("navs", [])
        # Also pull /latest to ensure we never miss today's newly published NAV
        try:
            lat_res = _http_get_json(
                f"https://www.finnomena.com/fn3/api/fund/v2/public/funds/{fund_id}/latest",
                timeout=8.0,
            )
            lat = lat_res.get("data", {})
        except Exception:
            lat = {}

        nav_map: dict[str, float] = {}
        aum_thb: Optional[float] = None
        for row in navs:
            d = str(row.get("date", ""))[:10]
            val = row.get("value")
            if d and val is not None:
                nav_map[d] = float(val)
            if row.get("amount") is not None:
                aum_thb = float(row["amount"])

        if lat.get("date") and lat.get("value") is not None:
            ld = str(lat["date"])[:10]
            nav_map[ld] = float(lat["value"])
            if lat.get("amount") is not None:
                aum_thb = float(lat["amount"])

        sorted_dates = sorted(nav_map.keys())
        latest_date = sorted_dates[-1] if sorted_dates else ""
        latest_nav = nav_map[latest_date] if latest_date else 0.0

        payload = {
            "nav_map": nav_map,
            "aum_thb": aum_thb,
            "latest_date": latest_date,
            "latest_nav": latest_nav,
        }
        _cache.set(cache_key, payload)
        return payload
    except Exception:
        stale = _cache.get_stale(cache_key)
        if stale is not None:
            return stale
        raise


def _ts_to_local_date(ts: int, gmtoffset: int) -> str:
    return datetime.datetime.fromtimestamp(ts + gmtoffset, datetime.UTC).strftime("%Y-%m-%d")


def _ts_to_bkk_date(ts: int) -> str:
    return datetime.datetime.fromtimestamp(ts + 7 * 3600, datetime.UTC).strftime("%Y-%m-%d")


def parse_yahoo_chart_payload(raw: dict[str, Any], is_futures: bool = False) -> dict[str, Any]:
    """
    Parses Yahoo Finance v8 chart JSON into clean OHLC daily map + live metadata.
    Correctly skips placeholder `close: None` bars and merges `regularMarketPrice`
    onto its true exchange-local date.
    """
    chart = raw.get("chart", {})
    results = chart.get("result") or []
    if not results:
        raise ValueError(f"Empty Yahoo chart result: {chart.get('error')}")
    res = results[0]
    meta = res.get("meta", {})
    gmtoff = int(meta.get("gmtoffset", 0) or 0)
    ts_list = res.get("timestamp") or []
    quotes = (res.get("indicators", {}).get("quote") or [{}])[0]
    opens = quotes.get("open") or []
    highs = quotes.get("high") or []
    lows = quotes.get("low") or []
    closes = quotes.get("close") or []

    bars: dict[str, dict[str, float]] = {}
    ordered_bar_list: list[tuple[int, str, float]] = []

    for i, t in enumerate(ts_list):
        c = closes[i] if i < len(closes) else None
        if c is None:
            continue
        o = opens[i] if i < len(opens) and opens[i] is not None else c
        h = highs[i] if i < len(highs) and highs[i] is not None else c
        l = lows[i] if i < len(lows) and lows[i] is not None else c
        d_loc = _ts_to_local_date(int(t), gmtoff)

        if is_futures:
            # Futures have a 05:00 UTC daily settlement bar and sometimes a live overnight bar
            ordered_bar_list.append((int(t), d_loc, float(c)))
            # Keep first daily bar for the local date if not yet set, track overnight separately
            if d_loc not in bars:
                bars[d_loc] = {
                    "open": float(o),
                    "high": float(h),
                    "low": float(l),
                    "close": float(c),
                    "ts": int(t),
                }
        else:
            bars[d_loc] = {
                "open": float(o),
                "high": float(h),
                "low": float(l),
                "close": float(c),
                "ts": int(t),
            }

    reg_price = meta.get("regularMarketPrice")
    reg_time = meta.get("regularMarketTime")
    overnight_return_pct = 0.0
    overnight_ref_date = None
    overnight_bkk_date = None

    if reg_price is not None and reg_time is not None:
        reg_p = float(reg_price)
        reg_t = int(reg_time)
        reg_loc_date = _ts_to_local_date(reg_t, gmtoff)
        overnight_bkk_date = _ts_to_bkk_date(reg_t)

        if is_futures and len(ordered_bar_list) >= 1:
            # Find latest settlement bar strictly older than reg_t by > 2 hours or earlier date
            # In Yahoo, daily settlement bar for day D sits at ~05:00 UTC (00:00 NY),
            # while overnight live bar is after ~22:00 UTC (18:00 NY) -> +18h later
            settled = [b for b in ordered_bar_list if abs(reg_t - b[0]) > 3600]
            if settled:
                prev_ts, prev_date, prev_close = settled[-1]
                # If reg_t is after US close (16:00 NY = 21:00 UTC on prev_date or later)
                if prev_close > 0 and reg_t > prev_ts + 18 * 3600:
                    overnight_return_pct = (reg_p / prev_close - 1.0) * 100.0
                    overnight_ref_date = prev_date
        else:
            if reg_loc_date not in bars:
                bars[reg_loc_date] = {
                    "open": reg_p,
                    "high": reg_p,
                    "low": reg_p,
                    "close": reg_p,
                    "ts": reg_t,
                }
            else:
                # Update latest bar's close with live/official regularMarketPrice if timestamp is newer or intraday
                if reg_t >= bars[reg_loc_date]["ts"]:
                    bars[reg_loc_date]["close"] = reg_p
                    bars[reg_loc_date]["ts"] = reg_t

    sorted_dates = sorted(bars.keys())
    latest_date = sorted_dates[-1] if sorted_dates else ""
    latest_close = bars[latest_date]["close"] if latest_date else None

    return {
        "symbol": meta.get("symbol", ""),
        "currency": meta.get("currency", "USD"),
        "short_name": meta.get("shortName", ""),
        "gmtoffset": gmtoff,
        "regular_market_price": float(reg_price) if reg_price is not None else latest_close,
        "regular_market_time": int(reg_time) if reg_time is not None else None,
        "latest_date": latest_date,
        "latest_close": latest_close,
        "overnight_return_pct": overnight_return_pct,
        "overnight_ref_date": overnight_ref_date,
        "overnight_bkk_date": overnight_bkk_date,
        "bars": bars,
    }


def fetch_yahoo_ohlc(
    symbol: str, range_str: str = "3y", force_refresh: bool = False, is_futures: bool = False
) -> dict[str, Any]:
    cache_key = f"yahoo:{symbol}:{range_str}:{'fut' if is_futures else 'spot'}"
    ttl = LIVE_TTL_SEC if is_futures else HIST_TTL_SEC
    if not force_refresh:
        cached = _cache.get(cache_key, ttl)
        if cached is not None:
            return cached
        # Reuse 3y cache if 2y requested
        if range_str == "2y":
            cached_3y = _cache.get(f"yahoo:{symbol}:3y:{'fut' if is_futures else 'spot'}", ttl)
            if cached_3y is not None:
                return cached_3y

    encoded = urllib.parse.quote(symbol, safe="")
    url = f"https://query2.finance.yahoo.com/v8/finance/chart/{encoded}?range={range_str}&interval=1d"
    try:
        raw = _http_get_json(url, timeout=10.0)
        parsed = parse_yahoo_chart_payload(raw, is_futures=is_futures)
        _cache.set(cache_key, parsed)
        return parsed
    except Exception:
        stale = _cache.get_stale(cache_key)
        if stale is not None:
            return stale
        raise


def fetch_many_yahoo(
    symbols: list[str],
    range_str: str = "3y",
    force_refresh: bool = False,
    futures_symbols: Optional[set[str]] = None,
) -> dict[str, dict[str, Any]]:
    unique_syms = list(dict.fromkeys([s for s in symbols if s]))
    fut_set = futures_symbols or set()

    def _worker(sym: str) -> tuple[str, Optional[dict[str, Any]]]:
        try:
            return sym, fetch_yahoo_ohlc(
                sym, range_str=range_str, force_refresh=force_refresh, is_futures=(sym in fut_set)
            )
        except Exception:
            return sym, None

    with ThreadPoolExecutor(max_workers=3) as ex:
        results = list(ex.map(_worker, unique_syms))
    return {sym: data for sym, data in results if data is not None}


_yahoo_crumb_lock = threading.Lock()
_yahoo_crumb: Optional[str] = None
HOLDINGS_TTL_SEC = 24 * 3600


def _extract_yahoo_raw(val: Any) -> Optional[float]:
    if val is None:
        return None
    if isinstance(val, dict):
        val = val.get("raw")
    try:
        out = float(val)
        return out if out == out else None
    except (TypeError, ValueError):
        return None


def _get_yahoo_crumb(force: bool = False) -> str:
    global _yahoo_crumb
    import urllib.request

    with _yahoo_crumb_lock:
        if _yahoo_crumb and not force:
            return _yahoo_crumb
        _ensure_yahoo_cookie(force=force)
        req = urllib.request.Request(
            "https://query2.finance.yahoo.com/v1/test/getcrumb",
            headers=HEADERS,
        )
        with _yahoo_rate_lock:
            time.sleep(0.15)
            with _yahoo_opener.open(req, timeout=10.0) as resp:
                crumb = resp.read().decode("utf-8", errors="replace").strip()
        if not crumb or crumb.startswith("{") or "<html" in crumb.lower():
            raise RuntimeError(f"Invalid Yahoo crumb response: {crumb[:80]}")
        _yahoo_crumb = crumb
        return crumb


def fetch_yahoo_top_holdings(symbol: str, force_refresh: bool = False) -> dict[str, Any]:
    """Fetch live Top Holdings & asset allocation from Yahoo Finance quoteSummary."""
    from datetime import datetime, timezone

    cache_key = f"yahoo_holdings:{symbol}"
    if not force_refresh:
        cached = _cache.get(cache_key, HOLDINGS_TTL_SEC)
        if cached is not None:
            return cached

    encoded = urllib.parse.quote(symbol, safe="")
    last_err: Optional[Exception] = None
    for attempt in range(2):
        try:
            crumb = _get_yahoo_crumb(force=(attempt > 0 or force_refresh))
            crumb_q = urllib.parse.quote(crumb, safe="")
            url = (
                f"https://query2.finance.yahoo.com/v10/finance/quoteSummary/{encoded}"
                f"?modules=topHoldings&crumb={crumb_q}"
            )
            raw = _http_get_json(url, timeout=12.0, retries=2)
            results = (raw.get("quoteSummary") or {}).get("result") or []
            if not results:
                err_obj = (raw.get("quoteSummary") or {}).get("error")
                raise RuntimeError(f"Empty quoteSummary topHoldings for {symbol}: {err_obj}")
            top = results[0].get("topHoldings") or {}
            stock_pos = _extract_yahoo_raw(top.get("stockPosition"))
            cash_pos = _extract_yahoo_raw(top.get("cashPosition"))
            raw_holdings = top.get("holdings") or []
            holdings: list[dict[str, Any]] = []
            for h in raw_holdings:
                sym = str(h.get("symbol") or "").strip()
                name = str(h.get("holdingName") or sym or "").strip()
                w_raw = _extract_yahoo_raw(h.get("holdingPercent"))
                if w_raw is None or w_raw <= 0:
                    continue
                holdings.append(
                    {
                        "symbol": sym,
                        "name": name,
                        "weight_raw": round(w_raw, 6),
                        "weight_pct": round(w_raw * 100.0, 2),
                    }
                )
            parsed = {
                "symbol": symbol,
                "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                "stock_position": round(stock_pos, 4) if stock_pos is not None else None,
                "cash_position": round(cash_pos, 4) if cash_pos is not None else None,
                "holdings": holdings,
            }
            _cache.set(cache_key, parsed)
            return parsed
        except Exception as exc:
            last_err = exc
            time.sleep(0.4)

    stale = _cache.get_stale(cache_key)
    if stale is not None:
        return stale
    raise RuntimeError(f"Failed to fetch Yahoo topHoldings for {symbol}: {last_err}")

