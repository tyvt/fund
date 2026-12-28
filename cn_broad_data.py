"""A 股宽基指数（科创50）估值序列构建。"""

from datetime import date

import pandas as pd

from config import CN_BROAD_INDICES, get_cn_broad_signal_config
from danjuan_data import build_danjuan_valuation_history, is_danjuan_index
from market_data import (
    asof_datetime,
    attach_bond_yield,
    get_gov_bond_yield_history,
    get_index_perf_history,
    read_indicator_history,
    rolling_percentile_series,
)
from dividend_data import calibrate_dividend_ratio
from index_meta import get_cn_broad_total_return_code
from price_position import attach_ma_trend_with_warmup, attach_pct_above_low, attach_pct_below_high, attach_year_range_position, row_price_position_fields
from signal_format import merge_history_meta

CN_BROAD_INDEX_BY_CODE = {item["code"]: item for item in CN_BROAD_INDICES}


def _load_full_price_history(index_code, end_date=None):
    """加载缓存中该指数全量真实日收盘价（不截断起点），供 MA200 预热使用。"""
    if is_danjuan_index(index_code):
        from danjuan_data import fetch_danjuan_price_history

        return fetch_danjuan_price_history(index_code)
    return get_index_perf_history(index_code, start_date=None, end_date=end_date, years=None)


def attach_cn_broad_total_return_close(panel, index_code: str):
    """合并宽基全收益收盘价（H 代码 perf），用于官方回测估值与 XIRR 口径。"""
    if panel is None or panel.empty or "date" not in panel.columns:
        return panel
    tr_code = get_cn_broad_total_return_code(index_code)
    if not tr_code:
        out = panel.copy()
        out["total_return_close"] = out["close"]
        return out
    start = panel["date"].min()
    end = panel["date"].max()
    if hasattr(start, "strftime"):
        start_s = start.strftime("%Y%m%d")
        end_s = end.strftime("%Y%m%d")
    else:
        start_s = str(start).replace("-", "")
        end_s = str(end).replace("-", "")
    tr_hist = get_index_perf_history(tr_code, start_s, end_s)
    if tr_hist is None or tr_hist.empty:
        out = panel.copy()
        out["total_return_close"] = out["close"]
        return out
    tr = tr_hist[["date", "close"]].rename(columns={"close": "total_return_close"})
    out = panel.copy()
    out["date"] = pd.to_datetime(out["date"]).dt.date
    tr["date"] = pd.to_datetime(tr["date"]).dt.date
    out = out.merge(tr, on="date", how="left")
    out["total_return_close"] = out["total_return_close"].fillna(out["close"])
    return out


def read_cn_broad_indicator(index_code):
    """读取官方指标文件（近约 20 个交易日）。"""
    return read_indicator_history(index_code)


def _apply_pe_jump_freeze(panel, cfg, *, last_only=False):
    """调样日口径切换保护：沿用前日 PE 与分位，避免拼接假极值触发清仓。

    ``last_only=True`` 仅处理最新一行（当日建议快照），并返回标注文案；
    ``last_only=False`` 对全历史序列逐日应用（回测/图表与信号同源）。
    连续跳变天数达到 ``pe_freeze_max_days`` 后接受新值，不再冻结。
    """
    if not cfg.get("pe_jump_freeze_enabled", True):
        return None
    if panel is None or len(panel) < 2:
        return None
    threshold = float(cfg.get("pe_jump_freeze_pct", 30)) / 100.0
    max_days = int(cfg.get("pe_freeze_max_days", 3))
    pe = pd.to_numeric(panel["pe"], errors="coerce")
    freeze_note = "调样日估值口径切换，分位沿用前值"

    if last_only:
        frozen_days = 0
        for i in range(len(pe) - 1, 0, -1):
            cur, prev = pe.iloc[i], pe.iloc[i - 1]
            if pd.isna(cur) or pd.isna(prev) or prev == 0:
                break
            if abs(cur / prev - 1) > threshold:
                frozen_days += 1
            else:
                break
        if frozen_days == 0 or frozen_days >= max_days:
            return None
        last = panel.index[-1]
        prev_idx = panel.index[-2]
        panel.at[last, "pe"] = pe.iloc[-2]
        if "pe_percentile" in panel.columns:
            panel.at[last, "pe_percentile"] = panel.at[prev_idx, "pe_percentile"]
        return freeze_note

    streak = 0
    for i in range(1, len(pe)):
        cur, prev = pe.iloc[i], pe.iloc[i - 1]
        if pd.isna(cur) or pd.isna(prev) or prev == 0:
            streak = 0
            continue
        if abs(cur / prev - 1) > threshold:
            streak += 1
            if 0 < streak < max_days:
                prev_idx = panel.index[i - 1]
                idx = panel.index[i]
                panel.at[idx, "pe"] = pe.iloc[i - 1]
                if "pe_percentile" in panel.columns:
                    panel.at[idx, "pe_percentile"] = panel.at[
                        prev_idx, "pe_percentile"
                    ]
        else:
            streak = 0
    return None


def _freeze_latest_pe_jump(panel, cfg):
    """兼容别名：仅冻结最新信号一行。"""
    return _apply_pe_jump_freeze(panel, cfg, last_only=True)


def build_cn_broad_valuation_history(
    index_code, start_date=None, end_date=None, bond_history=None
):
    """构建含 PE、股息率、股债利差的历史序列。"""
    if is_danjuan_index(index_code):
        return build_danjuan_valuation_history(
            index_code,
            start_date=start_date,
            end_date=end_date,
            bond_history=bond_history,
        )
    from index_meta import get_index_base_date

    if start_date is None:
        start_date = get_index_base_date(index_code) or "20150101"
    if end_date is None:
        end_date = date.today().strftime("%Y%m%d")
    if bond_history is None:
        bond_history = get_gov_bond_yield_history()

    indicator = read_cn_broad_indicator(index_code)
    div_pe_ratio = calibrate_dividend_ratio(indicator)

    perf = get_index_perf_history(index_code, start_date, end_date)
    if perf is None or perf.empty:
        return None

    panel = perf.sort_values("date").reset_index(drop=True)
    panel = attach_bond_yield(panel, bond_history)

    panel["date_dt"] = asof_datetime(panel["date"])
    if indicator is not None and not indicator.empty:
        official = indicator.copy()
        official["date_dt"] = asof_datetime(official["date"])
        official = official.sort_values("date_dt")
        panel = panel.sort_values("date_dt")
        panel = pd.merge_asof(
            panel,
            official[["date_dt", "pe", "dividend_yield"]].rename(
                columns={
                    "pe": "official_pe",
                    "dividend_yield": "official_div",
                }
            ),
            on="date_dt",
            direction="backward",
        )
        panel["official_pe"] = pd.to_numeric(panel["official_pe"], errors="coerce")
        panel["rolling_pe"] = pd.to_numeric(panel["rolling_pe"], errors="coerce")
        panel["official_div"] = pd.to_numeric(panel["official_div"], errors="coerce")
        # PE 统一为 perf(peg) 单源：官方 indicator P/E1 仅约 41 日历史，
        # 无法支撑 2520 日分位；调样日两源口径同时切换会产生拼接假极值。
        panel["pe"] = panel["rolling_pe"]
        if div_pe_ratio is not None:
            panel["dividend_yield"] = panel["official_div"].combine_first(
                div_pe_ratio / panel["pe"]
            )
        else:
            panel["dividend_yield"] = panel["official_div"]
    else:
        panel["pe"] = panel["rolling_pe"]
        if div_pe_ratio is not None:
            panel["dividend_yield"] = div_pe_ratio / panel["pe"]
        else:
            panel["dividend_yield"] = None

    panel = panel.dropna(subset=["pe", "dividend_yield", "bond_yield"])
    panel["spread"] = panel["dividend_yield"] - panel["bond_yield"]
    import danjuan_data

    if index_code in danjuan_data.CN_BROAD_WEEKLY_PB_CODES:
        panel["pb"] = danjuan_data.align_cn_broad_pb(index_code, panel["date"]).to_numpy(
            dtype=float
        )
    else:
        panel["pb"] = float("nan")
    drop_cols = [
        c
        for c in ("date_dt", "official_pe", "official_div")
        if c in panel.columns
    ]
    if drop_cols:
        panel = panel.drop(columns=drop_cols)
    panel = panel.sort_values("date").reset_index(drop=True)

    # 估值起点仍按 start_date 截断；MA200 斜率仅用缓存中更早的真实收盘价预热。
    warmup_prices = _load_full_price_history(index_code, end_date=end_date)
    if warmup_prices is not None and not warmup_prices.empty:
        panel = attach_ma_trend_with_warmup(
            panel,
            warmup_prices,
            ma_days=get_cn_broad_signal_config(index_code)["buy_trend_ma_days"],
            slope_lookback=get_cn_broad_signal_config(index_code)[
                "buy_trend_slope_lookback_days"
            ],
        )
    return panel


def _recent_pe_confirm_streak(panel, trim_pe_pct, confirm_days):
    """从快照历史面板尾部计算连续多少个交易日自身 PE 分位≥阈值（跨进程恢复）。"""
    if panel is None or panel.empty or "pe_percentile" not in panel.columns:
        return 0
    recent = pd.to_numeric(panel.tail(confirm_days)["pe_percentile"], errors="coerce")
    streak = 0
    for val in recent.iloc[::-1]:
        if pd.notna(val) and float(val) >= float(trim_pe_pct):
            streak += 1
        else:
            break
    return streak


def attach_cn_broad_percentiles(panel, index_code, window=None, min_days=None):
    """为 PE、PB、股息率、股债利差计算滚动历史分位。"""
    if panel is None or panel.empty:
        return None

    cfg = get_cn_broad_signal_config(index_code)
    window = window if window is not None else cfg["percentile_window"]
    min_days = min_days if min_days is not None else cfg["percentile_min_days"]
    lookback_days = cfg["buy_low_lookback_days"]
    high_lookback_days = cfg.get("buy_high_lookback_days", 252)

    out = panel.copy()
    close = pd.to_numeric(out["close"], errors="coerce")
    out["ma20"] = close.rolling(20).mean()
    out["ret20"] = close / close.shift(20) - 1
    out["dd60"] = close / close.rolling(60).max() - 1
    out["pe_percentile"] = rolling_percentile_series(out["pe"], window, min_days)
    pb_series = (
        out["pb"] if "pb" in out.columns
        else pd.Series(float("nan"), index=out.index, dtype="float64")
    )
    out["pb_percentile"] = rolling_percentile_series(pb_series, window, min_days)
    out["dividend_percentile"] = rolling_percentile_series(
        out["dividend_yield"], window, min_days
    )
    out["spread_percentile"] = rolling_percentile_series(
        out["spread"], window, min_days
    )
    out = attach_pct_above_low(out, lookback_days=lookback_days)
    out = attach_pct_below_high(out, lookback_days=high_lookback_days)
    out = attach_year_range_position(
        out, lookback_days=cfg["buy_range_lookback_days"]
    )
    out = attach_ma_trend_with_warmup(
        out,
        _load_full_price_history(index_code),
        ma_days=cfg["buy_trend_ma_days"],
        slope_lookback=cfg["buy_trend_slope_lookback_days"],
    )
    # 成交额缩量比：当日成交额 / 近 N 日均成交额（转折点缩量判据；缺列时为 NaN）
    vol_days = int(cfg.get("buy_volume_ma_days") or 60)
    if "trading_value" in out.columns:
        _tv = pd.to_numeric(out["trading_value"], errors="coerce")
        _tv_mean = _tv.rolling(vol_days, min_periods=max(1, vol_days // 2)).mean()
        out["volume_ratio"] = _tv / _tv_mean
    else:
        out["volume_ratio"] = float("nan")
    from cyb_data import _market_pe_percentile_by_date

    # 面板 date 为 datetime64，而映射 key 是 "%Y-%m-%d" 字符串；需先转换再 map，
    # 与 cyb_data._attach_market_pe_percentile 口径一致，否则整列 miss→全否决。
    _mkt_dates = pd.to_datetime(out["date"], errors="coerce").dt.strftime("%Y-%m-%d")
    out["market_pe_percentile"] = _mkt_dates.map(_market_pe_percentile_by_date())
    if index_code in ("399006", "000688"):
        from danjuan_data import attach_weekly_valuation_percentiles

        out = attach_weekly_valuation_percentiles(out, index_code)
    return out


def fetch_cn_broad_snapshot(index_code, bond_history=None):
    """拉取最新指标与历史分位。"""
    from data_cache import run_memo

    def _build():
        return _fetch_cn_broad_snapshot_uncached(index_code, bond_history)

    return run_memo(f"cn_broad:{index_code}", _build)


def _fetch_cn_broad_snapshot_uncached(index_code, bond_history=None):
    """拉取最新指标与历史分位（无进程内记忆）。"""
    meta = CN_BROAD_INDEX_BY_CODE.get(index_code)
    if meta is None:
        raise ValueError(f"未知宽基指数代码: {index_code}")

    if bond_history is None:
        bond_history = get_gov_bond_yield_history()

    panel = build_cn_broad_valuation_history(
        index_code, bond_history=bond_history
    )
    if panel is None or panel.empty:
        raise RuntimeError(f"无法构建 {meta['name']} 估值历史序列")

    panel = attach_cn_broad_percentiles(panel, index_code)
    cfg = get_cn_broad_signal_config(index_code)
    # 调样日口径切换保护仅作用于最新信号；历史回测重放不调用本函数。
    pe_freeze_note = _freeze_latest_pe_jump(panel, cfg)
    from price_position import attach_since_buy_low_column
    from cn_broad_signal import evaluate_cn_broad_buy

    def _live_buy(row):
        from sell_trailing import row_field

        return evaluate_cn_broad_buy(
            {
                "code": index_code,
                "pe": row_field(row, "pe"),
                "pb": row_field(row, "pb"),
                "volume_ratio": row_field(row, "volume_ratio"),
                "pe_percentile": row_field(row, "pe_percentile"),
                "pb_percentile": row_field(row, "pb_percentile"),
                "dividend_percentile": row_field(row, "dividend_percentile"),
                "spread_percentile": row_field(row, "spread_percentile"),
                "dividend_yield": row_field(row, "dividend_yield"),
                "pct_above_low": row_field(row, "pct_above_low"),
                "pct_above_low_since_buy": row_field(row, "pct_above_low_since_buy"),
                "pct_below_high": row_field(row, "pct_below_high"),
                "year_range_position": row_field(row, "year_range_position"),
                "ma_slope_pct": row_field(row, "ma_slope_pct"),
            },
            buy_only=True,
        )["is_buy"]

    panel = attach_since_buy_low_column(panel, _live_buy, index_code=index_code)
    latest_row = panel.iloc[-1]
    pe = float(latest_row["pe"])
    dividend_yield = float(latest_row["dividend_yield"])
    bond_yield = float(latest_row["bond_yield"])
    spread = float(latest_row["spread"])

    snapshot = {
        "code": meta["code"],
        "name": meta["name"],
        "date": latest_row["date"],
        "close": float(latest_row["close"]),
        "pe": pe,
        "pb": (
            float(latest_row["pb"])
            if pd.notna(latest_row.get("pb"))
            else None
        ),
        "volume_ratio": (
            float(latest_row["volume_ratio"])
            if pd.notna(latest_row.get("volume_ratio"))
            else None
        ),
        "dividend_yield": dividend_yield,
        "bond_yield": bond_yield,
        "spread": spread,
        "pe_percentile": latest_row["pe_percentile"],
        "pb_percentile": (
            float(latest_row["pb_percentile"])
            if pd.notna(latest_row.get("pb_percentile"))
            else None
        ),
        "pe_freeze_note": pe_freeze_note,
        "dividend_percentile": latest_row["dividend_percentile"],
        "spread_percentile": latest_row["spread_percentile"],
        "market_pe_percentile": (
            float(latest_row["market_pe_percentile"])
            if pd.notna(latest_row.get("market_pe_percentile"))
            else None
        ),
        "weekly_pe_pct": (
            float(latest_row["weekly_pe_pct"])
            if pd.notna(latest_row.get("weekly_pe_pct"))
            else None
        ),
        "weekly_pb_pct": (
            float(latest_row["weekly_pb_pct"])
            if pd.notna(latest_row.get("weekly_pb_pct"))
            else None
        ),
        "pct_above_low": (
            float(latest_row["pct_above_low"])
            if pd.notna(latest_row.get("pct_above_low"))
            else None
        ),
        "pct_above_low_since_buy": (
            float(latest_row["pct_above_low_since_buy"])
            if pd.notna(latest_row.get("pct_above_low_since_buy"))
            else None
        ),
        "pct_below_high": (
            float(latest_row["pct_below_high"])
            if pd.notna(latest_row.get("pct_below_high"))
            else None
        ),
        "year_range_position": (
            float(latest_row["year_range_position"])
            if pd.notna(latest_row.get("year_range_position"))
            else None
        ),
        "ma_slope_pct": (
            float(latest_row["ma_slope_pct"])
            if pd.notna(latest_row.get("ma_slope_pct"))
            else None
        ),
        "ma20": (
            float(latest_row["ma20"]) if pd.notna(latest_row.get("ma20")) else None
        ),
        "ret20": (
            float(latest_row["ret20"]) if pd.notna(latest_row.get("ret20")) else None
        ),
        "dd60": (
            float(latest_row["dd60"]) if pd.notna(latest_row.get("dd60")) else None
        ),
        "pe_confirm_streak": _recent_pe_confirm_streak(
            panel,
            float(cfg.get("sell_momentum_trim_pe_pct", 90.0)),
            int(cfg.get("sell_momentum_confirm_days", 3)),
        ),
        "below_ma": (
            bool(latest_row["below_ma"])
            if pd.notna(latest_row.get("below_ma"))
            else None
        ),
        "high_lookback_days": cfg.get("buy_high_lookback_days", 252),
        "pb": (
            float(latest_row["pb"])
            if pd.notna(latest_row.get("pb"))
            else None
        ),
        "volume_ratio": (
            float(latest_row["volume_ratio"])
            if pd.notna(latest_row.get("volume_ratio"))
            else None
        ),
        "history_days": int(panel["pe"].notna().sum()),
        "panel": panel,
        **row_price_position_fields(latest_row),
    }
    from cn_broad_signal import (
        evaluate_cn_broad_buy,
        evaluate_cn_broad_sell_from_panel,
    )
    from sell_trailing import (
        BUY_SIGNAL_COL,
        attach_buy_signal_column,
        compute_peak_since_last_buy_from_column,
        compute_recent_signal_buy_avg_from_column,
        last_buy_date_from_column,
        row_field,
    )

    def _row_snap(row):
        return {
            "code": index_code,
            "close": row_field(row, "close"),
            "pe": row_field(row, "pe"),
            "pb": row_field(row, "pb"),
            "volume_ratio": row_field(row, "volume_ratio"),
            "pe_percentile": row_field(row, "pe_percentile"),
            "pb_percentile": row_field(row, "pb_percentile"),
            "spread_percentile": row_field(row, "spread_percentile"),
            "dividend_yield": row_field(row, "dividend_yield"),
            "market_pe_percentile": row_field(row, "market_pe_percentile"),
            "weekly_pe_pct": row_field(row, "weekly_pe_pct"),
            "weekly_pb_pct": row_field(row, "weekly_pb_pct"),
            "pct_above_low": row_field(row, "pct_above_low"),
            "pct_below_high": row_field(row, "pct_below_high"),
            "year_range_position": row_field(row, "year_range_position"),
            "ma_slope_pct": row_field(row, "ma_slope_pct"),
            "ma20": row_field(row, "ma20"),
            "ret20": row_field(row, "ret20"),
            "dd60": row_field(row, "dd60"),
        }

    def _buy_eval(snap):
        return evaluate_cn_broad_buy({**snap, "code": index_code}, buy_only=True)

    panel = attach_buy_signal_column(panel, _buy_eval, _row_snap)
    lookback = cfg.get("sell_cost_lookback_days", 252)
    snapshot["recent_signal_buy_avg"] = compute_recent_signal_buy_avg_from_column(
        panel,
        lookback_days=lookback,
    )
    snapshot["peak_since_last_buy"] = compute_peak_since_last_buy_from_column(panel)
    decision = evaluate_cn_broad_sell_from_panel(
        index_code, panel, BUY_SIGNAL_COL, cfg=cfg
    )
    snapshot["_sell_eval"] = {
        "is_sell": bool(decision["is_sell"]),
        "fraction": float(decision["fraction"]),
        "reason": decision.get("reason"),
    }
    from sell_trailing import last_buy_signal_price_from_column

    snapshot["last_buy_signal_price"] = last_buy_signal_price_from_column(panel)
    last_buy_date = last_buy_date_from_column(panel)
    if last_buy_date is not None:
        snapshot["days_since_last_buy"] = (
            pd.Timestamp(latest_row["date"]) - pd.Timestamp(last_buy_date)
        ).days
    return merge_history_meta(snapshot, panel)
