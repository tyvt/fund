"""pct_above_low_since_buy 列跟踪（仅采集，不参与买入判定）+ 移除低涨幅豁免后的反例。"""

import numpy as np
import pandas as pd
import pytest

from cn_broad_signal import evaluate_cn_broad_buy, vectorized_cn_broad_buy_mask
from cyb_signal import evaluate_cyb_signal
from dividend_data import is_buy_signal, is_buy_signal_row
from price_position import (
    SINCE_BUY_LOW_PCT_FIELD,
    PostBuyLowTracker,
    SinceBuyLowTracker,
    attach_since_buy_low_column,
    since_buy_low_pct,
)
from us_index_signal import evaluate_signal as evaluate_us_signal


def _cn_broad_fail_snapshot(pct_above_low=0.20):
    """除 MA200 外其它门槛可故意设差；用于验证近低不能替代前置门。"""
    return {
        "code": "399330",
        "pe_percentile": 99.0,
        "pb_percentile": 99.0,
        "spread_percentile": 5.0,
        "dividend_yield": 1.0,
        "year_range_position": 0.95,
        "pct_above_low": pct_above_low,
        "pct_below_high": 0.01,
        "close": 90.0,
        "lookback_low_price": 100.0,
        "lookback_high_price": 100.0,
        "weekly_pe_pct": 99.0,
        "weekly_pb_pct": 99.0,
    }


def _cn_broad_pass_gates_ma_up(pct_above_low=0.01, slope=-0.01):
    return {
        "code": "399330",
        "pe_percentile": 11.0,
        "pb_percentile": 5.0,
        "spread_percentile": 96.0,
        "year_range_position": 0.30,
        "pct_above_low": pct_above_low,
        "pct_below_high": 0.30,
        "close": 4500.0,
        "lookback_low_price": 4400.0,
        "lookback_high_price": 6000.0,
        "weekly_pe_pct": 10.0,
        "weekly_pb_pct": 5.0,
        "pct_above_low_since_buy": pct_above_low,
    }


def _cyb_pass_gates_ma_up(pct_above_low=0.01, slope=-0.01):
    return {
        "code": "399006",
        "pe": 40.0,
        "pct_above_low": pct_above_low,
        "pct_below_high": 0.25,
        "year_range_position": 0.25,
        "close": 2000.0,
        "lookback_low_price": 1980.0,
        "weekly_pe_pct": 10.0,
        "weekly_pb_pct": 5.0,
        "pct_above_low_since_buy": pct_above_low,
    }


def test_since_buy_low_pct_and_tracker():
    assert since_buy_low_pct(3300.0, 3000.0) == pytest.approx(0.10)
    tracker = SinceBuyLowTracker()
    assert tracker.decorate({"close": 3300.0})[SINCE_BUY_LOW_PCT_FIELD] == pytest.approx(0.0)
    buy_row = tracker.decorate({"close": 3600.0})
    assert buy_row[SINCE_BUY_LOW_PCT_FIELD] == pytest.approx(3600.0 / 3300.0 - 1.0)
    assert tracker.decorate({"close": 2900.0})[SINCE_BUY_LOW_PCT_FIELD] == pytest.approx(0.0)


def test_post_buy_low_tracker_chain_only_after_buy():
    tr = PostBuyLowTracker()
    assert tr.decorate({"close": 100.0}).get(SINCE_BUY_LOW_PCT_FIELD) is None
    tr.on_buy({"close": 100.0})
    assert tr.decorate({"close": 90.0})[SINCE_BUY_LOW_PCT_FIELD] == pytest.approx(0.0)
    assert tr.decorate({"close": 95.0})[SINCE_BUY_LOW_PCT_FIELD] == pytest.approx(
        95.0 / 90.0 - 1.0
    )
    tr.clear_chain()
    assert tr.decorate({"close": 80.0}).get(SINCE_BUY_LOW_PCT_FIELD) is None


def test_attach_since_buy_replays_buy_chain():
    panel = pd.DataFrame(
        {"close": [100.0, 95.0, 90.0, 88.0, 92.0]},
        index=pd.date_range("2020-01-01", periods=5),
    )
    buy_days = {1, 3}
    out = attach_since_buy_low_column(
        panel, buy_fn=lambda r: panel.index.get_loc(r.name) in buy_days
    )
    sb = out[SINCE_BUY_LOW_PCT_FIELD].tolist()
    assert pd.isna(sb[0])
    assert sb[1] == pytest.approx(0.0)
    assert sb[2] == pytest.approx(0.0)  # 链内新低 90
    assert sb[3] == pytest.approx(0.0)
    assert sb[4] == pytest.approx(92.0 / 88.0 - 1.0)


def test_attach_since_buy_clears_chain_when_tracking_ceiling_hit():
    """链内涨幅触及 10% 上限后结束跟踪段（不参与买入判定）。"""
    panel = pd.DataFrame(
        {"close": [100.0, 100.0, 111.0, 105.0]},
        index=pd.date_range("2020-01-01", periods=4),
    )

    def buy_fn(row):
        loc = panel.index.get_loc(row.name)
        return loc == 0

    out = attach_since_buy_low_column(panel, buy_fn=buy_fn, index_code="399330")
    sb = out[SINCE_BUY_LOW_PCT_FIELD].tolist()
    assert sb[0] == pytest.approx(0.0)
    assert sb[1] == pytest.approx(0.0)
    assert pd.isna(sb[2])  # 111/100-1=11% 触发清链
    assert pd.isna(sb[3])


def test_chain_near_low_no_longer_waives_weekly_or_valuation(monkeypatch):
    snap = {**_cn_broad_pass_gates_ma_up(), "pct_above_low_since_buy": 0.01}
    eval_full = evaluate_cn_broad_buy(snap)
    assert not [c for c in eval_full["criteria"] if c.get("indicator_id") == "chain_low_exempt"]

    weekly = {
        "code": "399330",
        "pe": 25.0,
        "weekly_pe_pct": 99.0,
        "weekly_pb_pct": 99.0,
        "pe_percentile": 10.0,
        "pb_percentile": 5.0,
        "spread_percentile": 96.0,
        "year_range_position": 0.30,
        "pct_above_low": 0.01,
        "pct_below_high": 0.30,
        "close": 1000.0,
        "ma_trend": 1100.0,
        "pct_above_low_since_buy": 0.01,
    }
    from config.cn_broad import get_cn_broad_signal_config

    monkeypatch.setenv("CN_BROAD_399330_BUY_WEEKLY_PE_PCT_MAX", "50")
    get_cn_broad_signal_config.cache_clear()
    assert evaluate_cn_broad_buy(weekly, buy_only=True)["is_buy"] is False
    get_cn_broad_signal_config.cache_clear()

    cyb_weekly = {
        **_cyb_pass_gates_ma_up(),
        "weekly_pe_pct": 99.0,
        "weekly_pb_pct": 99.0,
        "pct_above_low_since_buy": 0.01,
    }
    assert evaluate_cyb_signal(cyb_weekly)["is_buy"] is False

    fail = {**_cn_broad_fail_snapshot(0.05), "pct_above_low_since_buy": 0.05, "pe": 99.0}
    assert evaluate_cn_broad_buy(fail, buy_only=True)["is_buy"] is False
    monkeypatch.delenv("CN_BROAD_399330_BUY_WEEKLY_PE_PCT_MAX", raising=False)
    get_cn_broad_signal_config.cache_clear()


def test_vectorized_mask_equals_scalar_without_chain_high():
    panel = pd.DataFrame(
        {
            "code": ["399330"] * 4,
            "pe_percentile": [11.0, 99.0, 11.0, 11.0],
            "pb_percentile": [5.0, 5.0, 5.0, 5.0],
            "spread_percentile": [96.0, 96.0, 96.0, 96.0],
            "year_range_position": [0.30, 0.30, 0.30, 0.30],
            "pct_above_low": [0.01, 0.01, 0.01, 0.01],
            "pct_below_high": [0.30, 0.30, 0.30, 0.30],
            "weekly_pe_pct": [10.0, 10.0, 10.0, 10.0],
            "weekly_pb_pct": [5.0, 5.0, 5.0, 5.0],
            "pct_above_low_since_buy": [0.01, np.nan, 0.01, np.nan],
            "close": [4500.0] * 4,
            "lookback_low_price": [4400.0] * 4,
            "lookback_high_price": [6000.0] * 4,
        }
    )
    mask = [bool(x) for x in vectorized_cn_broad_buy_mask(panel, "399330")]
    scalar = [
        evaluate_cn_broad_buy(row.to_dict(), buy_only=True)["is_buy"]
        for _, row in panel.iterrows()
    ]
    assert mask == scalar == [True, False, True, True]


def test_chain_high_no_longer_exempts_buy_gates():
    snap = {
        **_cn_broad_fail_snapshot(0.25),
        "close": 90.0,
        "last_buy_chain_high": 100.0,
        "ma_trend": 95.0,
    }
    assert evaluate_cn_broad_buy(snap, buy_only=True)["is_buy"] is False
    cyb = {
        **_cyb_pass_gates_ma_up(pct_above_low=0.25),
        "close": 2000.0,
        "last_buy_chain_high": 2100.0,
        "ma_trend": 1500.0,
    }
    assert evaluate_cyb_signal(cyb)["is_buy"] is False


def test_chain_high_does_not_override_ma200_point():
    snap = {
        **_cn_broad_fail_snapshot(0.25),
        "close": 4770.0,
        "last_buy_chain_high": 4773.0,
        "ma_trend": 4621.0,
    }
    assert evaluate_cn_broad_buy(snap, buy_only=True)["is_buy"] is False


def test_dividend_and_us_no_longer_short_circuit_on_near_low():
    assert (
        is_buy_signal(
            "H30269",
            pct_below_high=0.01, pb_percentile=99.0,
        )
        is False
    )
    row = {
        "pb_percentile": 99.0,
        "pct_below_high": 0.01,
        "pct_above_low": 0.10,
    }
    assert is_buy_signal_row(row, "H30269") is False
    us = {
        "pct_below_high": 0.01,
        "pct_above_low": 0.10,
        "close": 90.0,
        "lookback_high_price": 100.0,
    }
    assert evaluate_us_signal("NDX", us)["is_buy"] is False
