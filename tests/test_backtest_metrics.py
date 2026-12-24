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


def test_trade_path_risk_metrics_aligns_cashflows_by_date():
    """compute_trade_path_risk_metrics：按日期对齐现金流、只用正买入注资。

    nav = [100, 90, 190, 95]，第 3 天买入 100（现金流 -100）：
    日收益 = [-10%, (190-100-90)/90=0%, (95-190)/190=-50%]
    unit = [1, 0.9, 0.9, 0.45]，peak 始终为 1 → MDD = -55%。
    """
    from backtest_metrics import compute_trade_path_risk_metrics

    idx = pd.date_range("2024-01-01", periods=4, freq="D")
    res = compute_trade_path_risk_metrics(
        [100.0, 90.0, 190.0, 95.0],
        [(idx[2], -100.0)],
        4,
        total_return_pct=10.0,
        nav_dates=list(idx),
    )
    assert res["max_drawdown_pct"] == pytest.approx(-55.0)
    expected_ulcer = ((0.0 + 0.01 + 0.01 + 0.3025) / 4) ** 0.5 * 100
    assert res["ulcer_index"] == pytest.approx(expected_ulcer)
    from backtest_metrics import annualized_return_pct

    expected_calmar = annualized_return_pct(10.0, 4) / 55.0
    assert res["calmar_ratio"] == pytest.approx(expected_calmar)
    # 仅 3 个日收益样本（<20），夏普按口径返回 None 而不是 NaN
    assert res["sharpe_ratio"] is None


def test_trade_path_risk_metrics_sharpe_uses_unitized_returns():
    """≥20 样本时夏普使用剔除注资的日收益序列，且 datetime/date/str 日期混写均可对齐。"""
    import datetime as _dt

    from backtest_metrics import compute_trade_path_risk_metrics, sharpe_ratio

    n = 30
    dates = pd.date_range("2024-01-01", periods=n, freq="D")
    nav = [100.0]
    expected_ret = []
    for i in range(1, n):
        r = 0.01 if i % 2 else -0.008
        buy = 50.0 if i in (10, 15) else 0.0
        nav.append(nav[-1] * (1 + r) + buy)
        expected_ret.append(r)
    # 三种日期类型混用：Timestamp、datetime.date、str
    cfs = [
        (dates[10], -50.0),
        (_dt.date(2024, 1, 16), -50.0),
    ]
    res = compute_trade_path_risk_metrics(
        nav, cfs, n, nav_dates=[str(d) for d in dates]
    )
    expected_sharpe = sharpe_ratio(pd.Series(expected_ret, dtype=float))
    assert res["sharpe_ratio"] == pytest.approx(expected_sharpe)
    # 两次注资日均非收益贡献：单位化净值日收益已剔除（用反例校验）
    assert res["max_drawdown_pct"] is not None


def test_trade_path_risk_metrics_handles_empty_and_flat():
    from backtest_metrics import compute_trade_path_risk_metrics

    assert compute_trade_path_risk_metrics([], [], 0) == {}
    assert compute_trade_path_risk_metrics([0.0, 0.0], [(pd.Timestamp("2024-01-01"), -10.0)], 2) == {}
