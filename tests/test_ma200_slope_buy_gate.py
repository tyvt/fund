"""非红利 A 股 MA200 斜率向上禁买硬门单测（红利豁免）。"""

import numpy as np
import pandas as pd
import pytest

from cn_broad_signal import evaluate_cn_broad_buy, vectorized_cn_broad_buy_mask
from cyb_signal import evaluate_cyb_signal
from price_position import (
    ma200_slope_mask,
    ma200_slope_ok,
    make_ma200_slope_criterion,
)


def _cn_broad_snapshot(slope=-0.01, code="399330"):
    base = {
        "code": code,
        "pe_percentile": 11.0,
        "pb_percentile": 5.0,
        "spread_percentile": 96.0,
        "year_range_position": 0.30,
        "pct_above_low": 0.01,
        "pct_below_high": 0.30,
        "ma_slope_pct": slope,
        "close": 4500.0,
        "lookback_low_price": 4400.0,
        "lookback_high_price": 6000.0,
    }
    if code == "000688":
        base.update(
            pe=30.0,
            pb_percentile=None,
            market_pe_percentile=20.0,
            weekly_pe_pct=99.0,
            weekly_pb_pct=5.0,
            pct_above_low=0.12,
        )
    elif code == "000852":
        base.update(pe=24.0, pb=1.7, volume_ratio=0.9, pe_percentile=None, pb_percentile=None)
    return base


def _cyb_snapshot(slope=-0.01):
    return {
        "code": "399006",
        "pe": 40.0,
        "pct_above_low": 0.01,
        "pct_below_high": 0.25,
        "year_range_position": 0.25,
        "close": 2000.0,
        "lookback_low_price": 1980.0,
        "weekly_pe_pct": 10.0,
        "weekly_pb_pct": 5.0,
        "ma_slope_pct": slope,
    }


@pytest.mark.parametrize("code", ["399330", "000688", "000852"])
@pytest.mark.parametrize("slope", [-0.03, 0.0])
def test_cn_broad_slope_non_positive_allows_buy(code, slope):
    snap = _cn_broad_snapshot(slope=slope, code=code)
    assert evaluate_cn_broad_buy(snap, buy_only=True)["is_buy"] is True


@pytest.mark.parametrize("code", ["399330"])
@pytest.mark.parametrize("slope", [0.0001, 0.03, None, float("nan"), "abc"])
def test_cn_broad_slope_up_or_missing_blocks_buy(code, slope):
    snap = _cn_broad_snapshot(slope=slope, code=code)
    ev = evaluate_cn_broad_buy(snap)
    assert ev["is_buy"] is False
    if slope is None or (isinstance(slope, float) and slope != slope):
        assert "数据不足" in ev["summary"]
    else:
        assert "MA200斜率" in ev["summary"] or "斜率向上" in ev["summary"]
    gate = next(c for c in ev["criteria"] if c["name"] == "MA200斜率")
    assert gate["passed"] is False
    assert gate["display_only"] is True
    assert gate["applicable"] is True


@pytest.mark.parametrize("slope", [0.0001, 0.03, None, float("nan"), "abc"])
def test_000688_ma200_slope_gate_removed(slope):
    """科创50 已关闭 MA200 斜率买入闸与指标展示（2026-12-29 用户要求）。"""
    ev = evaluate_cn_broad_buy(_cn_broad_snapshot(slope=slope, code="000688"))
    assert ev["is_buy"] is True
    assert all(c.get("indicator_id") != "ma200_slope" for c in ev["criteria"])
    assert "MA200斜率" not in ev["summary"]
    assert "斜率向上" not in ev["summary"]
    panel = pd.DataFrame(
        {
            "pe": [30.0, 30.0],
            "weekly_pe_pct": [99.0, 99.0],
            "weekly_pb_pct": [5.0, 5.0],
            "pe_percentile": [10.0, 10.0],
            "spread_percentile": [96.0, 96.0],
            "year_range_position": [0.30, 0.30],
            "pct_above_low": [0.50, 0.50],
            "pct_below_high": [0.30, 0.30],
            "ma_slope_pct": [slope, slope],
        }
    )
    assert list(vectorized_cn_broad_buy_mask(panel, "000688")) == [True, True]


@pytest.mark.parametrize("slope", [0.0001, 0.03, None, float("nan"), "abc"])
def test_000852_ma200_slope_gate_removed(slope):
    """中证1000 已关闭 MA200 斜率买入闸与指标展示（2026-12-29 用户要求）。"""
    ev = evaluate_cn_broad_buy(_cn_broad_snapshot(slope=slope, code="000852"))
    assert ev["is_buy"] is True
    assert all(c.get("indicator_id") != "ma200_slope" for c in ev["criteria"])
    assert all(c["name"] != "MA200斜率" for c in ev["criteria"])
    assert "MA200斜率" not in ev["summary"]
    assert "斜率向上" not in ev["summary"]
    panel = pd.DataFrame(
        {
            "pe": [24.0, 24.0],
            "pb": [1.7, 1.7],
            "volume_ratio": [1.4, 1.4],
            "spread_percentile": [60.0, 60.0],
            "year_range_position": [0.20, 0.20],
            "ma_slope_pct": [slope, slope],
        }
    )
    assert list(vectorized_cn_broad_buy_mask(panel, "000852")) == [True, True]


def test_cn_broad_slope_criterion_not_in_scoring():
    ok = evaluate_cn_broad_buy(_cn_broad_snapshot(-0.01))
    blocked = evaluate_cn_broad_buy(_cn_broad_snapshot(0.01))
    assert (ok["score"], ok["total"]) == (blocked["score"], blocked["total"])
    gate = next(c for c in ok["criteria"] if c["name"] == "MA200斜率")
    assert gate["passed"] is True
    assert "需≤0%" in gate["detail"]


def test_cn_broad_vectorized_slope_mask_matches_scalar():
    panel = pd.DataFrame(
        {
            "pe_percentile": [11.0] * 5,
            "pb_percentile": [5.0] * 5,
            "spread_percentile": [96.0] * 5,
            "year_range_position": [0.30] * 5,
            "pct_above_low": [0.01] * 5,
            "pct_below_high": [0.30] * 5,
            "ma_slope_pct": [-0.02, 0.0, 0.0001, np.nan, None],
        }
    )
    mask = vectorized_cn_broad_buy_mask(panel, "399330")
    expected = [True, True, False, False, False]
    assert [bool(x) for x in mask] == expected
    for i, want in enumerate(expected):
        snap = {**panel.iloc[i].to_dict(), "code": "399330"}
        assert evaluate_cn_broad_buy(snap, buy_only=True)["is_buy"] is want


def test_rescue_buy_also_blocked_by_slope(monkeypatch):
    from config import cn_broad as cn_broad_cfg

    monkeypatch.setenv("CN_BROAD_399330_BUY_RESCUE_ENABLED", "1")
    monkeypatch.setenv("CN_BROAD_399330_BUY_RESCUE_YEAR_RANGE_MAX", "0.30")
    monkeypatch.setenv("CN_BROAD_399330_BUY_RESCUE_SPREAD_MIN", "90")
    monkeypatch.setenv("CN_BROAD_399330_BUY_RESCUE_DIVIDEND_YIELD_MIN", "2.0")
    monkeypatch.setenv("CN_BROAD_399330_BUY_RESCUE_PE_ABS_MAX", "15")
    cn_broad_cfg.get_cn_broad_signal_config.cache_clear()
    try:
        base = {
            "code": "399330",
            "pe_percentile": 99.0,
            "pb_percentile": 99.0,
            "spread_percentile": 96.0,
            "year_range_position": 0.20,
            "pct_above_low": 0.90,
            "pct_below_high": 0.01,
            "dividend_yield": 3.0,
            "pe": 12.0,
        }
        assert evaluate_cn_broad_buy({**base, "ma_slope_pct": -0.01}, buy_only=True)["is_buy"] is True
        assert evaluate_cn_broad_buy({**base, "ma_slope_pct": 0.01}, buy_only=True)["is_buy"] is False
    finally:
        for key in (
            "CN_BROAD_399330_BUY_RESCUE_ENABLED",
            "CN_BROAD_399330_BUY_RESCUE_YEAR_RANGE_MAX",
            "CN_BROAD_399330_BUY_RESCUE_SPREAD_MIN",
            "CN_BROAD_399330_BUY_RESCUE_DIVIDEND_YIELD_MIN",
            "CN_BROAD_399330_BUY_RESCUE_PE_ABS_MAX",
        ):
            monkeypatch.delenv(key, raising=False)
        cn_broad_cfg.get_cn_broad_signal_config.cache_clear()


@pytest.mark.parametrize("slope", [-0.02, 0.0])
def test_cyb_slope_non_positive_allows_buy(slope):
    assert evaluate_cyb_signal(_cyb_snapshot(slope))["is_buy"] is True


@pytest.mark.parametrize("slope", [0.0001, 0.05, None, float("nan")])
def test_cyb_slope_up_or_missing_blocks_buy(slope):
    ev = evaluate_cyb_signal(_cyb_snapshot(slope))
    assert ev["is_buy"] is False
    if slope is None or (isinstance(slope, float) and slope != slope):
        assert "数据不足" in ev["summary"]
    gate = next(c for c in ev["criteria"] if c["name"] == "MA200斜率")
    assert gate["passed"] is False
    assert gate["display_only"] is True


def test_cn_broad_near_low_no_longer_waives_ma200_after_gates_pass():
    snap = {**_cn_broad_snapshot(slope=0.05), "pct_above_low_since_buy": 0.01}
    assert evaluate_cn_broad_buy(snap, buy_only=True)["is_buy"] is False
    ev = evaluate_cn_broad_buy(snap)
    gate = next(c for c in ev["criteria"] if c.get("indicator_id") == "ma200_slope")
    assert gate["passed"] is False


def test_cyb_near_low_no_longer_waives_ma200_after_gates_pass():
    snap = {**_cyb_snapshot(slope=0.05), "pct_above_low_since_buy": 0.01}
    assert evaluate_cyb_signal(snap)["is_buy"] is False


def test_ma200_slope_helper_and_env_threshold(monkeypatch):
    import config

    assert ma200_slope_ok(-0.01) is True
    assert ma200_slope_ok(0.0) is True
    assert ma200_slope_ok(0.001) is False
    assert ma200_slope_ok(None) is False
    from price_position import ma200_buy_block_summary

    assert "数据不足" in ma200_buy_block_summary(None)
    assert "斜率向上" in ma200_buy_block_summary(0.02)
    assert list(ma200_slope_mask(pd.Series([-0.01, 0.0, 0.001, np.nan]))) == [
        True,
        True,
        False,
        False,
    ]
    crit = make_ma200_slope_criterion(0.02)
    assert crit["name"] == "MA200斜率"
    assert crit["passed"] is False
    monkeypatch.setattr(config, "BUY_MA200_SLOPE_MAX_PCT", 0.05)
    assert ma200_slope_ok(0.02) is True
    assert make_ma200_slope_criterion(0.02)["passed"] is True


def test_dividend_buy_path_unchanged_by_ma200_slope():
    """红利 H30269 买入判定不检查 ma_slope_pct，保持豁免。"""
    from dividend_data import is_buy_signal_row

    row = {
        "spread_percentile": 40.0,
        "pe_percentile": 50.0,
        "pct_below_high": 0.20,
    }
    assert is_buy_signal_row(row, "H30269") is True
    assert is_buy_signal_row({**row, "ma_slope_pct": 0.10}, "H30269") is True
