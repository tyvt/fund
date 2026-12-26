"""A 股宽基信号阈值。"""

from functools import lru_cache
import os

from config.env import ENV_BOOL_TRUE, _env_float_any, _env_int_any
from config.price_position import (
    BUY_NEAR_YEAR_LOW_ABOVE_LOW_RELAX,
    BUY_NEAR_YEAR_LOW_RANGE_PCT,
    BUY_NEAR_YEAR_LOW_SPREAD_RELAX,
)

# --- A 股宽基（各指数独立阈值，不回退 CN_BROAD_* 全局默认）---
# 买入：股债利差分位 + 价格位置（多数指标 favorable）；卖出：仅移动止盈。
# 覆盖方式：CN_BROAD_{代码}_*
_CN_BROAD_CFG_SUFFIX = {
    "buy_spread_percentile_min": "BUY_SPREAD_PERCENTILE_MIN",
    "buy_require_spread": "BUY_REQUIRE_SPREAD",
    "buy_pe_percentile_max": "BUY_PE_PERCENTILE_MAX",
    "buy_pb_percentile_max": "BUY_PB_PERCENTILE_MAX",
    "buy_pe_abs_max": "BUY_PE_ABS_MAX",
    "buy_pb_abs_max": "BUY_PB_ABS_MAX",
    "buy_volume_ratio_max": "BUY_VOLUME_RATIO_MAX",
    "buy_volume_ma_days": "BUY_VOLUME_MA_DAYS",
    "buy_min_applicable_criteria": "BUY_MIN_APPLICABLE_CRITERIA",
    "buy_min_pass_score_floor": "BUY_MIN_PASS_SCORE_FLOOR",
    "percentile_window": "PERCENTILE_WINDOW",
    "percentile_min_days": "PERCENTILE_MIN_DAYS",
    "buy_max_above_low_pct": "BUY_MAX_ABOVE_LOW_PCT",
    "buy_low_lookback_days": "BUY_LOW_LOOKBACK_DAYS",
    "buy_high_lookback_days": "BUY_HIGH_LOOKBACK_DAYS",
    "buy_min_drawdown_from_high_pct": "BUY_MIN_DRAWDOWN_FROM_HIGH_PCT",
    "buy_max_year_range_pct": "BUY_MAX_YEAR_RANGE_PCT",
    "buy_near_year_low_range_pct": "BUY_NEAR_YEAR_LOW_RANGE_PCT",
    "buy_near_year_low_spread_relax": "BUY_NEAR_YEAR_LOW_SPREAD_RELAX",
    "buy_near_year_low_pe_relax": "BUY_NEAR_YEAR_LOW_PE_RELAX",
    "buy_near_year_low_above_low_relax": "BUY_NEAR_YEAR_LOW_ABOVE_LOW_RELAX",
    "buy_near_year_low_drawdown_waive_pct": "BUY_NEAR_YEAR_LOW_DRAWDOWN_WAIVE_PCT",
    "buy_mid_range_position_pct": "BUY_MID_RANGE_POSITION_PCT",
    "buy_mid_range_max_above_low_pct": "BUY_MID_RANGE_MAX_ABOVE_LOW_PCT",
    "buy_range_lookback_days": "BUY_RANGE_LOOKBACK_DAYS",
    "buy_trend_ma_days": "BUY_TREND_MA_DAYS",
    "buy_trend_slope_lookback_days": "BUY_TREND_SLOPE_LOOKBACK_DAYS",
    "buy_trend_min_ma_slope_pct": "BUY_TREND_MIN_MA_SLOPE_PCT",
    "buy_trend_downtrend_max_range_pct": "BUY_TREND_DOWNTREND_MAX_RANGE_PCT",
    "sell_trailing_drawdown_pct": "SELL_TRAILING_DRAWDOWN_PCT",
    "sell_min_unrealized_gain_pct": "SELL_MIN_UNREALIZED_GAIN_PCT",
    "sell_trailing_min_hold_days": "SELL_TRAILING_MIN_HOLD_DAYS",
    "sell_cost_lookback_days": "SELL_COST_LOOKBACK_DAYS",
    "sell_extreme_enabled": "SELL_EXTREME_ENABLED",
    "sell_extreme_pe_split_pct": "SELL_EXTREME_PE_SPLIT_PCT",
    "sell_extreme_pe_clear_pct": "SELL_EXTREME_PE_CLEAR_PCT",
    "sell_extreme_gain_min_pct": "SELL_EXTREME_GAIN_MIN_PCT",
    "sell_extreme_trail_drawdown_pct": "SELL_EXTREME_TRAIL_DRAWDOWN_PCT",
    "sell_momentum_confirm_enabled": "SELL_MOMENTUM_CONFIRM_ENABLED",
    "sell_momentum_trim_pe_pct": "SELL_MOMENTUM_TRIM_PE_PCT",
    "sell_momentum_clear_pe_pct": "SELL_MOMENTUM_CLEAR_PE_PCT",
    "sell_momentum_confirm_days": "SELL_MOMENTUM_CONFIRM_DAYS",
    "sell_momentum_trail_floor_pe_pct": "SELL_MOMENTUM_TRAIL_FLOOR_PE_PCT",
    "sell_momentum_trail_drawdown_pct": "SELL_MOMENTUM_TRAIL_DRAWDOWN_PCT",
    "sell_momentum_weak_ret20_pct": "SELL_MOMENTUM_WEAK_RET20_PCT",
    "sell_momentum_weak_dd60_pct": "SELL_MOMENTUM_WEAK_DD60_PCT",
    "buy_market_pe_pct_max": "BUY_MARKET_PE_PCT_MAX",
    # 蛋卷周频自身 PE/PB 分位双闸门（仅 399006/000688 面板有对应列）
    "buy_weekly_pe_pct_max": "BUY_WEEKLY_PE_PCT_MAX",
    "buy_weekly_pb_pct_max": "BUY_WEEKLY_PB_PCT_MAX",
    "pe_jump_freeze_pct": "PE_JUMP_FREEZE_PCT",
    "pe_freeze_max_days": "PE_FREEZE_MAX_DAYS",
    "pe_jump_freeze_enabled": "PE_JUMP_FREEZE_ENABLED",
    # 低位极端估值救援分支（OR 叠加于主闸，仅开启的指数生效）
    "buy_rescue_enabled": "BUY_RESCUE_ENABLED",
    "buy_rescue_year_range_max": "BUY_RESCUE_YEAR_RANGE_MAX",
    "buy_rescue_spread_min": "BUY_RESCUE_SPREAD_MIN",
    "buy_rescue_dividend_yield_min": "BUY_RESCUE_DIVIDEND_YIELD_MIN",
    "buy_rescue_pe_abs_max": "BUY_RESCUE_PE_ABS_MAX",
}

_CN_BROAD_INT_KEYS = {
    "buy_min_applicable_criteria",
    "buy_min_pass_score_floor",
    "buy_volume_ma_days",
    "percentile_window",
    "percentile_min_days",
    "buy_low_lookback_days",
    "buy_high_lookback_days",
    "buy_range_lookback_days",
    "buy_trend_ma_days",
    "buy_trend_slope_lookback_days",
    "sell_trailing_min_hold_days",
    "sell_cost_lookback_days",
    "sell_momentum_confirm_days",
    "pe_freeze_max_days",
}


def _cn_broad_index_defaults(**overrides):
    """构造单只宽基指数的完整默认阈值（五只指数各自独立，仅用于初始化）。"""
    cfg = {
        "buy_spread_percentile_min": 55,
        "buy_require_spread": True,
        # 自身 PE 分位上限：>0 时取代股债利差分位作为买入首判据与硬门；0 表示关闸、沿用利差逻辑
        "buy_pe_percentile_max": 0.0,
        # 自身 PB 分位上限：>0 时与 PE 硬门叠加（AND）；0 表示关闸，其余指数零影响
        "buy_pb_percentile_max": 0.0,
        # 蛋卷周频自身 PE/PB 分位双闸门（<=0 关对应单闸；仅 399006/000688 使用）
        "buy_weekly_pe_pct_max": 0.0,
        "buy_weekly_pb_pct_max": 0.0,
        # 绝对估值硬门（<=0 关闸）与成交额缩量比硬门（成交额/均量 <= 上限，<=0 关闸）
        "buy_pe_abs_max": 0.0,
        "buy_pb_abs_max": 0.0,
        "buy_volume_ratio_max": 0.0,
        "buy_volume_ma_days": 60,
        "buy_min_applicable_criteria": 2,
        "buy_min_pass_score_floor": 3,
        "percentile_window": 2520,
        "percentile_min_days": 120,
        "buy_max_above_low_pct": 0.07,
        "buy_low_lookback_days": 120,
        "buy_high_lookback_days": 252,
        "buy_min_drawdown_from_high_pct": 0.14,
        "buy_max_year_range_pct": 0.48,
        "buy_near_year_low_range_pct": 0.20,
        "buy_near_year_low_spread_relax": 10.0,
        # 近一年低位时对自身 PE 分位上限的放松量；0 表示不放松
        "buy_near_year_low_pe_relax": 0.0,
        "buy_near_year_low_above_low_relax": 0.04,
        "buy_near_year_low_drawdown_waive_pct": 0.12,
        "buy_mid_range_position_pct": 0.45,
        "buy_mid_range_max_above_low_pct": 0.06,
        "buy_range_lookback_days": 252,
        "buy_trend_ma_days": 200,
        "buy_trend_slope_lookback_days": 60,
        "buy_trend_min_ma_slope_pct": -0.02,
        "buy_trend_downtrend_max_range_pct": 0.10,
        "sell_trailing_drawdown_pct": None,
        "sell_min_unrealized_gain_pct": 0.60,
        "sell_trailing_min_hold_days": 90,
        "sell_cost_lookback_days": 252,
        # 000688 卖出为正贡献（8 终点敏感性 5 个有效终点中仅 1 次「不卖」更优），
        # 保持启用、不可关闭；与 399006 的卖出分化经 config/backtest_risk.py:10 白名单生效。
        "sell_extreme_enabled": True,
        "sell_extreme_pe_split_pct": 85.0,
        "sell_extreme_pe_clear_pct": 95.0,
        "sell_extreme_gain_min_pct": 0.50,
        "sell_extreme_trail_drawdown_pct": 0.15,
        "sell_momentum_confirm_enabled": False,
        "sell_momentum_trim_pe_pct": 90.0,
        "sell_momentum_clear_pe_pct": 95.0,
        "sell_momentum_confirm_days": 3,
        "sell_momentum_trail_floor_pe_pct": 80.0,
        "sell_momentum_trail_drawdown_pct": 0.125,
        "sell_momentum_weak_ret20_pct": 0.0,
        "sell_momentum_weak_dd60_pct": -0.08,
        "buy_market_pe_pct_max": 0.0,
        "pe_jump_freeze_pct": 30.0,
        "pe_freeze_max_days": 3,
        "pe_jump_freeze_enabled": True,
        "buy_rescue_enabled": False,
        "buy_rescue_year_range_max": 0.0,
        "buy_rescue_spread_min": 90.0,
        "buy_rescue_dividend_yield_min": 0.0,
        "buy_rescue_pe_abs_max": 0.0,
    }
    cfg.update(overrides)
    return cfg


_CN_BROAD_PER_INDEX_DEFAULTS = {
    # 科创50：夏普偏低但绝对收益高，轻度收紧
    "000688": _cn_broad_index_defaults(
        # 大盘 PE 分位闸门 37→33：2015 年以来回测买次 286→256（约 −10.5%，2026-12-24）；仅本指数覆盖
        # 2026-12-24 移除大盘PE分位，改蛋卷周频自身 PE/PB 分位双闸门；
        # 全网格消融（output/ablation/weekly_pe_pb.md）PE≤60 且 PB≤10 为双闸内 XIRR/夏普最优：
        # 买次 312、收益 +136.25%、XIRR 27.84%、夏普 0.11、最大回撤 -48.54%
        # （原大盘PE分位≤33 基准：买次 256、+145.87%、XIRR 31.93%、夏普 0.18、-47.86%；
        #   双闸内无组合同时优于基准 XIRR 与夏普，详见消融报告）。
        # 2026-12-24 用户要求增买次且 |ΔXIRR|≤1pp：细网格消融后 PB≤15、
        # 距120日低点≤12%（近低 16%）、近1年区间≤42% → 买次 312→402、
        # 收益 +134.05%、XIRR 27.36%（Δ-0.48pp）、夏普 0.108、MDD -48.54%。
        percentile_min_days=250,
        buy_weekly_pe_pct_max=60.0,
        buy_weekly_pb_pct_max=15.0,
        # 2026-12-25 指标库消融（output/ablation/indicator_library_ablation_non_us.md）：绝对 PE≤44 硬门，
        # 买次 420→370（-11.9%）、XIRR 26.58%→29.63%、MDD -60.1%→-45.2%。仅本指数覆盖。
        # 2026-12-26 按用户要求收紧：绝对 PE 硬门 44→40。
        buy_pe_abs_max=40.0,
        buy_spread_percentile_min=0,
        buy_require_spread=False,
        buy_max_above_low_pct=0.12,
        buy_min_drawdown_from_high_pct=None,
        buy_max_year_range_pct=None,
        buy_mid_range_max_above_low_pct=0.05,
        buy_trend_downtrend_max_range_pct=0.06,
        # 科创50 极值卖点首档 85→90（全量敏感度测试：split 档 XIRR 极差 2.05pp，为有效旋钮；
        # 90 档更贴近「不轻易交出筹码、保住约 80% 牛市利润」的右侧止盈偏好）。仅本指数覆盖，全局默认仍 85。
        sell_extreme_pe_split_pct=90.0,
        sell_trailing_drawdown_pct=0.125,
        sell_min_unrealized_gain_pct=0.50,
        sell_trailing_min_hold_days=60,
        sell_momentum_confirm_enabled=True,
    ),
    # 深证100：蛋卷周频估值前向填充，无中证调样日口径切换，关闭 PE 跳变冻结
    # 波动显著，买入沿用双创回撤加码阶梯，卖出走独立分指数移动止盈（触发即全部卖出）：
    # 399330 浮盈≥50% 且自峰值回撤≥10% / 持有≥60日（50/10：XIRR 11.37%、Ulcer 9.68）
    "399330": _cn_broad_index_defaults(
        # 55→80：历史回测（截至 2026-12-23）买入次数 542→437，削减约 19.4%；
        # 收益 +52.8%→+60.7%、卖出 2 次不变；仅本指数覆盖，近一年低位仍放松 10
        # 再收紧距低点上限 0.07→0.037：买次 437→392（−10.3%≈10%），
        # 收益 +60.7%→+59.9%、XIRR +9.30%→+9.35%、卖出 2 次不变；
        # 常规区间上限 3.7%，近一年低位按 +0.04 放松至 7.7%，多旋钮同向时收益降幅更大故不选
        # 再收紧利差分位下限 80→96：买次 392→315（−19.6%≈20%），
        # 收益 +59.9%→+71.4%、XIRR +9.35%→+9.62%、卖出 2 次不变；
        # 常规区间下限 96%，近一年低位按 −10 放松至 86%，多旋钮同向时收益更差故不选
        # 近一年低位利差放松 10→5：买次 315→240，收益 +71.4%→+76.9%、XIRR 9.62%→9.42%，卖出 2 次不变
        # 改为自身PE分位口径（利差由单日股息率反推、非真实历史股息率）：
        # 自身PE分位≤11 买286、卖2、收益 +74.04%、XIRR 9.597%（全网格 XIRR 最优），
        # 现利差≥96/近低91 为买240、卖2、+76.89%、XIRR 9.42%；
        # 保留原利差阈值不动，env 将 PE 上限置 0 时精确回退原利差硬门
        # 放宽自身 PE/PB 分位上限至 25/15（用户 m01051，XIRR 影响≤1pp 前提下放宽）：
        # 联合消融基线 PE≤11/PB≤11 买260、卖2、+76.59%、XIRR 9.6706%；
        # PE≤25/PB≤15 买314、卖2、XIRR 9.6791%（Δ+0.0085pp，几乎无损）；
        # 对称 60 仍 Δ-0.7565pp，对称 70 达 -1.2423pp（1pp 红线约对称 65）
        # 价格位置消融（用户 m01204）：移除近120日低点闸门（None）+ 近1年区间上限 0.48→0.40；
        # 基线 314 买/2 卖/+69.05%/XIRR 9.6791%/夏普 0.041 → 409 买/2 卖/+65.89%/XIRR 9.9407%/夏普 0.046
        # （Δ+0.2616pp；近120日低点单闸影响 <0.3pp，0.48 放宽无绑定，yr≤0.35 存在收益断崖）
        # 2026-12-24 用户要求增买次且 |ΔXIRR|≤1pp：细网格消融后 PE≤32、近1年区间≤55%
        # → 买次 409→489、卖 2、收益 +61.62%、XIRR 10.01%（Δ+0.07pp）、夏普 0.041。
        buy_max_above_low_pct=None,
        buy_max_year_range_pct=0.55,
        buy_pe_percentile_max=32.0,
        buy_pb_percentile_max=15.0,
        # 消融：PE 主门下利差/近低利差放松冗余，不再参与判定
        buy_spread_percentile_min=0,
        buy_require_spread=False,
        buy_near_year_low_spread_relax=0.0,
        percentile_min_days=250,
        pe_jump_freeze_enabled=False,
        sell_trailing_drawdown_pct=0.10,
        sell_min_unrealized_gain_pct=0.50,
        sell_trailing_min_hold_days=60,
        sell_extreme_enabled=False,
    ),
}

# 沪深300/中证500/1000/2000：消融校准起点（scripts/ablation_csi_breadth.py），达标后写回注释证据
_CSI_CALIBRATION_DEFAULTS = {
    # 沪深300：增买次平台配置（2026-12-25，scripts/verify_clean_picks.py 官方标量核验）
    # PE分位≤22 + 距1260日高点回撤≥15% + 年区间≤30% + 评分门2 + 移动止盈浮盈40%/回撤4%/持有15日
    # 官方口径（2015起，涨跌缩放金额）：149 买 / 1 卖 / XIRR≈12.13%（fixed≈12.15%）；
    # 较原 82 买 / 13.06% 买次 +82%，XIRR 仅 -0.93pp；回撤 2.5%~5% 邻域 XIRR 均约 12.0%~12.5%。
    # 2026-12-25 指标库消融：主闸回撤 0.15→0.40（91 买 / 14.46% / MDD -15.7%）腾出 XIRR 空间，
    # 再 OR 叠加低位极端估值救援（年区间位置≤0 ∧ 利差分位≥90 ∧ 股息率≥3.7% ∧ 绝对PE≤12）
    # 补抓 2016-01-28 / 2018-12-27 / 2019-01-02 / 2019-01-03；
    # 官方口径：99 买 / XIRR≈12.27%（较基线 -0.03pp）/ MDD≈-14.9% / Sharpe≈0.63。
    # 2026-12-25 增买次：PE分位22→25、主闸回撤0.40→0.38、年区间0.30→0.50（救援/卖出不动）；
    # 官方口径：175 买 / XIRR≈12.02%（较上一版 -0.25pp）/ MDD≈-15.1% / Sharpe≈0.61。
    "000300": _cn_broad_index_defaults(
        buy_pe_percentile_max=25.0,
        buy_pb_percentile_max=0.0,
        buy_spread_percentile_min=0,
        buy_high_lookback_days=1260,
        buy_max_above_low_pct=None,
        buy_min_drawdown_from_high_pct=0.38,
        buy_near_year_low_drawdown_waive_pct=-0.001,
        buy_near_year_low_range_pct=0.0,
        buy_near_year_low_pe_relax=0.0,
        buy_near_year_low_above_low_relax=0.0,
        buy_max_year_range_pct=0.5,
        buy_min_pass_score_floor=2,
        buy_rescue_enabled=True,
        buy_rescue_year_range_max=0.0,
        buy_rescue_spread_min=90.0,
        buy_rescue_dividend_yield_min=0.037,
        buy_rescue_pe_abs_max=12.0,
        sell_trailing_drawdown_pct=0.04,
        sell_min_unrealized_gain_pct=0.40,
        sell_trailing_min_hold_days=15,
        sell_extreme_enabled=False,
    ),
    # 中证500：增买次平台配置（2026-12-25，官方标量核验）
    # 绝对PE≤28 + 绝对PB≤1.75 + 量比≤1.0 + 利差分位≥50 + 年区间≤80% + 移动止盈60%/回撤3%/0日
    # 官方口径（2015起，涨跌缩放金额）：315 买 / 2 卖 / XIRR≈12.30%（fixed≈13.20%）；
    # 较原 35 买 / 12.12% 买次约 9 倍，XIRR 微升 0.18pp，覆盖 2018/2019/2022-2025 六个年份。
    "000905": _cn_broad_index_defaults(
        buy_pe_percentile_max=0.0,
        buy_pb_percentile_max=0.0,
        buy_pe_abs_max=28.0,
        buy_pb_abs_max=1.75,
        buy_volume_ratio_max=1.0,
        buy_spread_percentile_min=50,
        buy_require_spread=True,
        buy_near_year_low_spread_relax=0.0,
        buy_near_year_low_drawdown_waive_pct=0.0,
        buy_max_above_low_pct=None,
        buy_min_drawdown_from_high_pct=None,
        buy_max_year_range_pct=0.8,
        buy_min_pass_score_floor=2,
        buy_min_applicable_criteria=2,
        sell_trailing_drawdown_pct=0.03,
        sell_min_unrealized_gain_pct=0.60,
        sell_trailing_min_hold_days=0,
        sell_extreme_enabled=False,
        pe_jump_freeze_enabled=False,
    ),
    # 中证1000：增买次平台配置（2026-12-25，官方标量核验）
    # 绝对PE≤40 + 绝对PB≤2.0 + 量比≤1.1 + 评分门2 + 移动止盈浮盈60%/回撤3%/持有15日
    # 官方口径（2015起，涨跌缩放金额）：288 买 / 2 卖 / XIRR≈12.93%（fixed≈14.32%）；
    # 较原 177 买 / 11.24% 买次 +63%，XIRR +1.69pp；回撤 4% 邻域仍 XIRR≈12.64%。
    "000852": _cn_broad_index_defaults(
        buy_pe_percentile_max=0.0,
        buy_pb_percentile_max=0.0,
        buy_pe_abs_max=40.0,
        buy_pb_abs_max=2.0,
        buy_volume_ratio_max=1.1,
        buy_spread_percentile_min=0,
        buy_require_spread=False,
        buy_near_year_low_spread_relax=0.0,
        buy_near_year_low_drawdown_waive_pct=0.0,
        buy_max_above_low_pct=None,
        buy_min_drawdown_from_high_pct=None,
        buy_max_year_range_pct=None,
        buy_min_pass_score_floor=2,
        buy_min_applicable_criteria=1,
        sell_trailing_drawdown_pct=0.03,
        sell_min_unrealized_gain_pct=0.60,
        sell_trailing_min_hold_days=15,
        sell_extreme_enabled=False,
        pe_jump_freeze_enabled=False,
    ),
}
_CSI_CALIBRATION_DEFAULTS.update(_CN_BROAD_PER_INDEX_DEFAULTS)
_CN_BROAD_PER_INDEX_DEFAULTS = _CSI_CALIBRATION_DEFAULTS


@lru_cache(maxsize=None)
def get_cn_broad_signal_config(index_code):
    """读取单只 A 股宽基指数的买入/卖出阈值（仅分指数默认 + 分指数环境变量）。"""
    per_index = _CN_BROAD_PER_INDEX_DEFAULTS.get(index_code)
    if per_index is None:
        raise ValueError(f"未知宽基指数代码: {index_code}")
    cfg = {}
    for key, suffix in _CN_BROAD_CFG_SUFFIX.items():
        default = per_index[key]
        env_names = [f"CN_BROAD_{index_code}_{suffix}"]
        if key in (
            "buy_require_spread",
            "sell_extreme_enabled",
            "sell_momentum_confirm_enabled",
            "pe_jump_freeze_enabled",
            "buy_rescue_enabled",
        ):
            raw = None
            for name in env_names:
                raw = os.environ.get(name)
                if raw is not None and raw != "":
                    break
            if raw is None or raw == "":
                cfg[key] = default
            else:
                cfg[key] = raw.strip().lower() in ENV_BOOL_TRUE
            continue
        if key in _CN_BROAD_INT_KEYS:
            cfg[key] = _env_int_any(tuple(env_names), default)
            continue
        cfg[key] = _env_float_any(tuple(env_names), default)
    return cfg


def cn_broad_valuation_sell_enabled(cfg):
    """宽基估值类卖点已移除。"""
    del cfg
    return False
