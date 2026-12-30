"""卖出门槛面板冗余项（scripts/ablation_sell_indicators.py，2015-01-01）。

仅用于 sell_mode≠trailing（如 000688 动量止盈）；trailing-only（399330/000852 等）
在 backtest_html 中始终展示完整移动止盈三门槛。
"""

from __future__ import annotations

# 指数 code -> 关掉后 sell_dates 与基线相同的 panel indicator id（动量族等）
SELL_PANEL_REDUNDANT_IDS: dict[str, frozenset[str]] = {
    "000688": frozenset(
        {
            "sell_momentum_clear",
            "sell_momentum_trail_dd",
            "sell_momentum_weak_dd60",
        }
    ),
}


def sell_panel_redundant_ids(index_code: str) -> frozenset[str]:
    return SELL_PANEL_REDUNDANT_IDS.get(str(index_code or "").strip(), frozenset())
