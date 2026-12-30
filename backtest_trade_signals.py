"""按当前买入/卖出标准回测波段交易收益（库模块，供优化脚本等调用）。"""

from dataclasses import dataclass, field

import pandas as pd

from backtest_metrics import (
    compute_trade_path_risk_metrics,
    index_daily_returns,
    sharpe_ratio,
)
from backtest_buy_signals import (
    BACKTEST_RETURN_FOOTNOTE,
    CN_BROAD_BACKTEST_INDICES,
    BacktestRange,
    EXCLUDED_RANKING_NOTE,
    US_INDEX_META,
    US_INDEX_NOTES,
    _count_buy_days,
    _us_buy_snapshot,
    is_ranking_excluded,
)
from cn_broad_signal import evaluate_cn_broad_buy
from price_position import _format_pct_threshold
from config import (
    BACKTEST_RISK_FREE_RATE,
    INDICES,
    CYB_BUY_MAX_ABOVE_LOW_PCT,
    CYB_INDEX,
    CYB_SELL_ENABLED,
    cn_broad_sell_enabled,
    cn_broad_any_sell_enabled,
    cn_broad_trailing_sell_enabled,
    format_backtest_amount_note,
    get_backtest_buy_amount,
    get_chart_buy_amount,
    get_cn_broad_signal_config,
    get_us_index_sell_config,
    BACKTEST_OUTPUT_DIR,
    resolve_backtest_amounts,
    US_INDEX_KEYS,
    us_index_sell_enabled,
)
from buy_amount_config import resolve_simulate_amount
from cyb_signal import evaluate_cyb_signal
from dividend_data import is_buy_signal_row
from sell_trailing import _normalize_sell_result, simulate_trades_trailing

BACKTEST_DIR = BACKTEST_OUTPUT_DIR
DEFAULT_START = "2015-01-01"


@dataclass
class TradeResult:
    code: str
    name: str
    has_sell: bool
    buy_count: int = 0
    sell_count: int = 0
    total_bought: float = 0.0
    total_sold: float = 0.0
    final_units: float = 0.0
    final_price: float = 0.0
    final_date: object = None
    final_value: float = 0.0
    profit: float = 0.0
    return_pct: float | None = None
    sharpe_ratio: float | None = None
    benchmark_sharpe: float | None = None
    max_drawdown_pct: float | None = None
    calmar_ratio: float | None = None
    ulcer_index: float | None = None
    annualized_return_pct: float | None = None
    xirr_pct: float | None = None
    deployed_annualized_return_pct: float | None = None
    capital_utilization_pct: float | None = None
    time_in_market_pct: float | None = None
    note: str = "日频，每交易日评估"
    buy_dates: list = field(default_factory=list)
    sell_dates: list = field(default_factory=list)


def _trade_result_fields(stats: dict) -> dict:
    skip = {"code", "name", "has_sell", "note"}
    allowed = set(TradeResult.__dataclass_fields__) - skip
    return {k: stats[k] for k in allowed if k in stats}


def _excluded_trade_result(
    code,
    name,
    panel,
    start_date,
    end_date,
    buy_fn,
    has_sell=False,
    date_col="date",
):
    """未参与额度分配时，仍输出买卖信号统计（投入/收益为 0）。"""
    date_range = BacktestRange(
        start=start_date,
        end=end_date,
        label=f"{start_date}_{end_date or 'present'}",
    )
    counted = _count_buy_days(panel, date_range, buy_fn, date_col=date_col)
    if not counted:
        return None
    return TradeResult(
        code=code,
        name=name,
        has_sell=has_sell,
        buy_count=counted["buy_days"],
        sell_count=0,
        total_bought=0.0,
        note=EXCLUDED_RANKING_NOTE,
    )


def _skip_or_excluded_trade(
    amt, amounts, code, panel, start_date, end_date, buy_fn, name, **kwargs
):
    """amt==0 时：非末位指数跳过，末位指数仍输出统计行。"""
    if not amounts or amt != 0:
        return None
    if not is_ranking_excluded(code, amounts):
        return []
    result = _excluded_trade_result(
        code, name, panel, start_date, end_date, buy_fn, **kwargs
    )
    return [result] if result else []


def _row_date(row, date_col="date"):
    if date_col == "date_only":
        return pd.Timestamp(row["date_only"])
    return pd.Timestamp(row[date_col])


def _filter_panel(panel, start_date, end_date, date_col="date"):
    if panel is None or panel.empty:
        return panel.copy() if panel is not None else pd.DataFrame()
    work = panel.copy()
    if date_col == "date_only":
        work["_dt"] = pd.to_datetime(work["date_only"])
    else:
        work["_dt"] = pd.to_datetime(work[date_col])
    mask = pd.Series(True, index=work.index)
    if start_date:
        mask &= work["_dt"] >= pd.Timestamp(start_date)
    if end_date:
        mask &= work["_dt"] <= pd.Timestamp(end_date)
    return work.loc[mask].dropna(subset=["close"])


# A 方案单一粗移动止盈：三指数统一口径（浮盈≥50% 且自峰值回撤≥15% 且持有≥90日）。
# 旧估值分档 / 利差 / MA200 / PEG / TTM-PE 卖出逻辑已删除；创业板为两条件移动止盈（无持有天数）。
_UNIFIED_SELL_TRAILING = {
    "trailing_drawdown_pct": 0.15,
    "min_unrealized_gain_pct": 0.50,
    "min_hold_days": 90,
}
_CYB_SELL_TRAILING = {
    "trailing_drawdown_pct": 0.15,
    "min_unrealized_gain_pct": 0.50,
    "min_hold_days": None,
}


def _cn_broad_trailing_cfg(code):
    if cn_broad_sell_enabled(code):
        return dict(_UNIFIED_SELL_TRAILING)
    if cn_broad_trailing_sell_enabled(code):
        cfg = get_cn_broad_signal_config(code)
        return {
            "trailing_drawdown_pct": cfg["sell_trailing_drawdown_pct"],
            "min_unrealized_gain_pct": cfg["sell_min_unrealized_gain_pct"],
            "min_hold_days": cfg["sell_trailing_min_hold_days"],
        }
    return None


def _cyb_trailing_cfg():
    if not CYB_SELL_ENABLED:
        return None
    return dict(_CYB_SELL_TRAILING)


def _us_trailing_cfg(key):
    if not us_index_sell_enabled(key):
        return None
    if key.lower() == "spx":
        min_gain = 0.0
    return dict(_UNIFIED_SELL_TRAILING)


def _cooldown_buy_fn(
    panel,
    buy_fn,
    index_code,
    start_date,
    end_date=None,
    date_col="date",
    price_col="close",
):
    """与 backtest_buy_signals 一致：对信号买入日应用冷却期（含大跌解除）。"""
    from buy_cooldown import apply_cooldown_to_mask, buy_cooldown_enabled

    if buy_fn is None or not buy_cooldown_enabled(index_code):
        return buy_fn

    sample = _filter_panel(panel, start_date, end_date, date_col=date_col)
    if sample.empty:
        return buy_fn

    raw = sample.apply(lambda row: bool(buy_fn(row)), axis=1)
    px_col = price_col if price_col in sample.columns else "close"
    prices = sample[px_col] if px_col in sample.columns else None
    cool = apply_cooldown_to_mask(raw, prices=prices, index_code=index_code)
    allowed = {
        pd.Timestamp(sample.loc[i, "_dt"]).strftime("%Y-%m-%d")
        for i, ok in cool.items()
        if ok
    }

    def wrapped(row, _allowed=allowed, _date_col=date_col):
        from sell_trailing import row_field

        dt = row_field(row, "_dt")
        if dt is None:
            dt = row_field(row, _date_col)
        if dt is None:
            return False
        return pd.Timestamp(dt).strftime("%Y-%m-%d") in _allowed

    return wrapped


def _run_index_trades(
    panel,
    code,
    start_date,
    end_date,
    sim_amt,
    buy_fn,
    sell_fn,
    has_sell,
    trailing_cfg=None,
    valuation_sell_fn=None,
    date_col="date",
    valuation_price_col=None,
    capture_state=False,
):
    if valuation_sell_fn is None and has_sell and trailing_cfg is not None:
        if code == CYB_INDEX["code"] and CYB_SELL_ENABLED:
            from cyb_signal import cyb_valuation_sell_fn

            valuation_sell_fn = cyb_valuation_sell_fn
        elif cn_broad_sell_enabled(code):
            from cn_broad_signal import cn_broad_valuation_sell_fn

            valuation_sell_fn = lambda r, c=code: cn_broad_valuation_sell_fn(c, r)

    if has_sell and trailing_cfg is not None:
        return simulate_trades_trailing(
            panel,
            start_date,
            end_date,
            amount=sim_amt,
            date_col=date_col,
            buy_fn=buy_fn,
            valuation_sell_fn=valuation_sell_fn,
            trailing_cfg=trailing_cfg,
            valuation_price_col=valuation_price_col,
            index_code=code,
            capture_state=capture_state,
        )
    return simulate_trades(
        panel,
        start_date,
        end_date,
        amount=sim_amt,
        buy_fn=buy_fn,
        sell_fn=sell_fn,
        has_sell=has_sell,
        date_col=date_col,
        valuation_price_col=valuation_price_col,
        index_code=code,
    )


def _signal_cache_key(row):
    from sell_trailing import row_field

    key = row_field(row, "_dt")
    if key is not None:
        return key
    return row_field(row, "date")


def _cached_signal_pair(eval_pair_fn):
    """同一交易日买卖信号只评估一次，避免 buy_fn/sell_fn 各算一遍。"""
    cache = {}

    def _lookup(row):
        key = _signal_cache_key(row)
        hit = cache.get(key)
        if hit is None:
            hit = eval_pair_fn(row)
            cache[key] = hit
        return hit

    return (lambda row: _lookup(row)[0], lambda row: _lookup(row)[1])


def _cn_broad_row_snapshot(row, index_code):
    from backtest_buy_signals import cn_broad_row_snapshot

    return cn_broad_row_snapshot(row, index_code)


def _cn_broad_signals(row, index_code):
    ev = evaluate_cn_broad_buy(_cn_broad_row_snapshot(row, index_code))
    return ev["is_buy"], ev.get("is_sell", False)


def _cn_broad_signal_fns(index_code):
    return _cached_signal_pair(lambda row, c=index_code: _cn_broad_signals(row, c))


def _cyb_signals(row):
    from sell_trailing import row_field

    ev = evaluate_cyb_signal(
        {
            "pe": row_field(row, "pe"),
            "pb": row_field(row, "pb"),
            "pe_percentile": row_field(row, "pe_percentile"),
            "pb_percentile": row_field(row, "pb_percentile"),
            "market_pe_percentile": row_field(row, "market_pe_percentile"),
            "weekly_pe_pct": row_field(row, "weekly_pe_pct"),
            "weekly_pb_pct": row_field(row, "weekly_pb_pct"),
            "pct_above_low": row_field(row, "pct_above_low"),
            "pct_above_low_since_buy": row_field(row, "pct_above_low_since_buy"),
            "pct_below_high": row_field(row, "pct_below_high"),
            "year_range_position": row_field(row, "year_range_position"),
            "below_ma": row_field(row, "below_ma"),
            "close": row_field(row, "close"),
            "recent_signal_buy_avg": row_field(row, "recent_signal_buy_avg"),
            "peak_since_last_buy": row_field(row, "peak_since_last_buy"),
            "days_since_last_buy": row_field(row, "days_since_last_buy"),
        }
    )
    return ev["is_buy"], ev.get("is_sell", False)


def _cyb_signal_fns():
    return _cached_signal_pair(_cyb_signals)


def _attach_risk_metrics(
    panel,
    start_date,
    end_date,
    amount,
    buy_fn,
    sell_fn,
    has_sell,
    total_return_pct,
    date_col="date",
    valuation_price_col=None,
    stats=None,
):
    """按实际交易路径（真实买卖、回撤加码、移动止盈）附加风险指标。

    优先使用 `stats` 里 `simulate_trades`/`simulate_trades_trailing` 已记录的
    `trade_nav_daily`（现金+持仓市值）与带符号现金流；缺省时回退到按实际口径
    重新模拟一次。最大回撤、夏普、卡玛、Ulcer 均基于剔除现金流后的单位化净值。
    """
    nav_daily = stats.get("trade_nav_daily") if stats else None
    nav_dates = stats.get("trade_nav_dates") if stats else None
    cashflows = stats.get("cashflows") if stats else None
    trading_days = stats.get("trading_days") if stats else None
    if nav_daily is None or cashflows is None:
        # stats 缺路径数据（旧调用方/兼容分支）时无法按实际交易口径计算
        return {}
    if not nav_daily:
        return {}
    risk = compute_trade_path_risk_metrics(
        nav_daily,
        cashflows,
        trading_days or len(nav_daily),
        total_return_pct,
        nav_dates=nav_dates,
    )
    # 基准夏普：同期指数收盘价日收益
    val_col = valuation_price_col or "close"
    sample = _filter_panel(panel, start_date, end_date, date_col=date_col)
    if sample is not None and not sample.empty:
        col = val_col if val_col in sample.columns else "close"
        if col in sample.columns:
            prices = pd.Series(
                sample[col].astype(float).to_numpy(),
                index=pd.DatetimeIndex(pd.to_datetime(sample[date_col])),
            )
            risk["benchmark_sharpe"] = sharpe_ratio(index_daily_returns(prices))
    return risk


def _resolve_buy_amount(amount, row):
    if callable(amount):
        return float(amount(row))
    return float(amount)


def simulate_trades(
    panel,
    start_date,
    end_date=None,
    amount=100.0,
    date_col="date",
    buy_fn=None,
    sell_fn=None,
    has_sell=False,
    valuation_price_col=None,
    index_code=None,
):
    """按日模拟买入/卖出；has_sell=False 时仅买入持有。

    amount 可为固定金额（float），或 amount_fn(row) 按行计算分档金额。
    index_code 用于应用与买入信号回测一致的冷却期。
    """
    if index_code and buy_fn is not None:
        buy_fn = _cooldown_buy_fn(
            panel,
            buy_fn,
            index_code,
            start_date,
            end_date,
            date_col=date_col,
            price_col="close",
        )
    val_col = valuation_price_col or "close"
    sample = _filter_panel(panel, start_date, end_date, date_col=date_col)
    if sample.empty:
        return None

    if val_col not in sample.columns:
        val_col = "close"

    latest = sample.iloc[-1]
    latest_price = float(latest[val_col])
    latest_date = latest["_dt"]

    units = 0.0
    cash = 0.0
    total_bought = 0.0
    total_sold = 0.0
    buy_count = 0
    sell_count = 0
    buy_dates = []
    sell_dates = []

    from backtest_metrics import CapitalTracker

    trade_capital = CapitalTracker()

    cols = sample.columns.tolist()
    for tup in sample.itertuples(index=False, name=None):
        row = dict(zip(cols, tup))
        price = float(row[val_col])
        dt = row["_dt"]
        day = dt.strftime("%Y-%m-%d")
        is_buy = buy_fn(row) if buy_fn else False
        is_sell = (
            _normalize_sell_result(sell_fn(row))[0]
            if sell_fn and has_sell
            else False
        )

        buy_amount = _resolve_buy_amount(amount, row) if is_buy else 0.0
        if is_buy and buy_amount > 0:
            units += buy_amount / price
            total_bought += buy_amount
            buy_count += 1
            buy_dates.append(day)
            trade_capital.record_buy(dt, buy_amount)
        elif is_sell and units > 0:
            proceeds = units * price
            cash += proceeds
            total_sold += proceeds
            trade_capital.record_sell(dt, proceeds)
            units = 0.0
            sell_count += 1
            sell_dates.append(day)

        trade_capital.record_day(units * price)
        trade_capital.record_nav(dt, cash + units * price)

    final_value = total_sold + units * latest_price
    profit = final_value - total_bought
    return_pct = profit / total_bought * 100 if total_bought > 0 else None

    trading_days = len(sample)
    trade_metrics = trade_capital.finalize(
        latest_date, final_value, trading_days, profit, total_bought
    )
    capital = trade_metrics

    return {
        "buy_count": buy_count,
        "sell_count": sell_count,
        "total_bought": total_bought,
        "total_sold": total_sold,
        "final_units": units,
        "final_price": latest_price,
        "final_date": latest_date,
        "final_value": final_value,
        "profit": profit,
        "return_pct": return_pct,
        "buy_dates": buy_dates,
        "sell_dates": sell_dates,
        "trade_nav_daily": trade_capital.trade_nav_daily,
        "trade_nav_dates": trade_capital.trade_nav_dates,
        "cashflows": trade_capital.cashflows(),
        **capital,
    }


def _resolve_trade_amount(
    code,
    base_amt,
    amounts,
    panel,
    start_date,
    end_date,
    buy_fn,
    date_col="date",
):
    buy_fn = _cooldown_buy_fn(
        panel, buy_fn, code, start_date, end_date, date_col=date_col
    )
    return resolve_simulate_amount(
        code, base_amt, amounts, panel, start_date, end_date, buy_fn, date_col
    )


def backtest_all(
    start_date=DEFAULT_START,
    end_date=None,
    amounts=None,
    panels=None,
):
    from concurrent.futures import ThreadPoolExecutor

    from backtest_buy_signals import get_panels
    from buy_amount_ranking import _preload_ranking_panels

    if amounts is None:
        amounts = resolve_backtest_amounts(panels=panels)
    panels = panels or get_panels()
    _preload_ranking_panels(panels)

    results = []

    # 红利低波底仓：按买入信号定投，不设卖点（config/dividend.py 口径）。
    for item in INDICES:
        panel = panels.dividend_panel(item["code"])
        code = item["code"]
        amt = get_backtest_buy_amount(code, amounts)
        buy_fn = lambda r, c=code: is_buy_signal_row(r, c)  # noqa: E731
        excluded = _skip_or_excluded_trade(
            amt,
            amounts,
            code,
            panel,
            start_date,
            end_date,
            buy_fn,
            item["name"],
            date_col="date",
        )
        if excluded is not None:
            results.extend(excluded)
            continue
        sim_amt = _resolve_trade_amount(
            code, amt, amounts, panel, start_date, end_date, buy_fn
        )
        sell_on = False
        stats = _run_index_trades(
            panel,
            code,
            start_date,
            end_date,
            sim_amt,
            buy_fn,
            None,
            sell_on,
            valuation_price_col="total_return_close",
        )
        if stats:
            ret = stats.get("return_pct")
            metrics = _attach_risk_metrics(
                panel,
                start_date,
                end_date,
                amt,
                buy_fn,
                None,
                sell_on,
                ret,
                valuation_price_col="total_return_close",
                stats=stats,
            )
            metrics.pop("trading_days", None)
            stats.update(metrics)
            results.append(
                TradeResult(
                    code=code,
                    name=item["name"],
                    has_sell=sell_on,
                    **_trade_result_fields(stats),
                )
            )

    def _backtest_cn_broad(item):
        panel = panels.cn_broad_panel(item["code"])
        code = item["code"]
        val_col = (
            "total_return_close"
            if "total_return_close" in panel.columns
            else "close"
        )
        amt = get_backtest_buy_amount(code, amounts)
        sell_on = cn_broad_any_sell_enabled(code)
        trail_cfg = _cn_broad_trailing_cfg(code) if sell_on else None
        buy_fn, sell_fn = _cn_broad_signal_fns(code)
        excluded = _skip_or_excluded_trade(
            amt,
            amounts,
            code,
            panel,
            start_date,
            end_date,
            buy_fn,
            item["name"],
            has_sell=sell_on,
        )
        if excluded is not None:
            return excluded
        sim_amt = _resolve_trade_amount(
            code, amt, amounts, panel, start_date, end_date, buy_fn
        )
        stats = _run_index_trades(
            panel,
            code,
            start_date,
            end_date,
            sim_amt,
            buy_fn,
            sell_fn,
            sell_on,
            trailing_cfg=trail_cfg,
            valuation_price_col=val_col,
        )
        if not stats:
            return []
        ret = stats.get("return_pct")
        metrics = _attach_risk_metrics(
            panel,
            start_date,
            end_date,
            amt,
            buy_fn,
            sell_fn,
            sell_on,
            ret,
            stats=stats,
            valuation_price_col=val_col,
        )
        metrics.pop("trading_days", None)
        stats.update(metrics)
        return [
            TradeResult(
                code=code,
                name=item["name"],
                has_sell=sell_on,
                **_trade_result_fields(stats),
            )
        ]

    with ThreadPoolExecutor(max_workers=min(8, max(1, len(CN_BROAD_BACKTEST_INDICES)))) as executor:
        for chunk in executor.map(_backtest_cn_broad, CN_BROAD_BACKTEST_INDICES):
            results.extend(chunk)

    cyb_panel = panels.cyb_panel()
    cyb_code = CYB_INDEX["code"]
    cyb_amt = get_backtest_buy_amount(cyb_code, amounts)
    cyb_buy, cyb_sell = _cyb_signal_fns()
    excluded = _skip_or_excluded_trade(
        cyb_amt,
        amounts,
        cyb_code,
        cyb_panel,
        start_date,
        end_date,
        cyb_buy,
        CYB_INDEX["name"],
        has_sell=CYB_SELL_ENABLED,
        date_col="date",
    )
    if excluded is not None:
        results.extend(excluded)
    elif cyb_amt > 0:
        sim_amt = _resolve_trade_amount(
            cyb_code, cyb_amt, amounts, cyb_panel, start_date, end_date, cyb_buy
        )
        stats = _run_index_trades(
            cyb_panel,
            cyb_code,
            start_date,
            end_date,
            sim_amt,
            cyb_buy,
            cyb_sell,
            CYB_SELL_ENABLED,
            trailing_cfg=_cyb_trailing_cfg(),
            date_col="date",
        )
        if stats:
            ret = stats.get("return_pct")
            metrics = _attach_risk_metrics(
                cyb_panel,
                start_date,
                end_date,
                cyb_amt,
                cyb_buy,
                cyb_sell,
                CYB_SELL_ENABLED,
                ret,
                stats=stats,
            )
            metrics.pop("trading_days", None)
            stats.update(metrics)
            results.append(
                TradeResult(
                    code=CYB_INDEX["code"],
                    name=CYB_INDEX["name"],
                    has_sell=CYB_SELL_ENABLED,
                    **_trade_result_fields(stats),
                )
            )

    for key in US_INDEX_KEYS:
        daily = panels.us_index_panel(key)
        meta = US_INDEX_META[key]
        us_amt = get_backtest_buy_amount(meta["code"], amounts)
        us_buy = lambda r, k=key: _us_buy_snapshot(k, r)
        excluded = _skip_or_excluded_trade(
            us_amt,
            amounts,
            meta["code"],
            daily,
            start_date,
            end_date,
            us_buy,
            meta["name"],
            date_col="date",
        )
        if excluded is not None:
            results.extend(excluded)
            continue
        sim_amt = _resolve_trade_amount(
            meta["code"], us_amt, amounts, daily, start_date, end_date, us_buy
        )
        sell_on = us_index_sell_enabled(key)
        trail_cfg = _us_trailing_cfg(key) if sell_on else None
        stats = _run_index_trades(
            daily,
            meta["code"],
            start_date,
            end_date,
            sim_amt,
            us_buy,
            None,
            sell_on,
            trailing_cfg=trail_cfg,
        )
        if stats:
            ret = stats.get("return_pct")
            metrics = _attach_risk_metrics(
                daily,
                start_date,
                end_date,
                us_amt,
                us_buy,
                None,
                sell_on,
                ret,
                stats=stats,
            )
            metrics.pop("trading_days", None)
            stats.update(metrics)
            results.append(
                TradeResult(
                    code=meta["code"],
                    name=meta["name"],
                    has_sell=sell_on,
                    note=US_INDEX_NOTES[key],
                    **_trade_result_fields(stats),
                )
            )

    return results, None


def _append_sell_dates_column(table, sell_dates):
    from backtest_html import append_sell_dates_column

    return append_sell_dates_column(table, sell_dates)


def resolve_chart_sell_dates(
    code,
    panel,
    start_date,
    end_date,
    amounts,
    buy_fn,
    date_col="date",
    price_col="close",
    capture_state=False,
):
    """按波段回测模拟结果返回图表用卖出日期。"""
    amt = get_chart_buy_amount(code, amounts)
    if amt <= 0:
        return ([], []) if capture_state else []
    sim_amt = _resolve_trade_amount(
        code, amt, amounts, panel, start_date, end_date, buy_fn, date_col
    )
    if sim_amt == 0:
        return ([], []) if capture_state else []

    if cn_broad_any_sell_enabled(code):
        trail_cfg = _cn_broad_trailing_cfg(code)
        if trail_cfg:
            stats = _run_index_trades(
                panel,
                code,
                start_date,
                end_date,
                sim_amt,
                buy_fn,
                lambda r: False,
                True,
                trailing_cfg=trail_cfg,
                date_col=date_col,
                valuation_price_col=price_col,
                capture_state=capture_state,
            )
            if capture_state:
                return (
                    (stats.get("sell_dates", []), stats.get("sell_replay_state", []))
                    if stats else ([], [])
                )
            return stats.get("sell_dates", []) if stats else []

    # 创业板卖出日期：与回测同口径（单一粗移动止盈）
    if code == CYB_INDEX["code"] and CYB_SELL_ENABLED:
        trail_cfg = _cyb_trailing_cfg()
        if trail_cfg:
            stats = _run_index_trades(
                panel,
                code,
                start_date,
                end_date,
                sim_amt,
                buy_fn,
                lambda r: False,
                True,
                trailing_cfg=trail_cfg,
                date_col=date_col,
                valuation_price_col=price_col,
                capture_state=capture_state,
            )
            if capture_state:
                return (
                    (stats.get("sell_dates", []), stats.get("sell_replay_state", []))
                    if stats else ([], [])
                )
            return stats.get("sell_dates", []) if stats else []

    for key, meta in US_INDEX_META.items():
        if meta["code"] != code or not us_index_sell_enabled(key):
            continue
        trail_cfg = _us_trailing_cfg(key)
        if trail_cfg:
            stats = _run_index_trades(
                panel,
                code,
                start_date,
                end_date,
                sim_amt,
                buy_fn,
                lambda r: False,
                True,
                trailing_cfg=trail_cfg,
                date_col=date_col,
                valuation_price_col=price_col,
                capture_state=capture_state,
            )
            if capture_state:
                return (
                    (stats.get("sell_dates", []), stats.get("sell_replay_state", []))
                    if stats else ([], [])
                )
            return stats.get("sell_dates", []) if stats else []

    return ([], []) if capture_state else []


def append_sell_dates_to_chart_table(
    table,
    code,
    panel,
    start_date,
    end_date,
    amounts,
    buy_fn,
    date_col="date",
    price_col="close",
):
    """为图表逐日表附加波段回测卖出日期列。"""
    sell_dates = resolve_chart_sell_dates(
        code,
        panel,
        start_date,
        end_date,
        amounts,
        buy_fn,
        date_col=date_col,
        price_col=price_col,
    )
    return _append_sell_dates_column(table, sell_dates)


def _append_sell_column(table, panel, start_date, end_date, sell_fn, date_col="date"):
    if sell_fn is None or table.empty:
        return table
    work = _filter_panel(panel, start_date, end_date, date_col=date_col)
    sell_by_date = {}
    for _, row in work.iterrows():
        if _normalize_sell_result(sell_fn(row))[0]:
            day = row["_dt"].strftime("%Y-%m-%d")
            sell_by_date[day] = "卖出"
    if not sell_by_date:
        return table
    out = table.copy()
    out["sell"] = out["date"].map(lambda d: sell_by_date.get(d, ""))
    return out


def collect_trade_chart_tables(
    start_date,
    end_date=None,
    amounts=None,
    panels=None,
):
    """收集波段回测各指数图表数据（含买卖标记）。"""
    from backtest_buy_signals import (
        build_daily_table_range,
        daily_conditions_by_code,
        patch_sell_day_cond_json_in_table,
        CYB_INDEX,
    )

    if amounts is None:
        amounts = resolve_backtest_amounts(panels=panels)
    from backtest_buy_signals import get_panels

    panels = panels or get_panels()
    tables = []

    def _maybe_add(
        panel,
        code,
        name,
        buy_fn,
        sell_dates_fn=None,
        date_col="date",
        price_col="close",
        cond_kind=None,
        valuation_col=None,
        sell_replay_state_fn=None,
    ):
        from backtest_buy_signals import BacktestRange, _chart_simulate_amount
        from price_position import LAST_BUY_CHAIN_HIGH_FIELD, chain_high_exempt_active
        from sell_trailing import row_field

        # 用「基础买信号 + 真实卖出日」回放本轮未清仓连续买入链的最高买点；
        # 豁免买点必然低于该最高点，不会抬高它，故与最终买信号回放一致。
        base_buy_fn = buy_fn
        sell_dates = sell_dates_fn() if sell_dates_fn else []
        sell_set = {str(d)[:10] for d in sell_dates}
        date_strs = (
            pd.to_datetime(panel[date_col]).dt.strftime("%Y-%m-%d").tolist()
            if date_col in panel.columns and not panel.empty
            else []
        )
        chain_high_by_date = {}
        chain_active = False
        chain_high = None
        for ds, (_, row) in zip(date_strs, panel.iterrows()):
            if ds in sell_set:
                chain_active = False
                chain_high = None
            try:
                base_is_buy = bool(base_buy_fn(row))
            except Exception:  # noqa: BLE001 - 单行判据异常按非买处理
                base_is_buy = False
            if base_is_buy:
                c = row_field(row, price_col) or row_field(row, "close")
                if isinstance(c, (int, float)) and c > 0:
                    if not chain_active:
                        chain_active = True
                        chain_high = float(c)
                    else:
                        chain_high = max(chain_high, float(c))
            chain_high_by_date[ds] = chain_high if chain_active else None
        panel_aug = panel.copy()
        panel_aug[LAST_BUY_CHAIN_HIGH_FIELD] = [
            chain_high_by_date.get(ds) for ds in date_strs
        ] if len(date_strs) == len(panel_aug) else None

        def _buy_with_chain_high(
            r,
            bf=base_buy_fn,
            highs=chain_high_by_date,
            dcol=date_col,
            ck=cond_kind,
            ic=code,
        ):
            from sell_trailing import row_field

            d = r[dcol] if hasattr(r, "__getitem__") else None
            ds = str(d)[:10] if d is not None else ""
            extra = {
                "close": row_field(r, "close"),
                LAST_BUY_CHAIN_HIGH_FIELD: highs.get(ds),
                "ma_trend": row_field(r, "ma_trend"),
            }
            try:
                if ck == "cn_broad":
                    from backtest_buy_signals import cn_broad_row_snapshot

                    snap = cn_broad_row_snapshot(r, ic)
                    snap.update(extra)
                    return bool(evaluate_cn_broad_buy(snap, buy_only=True)["is_buy"])
                if ck == "cyb":
                    from backtest_buy_signals import _cyb_row_snapshot

                    snap = dict(_cyb_row_snapshot(r))
                    snap.update(extra)
                    return bool(evaluate_cyb_signal(snap)["is_buy"])
                if chain_high_exempt_active(extra):
                    return True
                return bool(bf(r))
            except Exception:  # noqa: BLE001
                return False

        panel = panel_aug
        buy_fn = _buy_with_chain_high
        if amounts is not None:
            date_range = BacktestRange(
                start=start_date,
                end=end_date,
                label=f"{start_date}_{end_date or 'present'}",
            )
            sim_amt = _chart_simulate_amount(
                code, amounts, panel, date_range, buy_fn, date_col
            )
            if sim_amt == 0:
                return
        else:
            base = get_backtest_buy_amount(code, amounts)
            if base <= 0:
                return
            sim_amt = base
        cond_by_date = None
        if cond_kind:
            cond_by_date = daily_conditions_by_code(
                code, panel, cond_kind, date_col=date_col
            )
        table = build_daily_table_range(
            panel,
            start_date,
            end_date,
            buy_fn,
            date_col=date_col,
            price_col=price_col,
            amount=sim_amt,
            index_code=code,
            cond_by_date=cond_by_date,
            valuation_col=valuation_col,
        )
        if table.empty:
            return
        if sell_dates_fn:
            table = _append_sell_dates_column(table, sell_dates)
        if cond_kind:
            table = patch_sell_day_cond_json_in_table(
                table,
                code,
                panel,
                cond_kind,
                date_col=date_col,
                start_date=start_date,
                end_date=end_date,
                amounts=amounts,
                buy_fn=buy_fn,
            )
        tables.append({"name": name, "code": code, "table": table})
        if sell_replay_state_fn:
            state = sell_replay_state_fn()
            if state:
                tables[-1]["sell_replay_state"] = state
        if cond_kind == "cn_broad":
            from backtest_html import _momentum_features_for_panel

            feat = _momentum_features_for_panel(
                panel,
                code,
                table["date"].astype(str).tolist(),
                date_col=date_col,
            )
            if feat:
                tables[-1]["momentum_features"] = feat

    # 红利低波底仓（如 H30269）：与 backtest_all 的 INDICES 分支保持一致，
    # 使其进入图表下拉；仅接受含估值列的面板，避免未来配置扩展引入非红利指数时绘图异常。
    for item in INDICES:
        code = item["code"]
        dividend_panel = panels.dividend_panel(code)
        if "total_return_close" not in dividend_panel.columns:
            continue
        buy_fn = lambda r, c=code: is_buy_signal_row(r, c)  # noqa: E731
        _maybe_add(
            dividend_panel,
            code,
            item["name"],
            buy_fn,
            price_col="close",
            cond_kind="dividend",
            valuation_col="total_return_close",
        )

    for item in CN_BROAD_BACKTEST_INDICES:
        code = item["code"]
        panel = panels.cn_broad_panel(code)
        sell_on = cn_broad_any_sell_enabled(code)
        buy_fn, _ = _cn_broad_signal_fns(code)

        def _cn_sell_dates(c=code, p=panel, bf=buy_fn, enabled=sell_on):
            if not enabled:
                return []
            return resolve_chart_sell_dates(
                c, p, start_date, end_date, amounts, bf,
            )

        def _cn_sell_state(c=code, p=panel, bf=buy_fn, enabled=sell_on):
            if not enabled:
                return []
            return resolve_chart_sell_dates(
                c, p, start_date, end_date, amounts, bf, capture_state=True,
            )[1]

        _maybe_add(
            panel,
            code,
            item["name"],
            buy_fn,
            sell_dates_fn=_cn_sell_dates if sell_on else None,
            sell_replay_state_fn=_cn_sell_state if sell_on else None,
            cond_kind="cn_broad",
        )

    cyb_panel = panels.cyb_panel()
    cyb_buy, _ = _cyb_signal_fns()

    def _cyb_sell_dates(c=CYB_INDEX["code"], p=cyb_panel, bf=cyb_buy):
        return resolve_chart_sell_dates(c, p, start_date, end_date, amounts, bf)

    def _cyb_sell_state(c=CYB_INDEX["code"], p=cyb_panel, bf=cyb_buy):
        return resolve_chart_sell_dates(
            c, p, start_date, end_date, amounts, bf, capture_state=True,
        )[1]

    _maybe_add(
        cyb_panel,
        CYB_INDEX["code"],
        CYB_INDEX["name"],
        cyb_buy,
        sell_dates_fn=_cyb_sell_dates,
        sell_replay_state_fn=_cyb_sell_state,
        cond_kind="cyb",
    )

    for key in US_INDEX_KEYS:
        daily = panels.us_index_panel(key)
        meta = US_INDEX_META[key]
        us_buy = lambda r, k=key: _us_buy_snapshot(k, r)

        def _us_sell_dates(c=meta["code"], p=daily, bf=us_buy, enabled=us_index_sell_enabled(key)):
            if not enabled:
                return []
            return resolve_chart_sell_dates(c, p, start_date, end_date, amounts, bf)

        def _us_sell_state(c=meta["code"], p=daily, bf=us_buy, enabled=us_index_sell_enabled(key)):
            if not enabled:
                return []
            return resolve_chart_sell_dates(
                c, p, start_date, end_date, amounts, bf, capture_state=True,
            )[1]

        _maybe_add(
            daily,
            meta["code"],
            meta["name"],
            us_buy,
            sell_dates_fn=_us_sell_dates if us_index_sell_enabled(key) else None,
            sell_replay_state_fn=_us_sell_state if us_index_sell_enabled(key) else None,
            cond_kind="us",
        )

    return tables


def _md_money(value):
    if value is None:
        return "—"
    return f"{value:,.0f}"


def _md_pct(value, digits: int = 1):
    if value is None:
        return "—"
    return f"{value:+.{digits}f}%"


def _md_sharpe(value):
    if value is None:
        return "—"
    return f"{value:.2f}"


def _trade_totals(results, portfolio=None):
    total_bought = sum(r.total_bought for r in results)
    trade_value = sum(r.final_value for r in results)
    trade_profit = sum(r.profit for r in results)
    trade_ret = trade_profit / total_bought * 100 if total_bought > 0 else None
    return {
        "buy_count": sum(r.buy_count for r in results),
        "sell_count": sum(r.sell_count for r in results),
        "total_bought": total_bought,
        "trade_value": trade_value,
        "trade_profit": trade_profit,
        "trade_ret": trade_ret,
    }


def _threshold_fragment(detail):
    """从条件详情中提取阈值口径（去掉实时读数，避免与图表选日混淆）。"""
    import re

    text = str(detail or "")
    m = re.search(r"（(需[^）]*)）", text)
    if m:
        return m.group(1).split("，增速")[0]
    m = re.search(r"（(收盘≤[^）]*)）", text)
    if m:
        return m.group(1)
    m = re.search(r"(>20%起每多跌10%加1倍（严格大于）)", text)
    if m:
        return m.group(1)
    if "买入需≤" in text:
        return text[text.find("买入需≤"):].rstrip("）)")
    return text


def _format_config_snapshot(daily_tables=None):
    """报告内嵌当前买入阈值摘要，直接取自回测/HTML 同源的逐日 criteria。"""
    import json

    lines = [
        "## 当前买入阈值（本报告依据）",
        "",
        "| 指数 | 代码 | 买入判定条件（与回测、HTML 同源） | 卖出 |",
        "| --- | --- | --- | --- |",
    ]
    by_code = {t["code"]: t["name"] for t in daily_tables or []}
    for item in list(INDICES) + list(CN_BROAD_BACKTEST_INDICES) + [CYB_INDEX] + [
        {"code": US_INDEX_META[k]["code"], "name": US_INDEX_META[k]["name"]}
        for k in US_INDEX_KEYS
    ]:
        code = item["code"]
        name = by_code.get(code, item["name"])
        buy_text = "—"
        for entry in daily_tables or []:
            if entry.get("code") != code or "cond_json" not in entry["table"].columns:
                continue
            table = entry["table"]
            for raw in reversed(table["cond_json"].tolist()):
                try:
                    conds = json.loads(raw) if isinstance(raw, str) else []
                except (TypeError, ValueError):
                    continue
                if not conds:
                    continue
                parts = [
                    f"{c.get('name', '')} {_threshold_fragment(c.get('detail'))}".strip()
                    for c in (
                        conds.get("rows")
                        if isinstance(conds, dict)
                        else conds
                        if isinstance(conds, list)
                        else []
                    )
                ]
                buy_text = "；".join(parts).replace("|", "｜")
                break
            break
        sell_text = (
            "估值+均线" if code in {c["code"] for c in CN_BROAD_BACKTEST_INDICES}
            else "移动止盈(50%/15%/90日)" if code == CYB_INDEX["code"]
            else "移动止盈" if code in {US_INDEX_META[k]["code"] for k in US_INDEX_KEYS}
            else "无（仅买）"
        )
        lines.append(f"| {name} | {code} | {buy_text} | {sell_text} |")
    lines.extend([
        "",
        "完整阈值见 `config.py` / `README.md`。",
        "",
    ])
    return lines


def _format_amount_snapshot(amounts):
    if amounts.get("ranking"):
        from buy_amount_ranking import format_ranking_markdown_table

        return format_ranking_markdown_table(
            {
                "rows": amounts.get("ranking_rows") or [],
                "excluded_codes": amounts.get("excluded_codes") or frozenset(),
                "exclude_bottom_n": len(amounts.get("excluded_codes") or ()),
                "as_of": amounts.get("ranking_as_of"),
            }
        )
    if amounts.get("by_code"):
        by_code = amounts.get("by_code") or {}
        change = amounts.get("change_scale")
        lines = [
            "## 买入金额配置",
            "",
            f"> {format_backtest_amount_note(amounts)}",
            "",
            "| 代码 | 基准单次（元） |",
            "| --- | ---: |",
        ]
        for code in sorted(by_code.keys()):
            amt = by_code.get(code, 0)
            if amt > 0:
                lines.append(f"| {code} | {amt:.0f} |")
        if change:
            lines.extend(
                [
                    "",
                    "实际单次 = 基准 × 年度预算缩放 × clamp(1 − 敏感度 × 当日涨跌幅，"
                    "下限–上限)；跌越多买越多，反弹少买。",
                ]
            )
        lines.append("")
        return lines
    return []


def format_markdown(results, start_date, end_date, amounts, portfolio=None, daily_tables=None):
    generated_at = pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")
    val_dates = [r.final_date for r in results if r.final_date is not None]
    val_date = max(val_dates).strftime("%Y-%m-%d") if val_dates else "—"
    end_label = end_date or "最新"

    lines = [
        f"# {start_date} 至 {end_label} 分指数买卖回测",
        "",
        f"> 生成时间：{generated_at}  ",
        "> 买入/卖出标准：当前 config 阈值  ",
        f"> 每次买入金额：{format_backtest_amount_note(amounts)}  ",
        "> 策略：**分指数独立买卖**（三指数统一买卖口径，不共享资金池）  ",
        "> 卖出规则：创业板为移动止盈（浮盈≥50%按平均成本、峰值回撤≥15%）；宽基为估值极值止盈；美股为移动止盈  ",
        "> 买入触发：信号日买入，默认无冷却期；非每日定投  ",
        "> 区间默认自 2015-01-01",
        "",
        f"估值截至 **{val_date}**。{BACKTEST_RETURN_FOOTNOTE}",
        "",
        *_format_config_snapshot(daily_tables),
        *_format_amount_snapshot(amounts),
        "## 交易统计",
        "",
        "| 指数 | 代码 | 策略 | 买入次 | 卖出次 | 总投入 | 备注 |",
        "| --- | --- | --- | ---: | ---: | ---: | --- |",
    ]
    for r in results:
        strategy = "买卖" if r.has_sell else "仅买入"
        lines.append(
            f"| {r.name} | {r.code} | {strategy} | {r.buy_count} | "
            f"{r.sell_count} | {_md_money(r.total_bought)} | {r.note} |"
        )
    totals = _trade_totals(results, portfolio)
    lines.append(
        f"| **合计** | — | — | {totals['buy_count']} | "
        f"{totals['sell_count']} | {_md_money(totals['total_bought'])} | "
        f"总收益 {totals['trade_profit']:+.0f} |"
    )

    lines.extend([
        "",
        "**说明**",
        "",
        "- 每只指数独立按自身买入与卖出规则执行，不再单独记一本只买不卖的对照账。",
        "",
        "## 风险调整收益（夏普比率）",
        "",
        f"> 无风险利率年化 **{BACKTEST_RISK_FREE_RATE * 100:.1f}%**（`BACKTEST_RISK_FREE_RATE`）；"
        f"策略日收益已剔除买入注资；基准为同期指数价格日收益。",
        "",
        "| 指数 | 代码 | 策略收益 | 年化收益 | 夏普 | 基准夏普 | 最大回撤 | 卡玛 | Ulcer | 性价比 |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ])
    ranked = sorted(
        results,
        key=lambda r: r.sharpe_ratio if r.sharpe_ratio is not None else -999,
        reverse=True,
    )
    for r in ranked:
        strat_ret = r.return_pct
        sharpe = r.sharpe_ratio
        bench = r.benchmark_sharpe
        if sharpe is None:
            tier = "—"
        elif sharpe >= 1.0:
            tier = "高"
        elif sharpe >= 0.5:
            tier = "中"
        elif sharpe >= 0:
            tier = "偏低"
        else:
            tier = "差"
        lines.append(
            f"| {r.name} | {r.code} | {_md_pct(strat_ret)} | "
            f"{_md_pct(r.annualized_return_pct)} | {_md_sharpe(sharpe)} | "
            f"{_md_sharpe(bench)} | {_md_pct(r.max_drawdown_pct)} | "
            f"{_md_sharpe(r.calmar_ratio)} | {_md_sharpe(r.ulcer_index)} | {tier} |"
        )
    lines.extend([
        "",
        "**解读**：夏普越高，单位风险带来的超额收益越好；"
        "最大回撤为剔除现金流后的单位化净值相对峰值的最大跌幅。",
        "",
        "## 买卖日期",
        "",
    ])

    for r in results:
        lines.append(f"### {r.name} ({r.code})")
        lines.append("")
        lines.append(f"买入 {r.buy_count} 次：")
        lines.append("")
        lines.append(", ".join(r.buy_dates) if r.buy_dates else "—")
        lines.append("")
        if r.has_sell:
            lines.append(f"卖出 {r.sell_count} 次：")
            lines.append("")
            lines.append(", ".join(r.sell_dates) if r.sell_dates else "—")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def print_table(results, start_date, end_date, amounts, portfolio=None):
    end_label = end_date or "最新"
    val_dates = [r.final_date for r in results if r.final_date is not None]
    val_date = max(val_dates).strftime("%Y-%m-%d") if val_dates else "—"
    print(
        f"\n=== {start_date} 至 {end_label} 分指数买卖回测 "
        f"（{format_backtest_amount_note(amounts)}，截至 {val_date}） ==="
    )
    print(
        f"{'指数':<14} {'代码':<8} {'策略':<8} {'买入':>5} {'卖出':>5} "
        f"{'投入':>8} {'收益':>8} {'夏普':>6} {'回撤':>8}"
    )
    print("-" * 88)
    for r in results:
        strategy = "买卖" if r.has_sell else "仅买"
        trade_ret = r.return_pct
        trade_text = f"{trade_ret:+.1f}%" if trade_ret is not None else "   —"
        sharpe_text = f"{r.sharpe_ratio:.2f}" if r.sharpe_ratio is not None else "   —"
        mdd_text = (
            f"{r.max_drawdown_pct:.1f}%"
            if r.max_drawdown_pct is not None
            else "   —"
        )
        print(
            f"{r.name:<14} {r.code:<8} {strategy:<8} "
            f"{r.buy_count:>5} {r.sell_count:>5} "
            f"{r.total_bought:>8.0f} {trade_text:>8} {sharpe_text:>6} {mdd_text:>8}"
        )
    totals = _trade_totals(results, portfolio)
    trade_ret = totals["trade_ret"]
    trade_text = f"{trade_ret:+.1f}%" if trade_ret is not None else "   —"
    print("-" * 88)
    print(
        f"{'合计':<14} {'—':<8} {'—':<8} "
        f"{totals['buy_count']:>5} {totals['sell_count']:>5} "
        f"{totals['total_bought']:>8.0f} {trade_text:>8} {'—':>6} {'—':>8}"
    )
    print("-" * 88)
    print(f"{'指数':<14} {'代码':<8} {'XIRR':>9}")
    print("-" * 88)
    for r in results:
        trade_xirr = r.xirr_pct
        tx = f"{trade_xirr:+.1f}%" if trade_xirr is not None else "   —"
        print(f"{r.name:<14} {r.code:<8} {tx:>9}")
    print("-" * 88)


def save_result(markdown, filename=None, **html_kwargs):
    from config import BACKTEST_PRESENT_LABEL

    if filename is None:
        filename = f"{BACKTEST_PRESENT_LABEL}.md"
    BACKTEST_DIR.mkdir(parents=True, exist_ok=True)
    path = BACKTEST_DIR / filename
    path.write_text(markdown, encoding="utf-8")
    html_path = None
    if html_kwargs.get("daily_tables"):
        from backtest_html import save_backtest_html

        stem = path.stem
        html_path = save_backtest_html(
            BACKTEST_DIR / f"{stem}.html",
            html_kwargs.get("title", "买卖信号回测"),
            html_kwargs["daily_tables"],
            start_date=html_kwargs.get("start_date"),
            end_date=html_kwargs.get("end_date"),
            subtitle=html_kwargs.get("subtitle", ""),
            return_pct_by_code=html_kwargs.get("return_pct_by_code"),
        )
    return path, html_path


def main(argv=None):
    import argparse
    import sys

    from backtest_buy_signals import configure_stdout_utf8

    configure_stdout_utf8()
    parser = argparse.ArgumentParser(
        description="自基日全量买卖信号回测，输出 Markdown 与 HTML 折线图"
    )
    parser.add_argument("--start", default=DEFAULT_START, help="起始日期")
    parser.add_argument("--end", default=None, help="结束日期")
    parser.add_argument(
        "--ranking",
        action="store_true",
        help="按全历史收益率排名分配买入金额（有未来函数，仅作对比）",
    )
    parser.add_argument(
        "--no-tier",
        action="store_true",
        help="禁用涨跌缩放，固定使用基准单次金额",
    )
    parser.add_argument(
        "--amount",
        type=float,
        default=None,
        help="统一覆盖所有指数单次买入金额（元）",
    )
    args = parser.parse_args(argv)
    tier_enabled = not args.no_tier

    from backtest_buy_signals import get_panels
    from buy_amount_ranking import _preload_ranking_panels

    # 先预热全局面板，供排名分配与回测共用，避免重复构建
    panels = get_panels()
    _preload_ranking_panels(panels)

    if args.amount is not None and args.amount <= 0:
        amounts = None
    elif args.amount is not None:
        amounts = resolve_backtest_amounts(args.amount, tier_enabled=tier_enabled)
    elif args.ranking:
        amounts = resolve_backtest_amounts(
            ranking_mode=True, tier_enabled=tier_enabled, panels=panels
        )
    else:
        amounts = resolve_backtest_amounts(tier_enabled=tier_enabled, panels=panels)

    try:
        results, portfolio = backtest_all(
            args.start,
            args.end,
            amounts=amounts,
            panels=panels,
        )
        print_table(results, args.start, args.end, amounts, portfolio=portfolio)
        daily_tables = collect_trade_chart_tables(
            args.start, args.end, amounts=amounts, panels=panels
        )
        md = format_markdown(
            results, args.start, args.end, amounts, portfolio=portfolio,
            daily_tables=daily_tables,
        )
        from backtest_html import resolve_return_pct_by_code

        path, html_path = save_result(
            md,
            filename="trade_inception_present.md",
            daily_tables=daily_tables,
            title="自基日分指数买卖回测",
            start_date=args.start,
            end_date=args.end,
            subtitle=format_backtest_amount_note(amounts),
            return_pct_by_code=resolve_return_pct_by_code(
                amounts=amounts, rows=results
            ),
        )
        import json as _json

        from dataclasses import asdict as _asdict

        json_path = path.with_suffix(".json")
        json_path.write_text(
            _json.dumps(
                [_asdict(r) for r in results],
                ensure_ascii=False,
                indent=2,
                default=str,
            ),
            encoding="utf-8",
        )
        print(f"\n回测结果已保存: {path}")
        print(f"明细 JSON 已保存: {json_path}")
        if html_path:
            print(f"折线图已保存: {html_path}")
    except Exception as exc:
        print(f"回测失败: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
