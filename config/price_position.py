"""价格位置与趋势过滤（全局默认）。"""

from config.env import _env_bool, _env_float, _env_float_or_default, _env_int

# 滚动区间位置（默认近 252 交易日 ≈ 1 年）：0=窗口内最低、1=窗口内最高
BUY_RANGE_LOOKBACK_DAYS = _env_int("BUY_RANGE_LOOKBACK_DAYS", 252)
BUY_MAX_YEAR_RANGE_PCT = _env_float("BUY_MAX_YEAR_RANGE_PCT", 0.58)
BUY_NEAR_YEAR_LOW_RANGE_PCT = _env_float("BUY_NEAR_YEAR_LOW_RANGE_PCT", 0.20)
BUY_NEAR_YEAR_LOW_SPREAD_RELAX = _env_float("BUY_NEAR_YEAR_LOW_SPREAD_RELAX", 10)
BUY_NEAR_YEAR_LOW_PE_RELAX = _env_float("BUY_NEAR_YEAR_LOW_PE_RELAX", 12)
BUY_NEAR_YEAR_LOW_ABOVE_LOW_RELAX = _env_float("BUY_NEAR_YEAR_LOW_ABOVE_LOW_RELAX", 0.04)
BUY_NEAR_YEAR_LOW_DRAWDOWN_WAIVE_PCT = _env_float(
    "BUY_NEAR_YEAR_LOW_DRAWDOWN_WAIVE_PCT", 0.12
)
BUY_MID_RANGE_POSITION_PCT = _env_float("BUY_MID_RANGE_POSITION_PCT", 0.45)
BUY_MID_RANGE_MAX_ABOVE_LOW_PCT = _env_float("BUY_MID_RANGE_MAX_ABOVE_LOW_PCT", 0.06)
# 均线趋势：MA200 点位（买入 MA200 斜率门已全指数移除）
BUY_TREND_MA_DAYS = _env_int("BUY_TREND_MA_DAYS", 200)
BUY_TREND_DOWNTREND_MAX_RANGE_PCT = _env_float(
    "BUY_TREND_DOWNTREND_MAX_RANGE_PCT", 0.10
)
# 非红利 A 股买入硬门：收盘价高于 MA200 均线点位时禁止买入
BUY_MA200_POINT_ENABLED = _env_bool("BUY_MA200_POINT_ENABLED", True)
# 仅用于 pct_above_low_since_buy 列跟踪（达到阈值结束跟踪段），不参与买入判定
BUY_LOW_DROP_EXEMPT_MAX_PCT = _env_float_or_default("BUY_LOW_DROP_EXEMPT_MAX_PCT", 0.10)
