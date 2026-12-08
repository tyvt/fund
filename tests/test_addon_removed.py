"""红利回撤加码移除后的配置导出与回本测试断言（审核 P1 建议）。"""

import pandas as pd

from export_advice_sqlite import _config_payload


def test_export_no_dividend_addon_ladder_but_keeps_dual_innovation():
    """红利三指数不再下发 ladder_text/addon_ladder；双创 ladder 仍下发。"""
    cfg = _config_payload()
    for code in ("H30269", "000922", "930955"):
        d = cfg["dividend"][code]
        assert "ladder_text" not in d
        assert "addon_ladder" not in d
    assert cfg["cn_broad"]["000688"]["addon_ladder"]
    assert cfg["cyb"]["addon_ladder"]


def test_break_even_system_strategy_is_equal_weight():
    """回本测试 system 策略回撤加码已移除：每期等权，不受回撤深度影响。"""
    from backtest_break_even import _daily_amounts

    deep_drawdown = pd.Series([100.0, 80.0, 50.0, 100.0])
    amounts = _daily_amounts(deep_drawdown, "system", 100_000.0)
    assert len(amounts) == 4
    assert all(abs(a - 25_000.0) < 1e-6 for a in amounts)
    assert abs(sum(amounts) - 100_000.0) < 1e-6
