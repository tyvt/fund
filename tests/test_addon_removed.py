"""红利回撤加码移除后的配置导出与回本测试断言（审核 P1 建议）。"""

import pandas as pd

from config import cn_broad_any_sell_enabled, cn_broad_trailing_sell_enabled
from config.cn_broad import get_cn_broad_signal_config
from export_advice_sqlite import _config_payload


def test_export_no_dividend_addon_ladder_but_keeps_addon_indices():
    """红利不下发 addon_ladder；宽基与创业板均下发同一加码阶梯。"""
    cfg = _config_payload()
    for code in ("H30269",):
        d = cfg["dividend"][code]
        assert "ladder_text" not in d
        assert "addon_ladder" not in d
    ladder = [
        [0.9, 9.0], [0.8, 8.0], [0.7, 7.0], [0.6, 6.0],
        [0.5, 5.0], [0.4, 4.0], [0.3, 3.0], [0.2, 2.0],
    ]
    assert cfg["cn_broad"]["000688"]["addon_ladder"] == ladder
    assert cfg["cn_broad"]["399330"]["addon_ladder"] == ladder
    assert cfg["cn_broad"]["000300"]["addon_ladder"] == ladder
    assert cfg["cn_broad"]["000905"]["addon_ladder"] == ladder
    assert cfg["cn_broad"]["000852"]["addon_ladder"] == ladder
    assert cfg["cyb"]["addon_ladder"] == ladder


def test_sz100_trailing_sell_kept_with_addon_and_other_indices_unchanged():
    """399330 保留移动止盈且已纳入回撤加码；全指数卖出均为全仓，其他卖出开关不变。"""
    cfg = get_cn_broad_signal_config("399330")
    assert (cfg["sell_trailing_drawdown_pct"], cfg["sell_min_unrealized_gain_pct"],
            cfg["sell_trailing_min_hold_days"]) == (0.10, 0.50, 60)
    assert "sell_stages" not in cfg
    assert cn_broad_trailing_sell_enabled("399330") is True
    assert cn_broad_any_sell_enabled("399330") is True
    # 其余指数卖出开关与移动止盈阈值不受影响
    assert cn_broad_any_sell_enabled("000688") is True
    assert cn_broad_trailing_sell_enabled("000688") is False
    kc = get_cn_broad_signal_config("000688")
    assert "sell_stages" not in kc
    assert (kc["sell_trailing_drawdown_pct"], kc["sell_min_unrealized_gain_pct"],
            kc["sell_trailing_min_hold_days"]) == (0.125, 0.50, 60)
    from config.cyb import CYB_SELL_STAGES

    assert CYB_SELL_STAGES == []
    from backtest_trade_signals import _cn_broad_trailing_cfg, _cyb_trailing_cfg, _us_trailing_cfg

    assert _cn_broad_trailing_cfg("399330") == {
        "trailing_drawdown_pct": 0.10, "min_unrealized_gain_pct": 0.50, "min_hold_days": 60
    }
    assert _cn_broad_trailing_cfg("000688") == {
        "trailing_drawdown_pct": 0.15, "min_unrealized_gain_pct": 0.50, "min_hold_days": 90
    }
    assert _cyb_trailing_cfg() == {
        "trailing_drawdown_pct": 0.15, "min_unrealized_gain_pct": 0.50, "min_hold_days": 90
    }
    assert _us_trailing_cfg("ndx") == {
        "trailing_drawdown_pct": 0.15, "min_unrealized_gain_pct": 0.50, "min_hold_days": 90
    }


def test_break_even_system_strategy_is_equal_weight():
    """回本测试 system 策略回撤加码已移除：每期等权，不受回撤深度影响。"""
    from backtest_break_even import _daily_amounts

    deep_drawdown = pd.Series([100.0, 80.0, 50.0, 100.0])
    amounts = _daily_amounts(deep_drawdown, "system", 100_000.0)
    assert len(amounts) == 4
    assert all(abs(a - 25_000.0) < 1e-6 for a in amounts)
    assert abs(sum(amounts) - 100_000.0) < 1e-6
