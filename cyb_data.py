"""创业板指（399006）估值数据拉取与历史分位计算。"""

import akshare as ak
import numpy as np
import pandas as pd

from config import (
    BUY_RANGE_LOOKBACK_DAYS,
    BUY_TREND_MA_DAYS,
    BUY_TREND_SLOPE_LOOKBACK_DAYS,
    CYB_BUY_HIGH_LOOKBACK_DAYS,
    CYB_BUY_LOW_LOOKBACK_DAYS,
    CYB_DIV_PERCENTILE_WINDOW,
    CYB_INDEX,
    CYB_PERCENTILE_MIN_DAYS,
    CYB_PERCENTILE_WINDOW,
    DATA_CACHE_DIR,
)
from data_cache import get_or_fetch_dataframe
from market_data import rolling_percentile_series
from price_position import (
    attach_ma_trend,
    attach_pct_above_low,
    attach_pct_below_high,
    attach_year_range_position,
    row_price_position_fields,
)
from signal_format import merge_history_meta

CYB_CODE = CYB_INDEX["code"]
CYB_NAME = CYB_INDEX["name"]
CYB_DAILY_SYMBOL = "sz399006"


def fetch_cyb_pe_history():
    """创业板 PE 周频历史（蛋卷 SZ399006，2016-12-22 起，不拼接旧月频）。"""
    from danjuan_data import fetch_danjuan_weekly_valuation

    return fetch_danjuan_weekly_valuation(CYB_CODE, "pe")


def fetch_cyb_pe_szse_official():
    """兼容别名：指向创业板周频 PE（原乐咕/深交所月频口径已停用）。"""
    return fetch_cyb_pe_history()


def fetch_cyb_pb_history():
    """创业板 PB 周频历史（蛋卷 SZ399006，2016-12-22 起，不拼接旧月频）。"""
    from danjuan_data import fetch_danjuan_weekly_valuation

    return fetch_danjuan_weekly_valuation(CYB_CODE, "pb")


def fetch_cyb_dividend_history():
    """乐咕乐股创业板板块股息率（日度，单位为百分比数值）。"""
    def _fetch():
        df = ak.stock_a_gxl_lg(symbol="创业板")
        out = df.rename(columns={"日期": "date", "股息率": "dividend_yield"})
        out["date"] = pd.to_datetime(out["date"])
        out["dividend_yield"] = pd.to_numeric(out["dividend_yield"], errors="coerce") / 100
        return out.dropna(subset=["date", "dividend_yield"]).sort_values("date").reset_index(
            drop=True
        )

    return get_or_fetch_dataframe("cyb_dividend", _fetch, subdir="cyb")


def fetch_cyb_price_history():
    """创业板指日线收盘价（用于波动率）。"""
    def _fetch():
        df = ak.stock_zh_index_daily(symbol=CYB_DAILY_SYMBOL)
        out = df.rename(columns={"date": "date", "close": "close"})
        out["date"] = pd.to_datetime(out["date"])
        out["close"] = pd.to_numeric(out["close"], errors="coerce")
        return out.dropna(subset=["date", "close"]).sort_values("date").reset_index(drop=True)

    return get_or_fetch_dataframe("cyb_price", _fetch, subdir="cyb")


def build_cyb_valuation_panel():
    """合并周频 PE/PB 与日频股息率为日度估值面板。

    蛋卷周频 PE/PB 按 14 天容忍 merge_asof(backward) 对齐日线价格，仅取估值
    发布日及之前已发布的周频值；不插值、不按收盘价折算、不拼接旧月频。
    """
    from danjuan_data import MAX_VALUATION_STALE_DAYS

    pb = fetch_cyb_pb_history()
    pe = fetch_cyb_pe_history()
    dividend = fetch_cyb_dividend_history()
    prices = fetch_cyb_price_history()

    panel = prices[["date", "close"]].dropna(subset=["date", "close"]).sort_values("date").reset_index(drop=True)
    panel["_date_dt"] = pd.to_datetime(panel["date"])
    tolerance = pd.Timedelta(days=MAX_VALUATION_STALE_DAYS)
    for kind, src in (("pb", pb), ("pe", pe)):
        val = (
            src[["date", kind]]
            .dropna(subset=["date", kind])
            .drop_duplicates("date", keep="last")
            .sort_values("date")
        )
        val["_val_dt"] = pd.to_datetime(val["date"])
        val["_asof_dt"] = val["_val_dt"]
        panel = pd.merge_asof(
            panel.sort_values("_date_dt"),
            val[["_val_dt", "_asof_dt", kind]],
            left_on="_date_dt",
            right_on="_val_dt",
            direction="backward",
            tolerance=tolerance,
        )
        stale_days = (panel["_date_dt"] - panel["_asof_dt"]).dt.days
        panel[kind] = pd.to_numeric(panel[kind], errors="coerce").where(
            stale_days <= MAX_VALUATION_STALE_DAYS
        )
        panel = panel.drop(columns=["_val_dt", "_asof_dt"])
    dividend_src = dividend[["date", "dividend_yield"]].dropna(
        subset=["date", "dividend_yield"]
    ).sort_values("date")
    panel = pd.merge_asof(
        panel,
        dividend_src,
        on="date",
        direction="backward",
    )
    panel = panel.dropna(subset=["pe", "pb", "dividend_yield"])
    panel["date_only"] = panel["date"].dt.date
    drop_cols = ["_date_dt", "close"]
    panel = panel.drop(columns=[c for c in drop_cols if c in panel.columns])
    return panel.reset_index(drop=True)


def compute_annualized_volatility(price_history, window=252):
    """基于日收益率计算年化波动率。"""
    if price_history is None or price_history.empty:
        return None
    prices = price_history.sort_values("date").copy()
    prices["ret"] = prices["close"].pct_change()
    recent = prices["ret"].dropna().tail(window)
    if len(recent) < window // 2:
        return None
    return float(recent.std() * (252**0.5))


_MARKET_PE_CODE = "000906"  # 中证全指：仓库既有的「全市场 PE」代理，近似万得全A


def _market_pe_percentile_by_date():
    """全市场 PE 滚动分位（000906），返回 date(str)->分位 的映射。

    口径与 A/B 一致：rolling_percentile_series(pe, 2520, 120)，按 perf 日期建键；
    逐日向前填充（AsOf）后与创业板面板按日期对齐，不使用未来数据。
    """
    from data_cache import load_dataframe

    perf = load_dataframe(DATA_CACHE_DIR / "cn" / f"index_perf_{_MARKET_PE_CODE}.csv")
    if perf is None or perf.empty or "rolling_pe" not in perf.columns:
        return {}
    perf = perf.sort_values("date")
    dates = pd.to_datetime(perf["date"], errors="coerce").dt.strftime("%Y-%m-%d")
    pe = pd.to_numeric(perf["rolling_pe"], errors="coerce").to_numpy(dtype=float)
    pct = rolling_percentile_series(pe, CYB_PERCENTILE_WINDOW, CYB_PERCENTILE_MIN_DAYS)
    valid = [(d, p) for d, p in zip(dates, pct) if isinstance(d, str) and pd.notna(p)]
    return dict(valid)


def _attach_market_pe_percentile(out):
    """为面板追加 market_pe_percentile 列（无条件生成，缺失记 NaN）。"""
    mapping = _market_pe_percentile_by_date()
    if not mapping:
        out["market_pe_percentile"] = np.nan
        return out
    dts = pd.to_datetime(out["date"], errors="coerce").dt.strftime("%Y-%m-%d")
    out["market_pe_percentile"] = dts.map(mapping)
    return out


def attach_percentiles(
    panel,
    window=CYB_PERCENTILE_WINDOW,
    div_window=CYB_DIV_PERCENTILE_WINDOW,
    min_days=CYB_PERCENTILE_MIN_DAYS,
):
    """计算 PE、PB、股息率滚动历史分位。"""
    if panel is None or panel.empty:
        return None

    out = panel.copy()
    out["pe_percentile"] = rolling_percentile_series(out["pe"], window, min_days)
    out["pb_percentile"] = rolling_percentile_series(out["pb"], window, min_days)
    out["dividend_percentile"] = rolling_percentile_series(
        out["dividend_yield"], div_window, min_days
    )
    out = _attach_market_pe_percentile(out)
    from danjuan_data import attach_weekly_valuation_percentiles

    out = attach_weekly_valuation_percentiles(out, "399006")
    return out


def fetch_cyb_snapshot():
    """拉取创业板指最新估值指标与历史分位。"""
    from data_cache import run_memo

    return run_memo("cyb:default", _fetch_cyb_snapshot_uncached)


def _fetch_cyb_snapshot_uncached():
    """拉取创业板指最新估值指标与历史分位（无进程内记忆）。"""
    panel = build_cyb_valuation_panel()
    if panel is None or panel.empty:
        raise RuntimeError("无法构建创业板指估值历史序列")

    panel = attach_percentiles(panel)
    price_history = fetch_cyb_price_history()
    price_history["date_only"] = pd.to_datetime(price_history["date"]).dt.date
    panel = panel.merge(
        price_history[["date_only", "close"]],
        on="date_only",
        how="left",
    )
    panel = attach_pct_above_low(panel, lookback_days=CYB_BUY_LOW_LOOKBACK_DAYS)
    panel = attach_pct_below_high(
        panel, lookback_days=CYB_BUY_HIGH_LOOKBACK_DAYS
    )
    panel = attach_year_range_position(
        panel, lookback_days=BUY_RANGE_LOOKBACK_DAYS, date_col="date_only"
    )
    panel = attach_ma_trend(
        panel,
        ma_days=BUY_TREND_MA_DAYS,
        slope_lookback=BUY_TREND_SLOPE_LOOKBACK_DAYS,
    )
    latest = panel.iloc[-1]
    volatility = compute_annualized_volatility(price_history)
    pct_above_low = (
        float(latest["pct_above_low"])
        if pd.notna(latest.get("pct_above_low"))
        else None
    )

    pe = float(latest["pe"])
    pb = float(latest["pb"])
    dividend_yield = float(latest["dividend_yield"])

    snapshot = {
        "code": CYB_CODE,
        "name": CYB_NAME,
        "date": latest["date_only"],
        "close": float(latest["close"]),
        "pe": pe,
        "pb": pb,
        "dividend_yield": dividend_yield,
        "pe_percentile": latest["pe_percentile"],
        "pb_percentile": latest["pb_percentile"],
        "market_pe_percentile": latest.get("market_pe_percentile"),
        "weekly_pe_pct": latest.get("weekly_pe_pct"),
        "weekly_pb_pct": latest.get("weekly_pb_pct"),
        "dividend_percentile": latest["dividend_percentile"],
        "pct_above_low": pct_above_low,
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
        "below_ma": (
            bool(latest["below_ma"])
            if pd.notna(latest.get("below_ma"))
            else None
        ),
        "volatility": volatility,
        "history_days": int(panel["pe"].notna().sum()),
        "panel": panel,
        "high_lookback_days": CYB_BUY_HIGH_LOOKBACK_DAYS,
        **row_price_position_fields(latest),
    }
    from cyb_signal import evaluate_cyb_signal
    from sell_trailing import (
        attach_buy_signal_column,
        compute_peak_since_last_buy_from_column,
        compute_recent_signal_buy_avg_from_column,
        last_buy_date_from_column,
        last_buy_signal_price_from_column,
        row_field,
    )

    def _row_snap(row):
        return {
            "pe": row_field(row, "pe"),
            "pb": row_field(row, "pb"),
            "pe_percentile": row_field(row, "pe_percentile"),
            "pb_percentile": row_field(row, "pb_percentile"),
            "pct_above_low": row_field(row, "pct_above_low"),
            "pct_above_low_since_buy": row_field(row, "pct_above_low_since_buy"),
            "pct_below_high": row_field(row, "pct_below_high"),
            "year_range_position": row_field(row, "year_range_position"),
            "ma_slope_pct": row_field(row, "ma_slope_pct"),
        }

    from price_position import attach_since_buy_low_column

    panel = attach_since_buy_low_column(
        panel,
        lambda r: evaluate_cyb_signal(_row_snap(r))["is_buy"],
        index_code=CYB_CODE,
    )
    panel = attach_buy_signal_column(panel, evaluate_cyb_signal, _row_snap)
    latest = panel.iloc[-1]
    snapshot["pct_above_low_since_buy"] = (
        float(latest["pct_above_low_since_buy"])
        if pd.notna(latest.get("pct_above_low_since_buy"))
        else None
    )
    snapshot["recent_signal_buy_avg"] = compute_recent_signal_buy_avg_from_column(
        panel,
        lookback_days=CYB_BUY_HIGH_LOOKBACK_DAYS,
    )
    snapshot["peak_since_last_buy"] = compute_peak_since_last_buy_from_column(panel)
    snapshot["last_buy_signal_price"] = last_buy_signal_price_from_column(panel)
    last_buy_date = last_buy_date_from_column(panel, date_col="date_only")
    if last_buy_date is not None:
        snapshot["days_since_last_buy"] = (
            pd.Timestamp(latest["date_only"]) - pd.Timestamp(last_buy_date)
        ).days
    return merge_history_meta(snapshot, panel, date_col="date_only")
