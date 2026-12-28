"""美股指数（纳指 100 / 标普 500）日频价格与美债收益率数据。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from io import StringIO
import re
from typing import Any

import pandas as pd
import requests

import config
from config import (
    BUY_RANGE_LOOKBACK_DAYS,
    BUY_TREND_MA_DAYS,
    BUY_TREND_SLOPE_LOOKBACK_DAYS,
    FRED_NASDAQ100_SERIES,
    HEADERS,
    NDX_INDEX,
    REQUEST_TIMEOUT,
    SPX_INDEX,
    US_INDEX_KEYS,
)
from data_cache import (
    get_or_fetch_us_dataframe,
    offline_mode_enabled,
    get_or_fetch_us_json,
    is_fresh_today,
    load_text,
    merge_dataframes_by_date,
    save_dataframe,
    save_json,
    save_text,
    us_cache_path,
)
from market_data import rolling_percentile_series
from price_position import (
    attach_ma_trend,
    attach_pct_above_low,
    attach_pct_below_high,
    attach_year_range_position,
    row_price_position_fields,
)
from signal_format import merge_history_meta

FRED_US10Y_SERIES = "DGS10"
NASDAQ_ETF_SUMMARY_URL = (
    "https://api.nasdaq.com/api/quote/{symbol}/summary?assetclass=etf"
)

US_INDEX_SPECS: dict[str, dict[str, Any]] = {
    "ndx": {
        "index": NDX_INDEX,
        "fred_price_series": FRED_NASDAQ100_SERIES,
        "akshare_symbol": ".NDX",
        "price_cache": "ndx_price_akshare.csv",
        "dividend_proxy": config.NDX_DIVIDEND_PROXY_SYMBOL,
        "dividend_cache": "ndx_qqq_dividend_yield.json",
        "runtime_error": "无法构建纳斯达克 100 日频价格序列",
    },
    "spx": {
        "index": SPX_INDEX,
        "fred_price_series": "SP500",
        "akshare_symbol": ".INX",
        "price_cache": "spx_price_akshare.csv",
        "dividend_proxy": config.SPX_DIVIDEND_PROXY_SYMBOL,
        "dividend_cache": "spx_spy_dividend_yield.json",
        "runtime_error": "无法构建标普 500 日频价格序列",
    },
}


def _cfg(key: str, suffix: str):
    return getattr(config, f"{key.upper()}_{suffix}")


def _spec(key: str) -> dict[str, Any]:
    if key not in US_INDEX_SPECS:
        raise ValueError(f"未知美股指数: {key}，可选 {', '.join(US_INDEX_KEYS)}")
    return US_INDEX_SPECS[key]


def _history_start(key: str):
    years = _cfg(key, "HISTORY_YEARS")
    return pd.Timestamp(date.today()) - pd.DateOffset(years=years)


def _data_start(key: str):
    """自基日或配置窗口起算的数据起点。"""
    from index_meta import get_index_base_date_iso

    code = _spec(key)["index"]["code"]
    base = get_index_base_date_iso(code)
    if base:
        return pd.Timestamp(base)
    return _history_start(key)


def _filter_since(frame, date_col="date", *, key: str):
    if frame is None or frame.empty:
        return frame
    return frame[frame[date_col] >= _data_start(key)].copy()


def trim_us_index_cache() -> list[str]:
    """裁剪美股指数本地缓存：删除各指数基日前的历史数据。"""
    from index_meta import get_index_base_date_iso

    lines: list[str] = []
    ndx_cut = pd.Timestamp(get_index_base_date_iso(NDX_INDEX["code"]))
    spx_cut = pd.Timestamp(get_index_base_date_iso(SPX_INDEX["code"]))
    earliest_us = min(ndx_cut, spx_cut)

    def _trim_csv(name: str, cutoff: pd.Timestamp, date_col: str | None = None):
        path = us_cache_path(name)
        if not path.exists():
            return
        try:
            frame = pd.read_csv(path)
        except Exception:
            return
        if frame is None or frame.empty:
            return
        col = date_col or (
            "observation_date" if "observation_date" in frame.columns else "date"
        )
        before = len(frame)
        frame[col] = pd.to_datetime(frame[col], errors="coerce")
        trimmed = frame[frame[col] >= cutoff].reset_index(drop=True)
        if len(trimmed) < before:
            save_dataframe(path, trimmed)
            lines.append(
                f"  {name}: {before} -> {len(trimmed)} 行（自 {cutoff.date()}）"
            )

    _trim_csv("fred_NASDAQ100.csv", ndx_cut, "observation_date")
    _trim_csv("ndx_price_akshare.csv", ndx_cut)

    _trim_csv("fred_SP500.csv", spx_cut, "observation_date")
    _trim_csv("spx_price_akshare.csv", spx_cut)

    _trim_csv("fred_DGS10.csv", earliest_us, "observation_date")
    _trim_csv("us10y_akshare.csv", earliest_us)

    return lines


def _fetch_json(url, timeout=REQUEST_TIMEOUT):
    response = requests.get(url, headers=HEADERS, timeout=timeout)
    response.raise_for_status()
    return response.json()


def _fred_network_timeout() -> int:
    return min(5, max(_cfg("ndx", "FRED_NETWORK_TIMEOUT"), REQUEST_TIMEOUT))


def _load_fred_csv_text(series_id: str, *, allow_network: bool = True) -> str:
    """读取 FRED CSV；优先当日缓存，过期则短超时刷新，失败回退历史缓存。"""
    cache_name = f"fred_{series_id}.csv"
    path = us_cache_path(cache_name)
    cached_text = load_text(path)

    if offline_mode_enabled():
        allow_network = False
    if not allow_network:
        if not cached_text:
            raise RuntimeError(f"FUND_OFFLINE=1: missing FRED {series_id} cache at {path}")
        return cached_text

    if is_fresh_today(path) and cached_text:
        return cached_text

    try:
        response = requests.get(
            config.fred_csv_url(series_id),
            headers=HEADERS,
            timeout=_fred_network_timeout(),
        )
        response.raise_for_status()
        text = response.text
        save_text(path, text)
        return text
    except (requests.RequestException, OSError):
        if cached_text:
            return cached_text
        raise


def fetch_fred_series(series_id, start_date=None, *, allow_network=True):
    """从 FRED 拉取 CSV；当日已缓存则直接读取。"""
    text = _load_fred_csv_text(series_id, allow_network=allow_network)

    frame = pd.read_csv(StringIO(text))
    value_col = [column for column in frame.columns if column != "observation_date"][0]
    frame = frame.rename(columns={"observation_date": "date", value_col: "value"})
    frame["date"] = pd.to_datetime(frame["date"], errors="coerce")
    frame["value"] = pd.to_numeric(frame["value"], errors="coerce")
    frame = frame.dropna(subset=["date", "value"]).sort_values("date")
    if start_date is None:
        start_date = _data_start("ndx")
    frame = frame[frame["date"] >= pd.Timestamp(start_date)]
    return frame.reset_index(drop=True)


def _fetch_us10y_from_akshare():
    def _download():
        import akshare as ak

        raw = ak.bond_zh_us_rate()
        out = raw.rename(columns={"日期": "date", "美国国债收益率10年": "us10y"})
        out["date"] = pd.to_datetime(out["date"], errors="coerce")
        out["us10y"] = pd.to_numeric(out["us10y"], errors="coerce") / 100
        out = out.dropna(subset=["date", "us10y"])
        return out[["date", "us10y"]].sort_values("date").reset_index(drop=True)

    return get_or_fetch_us_dataframe("us10y_akshare.csv", _download)


def fetch_us10y_history(*, key: str = "ndx"):
    """美国 10 年期国债收益率。"""
    start = _data_start(key)
    try:
        history = fetch_fred_series(FRED_US10Y_SERIES, start_date=start)
        history["value"] = history["value"] / 100
        return history.rename(columns={"value": "us10y"})
    except (requests.RequestException, RuntimeError) as fred_error:
        try:
            out = _fetch_us10y_from_akshare()
            return out[out["date"] >= pd.Timestamp(start)].reset_index(drop=True)
        except Exception as fallback_error:
            raise RuntimeError(
                f"FRED 10Y source: {fred_error}; AkShare fallback: {fallback_error}"
            ) from fallback_error


def _fetch_price_from_akshare(key: str):
    spec = _spec(key)

    def _download():
        import akshare as ak

        frame = ak.index_us_stock_sina(symbol=spec["akshare_symbol"])
        out = frame.rename(columns={"date": "date", "close": "close"})
        out["date"] = pd.to_datetime(out["date"], errors="coerce")
        out["close"] = pd.to_numeric(out["close"], errors="coerce")
        return out.dropna(subset=["date", "close"]).sort_values("date").reset_index(drop=True)

    return get_or_fetch_us_dataframe(spec["price_cache"], _download)


def fetch_price_history(key: str):
    """价格历史：FRED 覆盖基日起始段，akshare 补齐并覆盖近期（更新更及时）。"""
    spec = _spec(key)
    start = pd.Timestamp(_data_start(key))
    merged = None
    source_errors = []

    try:
        fred = fetch_fred_series(spec["fred_price_series"], start_date=start)
        fred = fred.rename(columns={"value": "close"})
        merged = fred
    except (requests.RequestException, RuntimeError) as exc:
        source_errors.append(str(exc))

    try:
        ak = _fetch_price_from_akshare(key)
        ak = ak[ak["date"] >= start].copy()
        if not ak.empty:
            merged = (
                merge_dataframes_by_date(merged, ak, date_col="date")
                if merged is not None and not merged.empty
                else ak
            )
    except Exception as exc:
        source_errors.append(str(exc))

    if merged is None or merged.empty:
        details = "; ".join(source_errors) or "没有可用数据源"
        raise RuntimeError(f"无法获取{spec['index']['name']}价格历史: {details}")

    out = merged.sort_values("date").reset_index(drop=True)
    out["date"] = pd.to_datetime(out["date"])
    return out


def fetch_dividend_yield_proxy(key: str):
    spec = _spec(key)

    def _fetch():
        url = NASDAQ_ETF_SUMMARY_URL.format(symbol=spec["dividend_proxy"])
        payload = _fetch_json(url, timeout=_cfg(key, "FRED_NETWORK_TIMEOUT"))
        summary = (payload.get("data") or {}).get("summaryData") or {}
        raw = (summary.get("Yield") or {}).get("value")
        if not raw:
            return {"yield": None}
        text = str(raw).strip().replace("%", "")
        return {"yield": float(text) / 100}

    try:
        data = get_or_fetch_us_json(spec["dividend_cache"], _fetch)
    except requests.RequestException:
        data = None

    if key == "spx" and (not data or data.get("yield") is None):
        if offline_mode_enabled():
            return None
        from bs4 import BeautifulSoup

        ssga_url = "https://www.ssga.com/us/en/individual/etfs/state-street-spdr-sp-500-etf-trust-spy"
        response = requests.get(
            ssga_url,
            headers=HEADERS,
            timeout=_cfg(key, "FRED_NETWORK_TIMEOUT"),
        )
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        for row in soup.find_all("tr"):
            cells = [cell.get_text(" ", strip=True) for cell in row.find_all(["th", "td"])]
            if any("Fund Distribution Yield" in cell for cell in cells):
                match = re.search(r"(\d+(?:\.\d+)?)%", cells[-1] if cells else "")
                if match:
                    data = {
                        "yield": float(match.group(1)) / 100,
                        "source": "SSGA SPY Fund Distribution Yield",
                    }
                    save_json(us_cache_path(spec["dividend_cache"]), data)
                    break
        if not data or data.get("yield") is None:
            raise RuntimeError("SSGA SPY page does not contain Fund Distribution Yield")

    return data.get("yield") if data else None


def _load_us_valuation_sources(key: str):
    with ThreadPoolExecutor(max_workers=2) as executor:
        price_future = executor.submit(fetch_price_history, key)
        us10y_future = executor.submit(fetch_us10y_history, key=key)
        return price_future.result(), us10y_future.result()


def attach_daily_percentiles(panel, key: str):
    if panel is None or panel.empty:
        return None

    window = _cfg(key, "DAILY_PERCENTILE_WINDOW")
    min_days = _cfg(key, "DAILY_PERCENTILE_MIN_DAYS")
    out = panel.sort_values("date").reset_index(drop=True).copy()
    out["us10y_percentile"] = rolling_percentile_series(
        out["us10y"], window, min_days
    )
    lookback = _cfg(key, "BUY_RATE_SLOPE_LOOKBACK_DAYS")
    out["us10y_slope"] = out["us10y"] - out["us10y"].shift(lookback)
    return out


def build_daily_valuation_panel(key: str, sources=None):
    if sources is None:
        prices, us10y = _load_us_valuation_sources(key)
    else:
        prices, us10y = sources

    daily = prices[["date", "close"]].sort_values("date").reset_index(drop=True)
    daily["date"] = pd.to_datetime(daily["date"], errors="coerce").astype("datetime64[ns]")
    us10y_sorted = us10y.sort_values("date").copy()
    us10y_sorted["date"] = pd.to_datetime(us10y_sorted["date"], errors="coerce").astype("datetime64[ns]")
    daily = pd.merge_asof(
        daily,
        us10y_sorted,
        on="date",
        direction="backward",
    )

    daily = attach_daily_percentiles(daily, key)
    daily = attach_pct_above_low(daily, lookback_days=_cfg(key, "BUY_LOW_LOOKBACK_DAYS"))
    daily = attach_pct_below_high(
        daily, lookback_days=_cfg(key, "BUY_HIGH_LOOKBACK_DAYS")
    )
    daily = attach_year_range_position(daily, lookback_days=BUY_RANGE_LOOKBACK_DAYS)
    daily = attach_ma_trend(
        daily,
        ma_days=BUY_TREND_MA_DAYS,
        slope_lookback=BUY_TREND_SLOPE_LOOKBACK_DAYS,
    )
    from backtest_buy_signals import _us_buy_snapshot
    from price_position import attach_since_buy_low_column
    from us_index_signal import evaluate_signal

    daily = attach_since_buy_low_column(
        daily,
        lambda r: evaluate_signal(key, _us_buy_snapshot(key, r))["is_buy"],
        index_code=key,
    )
    return daily


def fetch_snapshot(key: str, expected_growth=None):
    from data_cache import run_memo

    growth_key = "default" if expected_growth is None else str(expected_growth)
    return run_memo(
        f"us:{key}:{growth_key}",
        lambda: _fetch_snapshot_uncached(key, expected_growth),
    )


def _fetch_snapshot_uncached(key: str, expected_growth=None):
    spec = _spec(key)
    sources = _load_us_valuation_sources(key)
    daily = build_daily_valuation_panel(key, sources=sources)
    if daily is None or daily.empty:
        raise RuntimeError(spec["runtime_error"])

    latest = daily.iloc[-1]
    index_meta = spec["index"]
    snapshot = {
        "code": index_meta["code"],
        "name": index_meta["name"],
        "us_index_key": key,
        "date": pd.Timestamp(latest["date"]).date(),
        "expected_growth": expected_growth,
        "dividend_yield": fetch_dividend_yield_proxy(key),
        "us10y": float(latest["us10y"]) if pd.notna(latest.get("us10y")) else None,
        "us10y_percentile": latest.get("us10y_percentile"),
        "us10y_slope": (
            float(latest["us10y_slope"])
            if pd.notna(latest.get("us10y_slope"))
            else None
        ),
        "pct_above_low": (
            float(latest["pct_above_low"])
            if pd.notna(latest.get("pct_above_low"))
            else None
        ),
        "pct_above_low_since_buy": (
            float(latest["pct_above_low_since_buy"])
            if pd.notna(latest.get("pct_above_low_since_buy"))
            else None
        ),
        "pct_below_high": (
            float(latest["pct_below_high"])
            if pd.notna(latest.get("pct_below_high"))
            else None
        ),
        "year_range_position": (
            float(latest["year_range_position"])
            if pd.notna(latest.get("year_range_position"))
            else None
        ),
        "ma_slope_pct": (
            float(latest["ma_slope_pct"])
            if pd.notna(latest.get("ma_slope_pct"))
            else None
        ),
        "history_years": _cfg(key, "HISTORY_YEARS"),
        "history_days": int(len(daily)),
        "daily_history_days": int(len(daily)),
        "panel": daily,
        "high_lookback_days": _cfg(key, "BUY_HIGH_LOOKBACK_DAYS"),
        **row_price_position_fields(latest),
    }
    from us_index_signal import resolve_expected_growth

    snapshot["expected_growth"] = resolve_expected_growth(key, snapshot)
    return merge_history_meta(snapshot, daily)
