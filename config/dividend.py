"""红利指数信号阈值。"""

from config.env import (
    _env_bool,
    _env_float,
    _env_float_any,
    _env_int,
    _env_int_any,
    _env_str,
)
from config.price_position import (
    BUY_MID_RANGE_MAX_ABOVE_LOW_PCT,
    BUY_MID_RANGE_POSITION_PCT,
    BUY_NEAR_YEAR_LOW_ABOVE_LOW_RELAX,
    BUY_NEAR_YEAR_LOW_RANGE_PCT,
    BUY_NEAR_YEAR_LOW_SPREAD_RELAX,
    BUY_NEAR_YEAR_LOW_PE_RELAX,
)

# --- 红利指数（H30269，按指数拆分阈值）---
# 买入：股息率-国债利差 > 阈值，且利差分位高、PE 分位低、距 N 日低点涨幅不过高（须同时满足）。
# 红利指数仅配置买入阈值，不设卖点。
# 默认阈值经 2016–2025 回测微调：利差 2.8%、H30269 利差分位 40/PE 74，
# 适度放宽价格位置与回撤，买入频次提升且收益不明显降低。
DIVIDEND_BUY_SPREAD_MIN = _env_float_any(
    ("DIVIDEND_BUY_SPREAD_MIN", "BUY_CONDITION_SPREAD"), 0.028
)
DIVIDEND_BUY_SPREAD_PERCENTILE_MIN = _env_float_any(
    ("DIVIDEND_BUY_SPREAD_PERCENTILE_MIN", "BUY_SPREAD_PERCENTILE_MIN"), 38
)
DIVIDEND_BUY_PE_PERCENTILE_MAX = _env_float_any(
    ("DIVIDEND_BUY_PE_PERCENTILE_MAX", "BUY_PE_PERCENTILE_MAX"), 72
)
DIVIDEND_SPREAD_PERCENTILE_WINDOW = _env_int_any(
    ("DIVIDEND_SPREAD_PERCENTILE_WINDOW", "SPREAD_PERCENTILE_WINDOW"), 756
)
DIVIDEND_SPREAD_PERCENTILE_MIN_DAYS = _env_int_any(
    ("DIVIDEND_SPREAD_PERCENTILE_MIN_DAYS", "SPREAD_PERCENTILE_MIN_DAYS"), 60
)
# 近 10 年（约 2520 交易日）利差分位，用于判断当前利差是否偏高
DIVIDEND_SPREAD_10Y_WINDOW = _env_int("DIVIDEND_SPREAD_10Y_WINDOW", 2520)
DIVIDEND_SPREAD_10Y_MIN_DAYS = _env_int("DIVIDEND_SPREAD_10Y_MIN_DAYS", 504)
DIVIDEND_SPREAD_HIGH_PERCENTILE_MIN = _env_float(
    "DIVIDEND_SPREAD_HIGH_PERCENTILE_MIN", 75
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
DIVIDEND_BUY_NEAR_YEAR_LOW_SPREAD_RELAX = _env_float_any(
    ("DIVIDEND_BUY_NEAR_YEAR_LOW_SPREAD_RELAX",), BUY_NEAR_YEAR_LOW_SPREAD_RELAX
)
DIVIDEND_BUY_NEAR_YEAR_LOW_PE_RELAX = _env_float_any(
    ("DIVIDEND_BUY_NEAR_YEAR_LOW_PE_RELAX",), BUY_NEAR_YEAR_LOW_PE_RELAX
)
# 近1年低位时放宽绝对利差门槛（百分点，如 0.012 = 放宽 1.2%）
DIVIDEND_BUY_NEAR_YEAR_LOW_SPREAD_MIN_RELAX = _env_float_any(
    ("DIVIDEND_BUY_NEAR_YEAR_LOW_SPREAD_MIN_RELAX",), 0.012
)
# 处于近1年区间极低位（如 ≤5%）时，可豁免绝对利差硬门槛（股债利率同向时低点利差仍可能偏小）
DIVIDEND_BUY_EXTREME_YEAR_LOW_RANGE_PCT = _env_float_any(
    ("DIVIDEND_BUY_EXTREME_YEAR_LOW_RANGE_PCT",), 0.05
)
# 股息可持续性：拦截「股价暴跌推高股息率」与极端低 PE（盈利恶化嫌疑）
DIVIDEND_BUY_MAX_YIELD_SPIKE = _env_float("DIVIDEND_BUY_MAX_YIELD_SPIKE", 1.50)
DIVIDEND_YIELD_SPIKE_LOOKBACK_DAYS = _env_int("DIVIDEND_YIELD_SPIKE_LOOKBACK_DAYS", 252)
DIVIDEND_BUY_MIN_PE = _env_float("DIVIDEND_BUY_MIN_PE", 5.0)
DIVIDEND_SUSTAINABILITY_ENABLED = _env_bool("DIVIDEND_SUSTAINABILITY_ENABLED", True)
# 近1年区间极低位时豁免股息率飙升检查（保留 PE 下限），避免系统性崩盘黄金坑拒买
DIVIDEND_YIELD_SPIKE_WAIVE_RANGE_PCT = _env_float(
    "DIVIDEND_YIELD_SPIKE_WAIVE_RANGE_PCT", 0.10
)

_DIVIDEND_CFG_SUFFIX = {
    "buy_spread_min": "BUY_SPREAD_MIN",
    "buy_spread_percentile_min": "BUY_SPREAD_PERCENTILE_MIN",
    "buy_pe_percentile_max": "BUY_PE_PERCENTILE_MAX",
    "buy_max_above_low_pct": "BUY_MAX_ABOVE_LOW_PCT",
    "buy_low_lookback_days": "BUY_LOW_LOOKBACK_DAYS",
    "buy_high_lookback_days": "BUY_HIGH_LOOKBACK_DAYS",
    "buy_min_drawdown_from_high_pct": "BUY_MIN_DRAWDOWN_FROM_HIGH_PCT",
    "buy_near_year_low_range_pct": "BUY_NEAR_YEAR_LOW_RANGE_PCT",
    "buy_near_year_low_spread_relax": "BUY_NEAR_YEAR_LOW_SPREAD_RELAX",
    "buy_near_year_low_pe_relax": "BUY_NEAR_YEAR_LOW_PE_RELAX",
    "buy_near_year_low_spread_min_relax": "BUY_NEAR_YEAR_LOW_SPREAD_MIN_RELAX",
    "buy_extreme_year_low_range_pct": "BUY_EXTREME_YEAR_LOW_RANGE_PCT",
    "buy_near_year_low_above_low_relax": "BUY_NEAR_YEAR_LOW_ABOVE_LOW_RELAX",
    "buy_mid_range_position_pct": "BUY_MID_RANGE_POSITION_PCT",
    "buy_mid_range_max_above_low_pct": "BUY_MID_RANGE_MAX_ABOVE_LOW_PCT",
}

_DIVIDEND_GLOBAL_DEFAULTS = {
    "buy_spread_min": DIVIDEND_BUY_SPREAD_MIN,
    "buy_spread_percentile_min": DIVIDEND_BUY_SPREAD_PERCENTILE_MIN,
    "buy_pe_percentile_max": DIVIDEND_BUY_PE_PERCENTILE_MAX,
    "buy_max_above_low_pct": DIVIDEND_BUY_MAX_ABOVE_LOW_PCT,
    "buy_low_lookback_days": DIVIDEND_BUY_LOW_LOOKBACK_DAYS,
    "buy_high_lookback_days": DIVIDEND_BUY_HIGH_LOOKBACK_DAYS,
    "buy_min_drawdown_from_high_pct": DIVIDEND_BUY_MIN_DRAWDOWN_FROM_HIGH_PCT,
    "buy_near_year_low_range_pct": DIVIDEND_BUY_NEAR_YEAR_LOW_RANGE_PCT,
    "buy_near_year_low_spread_relax": DIVIDEND_BUY_NEAR_YEAR_LOW_SPREAD_RELAX,
    "buy_near_year_low_pe_relax": DIVIDEND_BUY_NEAR_YEAR_LOW_PE_RELAX,
    "buy_near_year_low_spread_min_relax": DIVIDEND_BUY_NEAR_YEAR_LOW_SPREAD_MIN_RELAX,
    "buy_extreme_year_low_range_pct": DIVIDEND_BUY_EXTREME_YEAR_LOW_RANGE_PCT,
    "buy_near_year_low_above_low_relax": BUY_NEAR_YEAR_LOW_ABOVE_LOW_RELAX,
    "buy_mid_range_position_pct": BUY_MID_RANGE_POSITION_PCT,
    "buy_mid_range_max_above_low_pct": BUY_MID_RANGE_MAX_ABOVE_LOW_PCT,
}

# A/B3（2026-12-05 全窗口回测）结论：移除近90日低点对 H30269/000922 属冗余条件——
# 买入 +128/+170，最大回撤仅恶化 0.71pp/0.14pp，折价率与触发-非触发差均不降反升，
# 故这两只底仓指数设为 None（price_position_ok 恒 True，等效移除低点过滤）。
# 注意：PE 分位上限、近252日高点回撤门槛、A/B1 利差历史分位均保持不变。
_DIVIDEND_PER_INDEX_DEFAULTS = {
    "H30269": {
        "buy_spread_percentile_min": 40,
        "buy_pe_percentile_max": 74,
        "buy_max_above_low_pct": None,
        "buy_min_drawdown_from_high_pct": 0.10,
    },
    # 000922：首期复用 H30269 四项，待单独回测微调
    "000922": {
        "buy_spread_percentile_min": 40,
        "buy_pe_percentile_max": 74,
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
        if key == "buy_spread_min":
            env_names.append("BUY_CONDITION_SPREAD")
        elif key == "buy_spread_percentile_min":
            env_names.append("BUY_SPREAD_PERCENTILE_MIN")
        elif key == "buy_pe_percentile_max":
            env_names.append("BUY_PE_PERCENTILE_MAX")
        if key in int_keys:
            cfg[key] = _env_int_any(tuple(env_names), default)
        else:
            cfg[key] = _env_float_any(tuple(env_names), default)
    return cfg


# 兼容旧变量名
BUY_CONDITION_SPREAD = DIVIDEND_BUY_SPREAD_MIN
BUY_SPREAD_PERCENTILE_MIN = DIVIDEND_BUY_SPREAD_PERCENTILE_MIN
BUY_PE_PERCENTILE_MAX = DIVIDEND_BUY_PE_PERCENTILE_MAX
SPREAD_PERCENTILE_WINDOW = DIVIDEND_SPREAD_PERCENTILE_WINDOW
SPREAD_PERCENTILE_MIN_DAYS = DIVIDEND_SPREAD_PERCENTILE_MIN_DAYS


# --- B 规则：短分位闸门 + 按指数差异化回撤加码（2026-12-06 锁定）---
# 闸门阈值用面板 0-100 分位尺度；回撤阶梯用 pct_below_high 的 0-1 小数尺度。
DIVIDEND_B_STOP_SPREAD_PCT_FLOOR = _env_float_any(
    ("DIVIDEND_B_STOP_SPREAD_PCT_FLOOR",), 30.0
)
# 分指数利差分位下限覆盖（000922 收紧至 95 以抬高 XIRR，H30269 仍用全局 30）。
DIVIDEND_B_SPREAD_PCT_FLOOR_OVERRIDES = {
    "000922": _env_float_any(("DIVIDEND_000922_B_STOP_SPREAD_PCT_FLOOR",), 95.0),
}
DIVIDEND_B_STOP_PE_PCT_CEIL = _env_float_any(
    ("DIVIDEND_B_STOP_PE_PCT_CEIL",), 90.0
)
# 分指数 PE 分位上限覆盖：H30269=60；000922=25（2026-12-24 收紧达标 XIRR≥10%）；
# 可分别用 DIVIDEND_*_B_STOP_PE_PCT_CEIL 覆盖。
DIVIDEND_B_PE_PCT_CEIL_OVERRIDES = {
    "000922": _env_float_any(("DIVIDEND_000922_B_STOP_PE_PCT_CEIL",), 25.0),
    "H30269": _env_float_any(("DIVIDEND_H30269_B_STOP_PE_PCT_CEIL",), 60.0),
}
# PB 分位硬门槛（与 PE 上限同口径，纳入 B 闸判定与估值打分）；
# 可用 DIVIDEND_B_STOP_PB_PCT_CEIL 或分指数 DIVIDEND_*_B_STOP_PB_PCT_CEIL 覆盖。
DIVIDEND_B_STOP_PB_PCT_CEIL = _env_float_any(
    ("DIVIDEND_B_STOP_PB_PCT_CEIL",), 60.0
)
DIVIDEND_B_PB_PCT_CEIL_OVERRIDES = {
    "000922": _env_float_any(("DIVIDEND_000922_B_STOP_PB_PCT_CEIL",), 40.0),
    "H30269": _env_float_any(("DIVIDEND_H30269_B_STOP_PB_PCT_CEIL",), 60.0),
}
# 价格位置闸门（0-1 小数尺度，回撤不足即停投）。2026-12-24：在 PE≤60 等既有约束上，
# 仅再收紧 B 闸价格回撤下限约 10% 买点（2015 年以来回测：H30269 632→561、000922 643→565）。
# 同日：红利两指数 B 闸利差分位下限统一 30%；000922/H30269 PE 上限 60。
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
    "000922": _env_ratio_or(("DIVIDEND_000922_B_BUY_MIN_PCT_BELOW_HIGH",), 0.20),
    "H30269": _env_ratio_or(("DIVIDEND_H30269_B_BUY_MIN_PCT_BELOW_HIGH",), 0.10),
}
DIVIDEND_B_GATE_INDEX_CODES = ("H30269", "000922")

# 红利两指数回撤加码已移除（买入倍数恒 1×）；价格闸门阈值仍保留于本文件。
# 双创与深证100（创业板 399006 / 科创50 000688 / 深证100 399330）回撤加码阶梯（2026-12-23 用户确认，2026-12-24 纳入 399330）：
# 近252日高点回撤严格大于 20% 起，每多跌 10% 加 1 倍（>20%→2倍、>30%→3倍、>40%→4倍…）。
# 阈值单位 0-1 小数、按降序排列；回撤不超过 100%，最高档 >90%→9倍。
_DUAL_INNOVATION_ADDON_TIERS = tuple(range(90, 19, -10))
DUAL_INNOVATION_ADDON_LADDER = {
    code: tuple(
        (pct / 100.0, float(pct // 10)) for pct in _DUAL_INNOVATION_ADDON_TIERS
    )
    for code in ("399006", "000688", "399330")
}


def get_dividend_buy_gate_mode(index_code):
    """买入闸门模式：B（短分位）/ veto（旧一票否决）；env 可覆盖，默认 B。"""
    value = _env_str(f"DIVIDEND_{index_code}_BUY_GATE_MODE", None)
    if value is None or value == "":
        value = _env_str("DIVIDEND_BUY_GATE_MODE", "B")
    return value


def get_addon_ladder(index_code):
    """回撤加码阶梯：创业板/科创50/深证100；红利已移除、其余返回 None。"""
    return DUAL_INNOVATION_ADDON_LADDER.get(index_code)


def format_dividend_gate_pct(value):
    """回撤阈值 0-1 小数 → 百分比文案：0.10→「10%」、0.124→「12.4%」。"""
    pct = round(float(value) * 100.0, 1)
    if pct == int(pct):
        return f"{int(pct)}%"
    return f"{pct:.1f}%"


def describe_dividend_b_gate(index_code):
    """返回 B 闸门的展示口径（单一真源，供面板文案与生产判定共用）。

    非白名单或显式 veto 模式返回 mode="veto"；否则返回 mode="B" 以及
    B 闸门阈值（红利加码已移除，不再含加码阶梯字段）；pe_ceil 与
    pb_ceil、pct_below_high_floor 支持按指数覆盖（未知/None 代码走 veto 分支）。
    """
    if (
        index_code not in DIVIDEND_B_GATE_INDEX_CODES
        or get_dividend_buy_gate_mode(index_code) != "B"
    ):
        return {"mode": "veto"}

    pe_ceil = DIVIDEND_B_STOP_PE_PCT_CEIL
    pb_ceil = DIVIDEND_B_STOP_PB_PCT_CEIL
    pct_below_high_floor = DIVIDEND_B_BUY_MIN_PCT_BELOW_HIGH
    spread_floor = DIVIDEND_B_STOP_SPREAD_PCT_FLOOR
    if isinstance(index_code, str):
        pe_ceil = DIVIDEND_B_PE_PCT_CEIL_OVERRIDES.get(index_code, pe_ceil)
        pb_ceil = DIVIDEND_B_PB_PCT_CEIL_OVERRIDES.get(index_code, pb_ceil)
        pct_below_high_floor = DIVIDEND_B_MIN_PCT_BELOW_HIGH_OVERRIDES.get(
            index_code, pct_below_high_floor
        )
        spread_floor = DIVIDEND_B_SPREAD_PCT_FLOOR_OVERRIDES.get(
            index_code, spread_floor
        )
    return {
        "mode": "B",
        "spread_floor": spread_floor,
        "pe_ceil": pe_ceil,
        "pb_ceil": pb_ceil,
        "pct_below_high_floor": pct_below_high_floor,
    }
