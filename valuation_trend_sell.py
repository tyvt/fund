"""回撤买入倍数（252 日高点回撤）。

旧「估值 + MA200 破位分批卖出」逻辑已删除（A 方案：三指数统一为单一粗移动止盈）。
本模块仅保留买入端使用的 ``drawdown_amount_multiplier``。
"""

from __future__ import annotations

import math

# 「回撤加码」条件展示口径（与 config.DUAL_INNOVATION_ADDON_LADDER 同步；
# 前端 web/advice_engine.js 使用同一句文案）。
ADDON_RULE_TEXT = ">20%起每多跌10%加1倍（严格大于）"


def _num(value):
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number):
        return None
    return number


def format_drawdown_pct(pct_below_high):
    """把 0-1 小数的 252 日高点回撤格式化为展示百分比。

    None/缺字段/非数值/NaN/inf/超范围统一显示「—」，仅供详情展示，不参与判定。
    """
    value = _num(pct_below_high)
    if value is None or not math.isfinite(value) or value < 0 or value > 1:
        return "—"
    return f"{value * 100:.1f}%"


def drawdown_amount_multiplier(pct_below_high, index_code=None):
    """252 日高点回撤加码倍数。

    红利三指数（H30269/000922/930955）回撤加码已移除，恒 1×；
    双创与深证100（399006/000688/399330）走「>20% 起每多跌 10% 加 1 倍」阶梯（严格 > 阈值，单位 0-1 小数）；
    其余指数或 index_code=None 保持 legacy 25%/35% 阶梯（>= 阈值），向后兼容。
    """
    from config import DIVIDEND_B_GATE_INDEX_CODES, get_addon_ladder

    if index_code in DIVIDEND_B_GATE_INDEX_CODES:
        return 1.0
    drawdown = _num(pct_below_high)
    if drawdown is None:
        return 1.0
    ladder = get_addon_ladder(index_code)
    if ladder is not None:
        for threshold, mult in ladder:
            if drawdown > threshold:
                return mult
        return 1.0
    if drawdown >= 0.35:
        return 2.0
    if drawdown >= 0.25:
        return 1.5
    return 1.0
