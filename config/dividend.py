"""红利指数信号阈值。"""

from config.env import (
    _env_float,
    _env_float_any,
    _env_int_any,
    _env_str,
)
from config.price_position import (
    BUY_MID_RANGE_MAX_ABOVE_LOW_PCT,
    BUY_MID_RANGE_POSITION_PCT,
    BUY_NEAR_YEAR_LOW_ABOVE_LOW_RELAX,
    BUY_NEAR_YEAR_LOW_RANGE_PCT,
    BUY_NEAR_YEAR_LOW_PE_RELAX,
)

from config.indices import CN_BROAD_INDICES, CYB_INDEX

# --- 红利指数（H30269，按指数拆分阈值）---
# B 闸买入条件：PB分位(日频) ≤ 上限，且近252日回撤 ≥ 下限（须同时满足）。
# 红利指数仅配置买入阈值，不设卖点。
DIVIDEND_PB_PERCENTILE_WINDOW = _env_int_any(
    ("DIVIDEND_PB_PERCENTILE_WINDOW",), 756
)
DIVIDEND_PB_PERCENTILE_MIN_DAYS = _env_int_any(
    ("DIVIDEND_PB_PERCENTILE_MIN_DAYS",), 60
)
DIVIDEND_SIGNAL_HISTORY_START = _env_str(
    "DIVIDEND_SIGNAL_HISTORY_START", "20150101"
)
DIVIDEND_BUY_MAX_ABOVE_LOW_PCT = _env_float_any(
    ("DIVIDEND_BUY_MAX_ABOVE_LOW_PCT",), 0.05
)
DIVIDEND_BUY_LOW_LOOKBACK_DAYS = _env_int_any(
    ("DIVIDEND_BUY_LOW_LOOKBACK_DAYS",), 90
)
DIVIDEND_BUY_HIGH_LOOKBACK_DAYS = _env_int_any(
    ("DIVIDEND_BUY_HIGH_LOOKBACK_DAYS",), 252
)
DIVIDEND_BUY_MIN_DRAWDOWN_FROM_HIGH_PCT = _env_float_any(
    ("DIVIDEND_BUY_MIN_DRAWDOWN_FROM_HIGH_PCT",), 0.12
)
DIVIDEND_BUY_NEAR_YEAR_LOW_RANGE_PCT = _env_float_any(
    ("DIVIDEND_BUY_NEAR_YEAR_LOW_RANGE_PCT",), BUY_NEAR_YEAR_LOW_RANGE_PCT
)
DIVIDEND_BUY_NEAR_YEAR_LOW_PE_RELAX = _env_float_any(
    ("DIVIDEND_BUY_NEAR_YEAR_LOW_PE_RELAX",), BUY_NEAR_YEAR_LOW_PE_RELAX
)
DIVIDEND_BUY_EXTREME_YEAR_LOW_RANGE_PCT = _env_float_any(
    ("DIVIDEND_BUY_EXTREME_YEAR_LOW_RANGE_PCT",), 0.05
)

_DIVIDEND_CFG_SUFFIX = {
    "buy_max_above_low_pct": "BUY_MAX_ABOVE_LOW_PCT",
    "buy_low_lookback_days": "BUY_LOW_LOOKBACK_DAYS",
    "buy_high_lookback_days": "BUY_HIGH_LOOKBACK_DAYS",
    "buy_min_drawdown_from_high_pct": "BUY_MIN_DRAWDOWN_FROM_HIGH_PCT",
    "buy_near_year_low_range_pct": "BUY_NEAR_YEAR_LOW_RANGE_PCT",
    "buy_near_year_low_pe_relax": "BUY_NEAR_YEAR_LOW_PE_RELAX",
    "buy_extreme_year_low_range_pct": "BUY_EXTREME_YEAR_LOW_RANGE_PCT",
    "buy_near_year_low_above_low_relax": "BUY_NEAR_YEAR_LOW_ABOVE_LOW_RELAX",
    "buy_mid_range_position_pct": "BUY_MID_RANGE_POSITION_PCT",
    "buy_mid_range_max_above_low_pct": "BUY_MID_RANGE_MAX_ABOVE_LOW_PCT",
}

_DIVIDEND_GLOBAL_DEFAULTS = {
    "buy_max_above_low_pct": DIVIDEND_BUY_MAX_ABOVE_LOW_PCT,
    "buy_low_lookback_days": DIVIDEND_BUY_LOW_LOOKBACK_DAYS,
    "buy_high_lookback_days": DIVIDEND_BUY_HIGH_LOOKBACK_DAYS,
    "buy_min_drawdown_from_high_pct": DIVIDEND_BUY_MIN_DRAWDOWN_FROM_HIGH_PCT,
    "buy_near_year_low_range_pct": DIVIDEND_BUY_NEAR_YEAR_LOW_RANGE_PCT,
    "buy_near_year_low_pe_relax": DIVIDEND_BUY_NEAR_YEAR_LOW_PE_RELAX,
    "buy_extreme_year_low_range_pct": DIVIDEND_BUY_EXTREME_YEAR_LOW_RANGE_PCT,
    "buy_near_year_low_above_low_relax": BUY_NEAR_YEAR_LOW_ABOVE_LOW_RELAX,
    "buy_mid_range_position_pct": BUY_MID_RANGE_POSITION_PCT,
    "buy_mid_range_max_above_low_pct": BUY_MID_RANGE_MAX_ABOVE_LOW_PCT,
}

_DIVIDEND_PER_INDEX_DEFAULTS = {
    "H30269": {
        "buy_max_above_low_pct": None,
        "buy_min_drawdown_from_high_pct": 0.10,
    },
}


def get_dividend_signal_config(index_code):
    """读取单只红利指数的买入阈值（分指数默认 + 环境变量覆盖）。"""
    per_index = _DIVIDEND_PER_INDEX_DEFAULTS.get(index_code, {})
    cfg = {}
    int_keys = {"buy_low_lookback_days", "buy_high_lookback_days"}
    for key, suffix in _DIVIDEND_CFG_SUFFIX.items():
        default = per_index.get(key, _DIVIDEND_GLOBAL_DEFAULTS[key])
        env_names = [f"DIVIDEND_{index_code}_{suffix}", f"DIVIDEND_{suffix}"]
        if key in int_keys:
            cfg[key] = _env_int_any(tuple(env_names), default)
        else:
            cfg[key] = _env_float_any(tuple(env_names), default)
    return cfg


# --- B 规则：短分位闸门 + 按指数差异化回撤加码（2026-12-06 锁定）---
# 闸门阈值用面板 0-100 分位尺度；回撤阶梯用 pct_below_high 的 0-1 小数尺度。
# PB 分位硬门槛（纳入 B 闸判定与估值打分）；
# 可用 DIVIDEND_B_STOP_PB_PCT_CEIL 或分指数 DIVIDEND_*_B_STOP_PB_PCT_CEIL 覆盖。
DIVIDEND_B_STOP_PB_PCT_CEIL = _env_float_any(
    ("DIVIDEND_B_STOP_PB_PCT_CEIL",), 60.0
)
DIVIDEND_B_PB_PCT_CEIL_OVERRIDES = {
    "H30269": _env_float_any(("DIVIDEND_H30269_B_STOP_PB_PCT_CEIL",), 60.0),
}
# 价格位置闸门（0-1 小数尺度，回撤不足即停投）：H30269 近252日回撤下限约 10% 买点（2015 年以来回测口径）。
# 2026-12-24 消融结论：价格回撤下限统一放宽 13.3%/12.6% → 10%/10%（仍可用 env 覆盖）。
DIVIDEND_B_BUY_MIN_PCT_BELOW_HIGH = _env_float_any(
    ("DIVIDEND_B_BUY_MIN_PCT_BELOW_HIGH",), 0.10
)


def _env_ratio_or(names, default):
    """读取 0-1 比例型 env；非数字/越界/NaN 回退默认值，避免闸门失效。"""
    try:
        value = _env_float_any(names, default)
    except (TypeError, ValueError):
        return default
    if not isinstance(value, (int, float)) or not (0 < value <= 1):
        return default
    return float(value)


DIVIDEND_B_MIN_PCT_BELOW_HIGH_OVERRIDES = {
    "H30269": _env_ratio_or(("DIVIDEND_H30269_B_BUY_MIN_PCT_BELOW_HIGH",), 0.10),
}
DIVIDEND_B_GATE_INDEX_CODES = ("H30269",)

# 红利指数回撤加码已移除（买入倍数恒 1×）；价格闸门阈值仍保留于本文件。
# 宽基 + 创业板回撤加码阶梯（除美股 NDX/SPX、红利 H30269 外；基数默认 50 元，见 buy_amount）：
# 近252日高点回撤严格大于 20% 起，每多跌 10% 加 1 倍（>20%→2倍、>30%→3倍、>40%→4倍…）。
# 阈值单位 0-1 小数、按降序排列；回撤不超过 100%，最高档 >90%→9倍。
ADDON_LADDER_EXCLUDED_CODES = frozenset(("NDX", "SPX", "H30269"))
_DUAL_INNOVATION_ADDON_TIERS = tuple(range(90, 19, -10))
_ADDON_LADDER_STEP = tuple(
    (pct / 100.0, float(pct // 10)) for pct in _DUAL_INNOVATION_ADDON_TIERS
)
_ADDON_LADDER_ELIGIBLE_CODES = tuple(
    sorted({i["code"] for i in CN_BROAD_INDICES} | {CYB_INDEX["code"]})
)
DUAL_INNOVATION_ADDON_LADDER = {
    code: _ADDON_LADDER_STEP for code in _ADDON_LADDER_ELIGIBLE_CODES
}


def get_addon_ladder(index_code):
    """回撤加码阶梯：宽基+创业板；美股/红利豁免；无阶梯返回 None。"""
    if index_code in ADDON_LADDER_EXCLUDED_CODES:
        return None
    return DUAL_INNOVATION_ADDON_LADDER.get(index_code)


def format_dividend_gate_pct(value):
    """回撤阈值 0-1 小数 → 百分比文案：0.10→「10%」、0.124→「12.4%」。"""
    pct = round(float(value) * 100.0, 1)
    if pct == int(pct):
        return f"{int(pct)}%"
    return f"{pct:.1f}%"


def describe_dividend_b_gate(index_code):
    """返回 B 闸门的展示口径（单一真源，供面板文案与生产判定共用）。

    非白名单代码（含已下架红利指数）返回 mode="veto" 哨兵；白名单返回 mode="B"
    以及 PB 上限与近252日回撤下限（红利加码已移除）。
    """
    if index_code not in DIVIDEND_B_GATE_INDEX_CODES:
        return {"mode": "veto"}

    pb_ceil = DIVIDEND_B_STOP_PB_PCT_CEIL
    pct_below_high_floor = DIVIDEND_B_BUY_MIN_PCT_BELOW_HIGH
    if isinstance(index_code, str):
        pb_ceil = DIVIDEND_B_PB_PCT_CEIL_OVERRIDES.get(index_code, pb_ceil)
        pct_below_high_floor = DIVIDEND_B_MIN_PCT_BELOW_HIGH_OVERRIDES.get(
            index_code, pct_below_high_floor
        )
    return {
        "mode": "B",
        "pb_ceil": pb_ceil,
        "pct_below_high_floor": pct_below_high_floor,
    }
