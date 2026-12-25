"""乐咕乐股指数估值（akshare PE/PB）；滚动 PE 分位来自 stock_index_pe_lg 第 8 列。"""

from __future__ import annotations

import pandas as pd

from csindex_broad_pb import _PB_LG_SYMBOL
from data_cache import get_or_fetch_dataframe
from market_data import asof_datetime


def _fetch_pe_payload(symbol: str) -> pd.DataFrame:
    import akshare as ak

    df = ak.stock_index_pe_lg(symbol=symbol)
    cols = list(df.columns)
    if len(cols) < 8:
        raise ValueError(f"stock_index_pe_lg columns<{8}: {cols}")
    # 0日期 7滚动市盈率分位数（乐咕自带历史分位，0–100）
    out = pd.DataFrame({
        "date": pd.to_datetime(df[cols[0]], errors="coerce"),
        "legu_pe_pct": pd.to_numeric(df[cols[7]], errors="coerce"),
    })
    return out.dropna(subset=["date"]).sort_values("date").reset_index(drop=True)


def fetch_legu_pe_history(index_code: str, *, force: bool = False) -> pd.DataFrame | None:
    symbol = _PB_LG_SYMBOL.get(index_code.upper())
    if not symbol:
        return None
    return get_or_fetch_dataframe(
        f"legu_pe_lg_{index_code.upper()}",
        lambda: _fetch_pe_payload(symbol),
        subdir="cn",
        force=force,
    )


def _align_col(history: pd.DataFrame | None, dates, value_col: str) -> pd.Series:
    n = len(dates)
    result = pd.Series(float("nan"), index=range(n), dtype="float64")
    if history is None or history.empty or value_col not in history.columns or n == 0:
        return result
    target = pd.DataFrame({"date": pd.to_datetime(pd.Series(dates).reset_index(drop=True))})
    target["date_dt"] = asof_datetime(target["date"])
    val = history[["date", value_col]].copy()
    val["date_dt"] = asof_datetime(val["date"])
    merged = pd.merge_asof(
        target[["date_dt"]].sort_values("date_dt"),
        val[["date_dt", value_col]].sort_values("date_dt"),
        on="date_dt",
        direction="backward",
    )
    result.iloc[:] = pd.to_numeric(merged[value_col], errors="coerce").to_numpy(dtype=float)
    return result


def align_legu_pe_percentile(index_code: str, dates, *, force: bool = False) -> pd.Series:
    return _align_col(fetch_legu_pe_history(index_code, force=force), dates, "legu_pe_pct")


def align_legu_pb_percentile(index_code: str, dates, *, force: bool = False) -> pd.Series:
    """乐咕 PB 接口无历史分位列，与 legu_pe 对齐留空；用自算 pb_percentile。"""
    return pd.Series(float("nan"), index=range(len(dates)), dtype="float64")


def align_legu_dividend_percentile(index_code: str, dates, *, force: bool = False) -> pd.Series:
    """乐咕 PE 接口无股息分位列；用自算 dividend_percentile。"""
    return pd.Series(float("nan"), index=range(len(dates)), dtype="float64")
