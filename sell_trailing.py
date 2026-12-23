"""持仓成本追踪的移动止盈卖点（回测与实盘信号共用）。"""

import pandas as pd

BUY_SIGNAL_COL = "_is_buy_signal"


def row_field(row, name, default=None):
    """兼容 DataFrame.iterrows 的 Series 与 itertuples 的 namedtuple。"""
    getter = getattr(row, "get", None)
    if callable(getter):
        return getter(name, default)
    return getattr(row, name, default)


def attach_buy_signal_column(panel, buy_eval_fn, row_snapshot_fn, col=BUY_SIGNAL_COL):
    """一次性计算买入信号列，供后续峰值/成本统计复用。"""
    if panel is None or panel.empty:
        return panel
    out = panel.copy()
    # itertuples 比 iterrows 快数倍；row_snapshot_fn 需用 row_field 取值
    flags = []
    for row in out.itertuples(index=False):
        snap = row_snapshot_fn(row)
        flags.append(bool(buy_eval_fn(snap).get("is_buy")))
    out[col] = flags
    return out


def compute_recent_signal_buy_avg_from_column(
    panel,
    col=BUY_SIGNAL_COL,
    lookback_days=252,
    close_col="close",
):
    """近 N 个交易日内，策略买入信号日的收盘价算术平均（隐含持仓成本）。"""
    if panel is None or panel.empty or close_col not in panel.columns or col not in panel.columns:
        return None
    work = panel.tail(lookback_days)
    prices = work.loc[work[col], close_col].dropna()
    if prices.empty:
        return None
    return float(prices.astype(float).mean())


def compute_peak_since_last_buy_from_column(
    panel,
    col=BUY_SIGNAL_COL,
    close_col="close",
):
    """自最近一次买入信号日以来，收盘价最高点。"""
    if panel is None or panel.empty or close_col not in panel.columns or col not in panel.columns:
        return None
    buy_rows = panel.loc[panel[col]]
    if buy_rows.empty:
        return None
    closes = panel.loc[buy_rows.index[-1] :, close_col].dropna()
    if closes.empty:
        return None
    return float(closes.astype(float).max())


def last_buy_date_from_column(panel, col=BUY_SIGNAL_COL, date_col="date"):
    """最近一次买入信号日。"""
    if panel is None or panel.empty or col not in panel.columns or date_col not in panel.columns:
        return None
    buy_rows = panel.loc[panel[col]]
    if buy_rows.empty:
        return None
    return buy_rows.iloc[-1][date_col]


def last_buy_signal_price_from_column(
    panel,
    col=BUY_SIGNAL_COL,
    close_col="close",
):
    """最近一次买入信号日的收盘价。"""
    if panel is None or panel.empty or close_col not in panel.columns or col not in panel.columns:
        return None
    buy_rows = panel.loc[panel[col]]
    if buy_rows.empty:
        return None
    price = buy_rows.iloc[-1][close_col]
    if price is None or pd.isna(price):
        return None
    return float(price)


def trailing_sell_hit(
    *,
    close,
    cost_basis,
    peak_price,
    min_unrealized_gain_pct,
    trailing_drawdown_pct,
    min_hold_days=None,
    days_since_buy=None,
):
    """浮盈达标后，自持仓期峰值回撤超过阈值则触发移动止盈。"""
    if (
        close is None
        or cost_basis is None
        or cost_basis <= 0
        or peak_price is None
        or peak_price <= 0
        or trailing_drawdown_pct is None
        or min_unrealized_gain_pct is None
    ):
        return False
    gain = (close - cost_basis) / cost_basis
    if gain < min_unrealized_gain_pct:
        return False
    if min_hold_days and days_since_buy is not None and days_since_buy < min_hold_days:
        return False
    drawdown = (peak_price - close) / peak_price
    return drawdown >= trailing_drawdown_pct


def rebuy_allowed_after_take_profit(
    *,
    close,
    cost_basis,
    peak_price=None,
    stages_triggered=None,
    max_gain_pct=0.30,
    first_stage_gain_pct=0.50,
    gate_enabled=True,
):
    """止盈后再买入约束：已触发分批档或峰值曾达首档后，浮盈须回落至 max_gain_pct 及以下。

    无持仓成本时不拦截。清仓后由调用方清空 stages 即可恢复买入。
    """
    if not gate_enabled:
        return True
    if close is None or cost_basis is None or cost_basis <= 0:
        return True
    take_profit_active = bool(stages_triggered)
    if not take_profit_active and peak_price is not None and peak_price > 0:
        peak_gain = (peak_price - cost_basis) / cost_basis
        take_profit_active = peak_gain >= first_stage_gain_pct
    if not take_profit_active:
        return True
    current_gain = (close - cost_basis) / cost_basis
    return current_gain <= max_gain_pct


def _normalize_sell_result(result):
    """把卖点函数返回值归一化为 ``(is_sell, fraction)``。

    bool -> (b, 1.0)；dict -> (is_sell, fraction)；None -> (False, 0.0)。
    """
    if result is None:
        return False, 0.0
    if isinstance(result, dict):
        return bool(result.get("is_sell")), float(result.get("fraction") or 0.0)
    return bool(result), 1.0 if result else 0.0


def simulate_trades_trailing(
    panel,
    start_date,
    end_date=None,
    amount=100.0,
    date_col="date",
    buy_fn=None,
    valuation_sell_fn=None,
    trailing_cfg=None,
    valuation_price_col=None,
    index_code=None,
):
    """按日模拟买入；卖出支持移动止盈（优先）+ 可选估值卖点。"""
    from backtest_trade_signals import (
        _cooldown_buy_fn,
        _filter_panel,
        _resolve_buy_amount,
    )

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
    total_bought = 0.0
    total_sold = 0.0
    cost_basis = 0.0
    peak_since_buy = 0.0
    initial_units_at_position = 0.0
    last_buy_dt = None
    buy_count = 0
    sell_count = 0
    buy_dates = []
    sell_dates = []
    sold_since_buy = False

    trail = trailing_cfg or {}
    use_trailing = trail.get("trailing_drawdown_pct") is not None
    stages = trail.get("stages") or []
    stages_triggered: set[float] = set()
    rebuy_max_gain = trail.get("rebuy_max_gain_pct")
    if rebuy_max_gain is None:
        from config import SELL_REBUY_MAX_GAIN_PCT

        rebuy_max_gain = SELL_REBUY_MAX_GAIN_PCT
    rebuy_gate = trail.get("rebuy_gate_enabled")
    if rebuy_gate is None:
        from config import SELL_REBUY_GATE_ENABLED

        rebuy_gate = SELL_REBUY_GATE_ENABLED
    first_stage_gain = float(stages[0]["gain_pct"]) if stages else 0.50

    from backtest_metrics import CapitalTracker

    trade_capital = CapitalTracker()

    cols = sample.columns.tolist()
    for tup in sample.itertuples(index=False, name=None):
        row = dict(zip(cols, tup))
        price = float(row[val_col])
        dt = row["_dt"]
        day = dt.strftime("%Y-%m-%d")
        is_buy = buy_fn(row) if buy_fn else False

        can_sell = units > 0 and not sold_since_buy
        if units > 0:
            peak_since_buy = max(peak_since_buy, price)

        is_sell = False
        partial_sell_units = 0.0
        avg_cost = cost_basis / units if units > 0 else None
        val_is_sell = False
        val_fraction = 0.0
        if valuation_sell_fn is not None:
            # 极值 tracker 依赖持仓成本/峰值；面板行无这些列，注入引擎内部口径。
            # 空仓或卖出后未复买时传 cost=0 迫使 tracker 清除该 code 的 stage 状态，
            # 避免下一轮建仓后沿用旧的 A 后峰值误触发清仓。
            val_cost = avg_cost if can_sell and avg_cost is not None else 0.0
            val_peak = peak_since_buy if can_sell else 0.0
            val_row = {
                **row,
                "recent_signal_buy_avg": val_cost,
                "peak_since_last_buy": val_peak,
                "cost_basis": val_cost,
                "peak_price": val_peak,
            }
            val_is_sell, val_fraction = _normalize_sell_result(
                valuation_sell_fn(val_row)
            )

        if can_sell:
            days_since = (dt - last_buy_dt).days if last_buy_dt is not None else None
            gain = (price - avg_cost) / avg_cost if avg_cost and avg_cost > 0 else None

            if valuation_sell_fn is not None:
                if val_is_sell:
                    if val_fraction >= 1.0:
                        is_sell = True
                    elif val_fraction > 0:
                        partial_sell_units = min(units, units * val_fraction)
                        if units - partial_sell_units <= 1e-9:
                            partial_sell_units = units
            else:
                for stage in stages:
                    stage_key = float(stage["gain_pct"])
                    if stage_key in stages_triggered:
                        continue
                    if gain is None or gain < stage_key:
                        continue
                    if min_hold_days := trail.get("min_hold_days"):
                        if days_since is not None and days_since < min_hold_days:
                            continue
                    target = initial_units_at_position * float(
                        stage["fraction_of_initial"]
                    )
                    partial_sell_units = min(units, target)
                    if partial_sell_units > 0:
                        stages_triggered.add(stage_key)
                        break

                if partial_sell_units <= 0 and use_trailing and avg_cost is not None:
                    is_sell = trailing_sell_hit(
                        close=price,
                        cost_basis=avg_cost,
                        peak_price=peak_since_buy,
                        min_unrealized_gain_pct=trail.get("min_unrealized_gain_pct"),
                        trailing_drawdown_pct=trail.get("trailing_drawdown_pct"),
                        min_hold_days=trail.get("min_hold_days"),
                        days_since_buy=days_since,
                    )

        if is_buy and units > 0 and avg_cost is not None:
            if not rebuy_allowed_after_take_profit(
                close=price,
                cost_basis=avg_cost,
                peak_price=peak_since_buy,
                stages_triggered=stages_triggered,
                max_gain_pct=rebuy_max_gain,
                first_stage_gain_pct=first_stage_gain,
                gate_enabled=rebuy_gate,
            ):
                is_buy = False

        buy_amount = _resolve_buy_amount(amount, row) if is_buy else 0.0
        if is_buy and buy_amount > 0:
            new_units = buy_amount / price
            if units <= 0 or sold_since_buy:
                initial_units_at_position = 0.0
                stages_triggered.clear()
            units += new_units
            initial_units_at_position += new_units
            total_bought += buy_amount
            cost_basis += buy_amount
            buy_count += 1
            buy_dates.append(day)
            last_buy_dt = dt
            peak_since_buy = price
            trade_capital.record_buy(dt, buy_amount)
            sold_since_buy = False
        elif partial_sell_units > 0 and units > 0:
            sold = partial_sell_units
            proceeds = sold * price
            total_sold += proceeds
            trade_capital.record_sell(dt, proceeds)
            cost_basis *= 1.0 - sold / units
            units -= sold
            sell_count += 1
            sell_dates.append(day)
            sold_since_buy = True
            if valuation_sell_fn is not None:
                # 立即清空 tracker 状态，等待下一次真实买入后再评估。
                valuation_sell_fn(
                    {
                        **row,
                        "recent_signal_buy_avg": 0.0,
                        "peak_since_last_buy": 0.0,
                        "cost_basis": 0.0,
                        "peak_price": 0.0,
                    }
                )
            if units <= 0:
                cost_basis = 0.0
                peak_since_buy = 0.0
                initial_units_at_position = 0.0
                stages_triggered.clear()
        elif is_sell and units > 0:
            proceeds = units * price
            total_sold += proceeds
            trade_capital.record_sell(dt, proceeds)
            units = 0.0
            cost_basis = 0.0
            peak_since_buy = 0.0
            initial_units_at_position = 0.0
            stages_triggered.clear()
            sell_count += 1
            sell_dates.append(day)
            sold_since_buy = True
            if valuation_sell_fn is not None:
                valuation_sell_fn(
                    {
                        **row,
                        "recent_signal_buy_avg": 0.0,
                        "peak_since_last_buy": 0.0,
                        "cost_basis": 0.0,
                        "peak_price": 0.0,
                    }
                )

        trade_capital.record_day(units * price)

    final_value = total_sold + units * latest_price
    profit = final_value - total_bought
    return_pct = profit / total_bought * 100 if total_bought > 0 else None

    trading_days = len(sample)
    trade_metrics = trade_capital.finalize(
        latest_date, final_value, trading_days, profit, total_bought
    )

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
        **trade_metrics,
    }


def _extreme_field(row, key):
    """兼容 dict / pandas Series 两种行输入。"""
    if row is None:
        return None
    try:
        return row[key] if key in row else None
    except (TypeError, KeyError):
        return getattr(row, key, None)


def _pe_pct_value(value):
    """把分位值规整成 float；None / 非法 / NaN 一律视为缺失（返回 None）。"""
    if value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num != num:  # NaN
        return None
    return num


def pe_clear_sell_hit(market_pct, self_pct, threshold_pct, enabled):
    """PE 分位清仓判定：市场与自身分位为「或」关系，严格大于阈值即触发。

    缺失项忽略：只有一项有效时按该项判定；两项都缺失（None/NaN/非法）才不触发。
    不依赖持仓成本/浮盈。返回 ``(bool, reason|None)``，reason 区分触发来源。
    """
    if not enabled:
        return False, None
    threshold = float(threshold_pct)
    market = _pe_pct_value(market_pct)
    own = _pe_pct_value(self_pct)
    if market is not None and market > threshold:
        return True, "全指PE分位>%.0f%%清仓" % threshold
    if own is not None and own > threshold:
        return True, "自身PE分位>%.0f%%清仓" % threshold
    return False, None


class ExtremeSellTracker:
    """双创分层极值止盈：估值+浮盈卖一半，极端估值或 A 后回撤清仓。

    返回 ``{"is_sell": bool, "fraction": float, "reason": str|None}``。
    同一行重复求值返回缓存结果，避免回测与面板重复推进状态。
    """

    def __init__(self, *, enabled, pe_split_pct, pe_clear_pct,
                 gain_min_pct, trail_drawdown_pct):
        self.enabled = bool(enabled)
        self.pe_split_pct = float(pe_split_pct)
        self.pe_clear_pct = float(pe_clear_pct)
        self.gain_min_pct = float(gain_min_pct)
        self.trail_drawdown_pct = float(trail_drawdown_pct)
        self._states = {}

    def __call__(self, row):
        return self.evaluate(_extreme_field(row, "code") or "", row)

    def evaluate(self, code, row):
        empty = {"is_sell": False, "fraction": 0.0, "reason": None}
        if not self.enabled:
            return empty
        close = _extreme_field(row, "close")
        cost = _extreme_field(row, "recent_signal_buy_avg")
        if cost is None:
            cost = _extreme_field(row, "cost_basis")
        pe = _extreme_field(row, "pe_percentile")
        peak = _extreme_field(row, "peak_since_last_buy")
        if peak is None:
            peak = _extreme_field(row, "peak_price")
        try:
            close = float(close)
            cost = float(cost)
        except (TypeError, ValueError):
            return empty
        if close <= 0 or cost <= 0:
            self._states.pop(code, None)
            return empty
        key = (close, cost, pe, peak)
        state = self._states.setdefault(
            code, {"stage": 0, "peak_after_a": None, "last_key": None, "last": empty}
        )
        if state["last_key"] == key:
            return state["last"]
        state["last_key"] = key

        def finish(result):
            state["last"] = result
            return result

        gain = (close - cost) / cost
        if gain < 0:
            self._states.pop(code, None)
            return empty
        pe_val = None
        if pe is not None:
            try:
                pe_val = float(pe)
            except (TypeError, ValueError):
                pe_val = None
            if pe_val is not None and pe_val != pe_val:
                pe_val = None

        if state["stage"] == 1 and state["peak_after_a"] is not None:
            state["peak_after_a"] = max(state["peak_after_a"], close)

        if (pe_val is not None and pe_val >= self.pe_clear_pct
                and gain >= self.gain_min_pct):
            self._states.pop(code, None)
            return finish({"is_sell": True, "fraction": 1.0, "reason": "极端估值清仓"})
        if state["stage"] == 0:
            if (pe_val is not None and pe_val >= self.pe_split_pct
                    and gain >= self.gain_min_pct):
                state["stage"] = 1
                state["peak_after_a"] = close
                return finish({"is_sell": True, "fraction": 0.5,
                               "reason": "估值分层止盈50%"})
        else:
            if (state["peak_after_a"] is not None and state["peak_after_a"] > 0
                    and (state["peak_after_a"] - close) / state["peak_after_a"]
                    >= self.trail_drawdown_pct):
                self._states.pop(code, None)
                return finish({"is_sell": True, "fraction": 1.0,
                               "reason": "A后高点回撤15%清仓"})
        return finish(empty)

    def reset(self, code=None):
        if code is None:
            self._states.clear()
        else:
            self._states.pop(code, None)
