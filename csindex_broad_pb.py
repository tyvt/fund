"""中证宽基指数市净率（乐咕乐股 / akshare，与 perf 日期对齐）。"""

from __future__ import annotations

import pandas as pd

from data_cache import get_or_fetch_dataframe
from market_data import asof_datetime

# ak.stock_index_pb_lg 的 symbol 参数（中文简称）
_PB_LG_SYMBOL = {
    "000300": "沪深300",
    "000905": "中证500",
    "000852": "中证1000",
}

_PB_CODES = frozenset(_PB_LG_SYMBOL)


def _fetch_pb_series(symbol: str) -> pd.DataFrame:
    import akshare as ak

    df = ak.stock_index_pb_lg(symbol=symbol)
    out = df.rename(columns={"日期": "date", "市净率": "pb"})
    out["date"] = pd.to_datetime(out["date"])
    out["pb"] = pd.to_numeric(out["pb"], errors="coerce")
    return (
        out.dropna(subset=["date", "pb"])
        .sort_values("date")
        .reset_index(drop=True)
    )


def fetch_csindex_pb_history(index_code: str, *, force: bool = False) -> pd.DataFrame | None:
    """日度市净率缓存（仅 000300 / 000905 / 000852）。"""
    code = index_code.upper()
    symbol = _PB_LG_SYMBOL.get(code)
    if not symbol:
        return None
    return get_or_fetch_dataframe(
        f"csindex_pb_lg_{code}",
        lambda: _fetch_pb_series(symbol),
        subdir="cn",
        force=force,
    )


def align_csindex_broad_pb(index_code: str, dates, *, force: bool = False) -> pd.Series:
    """按交易日前向对齐 PB；非白名单指数返回全 NaN。"""
    n = len(dates)
    result = pd.Series(float("nan"), index=range(n), name="pb", dtype="float64")
    if index_code not in _PB_CODES or n == 0:
        return result
    history = fetch_csindex_pb_history(index_code, force=force)
    if history is None or history.empty:
        return result
    target = pd.DataFrame({"date": pd.to_datetime(pd.Series(dates).reset_index(drop=True))})
    target["date_dt"] = asof_datetime(target["date"])
    val = history[["date", "pb"]].copy()
    val["date_dt"] = asof_datetime(val["date"])
    merged = pd.merge_asof(
        target[["date_dt"]].sort_values("date_dt"),
        val[["date_dt", "pb"]].sort_values("date_dt"),
        on="date_dt",
        direction="backward",
    )
    result.iloc[:] = pd.to_numeric(merged["pb"], errors="coerce").to_numpy(dtype=float)
    return result


def cn_broad_pb_supported(index_code: str) -> bool:
    return index_code.upper() in _PB_CODES
