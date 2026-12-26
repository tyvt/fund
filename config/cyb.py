"""创业板指信号阈值。"""

from config.env import _env_bool, _env_float, _env_int
from config.price_position import (
    BUY_NEAR_YEAR_LOW_RANGE_PCT,
    BUY_TREND_MA_DAYS,
    BUY_TREND_SLOPE_LOOKBACK_DAYS,
)

# --- 创业板指（399006）---
# 买入：PEG(近5年增速) + 价格位置 + MA 趋势
CYB_EXPECTED_GROWTH = _env_float("CYB_EXPECTED_GROWTH", 0.3906)
# 兜底固定增速；启用自动时优先用面板滚动 5 年盈利 CAGR（close/PE）
CYB_HISTORICAL_GROWTH = _env_float("CYB_HISTORICAL_GROWTH", 0.1663)
CYB_HISTORICAL_GROWTH_AUTO = _env_bool("CYB_HISTORICAL_GROWTH_AUTO", True)
CYB_HISTORICAL_GROWTH_YEARS = _env_int("CYB_HISTORICAL_GROWTH_YEARS", 5)
CYB_HISTORICAL_GROWTH_MIN_DAYS = _env_int("CYB_HISTORICAL_GROWTH_MIN_DAYS", 756)
# 自动 CAGR 下限：默认等于历史兜底，避免自动化把 PEG 收得比原策略更严；
# 若希望按真实低增速收紧，可将 floor 调低（如 0.10）
CYB_HISTORICAL_GROWTH_FLOOR = _env_float("CYB_HISTORICAL_GROWTH_FLOOR", 0.1663)
CYB_ROE_AVG = _env_float("CYB_ROE_AVG", 0.1229)
# 创业板指：2016-2025 夏普偏低(0.41)且回撤大，2026-12-24 三轮收紧买入；
# 第二轮：PEG 1.9→1.8 + 大盘PE分位 55→52，买次 544→490（−9.9%≈10%），
# 收益 +90.3%→+93.4%、夏普 0.68→0.75、最大回撤 −26.2%→−21.3%；
# 第三轮：PEG 1.8→1.7，买次 490→395（−19.4%≈20%），
# 收益 +93.4%→+97.5%、XIRR +17.19%→+18.32%、夏普 0.75→0.82、最大回撤 −21.3%→−20.7%
# 第四轮（2026-12-26）：PEG 1.7→1.6，按用户要求进一步收紧。
CYB_BUY_PEG_HIST_MAX = _env_float("CYB_BUY_PEG_HIST_MAX", 1.6)
# 大盘绝对估值闸门已由周频自身 PE/PB 双闸门替代；保留 env 兼容旧脚本，默认关闭
CYB_BUY_MARKET_PE_PCT_MAX = _env_float("CYB_BUY_MARKET_PE_PCT_MAX", 0.0)
# 蛋卷周频自身 PE/PB 历史分位双闸门（<=0 表示关闭对应单闸）；
# 分位口径：周频序列 252 窗口 / 52 最小样本，asof 前向对齐到日频（最多 14 天）。
# 全网格消融（output/ablation/weekly_pe_pb.md，XIRR/夏普最优 + 买次≥30%/回撤恶化≤2pp 护栏）：
# PE≤20 且 PB≤10 买次 260、收益 +121.14%、XIRR 19.02%、夏普 0.83、最大回撤 -21.53%
# （原大盘PE分位≤52 基准：买次 395、+97.50%、XIRR 18.32%、夏普 0.82、-20.67%）。
# 2026-12-24 细网格消融后 PB 上限由 20 收回 10：PE≤20 且 PB≤20 为买次 320、+107.03%、
# XIRR 17.82%、夏普 0.81、-20.48%；收紧后收益/夏普回升，代价是当前 PB 19.05 不触发买入。
# 2026-12-24 用户要求增买次且 |ΔXIRR|≤1pp：PB≤16、距30日低点≤14%、放宽启用近低放宽的区间≤30%
# （距低点：近一年低位(区间≤0.20)按全局 +0.04 放宽到 18%，中高位(>0.45)收紧到 6%）→ 买次 260→340、
# 卖 2、收益 +115.33%、XIRR 18.63%（Δ-0.39pp）、夏普 0.819、MDD -21.38%。
CYB_BUY_WEEKLY_PE_PCT_MAX = _env_float("CYB_BUY_WEEKLY_PE_PCT_MAX", 20.0)
# 2026-12-25 指标库消融（output/ablation/indicator_library_ablation_non_us.md）：周频PB分位上限 16→10，
# 买次 340→301（-11.5%）、XIRR 18.62%→19.40%、MDD -20.3% 持平。
CYB_BUY_WEEKLY_PB_PCT_MAX = _env_float("CYB_BUY_WEEKLY_PB_PCT_MAX", 10.0)
CYB_PERCENTILE_WINDOW = _env_int("CYB_PERCENTILE_WINDOW", 2520)
CYB_DIV_PERCENTILE_WINDOW = _env_int("CYB_DIV_PERCENTILE_WINDOW", 1260)
CYB_PERCENTILE_MIN_DAYS = _env_int("CYB_PERCENTILE_MIN_DAYS", 120)
CYB_BUY_MAX_ABOVE_LOW_PCT = _env_float("CYB_BUY_MAX_ABOVE_LOW_PCT", 0.14)
CYB_BUY_LOW_LOOKBACK_DAYS = _env_int("CYB_BUY_LOW_LOOKBACK_DAYS", 30)
CYB_BUY_HIGH_LOOKBACK_DAYS = _env_int("CYB_BUY_HIGH_LOOKBACK_DAYS", 252)
CYB_BUY_MID_RANGE_POSITION_PCT = _env_float(
    "CYB_BUY_MID_RANGE_POSITION_PCT", 0.45
)
CYB_BUY_MID_RANGE_MAX_ABOVE_LOW_PCT = _env_float(
    "CYB_BUY_MID_RANGE_MAX_ABOVE_LOW_PCT", 0.06
)
CYB_BUY_TREND_MA_DAYS = _env_int("CYB_BUY_TREND_MA_DAYS", BUY_TREND_MA_DAYS)
CYB_BUY_TREND_SLOPE_LOOKBACK_DAYS = _env_int(
    "CYB_BUY_TREND_SLOPE_LOOKBACK_DAYS", BUY_TREND_SLOPE_LOOKBACK_DAYS
)
CYB_BUY_TREND_MIN_MA_SLOPE_PCT = _env_float(
    "CYB_BUY_TREND_MIN_MA_SLOPE_PCT", -0.015
)
CYB_BUY_TREND_DOWNTREND_MAX_RANGE_PCT = _env_float(
    "CYB_BUY_TREND_DOWNTREND_MAX_RANGE_PCT", 0.08
)
# 已与全局 BUY_NEAR_YEAR_LOW_RANGE_PCT (0.20) 解耦：后续改全局值不再影响创业板近低区间
CYB_BUY_NEAR_YEAR_LOW_RANGE_PCT = _env_float(
    "CYB_BUY_NEAR_YEAR_LOW_RANGE_PCT", 0.30
)

# --- 卖出：单一粗移动止盈（A 方案，参数硬编码 0.15/0.50/90，见 cyb_signal）---
CYB_SELL_ENABLED = _env_bool("CYB_SELL_ENABLED", True)
# 双层极值止盈：399006 默认关闭。8 终点敏感性回测中「不卖」更优 6/8 次（75%），
# 估值极值卖点拖累收益；关闭后回退 cyb_signal.py:87 的 trailing(0.15/0.50/90) 兜底，
# 故 CYB_SELL_ENABLED 保持 True，不得一刀切关闭整个卖出。000688 走 cn_broad 分支，不受此键影响。
# 如需恢复旧行为：CYB_SELL_EXTREME_ENABLED=1。
CYB_SELL_EXTREME_ENABLED = _env_bool("CYB_SELL_EXTREME_ENABLED", False)
CYB_SELL_EXTREME_PE_SPLIT_PCT = _env_float("CYB_SELL_EXTREME_PE_SPLIT_PCT", 85.0)
CYB_SELL_EXTREME_PE_CLEAR_PCT = _env_float("CYB_SELL_EXTREME_PE_CLEAR_PCT", 95.0)
CYB_SELL_EXTREME_GAIN_MIN_PCT = _env_float("CYB_SELL_EXTREME_GAIN_MIN_PCT", 0.50)
CYB_SELL_EXTREME_TRAIL_DRAWDOWN_PCT = _env_float(
    "CYB_SELL_EXTREME_TRAIL_DRAWDOWN_PCT", 0.15
)
CYB_SELL_COST_LOOKBACK_DAYS = _env_int("CYB_SELL_COST_LOOKBACK_DAYS", 252)
# 卖出即全部清仓，无分批止盈档位；保留空列表以兼容旧导入
CYB_SELL_STAGES = []
