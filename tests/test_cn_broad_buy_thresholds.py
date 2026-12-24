"""深证100（399330）股债利差分位买入阈值（80）边界与 env 覆盖单测。"""

from config.cn_broad import get_cn_broad_signal_config
from cn_broad_signal import evaluate_cn_broad_buy


def _snapshot(spread_percentile=80.0, year_range_position=0.30):
    return {
        "code": "399330",
        "spread_percentile": spread_percentile,
        "year_range_position": year_range_position,
        "pct_above_low": 0.01,
        "pct_below_high": 0.30,
        "close": 4500.0,
        "lookback_low_price": 4400.0,
        "lookback_high_price": 6000.0,
    }


def _spread_item(result):
    return next(c for c in result["criteria"] if c["name"] == "股债利差分位")


def test_399330_spread_min_override_only_this_index():
    assert get_cn_broad_signal_config("399330")["buy_spread_percentile_min"] == 80
    assert get_cn_broad_signal_config("000688")["buy_spread_percentile_min"] == 64


def test_399330_spread_boundary_normal_range():
    """非近一年低位：有效下限 80，>= 放行、< 停投。"""
    ok = evaluate_cn_broad_buy(_snapshot(spread_percentile=80.0))
    assert ok["is_buy"] is True
    assert "需≥80%" in _spread_item(ok)["detail"]

    blocked = evaluate_cn_broad_buy(_snapshot(spread_percentile=79.9))
    assert blocked["is_buy"] is False
    assert _spread_item(blocked)["passed"] is False
    assert "需≥80%" in _spread_item(blocked)["detail"]


def test_399330_spread_boundary_near_year_low():
    """近一年低位放松 10：有效下限 70，>= 放行、< 停投。"""
    ok = evaluate_cn_broad_buy(
        _snapshot(spread_percentile=70.0, year_range_position=0.10)
    )
    assert ok["is_buy"] is True
    assert "需≥70%" in _spread_item(ok)["detail"]

    blocked = evaluate_cn_broad_buy(
        _snapshot(spread_percentile=69.9, year_range_position=0.10)
    )
    assert blocked["is_buy"] is False
    assert _spread_item(blocked)["passed"] is False
    assert "需≥70%" in _spread_item(blocked)["detail"]


def test_399330_spread_min_env_override(monkeypatch):
    key = "CN_BROAD_399330_BUY_SPREAD_PERCENTILE_MIN"
    try:
        monkeypatch.setenv(key, "60")
        get_cn_broad_signal_config.cache_clear()
        assert get_cn_broad_signal_config("399330")["buy_spread_percentile_min"] == 60
        assert "需≥60%" in _spread_item(evaluate_cn_broad_buy(_snapshot(60.0)))["detail"]
        assert evaluate_cn_broad_buy(_snapshot(59.9))["is_buy"] is False
    finally:
        monkeypatch.delenv(key, raising=False)
        get_cn_broad_signal_config.cache_clear()
    assert get_cn_broad_signal_config("399330")["buy_spread_percentile_min"] == 80
