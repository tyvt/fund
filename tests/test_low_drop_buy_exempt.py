"""较前低涨幅 <= +10% 豁免全部买入条件直接买入（全指数入口）。"""

import numpy as np
import pandas as pd
import pytest

from cn_broad_signal import evaluate_cn_broad_buy, vectorized_cn_broad_buy_mask
from config.env import _env_float_or_default
from cyb_signal import evaluate_cyb_signal
from dividend_data import is_buy_signal, is_buy_signal_row
from price_position import (
    buy_low_drop_exempt,
    buy_low_drop_exempt_limit,
    buy_low_drop_exempt_mask,
    make_low_drop_exempt_criterion,
)
from us_index_signal import evaluate_signal as evaluate_us_signal


def _cn_broad_fail_snapshot(pct_above_low=0.20):
    """除豁免外全部买入门槛均不达标，且 MA200 斜率向上。"""
    return {
        "code": "399330",
        "pe_percentile": 99.0,
        "pb_percentile": 99.0,
        "spread_percentile": 5.0,
        "dividend_yield": 1.0,
        "year_range_position": 0.95,
        "pct_above_low": pct_above_low,
        "pct_below_high": 0.01,
        "ma_slope_pct": 0.05,
        "close": 90.0,
        "lookback_low_price": 100.0,
        "lookback_high_price": 100.0,
        "weekly_pe_pct": 99.0,
        "weekly_pb_pct": 99.0,
    }


def _cyb_fail_snapshot(pct_above_low=0.20):
    return {
        "code": "399006",
        "pe": 200.0,
        "pct_above_low": pct_above_low,
        "pct_below_high": 0.01,
        "year_range_position": 0.98,
        "close": 85.0,
        "lookback_low_price": 100.0,
        "weekly_pe_pct": 99.0,
        "weekly_pb_pct": 99.0,
        "ma_slope_pct": 0.05,
    }


@pytest.mark.parametrize(
    "value,expected",
    [
        (-0.25, True),
        (-0.10, True),
        (0.0, True),
        (0.10, True),
        (3300.0 / 3000.0 - 1.0, True),
        (0.100001, False),
        (0.25, False),
        (None, False),
        (float("nan"), False),
        ("abc", False),
        (object(), False),
    ],
)
def test_low_drop_exempt_helper_upper_bound_and_fail_closed(value, expected):
    assert buy_low_drop_exempt(value) is expected


def test_low_drop_exempt_vectorized_mask_and_criterion():
    s = pd.Series([-0.11, 0.0, 3300.0 / 3000.0 - 1.0, 0.100001, np.nan, None])
    assert list(buy_low_drop_exempt_mask(s)) == [True, True, True, False, False, False]
    crit = make_low_drop_exempt_criterion(0.10)
    assert crit["name"] == "较前低涨幅≤10%豁免"
    assert crit["passed"] is True
    assert crit["display_only"] is True
    assert "≤10%" in crit["detail"]
    assert make_low_drop_exempt_criterion(0.100001)["passed"] is False


def test_low_drop_exempt_env_override_and_illegal_fallback(monkeypatch):
    import config

    assert config.BUY_LOW_DROP_EXEMPT_MAX_PCT == 0.10
    monkeypatch.setenv("BUY_LOW_DROP_EXEMPT_MAX_PCT", "0.05")
    monkeypatch.setattr(
        config,
        "BUY_LOW_DROP_EXEMPT_MAX_PCT",
        _env_float_or_default("BUY_LOW_DROP_EXEMPT_MAX_PCT", 0.10),
    )
    assert buy_low_drop_exempt_limit() == 0.05
    assert buy_low_drop_exempt(0.06) is False
    assert buy_low_drop_exempt(0.05) is True
    monkeypatch.setenv("BUY_LOW_DROP_EXEMPT_MAX_PCT", "abc")
    assert _env_float_or_default("BUY_LOW_DROP_EXEMPT_MAX_PCT", 0.10) == 0.10
    monkeypatch.setattr(config, "BUY_LOW_DROP_EXEMPT_MAX_PCT", 0.10)
    assert buy_low_drop_exempt_limit() == 0.10


@pytest.mark.parametrize("code", ["399330", "000688", "000852"])
def test_cn_broad_exempts_all_buy_conditions(code):
    snap = _cn_broad_fail_snapshot()
    snap["code"] = code
    baseline = evaluate_cn_broad_buy(snap)
    assert baseline["is_buy"] is False
    ev = evaluate_cn_broad_buy({**snap, "pct_above_low": 3300.0 / 3000.0 - 1.0})
    assert ev["is_buy"] is True
    assert "豁免全部买入条件" in ev["summary"]
    assert evaluate_cn_broad_buy({**snap, "pct_above_low": 3301.0 / 3000.0 - 1.0})["is_buy"] is False
    crit = next(c for c in ev["criteria"] if c["name"] == "较前低涨幅≤10%豁免")
    assert crit["passed"] is True
    assert crit["display_only"] is True


def test_cn_broad_vectorized_mask_matches_scalar_with_exemption():
    panel = pd.DataFrame(
        {
            "pe_percentile": [99.0] * 5,
            "pb_percentile": [99.0] * 5,
            "spread_percentile": [5.0] * 5,
            "year_range_position": [0.95] * 5,
            "pct_above_low": [-0.12, 3300.0 / 3000.0 - 1.0, 3301.0 / 3000.0 - 1.0, np.nan, None],
            "pct_below_high": [0.01] * 5,
            "ma_slope_pct": [0.05] * 5,
        }
    )
    mask = vectorized_cn_broad_buy_mask(panel, "399330")
    expected = [True, True, False, False, False]
    assert [bool(x) for x in mask] == expected
    for i, want in enumerate(expected):
        snap = {**panel.iloc[i].to_dict(), "code": "399330"}
        assert evaluate_cn_broad_buy(snap, buy_only=True)["is_buy"] is want


def test_cn_broad_exemption_keeps_sell_priority(monkeypatch):
    import cn_broad_signal

    monkeypatch.setattr(
        cn_broad_signal,
        "evaluate_cn_broad_sell",
        lambda _snap: {"is_sell": True, "sell_criteria": [], "sell_summary": "卖出测试"},
    )
    ev = evaluate_cn_broad_buy(_cn_broad_fail_snapshot(3300.0 / 3000.0 - 1.0))
    assert ev["is_sell"] is True
    assert ev["is_buy"] is False


def test_cyb_exempts_all_buy_conditions():
    snap = _cyb_fail_snapshot()
    assert evaluate_cyb_signal(snap)["is_buy"] is False
    ev = evaluate_cyb_signal({**snap, "pct_above_low": 0.10})
    assert ev["is_buy"] is True
    assert "豁免全部买入条件" in ev["summary"]
    assert evaluate_cyb_signal({**snap, "pct_above_low": 0.100001})["is_buy"] is False
    crit = next(c for c in ev["criteria"] if c["name"] == "较前低涨幅≤10%豁免")
    assert crit["passed"] is True


def test_dividend_exempts_b_gate_and_legacy():
    # B 闸门：利差/PE/PB/回撤全部停投
    assert (
        is_buy_signal(
            0.01, 10.0, 99.0, "H30269",
            pct_above_low=0.20, pct_below_high=0.01, pb_percentile=99.0,
        )
        is False
    )
    assert (
        is_buy_signal(
            0.01, 10.0, 99.0, "H30269",
            pct_above_low=0.10, pct_below_high=0.01, pb_percentile=99.0,
        )
        is True
    )
    row = {
        "spread_percentile": 10.0,
        "pe_percentile": 99.0,
        "pb_percentile": 99.0,
        "pct_below_high": 0.01,
        "pct_above_low": 0.10,
    }
    assert is_buy_signal_row(row, "H30269") is True
    from core import build_dividend_signal_eval

    ev = build_dividend_signal_eval("H30269", row, 0.01, 10.0, 99.0)
    assert "豁免全部买入条件" in ev["summary"]
    assert any(c["name"] == "较前低涨幅≤10%豁免" and c["passed"] for c in ev["criteria"])


def test_us_index_exempts_trend_fuse():
    snap = {
        "pct_below_high": 0.01,
        "pct_above_low": 0.10,
        "close": 90.0,
        "lookback_high_price": 100.0,
    }
    ev = evaluate_us_signal("NDX", snap)
    assert ev["is_buy"] is True
    crit = next(c for c in ev["criteria"] if c["name"] == "较前低涨幅≤10%豁免")
    assert crit["passed"] is True
    assert evaluate_us_signal("NDX", {**snap, "pct_above_low": 0.100001})["is_buy"] is False
