"""创业板指信号阈值。"""

from config.env import _env_bool, _env_float, _env_int
from config.price_position import (
    BUY_NEAR_YEAR_LOW_RANGE_PCT,
    BUY_TREND_MA_DAYS,
)
# 大盘绝对估值闸门已由周频自身 PE/PB 双闸门替代；保留 env 兼容旧脚本，默认关闭
CYB_BUY_MARKET_PE_PCT_MAX = _env_float("CYB_BUY_MARKET_PE_PCT_MAX", 0.0)
# 蛋卷周频自身 PE/PB 历史分位双闸门（<=0 表示关闭对应单闸）；
# 分位口径：周频序列 252 窗口 / 52 最小样本，asof 前向对齐到日频（最多 14 天）。
# 全网格消融（output/ablation/weekly_pe_pb.md，XIRR/夏普最优 + 买次≥30%/回撤恶化≤2pp 护栏）：
# PE≤20 且 PB≤10 买次 260、收益 +121.14%、XIRR 19.02%、夏普 0.83、最大回撤 -21.53%
# （原大盘PE分位≤52 基准：买次 395、+97.50%、XIRR 18.32%、夏普 0.82、-20.67%）。
# 2026-12-24 细网格消融后 PB 上限由 20 收回 10：PE≤20 且 PB≤20 为买次 320、+107.03%、
# XIRR 17.82%、夏普 0.81、-20.48%；收紧后收益/夏普回升，代价是当前 PB 19.05 不触发买入。
# 2026-12-28：周频 PB 上限 28→20（在 PE 关闸前提下收紧估值闸门）。
# 历史参考：2026-12-25 PB≤28 消融（477 买、profit +53,426、XIRR 19.09%）；更早日 PB≤10。
# 2026-12-29 用户要求：周频 PB 上限 20→10。
# 2026-12-29 用户要求：周频 PB 上限 10→15。
CYB_BUY_WEEKLY_PE_PCT_MAX = _env_float("CYB_BUY_WEEKLY_PE_PCT_MAX", 0.0)
CYB_BUY_WEEKLY_PB_PCT_MAX = _env_float("CYB_BUY_WEEKLY_PB_PCT_MAX", 15.0)
CYB_PERCENTILE_WINDOW = _env_int("CYB_PERCENTILE_WINDOW", 2520)
CYB_PERCENTILE_MIN_DAYS = _env_int("CYB_PERCENTILE_MIN_DAYS", 120)
# 2026-12-29 用户要求：移除「近30日低点涨幅」买入门（与宽基 buy_max_above_low_pct=None 一致）
CYB_BUY_MAX_ABOVE_LOW_PCT = None
CYB_BUY_LOW_LOOKBACK_DAYS = _env_int("CYB_BUY_LOW_LOOKBACK_DAYS", 30)
CYB_BUY_HIGH_LOOKBACK_DAYS = _env_int("CYB_BUY_HIGH_LOOKBACK_DAYS", 252)
CYB_BUY_MID_RANGE_POSITION_PCT = _env_float(
    "CYB_BUY_MID_RANGE_POSITION_PCT", 0.45
)
CYB_BUY_MID_RANGE_MAX_ABOVE_LOW_PCT = _env_float(
    "CYB_BUY_MID_RANGE_MAX_ABOVE_LOW_PCT", 0.06
)
CYB_BUY_TREND_MA_DAYS = _env_int("CYB_BUY_TREND_MA_DAYS", BUY_TREND_MA_DAYS)
CYB_BUY_TREND_DOWNTREND_MAX_RANGE_PCT = _env_float(
    "CYB_BUY_TREND_DOWNTREND_MAX_RANGE_PCT", 0.08
)
# 已与全局 BUY_NEAR_YEAR_LOW_RANGE_PCT (0.20) 解耦：后续改全局值不再影响创业板近低区间
CYB_BUY_NEAR_YEAR_LOW_RANGE_PCT = _env_float(
    "CYB_BUY_NEAR_YEAR_LOW_RANGE_PCT", 0.30
)

# --- 卖出：移动止盈（浮盈≥50% 按平均成本、峰值回撤≥15%，无最短持有，见 cyb_signal）---
CYB_SELL_ENABLED = _env_bool("CYB_SELL_ENABLED", True)
CYB_SELL_COST_LOOKBACK_DAYS = _env_int("CYB_SELL_COST_LOOKBACK_DAYS", 252)
CYB_SELL_TRAILING_DRAWDOWN_PCT = _env_float("CYB_SELL_TRAILING_DRAWDOWN_PCT", 0.15)
CYB_SELL_MIN_UNREALIZED_GAIN_PCT = _env_float("CYB_SELL_MIN_UNREALIZED_GAIN_PCT", 0.50)
CYB_SELL_TRAILING_MIN_HOLD_DAYS = _env_int("CYB_SELL_TRAILING_MIN_HOLD_DAYS", 0)
# 卖出即全部清仓，无分批止盈档位；保留空列表以兼容旧导入
CYB_SELL_STAGES = []


def get_cyb_sell_config():
    """创业板移动止盈参数（与 panel / 回测卖点共用）。"""
    return {
        "sell_trailing_drawdown_pct": CYB_SELL_TRAILING_DRAWDOWN_PCT,
        "sell_min_unrealized_gain_pct": CYB_SELL_MIN_UNREALIZED_GAIN_PCT,
        "sell_trailing_min_hold_days": CYB_SELL_TRAILING_MIN_HOLD_DAYS,
    }
