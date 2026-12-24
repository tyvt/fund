"""深证100（399330）股债利差分位买入阈值（96）边界与 env 覆盖单测。"""

from config.cn_broad import get_cn_broad_signal_config
from cn_broad_signal import evaluate_cn_broad_buy, vectorized_cn_broad_buy_mask
from price_position import effective_max_above_low_pct


def _snapshot(spread_percentile=96.0, year_range_position=0.30, pct_above_low=0.01):
    return {
        "code": "399330",
        "spread_percentile": spread_percentile,
        "year_range_position": year_range_position,
        "pct_above_low": pct_above_low,
        "pct_below_high": 0.30,
        "close": 4500.0,
        "lookback_low_price": 4400.0,
        "lookback_high_price": 6000.0,
    }


def _spread_item(result):
    return next(c for c in result["criteria"] if c["name"] == "股债利差分位")


def test_399330_spread_min_override_only_this_index():
    assert get_cn_broad_signal_config("399330")["buy_spread_percentile_min"] == 96
    assert get_cn_broad_signal_config("399330")["buy_max_above_low_pct"] == 0.037
    assert get_cn_broad_signal_config("000688")["buy_spread_percentile_min"] == 64
    assert get_cn_broad_signal_config("000688")["buy_max_above_low_pct"] == 0.07


def test_399330_above_low_boundary_normal_range():
    """常规区间：距低点上限 3.7%。"""
    snap = _snapshot(pct_above_low=0.037, year_range_position=0.30)
    snap.pop("close", None)
    snap.pop("lookback_low_price", None)
    ok = evaluate_cn_broad_buy(snap)
    assert ok["is_buy"] is True
    price = next(c for c in ok["criteria"] if "日低点" in c["name"])
    assert "需≤3.7%" in price["detail"]

    snap2 = _snapshot(pct_above_low=0.038, year_range_position=0.30)
    snap2.pop("close", None)
    snap2.pop("lookback_low_price", None)
    blocked = evaluate_cn_broad_buy(snap2)
    assert blocked["is_buy"] is False
    price_b = next(c for c in blocked["criteria"] if "日低点" in c["name"])
    assert price_b["passed"] is False


def test_399330_above_low_boundary_near_year_low():
    """近一年低位：0.037 + 放松 0.04 = 7.7%。"""
    cfg = get_cn_broad_signal_config("399330")
    limit = effective_max_above_low_pct(
        cfg["buy_max_above_low_pct"],
        0.10,
        cfg.get("buy_near_year_low_range_pct"),
        cfg.get("buy_near_year_low_above_low_relax", 0),
        cfg.get("buy_mid_range_position_pct"),
        cfg.get("buy_mid_range_max_above_low_pct"),
    )
    assert abs(limit - 0.077) < 1e-9

    ok = evaluate_cn_broad_buy(
        {
            **_snapshot(year_range_position=0.10),
            "pct_above_low": limit,
        }
    )
    assert ok["is_buy"] is True
    price_detail = next(
        c for c in ok["criteria"] if "日低点" in c["name"]
    )["detail"]
    assert "7.7%" in price_detail

    blocked = evaluate_cn_broad_buy(
        {
            **_snapshot(year_range_position=0.10),
            "pct_above_low": limit + 0.001,
        }
    )
    assert blocked["is_buy"] is False


def test_399330_above_low_mid_range_caps_at_base():
    """中区间上限取 min(0.037, 0.06)=0.037。"""
    cfg = get_cn_broad_signal_config("399330")
    limit = effective_max_above_low_pct(
        cfg["buy_max_above_low_pct"],
        0.50,
        cfg.get("buy_near_year_low_range_pct"),
        cfg.get("buy_near_year_low_above_low_relax", 0),
        cfg.get("buy_mid_range_position_pct"),
        cfg.get("buy_mid_range_max_above_low_pct"),
    )
    assert limit == 0.037


def test_399330_vectorized_mask_matches_scalar_above_low():
    import pandas as pd

    panel = pd.DataFrame(
        {
            "spread_percentile": [96.0, 96.0],
            "year_range_position": [0.30, 0.30],
            "pct_above_low": [0.037, 0.038],
            "pct_below_high": [0.30, 0.30],
        }
    )
    mask = vectorized_cn_broad_buy_mask(panel, "399330")
    assert mask.iloc[0]
    assert not mask.iloc[1]


def test_399330_buy_max_above_low_env_override(monkeypatch):
    key = "CN_BROAD_399330_BUY_MAX_ABOVE_LOW_PCT"
    try:
        monkeypatch.setenv(key, "0.05")
        get_cn_broad_signal_config.cache_clear()
        assert get_cn_broad_signal_config("399330")["buy_max_above_low_pct"] == 0.05
    finally:
        monkeypatch.delenv(key, raising=False)
        get_cn_broad_signal_config.cache_clear()
    assert get_cn_broad_signal_config("399330")["buy_max_above_low_pct"] == 0.037


def test_399330_spread_boundary_normal_range():
    """非近一年低位：有效下限 96，>= 放行、< 停投。"""
    ok = evaluate_cn_broad_buy(_snapshot(spread_percentile=96.0))
    assert ok["is_buy"] is True
    assert "需≥96%" in _spread_item(ok)["detail"]

    blocked = evaluate_cn_broad_buy(_snapshot(spread_percentile=95.9))
    assert blocked["is_buy"] is False
    assert _spread_item(blocked)["passed"] is False
    assert "需≥96%" in _spread_item(blocked)["detail"]


def test_399330_spread_boundary_near_year_low():
    """近一年低位放松 10：有效下限 86，>= 放行、< 停投。"""
    ok = evaluate_cn_broad_buy(
        _snapshot(spread_percentile=86.0, year_range_position=0.10)
    )
    assert ok["is_buy"] is True
    assert "需≥86%" in _spread_item(ok)["detail"]

    blocked = evaluate_cn_broad_buy(
        _snapshot(spread_percentile=85.9, year_range_position=0.10)
    )
    assert blocked["is_buy"] is False
    assert _spread_item(blocked)["passed"] is False
    assert "需≥86%" in _spread_item(blocked)["detail"]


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
    assert get_cn_broad_signal_config("399330")["buy_spread_percentile_min"] == 96
