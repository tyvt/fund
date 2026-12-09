"""回撤指标口径单测：剔除定投注资后的单位化净值。"""

import pandas as pd
import pytest

from backtest_metrics import max_drawdown_pct, unitized_nav


def _series(values, flows=None, start="2024-01-01"):
    idx = pd.date_range(start, periods=len(values), freq="D")
    nav = pd.Series(values, index=idx, dtype=float)
    cf = pd.Series(flows, index=idx, dtype=float) if flows is not None else None
    return nav, cf


def test_flat_price_with_deposits_has_zero_drawdown():
    nav, cf = _series([100, 200, 300, 400], [100, 100, 100, 100])
    u = unitized_nav(nav, cf)
    assert u.iloc[0] == pytest.approx(1.0)
    assert u.tolist() == pytest.approx([1.0, 1.0, 1.0, 1.0])
    assert max_drawdown_pct(nav, cf) == pytest.approx(0.0)


def test_deposit_during_decline_no_longer_dilutes_drawdown():
    # 100→50 跌 50%；50 注资 100 后 nav=150；再跌到 90。
    # 单位化净值 [1, .5, .5, .3] → MDD -70%；原始 nav MDD 仅 -50%。
    nav, cf = _series([100, 50, 150, 90], [100, 0, 100, 0])
    assert unitized_nav(nav, cf).tolist() == pytest.approx([1.0, 0.5, 0.5, 0.3])
    assert max_drawdown_pct(nav, cf) == pytest.approx(-70.0)
    assert max_drawdown_pct(nav) == pytest.approx(-50.0)


def test_recovery_to_exact_peak_is_not_a_drawdown():
    nav, cf = _series([100, 80, 100], [100, 0, 0])
    u = unitized_nav(nav, cf)
    assert u.tolist() == pytest.approx([1.0, 0.8, 1.0])
    assert max_drawdown_pct(nav, cf) == pytest.approx(-20.0)


def test_empty_flows_fall_back_to_nav_ratio():
    nav, _ = _series([100, 90, 120])
    empty = pd.Series(dtype=float)
    assert unitized_nav(nav, empty).tolist() == pytest.approx([1.0, 0.9, 1.2])


def test_length_mismatch_raises():
    nav, _ = _series([100, 110, 120])
    with pytest.raises(ValueError):
        unitized_nav(nav, pd.Series([1.0, 2.0]))


def test_empty_nav_returns_none():
    assert max_drawdown_pct(pd.Series(dtype=float)) is None
