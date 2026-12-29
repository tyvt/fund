"""收盘价相对近期低点的位置（各指数买入过滤共用）。"""

import math

import pandas as pd

from signal_format import make_criterion


def _format_pct_threshold(value):
    """百分比阈值展示（保留 1 位小数，避免 1.5% 显示成 1%）。"""
    pct = value * 100
    if abs(pct - round(pct)) < 0.05:
        return f"{pct:.0f}%"
    return f"{pct:.1f}%"


def format_index_price(value):
    """报告用指数点位展示。"""
    if value is None or pd.isna(value):
        return "—"
    v = float(value)
    if v >= 1000:
        return f"{v:,.2f}"
    if v >= 100:
        return f"{v:.2f}"
    return f"{v:.4f}"


def row_price_position_fields(row, close_col="close"):
    """从面板行提取收盘价与滚动高低点（供 snapshot 合并）。"""

    def _pick(key):
        if row is None:
            return None
        val = row.get(key)
        if val is None or pd.isna(val):
            return None
        return float(val)

    close = _pick(close_col)
    if close is None:
        close = _pick("close")
    return {
        "close": close,
        "lookback_low_price": _pick("lookback_low_price"),
        "lookback_high_price": _pick("lookback_high_price"),
        "range_low_price": _pick("range_low_price"),
        "range_high_price": _pick("range_high_price"),
    }


def _max_close_above_low(low_price, max_above_low_pct):
    if low_price is None or max_above_low_pct is None:
        return None
    return low_price * (1 + max_above_low_pct)


def _min_close_for_drawdown(high_price, min_drawdown_pct):
    if high_price is None or min_drawdown_pct is None:
        return None
    return high_price * (1 - min_drawdown_pct)


def _max_close_in_year_range(range_low, range_high, max_year_range_pct):
    if (
        range_low is None
        or range_high is None
        or max_year_range_pct is None
        or range_high <= range_low
    ):
        return None
    return range_low + max_year_range_pct * (range_high - range_low)


def _min_close_sell_above_low(low_price, min_above_low_pct):
    if low_price is None or min_above_low_pct is None:
        return None
    return low_price * (1 + min_above_low_pct)


def attach_pct_above_low(panel, lookback_days=60, close_col="close"):
    """为面板增加 pct_above_low 列（收盘价 / N 日低点 - 1）及 lookback_low_price。"""
    out = panel.copy()
    min_periods = min(20, max(1, lookback_days // 3))
    low_n = out[close_col].rolling(lookback_days, min_periods=min_periods).min()
    out["lookback_low_price"] = low_n
    out["pct_above_low"] = out[close_col] / low_n - 1
    return out


SINCE_BUY_LOW_PCT_FIELD = "pct_above_low_since_buy"
LAST_BUY_CHAIN_HIGH_FIELD = "last_buy_chain_high"


def _positive_float(value):
    try:
        if value is None or pd.isna(value):
            return None
        v = float(value)
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def _finite_float(value):
    try:
        if value is None or pd.isna(value):
            return None
        v = float(value)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def since_buy_low_pct(close, low_since_buy):
    """收盘相对「上次买入后最低收盘」的涨幅；缺失/NaN/非正值返回 None。"""
    c, low = _positive_float(close), _positive_float(low_since_buy)
    return None if c is None or low is None else c / low - 1.0


class SinceBuyLowTracker:
    """维护「截至当日的累计最低收盘」（即上次新低），买入不重置。

    回测买入链请用 :class:`PostBuyLowTracker`。
    """

    def __init__(self, close_col="close"):
        self.close_col = close_col
        self._low = None

    @property
    def low(self):
        return self._low

    def decorate(self, row):
        close = _positive_float(row.get(self.close_col) if hasattr(row, "get") else None)
        if close is None:
            return row
        self._low = close if self._low is None else min(self._low, close)
        if isinstance(row, dict):
            return {
                **row,
                SINCE_BUY_LOW_PCT_FIELD: since_buy_low_pct(close, self._low),
            }
        return row

def attach_since_buy_low_column(
    panel,
    buy_fn=None,
    *,
    index_code=None,
    close_col="close",
    price_col="close",
    sell_fn=None,
):
    """给面板附加 pct_above_low_since_buy 列。

    提供 ``buy_fn`` 时按日回放买入链：每次买入开启/延续链，链内维护最低价；
    ``sell_fn`` 返回真时结束链；链内相对新低涨幅达到
    ``BUY_LOW_DROP_EXEMPT_MAX_PCT``（默认 10%）当日也结束豁免段（直至下次按全门买入
    再开链）。无 ``buy_fn`` 时退化为全样本 ``cummin``（红利等场景）。
    """
    if panel is None or panel.empty or close_col not in panel.columns:
        return panel
    out = panel.copy()
    close = pd.to_numeric(out[close_col], errors="coerce")
    if buy_fn is not None:
        from config import BUY_LOW_DROP_EXEMPT_MAX_PCT

        tracker = PostBuyLowTracker(close_col=close_col)
        pct_col = []
        for _, row in out.iterrows():
            if sell_fn is not None:
                try:
                    if sell_fn(row):
                        tracker.clear_chain()
                except Exception:
                    pass
            try:
                if buy_fn(row):
                    tracker.on_buy(row)
            except Exception:
                pass
            row_out = tracker.decorate(row)
            pct = row_out.get(SINCE_BUY_LOW_PCT_FIELD)
            if pct is not None and not pd.isna(pct):
                try:
                    if float(pct) >= float(BUY_LOW_DROP_EXEMPT_MAX_PCT) - 1e-9:
                        tracker.clear_chain()
                        pct = None
                except (TypeError, ValueError):
                    pass
            pct_col.append(pct)
        out[SINCE_BUY_LOW_PCT_FIELD] = pct_col
        return out
    low = close.cummin()
    out[SINCE_BUY_LOW_PCT_FIELD] = (close / low - 1.0).where(low > 0)
    return out


def attach_last_buy_chain_high_column(
    panel,
    buy_fn=None,
    *,
    close_col="close",
    sell_fn=None,
):
    """给面板附加 ``last_buy_chain_high``：本轮未清仓连续买入链中买入日的最高收盘。

    仅由基础买信号（不含本豁免）回放：豁免买点必然低于链内最高买点，不会抬高该值，
    因此与最终买信号回放结果完全一致；卖出（清仓）后链重置。
    """
    if panel is None or panel.empty or close_col not in panel.columns:
        return panel
    out = panel.copy()
    if buy_fn is None:
        out[LAST_BUY_CHAIN_HIGH_FIELD] = None
        return out
    tracker = PostBuyChainHighTracker(close_col=close_col)
    highs = []
    for _, row in out.iterrows():
        if sell_fn is not None:
            try:
                if sell_fn(row):
                    tracker.clear_chain()
            except Exception:  # noqa: BLE001 - 单行卖出判据异常不中断回放
                pass
        try:
            if buy_fn(row):
                tracker.on_buy(row)
        except Exception:  # noqa: BLE001 - 单行买入判据异常不中断回放
            pass
        highs.append(tracker.decorate(row).get(LAST_BUY_CHAIN_HIGH_FIELD))
    out[LAST_BUY_CHAIN_HIGH_FIELD] = highs
    return out


class PostBuyChainHighTracker:
    """连续买入链：仅记录买入日收盘价的最高值；清仓后清空。"""

    def __init__(self, close_col="close"):
        self.close_col = close_col
        self._chain_active = False
        self._high = None

    def clear_chain(self):
        self._chain_active = False
        self._high = None

    def on_buy(self, row):
        close = _positive_float(row.get(self.close_col) if hasattr(row, "get") else None)
        if close is None:
            return
        if not self._chain_active:
            self._chain_active = True
            self._high = close
        else:
            self._high = max(self._high, close)

    def decorate(self, row):
        high = self._high if self._chain_active else None
        if isinstance(row, dict):
            return {**row, LAST_BUY_CHAIN_HIGH_FIELD: high}
        out = row.copy()
        out[LAST_BUY_CHAIN_HIGH_FIELD] = high
        return out


class PostBuyLowTracker:
    """买入链内：记录自链起（含买入日）的最低收盘；未在链上时豁免读数为 NaN。"""

    def __init__(self, close_col="close"):
        self.close_col = close_col
        self._chain_active = False
        self._low = None

    def clear_chain(self):
        self._chain_active = False
        self._low = None

    def on_buy(self, row):
        close = _positive_float(row.get(self.close_col) if hasattr(row, "get") else None)
        if close is None:
            return
        if not self._chain_active:
            self._chain_active = True
            self._low = close
        else:
            self._low = min(self._low, close)

    def decorate(self, row):
        close = _positive_float(row.get(self.close_col) if hasattr(row, "get") else None)
        if not self._chain_active or close is None or self._low is None:
            pct = None
        else:
            self._low = min(self._low, close)
            pct = since_buy_low_pct(close, self._low)
        if isinstance(row, dict):
            return {**row, SINCE_BUY_LOW_PCT_FIELD: pct}
        out = row.copy()
        out[SINCE_BUY_LOW_PCT_FIELD] = pct
        return out


def chain_exempt_index_codes() -> frozenset:
    """允许「买入链内新低≤10%」全门槛豁免的指数代码集合（A 股宽基 + 创业板）。"""
    from config.indices import CN_BROAD_INDICES, CYB_INDEX

    allowed = {str(item["code"]) for item in CN_BROAD_INDICES}
    allowed.add(str(CYB_INDEX["code"]))
    return frozenset(allowed)


def valuation_post_buy_low_exempt_eligible(index_code) -> bool:
    """仅 A 股宽基/创业板可对估值门做「买入后新低≤10%」豁免；红利/美股返回 False。

    空 code 兼容合成快照调用；有 code 时按 config/indices.py 白名单判定。
    """
    if not index_code:
        return True
    return str(index_code) in chain_exempt_index_codes()


def post_buy_low_valuation_exempt_active(snapshot, *, index_code=None) -> bool:
    """链上且相对链内新低涨幅 ≤ BUY_LOW_DROP_EXEMPT_MAX_PCT。"""
    return chain_buy_exempt_unconstrained_active(snapshot, index_code=index_code)


def chain_buy_exempt_unconstrained_active(snapshot, *, index_code=None) -> bool:
    """买入链上且距链内新低涨幅 < BUY_LOW_DROP_EXEMPT_MAX_PCT（默认 10%）：连续买入不受其它买门约束。"""
    code = index_code
    if code is None and isinstance(snapshot, dict):
        code = snapshot.get("code")
    if not valuation_post_buy_low_exempt_eligible(code):
        return False
    return near_low_ma200_waive(exempt_pct_post_buy_chain(snapshot), threshold_pct=None)


def chain_high_exempt_active(snapshot, *, index_code=None) -> bool:
    """所有指数通用：当前收盘严格小于本轮未清仓连续买入链最高买点时豁免买入。"""
    if not isinstance(snapshot, dict):
        return False
    close = _positive_float(snapshot.get("close"))
    high = _positive_float(snapshot.get(LAST_BUY_CHAIN_HIGH_FIELD))
    return close is not None and high is not None and close < high - 1e-9


def exempt_pct_post_buy_chain(snapshot):
    """仅读取买入链内新低涨幅；无链时返回 None（不回退滚动低点）。"""
    if not isinstance(snapshot, dict):
        return None
    return _finite_float(snapshot.get(SINCE_BUY_LOW_PCT_FIELD))


def exempt_pct_above_low(snapshot):
    """豁免判定读数：优先链内新低涨幅 ``pct_above_low_since_buy``，缺失回退 ``pct_above_low``。"""
    if not isinstance(snapshot, dict):
        return None
    since = _finite_float(snapshot.get(SINCE_BUY_LOW_PCT_FIELD))
    return (
        since
        if since is not None
        else _finite_float(snapshot.get("pct_above_low"))
    )


def near_low_ma200_waive_limit(threshold_pct=None):
    """前置买入门均已满足时，较前低涨幅 ≤ 该上限可豁免 MA200 斜率硬门（默认配置 +10%）。"""
    from config import BUY_LOW_DROP_EXEMPT_MAX_PCT

    return BUY_LOW_DROP_EXEMPT_MAX_PCT if threshold_pct is None else float(threshold_pct)


def near_low_ma200_waive(pct_reading, threshold_pct=None):
    """读数 ≤ 阈值时允许豁免 MA200；缺失/NaN 不豁免。"""
    limit = near_low_ma200_waive_limit(threshold_pct)
    try:
        if pct_reading is None or pd.isna(pct_reading):
            return False
        return float(pct_reading) <= limit + 1e-9
    except (TypeError, ValueError):
        return False


def near_low_ma200_waive_mask(series, threshold_pct=None):
    limit = near_low_ma200_waive_limit(threshold_pct)
    s = pd.to_numeric(series, errors="coerce")
    return s.notna() & (s <= limit + 1e-9)


def ma200_slope_ok_with_near_low_waive(ma_slope_pct, snapshot, threshold_pct=None):
    """MA200 硬门；当前低涨幅读数满足 near_low 阈值时豁免（须由调用方保证前置门已通过）。"""
    if ma200_slope_ok(ma_slope_pct):
        return True
    return near_low_ma200_waive(exempt_pct_above_low(snapshot), threshold_pct)


def attach_pct_below_high(panel, lookback_days=252, close_col="close"):
    """为面板增加 pct_below_high 列及 lookback_high_price。"""
    out = panel.copy()
    min_periods = min(20, max(1, lookback_days // 3))
    high_n = out[close_col].rolling(lookback_days, min_periods=min_periods).max()
    out["lookback_high_price"] = high_n
    out["pct_below_high"] = 1 - out[close_col] / high_n
    return out


def attach_year_range_position(
    panel, lookback_days=252, close_col="close", date_col="date"
):
    """滚动 N 日高低点，计算区间位置（0=窗口内最低，1=窗口内最高）。

    date_col 保留以兼容旧调用，计算本身不依赖日历切片。
    """
    del date_col  # 兼容旧签名，区间位置按滚动窗口而非自然年
    out = panel.copy()
    min_periods = min(20, max(1, lookback_days // 3))
    low_n = out[close_col].rolling(lookback_days, min_periods=min_periods).min()
    high_n = out[close_col].rolling(lookback_days, min_periods=min_periods).max()
    out["range_low_price"] = low_n
    out["range_high_price"] = high_n
    span = (high_n - low_n).replace(0, pd.NA)
    out["year_range_position"] = pd.to_numeric(
        (out[close_col].astype(float) - low_n) / span, errors="coerce"
    )
    return out


def attach_ma_trend(panel, ma_days=200, slope_lookback=60, close_col="close"):
    """为面板增加均线趋势列：ma_slope_pct（N日MA变化率）、below_ma。"""
    out = panel.copy()
    min_periods = min(ma_days // 2, max(20, ma_days // 3))
    ma = out[close_col].rolling(ma_days, min_periods=min_periods).mean()
    ma_lag = ma.shift(slope_lookback)
    out["ma_trend"] = ma
    out["ma_slope_pct"] = pd.to_numeric(
        (ma - ma_lag) / ma_lag.replace(0, pd.NA), errors="coerce"
    )
    out["below_ma"] = out[close_col].astype(float) < ma
    return out


def attach_ma_trend_with_warmup(
    panel,
    price_history,
    ma_days=200,
    slope_lookback=60,
    date_col="date",
    close_col="close",
):
    """用更早的真实收盘价预热 MA 后，仅回贴 panel 原有日期行的趋势列。

    不改 panel 行集合、估值与分位起点；MA/斜率公式与 attach_ma_trend 一致。
    """
    if panel is None or panel.empty:
        return panel
    out = panel.copy()
    dt_key = "__ma_warmup_dt"
    if price_history is None or price_history.empty or date_col not in price_history:
        return attach_ma_trend(
            out, ma_days=ma_days, slope_lookback=slope_lookback, close_col=close_col
        )

    out[dt_key] = pd.to_datetime(out[date_col], errors="coerce")
    hist = price_history[[date_col, close_col]].copy()
    hist[dt_key] = pd.to_datetime(hist[date_col], errors="coerce")
    hist[close_col] = pd.to_numeric(hist[close_col], errors="coerce")
    first_dt = out[dt_key].min()
    pre = hist.loc[hist[dt_key] < first_dt, [dt_key, close_col]]
    cur = out[[dt_key, close_col]].copy()
    cur[close_col] = pd.to_numeric(cur[close_col], errors="coerce")
    combined = (
        pd.concat([pre, cur], ignore_index=True)
        .sort_values(dt_key, kind="mergesort")
        .drop_duplicates(subset=dt_key, keep="last")
        .reset_index(drop=True)
    )
    trend = attach_ma_trend(
        combined, ma_days=ma_days, slope_lookback=slope_lookback, close_col=close_col
    )
    warm = trend.loc[combined[dt_key] >= first_dt, ["ma_trend", "ma_slope_pct", "below_ma"]]
    if len(warm) != len(out):
        return attach_ma_trend(
            out.drop(columns=dt_key),
            ma_days=ma_days,
            slope_lookback=slope_lookback,
            close_col=close_col,
        )
    out["ma_trend"] = warm["ma_trend"].to_numpy()
    out["ma_slope_pct"] = warm["ma_slope_pct"].to_numpy()
    out["below_ma"] = warm["below_ma"].to_numpy()
    return out.drop(columns=dt_key)


def ma_slope_for_simulated_close(
    panel, idx, new_close, ma_days, slope_lookback, close_col="close"
):
    """推演价格变动后的 MA 斜率。"""
    need = ma_days + slope_lookback
    start = max(0, idx - need + 1)
    window = panel[close_col].iloc[start : idx + 1].astype(float).tolist()
    if len(window) < ma_days:
        return None
    window[-1] = new_close

    def _ma(closes, end_idx):
        seg = closes[max(0, end_idx - ma_days) : end_idx]
        if len(seg) < ma_days:
            return None
        return sum(seg) / len(seg)

    ma_now = _ma(window, len(window))
    lag_end = len(window) - slope_lookback
    ma_lag = _ma(window, lag_end)
    if ma_now is None or ma_lag is None or ma_lag <= 0:
        return None
    return (ma_now - ma_lag) / ma_lag


def ma200_slope_limit(max_slope_pct=None):
    """返回 MA200 斜率禁买阈值（默认取全局配置）。"""
    from config import BUY_MA200_SLOPE_MAX_PCT

    return BUY_MA200_SLOPE_MAX_PCT if max_slope_pct is None else float(max_slope_pct)


def ma200_slope_ok(slope_pct, max_slope_pct=None):
    """MA200 斜率 > 阈值则禁买；缺失/NaN 一律 fail-closed 禁买。"""
    limit = ma200_slope_limit(max_slope_pct)
    if slope_pct is None or pd.isna(slope_pct):
        return False
    try:
        return float(slope_pct) <= limit
    except (TypeError, ValueError):
        return False


def ma200_slope_missing(slope_pct):
    """MA200 斜率或均线未就绪（None/NaN）。"""
    if slope_pct is None:
        return True
    try:
        return bool(pd.isna(slope_pct))
    except (TypeError, ValueError):
        return True


def ma200_buy_block_summary(slope_pct, max_slope_pct=None):
    """买入被 MA200 硬门拒绝时的摘要文案。"""
    if ma200_slope_missing(slope_pct):
        return "MA200数据不足，禁止买入"
    if ma200_slope_ok(slope_pct, max_slope_pct):
        return ""
    return "MA200斜率向上，禁止买入"


def ma200_slope_mask(series, max_slope_pct=None):
    """向量化 MA200 斜率硬门；缺失/NaN 一律 fail-closed 禁买。"""
    limit = ma200_slope_limit(max_slope_pct)
    s = pd.to_numeric(series, errors="coerce")
    return s.notna() & (s <= limit)


def make_ma200_slope_criterion(
    slope_pct, max_slope_pct=None, *, display_only=True, passed_override=None
):
    """生成 MA200 斜率硬门展示行（默认仅展示，不参与评分）。"""
    from config import BUY_TREND_SLOPE_LOOKBACK_DAYS

    limit = ma200_slope_limit(max_slope_pct)
    ok = (
        bool(passed_override)
        if passed_override is not None
        else ma200_slope_ok(slope_pct, limit)
    )
    if slope_pct is None or pd.isna(slope_pct):
        detail = f"MA200/斜率数据不足（需≤{_format_pct_threshold(limit)}）"
    else:
        try:
            detail = (
                f"近{BUY_TREND_SLOPE_LOOKBACK_DAYS}日MA斜率 "
                f"{float(slope_pct) * 100:+.2f}%（需≤{_format_pct_threshold(limit)}）"
            )
        except (TypeError, ValueError):
            detail = f"—（需≤{_format_pct_threshold(limit)}）"
    block_msg = ma200_buy_block_summary(slope_pct, limit) or "MA200斜率向上，禁止买入"
    return make_criterion(
        None,
        ok,
        detail,
        block_msg,
        applicable=True,
        indicator_id="ma200_slope",
        display_only=display_only,
    )


def price_position_ok(pct_above_low, max_above_low_pct):
    """距低点涨幅是否在允许范围内。"""
    if max_above_low_pct is None:
        return True
    if pct_above_low is None or pd.isna(pct_above_low):
        return False
    return pct_above_low <= max_above_low_pct


def drawdown_from_high_ok(pct_below_high, min_drawdown_pct):
    """距高点回撤是否达到买入门槛。"""
    if min_drawdown_pct is None:
        return True
    if pct_below_high is None or pd.isna(pct_below_high):
        return False
    return pct_below_high >= min_drawdown_pct


def year_range_ok(year_range_position, max_year_range_pct):
    """滚动区间位置是否在允许上限内（越低越接近窗口内低点）。"""
    if max_year_range_pct is None:
        return True
    if year_range_position is None or pd.isna(year_range_position):
        return False
    return year_range_position <= max_year_range_pct


def is_near_year_low(year_range_position, near_threshold=0.15):
    """是否处于滚动区间下沿（用于低位放宽估值/回撤门槛）。"""
    if year_range_position is None or pd.isna(year_range_position):
        return False
    return year_range_position <= near_threshold


def effective_drawdown_threshold(
    min_drawdown_pct, year_range_position, near_threshold=0.15, waive_near_low=True
):
    """接近滚动区间低点时可豁免距高点回撤要求。"""
    if (
        waive_near_low
        and min_drawdown_pct is not None
        and is_near_year_low(year_range_position, near_threshold)
    ):
        return None
    return min_drawdown_pct


def effective_max_above_low_pct(
    max_above_low_pct,
    year_range_position,
    near_threshold=0.15,
    near_low_relax=0.0,
    mid_range_threshold=0.35,
    mid_range_cap=0.02,
):
    """近1年低位放宽距低点涨幅；中高位收紧，避免反弹途中追高。"""
    if max_above_low_pct is None:
        return None
    if is_near_year_low(year_range_position, near_threshold):
        return max_above_low_pct + near_low_relax
    if (
        mid_range_threshold is not None
        and mid_range_cap is not None
        and year_range_position is not None
        and not pd.isna(year_range_position)
        and year_range_position > mid_range_threshold
    ):
        return min(max_above_low_pct, mid_range_cap)
    return max_above_low_pct


def range_position_for_simulated_close(
    panel, idx, new_close, lookback_days, close_col="close"
):
    """推演价格变动后的近 N 日区间位置。"""
    start = max(0, idx - lookback_days + 1)
    window = panel[close_col].iloc[start : idx + 1].astype(float).tolist()
    window[-1] = new_close
    low_n = min(window)
    high_n = max(window)
    if high_n <= low_n:
        return 0.0
    return (new_close - low_n) / (high_n - low_n)


def pct_above_low_for_simulated_close(
    panel, idx, new_close, lookback_days, close_col="close"
):
    """推演价格下跌后的距低点涨幅。"""
    start = max(0, idx - lookback_days + 1)
    window = panel[close_col].iloc[start : idx + 1].astype(float).tolist()
    window[-1] = new_close
    low_n = min(window)
    if low_n <= 0:
        return None
    return new_close / low_n - 1


def pct_below_high_for_simulated_close(
    panel, idx, new_close, lookback_days, close_col="close"
):
    """推演价格下跌后的距高点回撤。"""
    start = max(0, idx - lookback_days + 1)
    window = panel[close_col].iloc[start : idx + 1].astype(float).tolist()
    window[-1] = new_close
    high_n = max(window)
    if high_n <= 0:
        return None
    return 1 - new_close / high_n


def make_year_range_criterion(
    year_range_position,
    max_year_range_pct,
    lookback_days=252,
    close=None,
    range_low=None,
    range_high=None,
):
    """生成报告用滚动区间位置判定行。"""
    if max_year_range_pct is None:
        return None
    ok = year_range_ok(year_range_position, max_year_range_pct)
    max_close = _max_close_in_year_range(range_low, range_high, max_year_range_pct)
    if close is not None and range_low is not None and range_high is not None:
        detail = (
            f"收盘 {format_index_price(close)}（区间 "
            f"{format_index_price(range_low)}–{format_index_price(range_high)}，"
            f"买入需≤{format_index_price(max_close)}，"
            f"=区间低+{_format_pct_threshold(max_year_range_pct)}×区间跨度）"
        )
    elif year_range_position is not None and not pd.isna(year_range_position):
        detail = (
            f"{year_range_position * 100:.0f}%（需≤{max_year_range_pct * 100:.0f}%）"
        )
    else:
        detail = "—"
    return make_criterion(
        None,
        ok,
        detail,
        "指数处于近1年偏高位置" if lookback_days == 252 else "指数处于近期偏高位置",
        applicable=year_range_position is not None and not pd.isna(year_range_position),
        indicator_id="yr_range",
        lookback_days=lookback_days,
    )


def make_drawdown_from_high_criterion(
    pct_below_high,
    min_drawdown_pct,
    lookback_days,
    close=None,
    lookback_high=None,
):
    """生成报告用距高点回撤判定行；未启用过滤时返回 None。"""
    if min_drawdown_pct is None:
        return None
    dd_ok = drawdown_from_high_ok(pct_below_high, min_drawdown_pct)
    min_close = _min_close_for_drawdown(lookback_high, min_drawdown_pct)
    if close is not None and lookback_high is not None:
        detail = (
            f"收盘 {format_index_price(close)}（近{lookback_days}日高 "
            f"{format_index_price(lookback_high)}，买入需≤{format_index_price(min_close)}，"
            f"=高点×{1 - min_drawdown_pct:.2f}，距该高点回撤≥{_format_pct_threshold(min_drawdown_pct)}）"
        )
    elif pct_below_high is not None and not pd.isna(pct_below_high):
        detail = (
            f"{pct_below_high * 100:.1f}%（需≥{min_drawdown_pct * 100:.0f}%）"
        )
    else:
        detail = "—"
    return make_criterion(
        None,
        dd_ok,
        detail,
        "指数距近期高点回撤不足",
        applicable=pct_below_high is not None and not pd.isna(pct_below_high),
        indicator_id="dd_from_high",
        lookback_days=lookback_days,
    )


def make_price_position_criterion(
    pct_above_low,
    max_above_low_pct,
    lookback_days,
    close=None,
    lookback_low=None,
):
    """生成报告用判定行；未启用过滤时返回 None。"""
    if max_above_low_pct is None:
        return None
    price_ok = price_position_ok(pct_above_low, max_above_low_pct)
    max_close = _max_close_above_low(lookback_low, max_above_low_pct)
    if close is not None and lookback_low is not None:
        detail = (
            f"收盘 {format_index_price(close)}（近{lookback_days}日低 "
            f"{format_index_price(lookback_low)}，买入需≤{format_index_price(max_close)}，"
            f"=低点×{1 + max_above_low_pct:.2f}，较该低点涨幅≤{_format_pct_threshold(max_above_low_pct)}）"
        )
    elif pct_above_low is not None and not pd.isna(pct_above_low):
        detail = (
            f"{pct_above_low * 100:.1f}%（需≤{_format_pct_threshold(max_above_low_pct)}）"
        )
    else:
        detail = "—"
    return make_criterion(
        None,
        price_ok,
        detail,
        "指数已从近期低点反弹较多",
        applicable=pct_above_low is not None and not pd.isna(pct_above_low),
        indicator_id="above_low",
        lookback_days=lookback_days,
    )


def make_chain_low_exempt_criterion(snapshot, *, index_code=None, threshold_pct=None):
    """买入链内相对新低涨幅展示门（display_only；链内短路逻辑见 chain_buy_exempt_unconstrained_active）。"""
    code = index_code
    if code is None and isinstance(snapshot, dict):
        code = snapshot.get("code")
    if not valuation_post_buy_low_exempt_eligible(code):
        return None
    limit = near_low_ma200_waive_limit(threshold_pct)
    pct = exempt_pct_post_buy_chain(snapshot)
    on_chain = pct is not None
    passed = on_chain and near_low_ma200_waive(pct, threshold_pct)
    if on_chain:
        detail = f"{pct * 100:.1f}%（需≤{_format_pct_threshold(limit)}）"
    else:
        detail = f"—（需≤{_format_pct_threshold(limit)}；未在买入链）"
    return make_criterion(
        None,
        passed,
        detail,
        applicable=True,
        display_only=True,
        indicator_id="chain_low_exempt",
    )


def make_chain_high_exempt_criterion(snapshot, *, index_code=None):
    """「低于上次连续买入最高点」展示门（display_only；短路逻辑见 chain_high_exempt_active）。"""
    if not isinstance(snapshot, dict):
        return None
    close = _positive_float(snapshot.get("close"))
    high = _positive_float(snapshot.get(LAST_BUY_CHAIN_HIGH_FIELD))
    passed = close is not None and high is not None and close < high - 1e-9
    if high is not None:
        detail = f"收盘 {format_index_price(close)}（需<上次连续买入最高点 {format_index_price(high)}）"
    else:
        detail = "—（需<上次连续买入最高点；未在买入链）"
    return make_criterion(
        None,
        passed,
        detail,
        applicable=True,
        display_only=True,
        indicator_id="chain_high_exempt",
    )


def price_position_sell_hit(pct_above_low, min_above_low_pct):
    """距低点涨幅是否达到卖出门槛。"""
    if min_above_low_pct is None:
        return False
    if pct_above_low is None or pd.isna(pct_above_low):
        return False
    return pct_above_low >= min_above_low_pct


def build_buy_price_ceilings(
    snapshot,
    max_above_low_pct,
    min_drawdown_pct,
    max_year_range_pct,
    low_lookback_days=90,
    high_lookback_days=252,
    range_lookback_days=252,
):
    """从快照提取各价格类买入条件的上限点位（收盘需≤该值）。"""
    ceilings = []
    low = snapshot.get("lookback_low_price")
    high = snapshot.get("lookback_high_price")
    range_low = snapshot.get("range_low_price")
    range_high = snapshot.get("range_high_price")

    if max_above_low_pct is not None and low is not None and not pd.isna(low):
        ceilings.append(
            (f"近{low_lookback_days}日低", _max_close_above_low(low, max_above_low_pct))
        )
    if min_drawdown_pct is not None and high is not None and not pd.isna(high):
        ceilings.append(
            (
                f"近{high_lookback_days}日高",
                _min_close_for_drawdown(high, min_drawdown_pct),
            )
        )
    if (
        max_year_range_pct is not None
        and range_low is not None
        and range_high is not None
        and not pd.isna(range_low)
        and not pd.isna(range_high)
    ):
        label = "近1年区间" if range_lookback_days == 252 else f"近{range_lookback_days}日区间"
        ceilings.append(
            (
                label,
                _max_close_in_year_range(range_low, range_high, max_year_range_pct),
            )
        )
    return ceilings


def format_price_bound_summary(bounds, bound_kind="上限"):
    """将 (标签, 点位) 列表格式化为报告用摘要。"""
    valid = [(label, price) for label, price in bounds if price is not None]
    if not valid:
        return None
    tightest = min(valid, key=lambda x: x[1]) if bound_kind == "上限" else max(valid, key=lambda x: x[1])
    label, price = tightest
    text = f"{label} {bound_kind} {format_index_price(price)}"
    extras = []
    for other_label, other_price in valid:
        if other_label == label:
            continue
        extras.append(f"{other_label} {bound_kind} {format_index_price(other_price)}")
    if extras:
        text += "；" + "；".join(extras)
    return text


def _live_base_buy_fn(code):
    """按指数类型取回测基础买点判定函数（不含本次最高点豁免）。"""
    from backtest_trade_signals import (
        _cn_broad_signal_fns,
        _cyb_signal_fns,
        _us_buy_snapshot,
    )
    from config.indices import INDICES
    from config.indices import CYB_INDEX
    from backtest_buy_signals import CN_BROAD_BACKTEST_INDICES, US_INDEX_META

    if any(item["code"] == code for item in INDICES):
        from dividend_data import is_buy_signal_row

        return lambda row: is_buy_signal_row(row, code)
    if any(item["code"] == code for item in CN_BROAD_BACKTEST_INDICES):
        return _cn_broad_signal_fns(code)[0]
    if code == CYB_INDEX["code"]:
        return _cyb_signal_fns()[0]
    for key, meta in US_INDEX_META.items():
        if meta["code"] == code:
            return lambda row, k=key: _us_buy_snapshot(k, row)
    return None


def decorate_live_sections_chain_high(sections, sell_dates_by_code=None):
    """为当日建议 section 补齐 last_buy_chain_high 与对应展示条件行。

    与逐日 cond_json 共用 PostBuyChainHighTracker，确保当日建议卡与回测末日悬停一致。
    """
    from backtest_buy_signals import (
        CN_BROAD_BACKTEST_INDICES,
        US_INDEX_META,
        get_panels,
    )
    from backtest_trade_signals import resolve_chart_sell_dates
    from config.indices import CYB_INDEX, INDICES

    panels = None
    sell_dates_by_code = sell_dates_by_code or {}
    for section in sections or []:
        snap = section.get("snapshot")
        if not isinstance(snap, dict):
            continue
        code = section.get("code") or snap.get("code")
        panel = snap.get("panel")
        if panel is None or getattr(panel, "empty", True):
            if panels is None:
                panels = get_panels()
            if code in ("H30269",):
                panel = panels.dividend_panel(code)
            elif any(item["code"] == code for item in CN_BROAD_BACKTEST_INDICES):
                panel = panels.cn_broad_panel(code)
            elif code == CYB_INDEX["code"]:
                panel = panels.cyb_panel()
            elif code in {meta["code"] for meta in US_INDEX_META.values()}:
                key = next(k for k, m in US_INDEX_META.items() if m["code"] == code)
                panel = panels.us_index_panel(key)
            else:
                continue
        buy_fn = _live_base_buy_fn(code)
        if buy_fn is None:
            continue
        sell_dates = sell_dates_by_code.get(code)
        if sell_dates is None and code not in {item["code"] for item in INDICES}:
            try:
                sell_dates = resolve_chart_sell_dates(
                    code, panel, None, None, None, buy_fn
                )
            except Exception:  # noqa: BLE001 - 卖出日期解析失败时按未清仓回放
                sell_dates = []
        sell_set = {str(d)[:10] for d in (sell_dates or [])}
        sell_fn = (
            (lambda row, s=sell_set: str(row.get("date") or row.get("date_only") or "")[:10] in s)
            if sell_set
            else None
        )
        decorated = attach_last_buy_chain_high_column(
            panel,
            buy_fn=buy_fn,
            sell_fn=sell_fn,
        )
        high = decorated[LAST_BUY_CHAIN_HIGH_FIELD].iloc[-1] if len(decorated) else None
        snap[LAST_BUY_CHAIN_HIGH_FIELD] = (
            None if high is None or pd.isna(high) else float(high)
        )
        criteria = list(section.get("criteria") or [])
        if not any(
            c.get("indicator_id") == "chain_high_exempt" or c.get("name") == "上次连续买入最高点"
            for c in criteria
        ):
            criteria.append(make_chain_high_exempt_criterion(snap, index_code=code))
            section["criteria"] = criteria
