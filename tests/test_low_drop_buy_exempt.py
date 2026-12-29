"""买入链内距新低<10%：连续买入不受其它买门约束（宽基/创业板，红利除外）。"""

import numpy as np
import pandas as pd
import pytest

from cn_broad_signal import evaluate_cn_broad_buy, vectorized_cn_broad_buy_mask
from config.env import _env_float_or_default
from cyb_signal import evaluate_cyb_signal
from dividend_data import is_buy_signal, is_buy_signal_row
from price_position import (
    SINCE_BUY_LOW_PCT_FIELD,
    PostBuyLowTracker,
    SinceBuyLowTracker,
    attach_since_buy_low_column,
    exempt_pct_above_low,
    near_low_ma200_waive,
    near_low_ma200_waive_limit,
    near_low_ma200_waive_mask,
    post_buy_low_valuation_exempt_active,
    since_buy_low_pct,
    valuation_post_buy_low_exempt_eligible,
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
        "ma_slope_pct": 0.05,
        "close": 90.0,
        "lookback_low_price": 100.0,
        "lookback_high_price": 100.0,
        "weekly_pe_pct": 99.0,
        "weekly_pb_pct": 99.0,
    }


def _cn_broad_pass_gates_ma_up(pct_above_low=0.01, slope=0.05):
    return {
        "code": "399330",
        "pe_percentile": 11.0,
        "pb_percentile": 5.0,
        "spread_percentile": 96.0,
        "year_range_position": 0.30,
        "pct_above_low": pct_above_low,
        "pct_below_high": 0.30,
        "ma_slope_pct": slope,
        "close": 4500.0,
        "lookback_low_price": 4400.0,
        "lookback_high_price": 6000.0,
        "weekly_pe_pct": 10.0,
        "weekly_pb_pct": 5.0,
        "pct_above_low_since_buy": pct_above_low,
    }


def _cyb_pass_gates_ma_up(pct_above_low=0.01, slope=0.05):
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
        "ma_slope_pct": slope,
        "pct_above_low_since_buy": pct_above_low,
    }


@pytest.mark.parametrize(
    "value,expected",
    [
        (-0.25, True),
        (0.0, True),
        (0.10, True),
        (3300.0 / 3000.0 - 1.0, True),
        (0.100001, False),
        (0.25, False),
        (None, False),
        (float("nan"), False),
    ],
)
def test_near_low_ma200_waive_helper(value, expected):
    assert near_low_ma200_waive(value) is expected


def test_near_low_ma200_waive_vectorized_mask():
    s = pd.Series([-0.11, 0.0, 3300.0 / 3000.0 - 1.0, 0.100001, np.nan, None])
    assert list(near_low_ma200_waive_mask(s)) == [True, True, True, False, False, False]


def test_near_low_ma200_waive_env_override_and_illegal_fallback(monkeypatch):
    import config

    assert config.BUY_LOW_DROP_EXEMPT_MAX_PCT == 0.10
    monkeypatch.setenv("BUY_LOW_DROP_EXEMPT_MAX_PCT", "0.05")
    monkeypatch.setattr(
        config,
        "BUY_LOW_DROP_EXEMPT_MAX_PCT",
        _env_float_or_default("BUY_LOW_DROP_EXEMPT_MAX_PCT", 0.10),
    )
    assert near_low_ma200_waive_limit() == 0.05
    assert near_low_ma200_waive(0.06) is False
    assert near_low_ma200_waive(0.05) is True
    monkeypatch.setenv("BUY_LOW_DROP_EXEMPT_MAX_PCT", "abc")
    assert _env_float_or_default("BUY_LOW_DROP_EXEMPT_MAX_PCT", 0.10) == 0.10
    monkeypatch.setattr(config, "BUY_LOW_DROP_EXEMPT_MAX_PCT", 0.10)
    assert near_low_ma200_waive_limit() == 0.10


def _cyb_fail_from_pass():
    s = _cyb_pass_gates_ma_up()
    s["weekly_pe_pct"] = 99.0
    return s


def test_near_low_does_not_buy_when_other_gates_fail():
    snap = _cn_broad_fail_snapshot(3300.0 / 3000.0 - 1.0)
    snap["pct_above_low_since_buy"] = None
    assert evaluate_cn_broad_buy(snap, buy_only=True)["is_buy"] is False
    assert evaluate_cyb_signal(
        {
            **_cyb_fail_from_pass(),
            "pct_above_low": 0.10,
            "pct_above_low_since_buy": None,
            "weekly_pe_pct": 99.0,
            "weekly_pb_pct": 99.0,
        }
    )["is_buy"] is False


def test_cn_broad_waives_ma200_only_after_gates_pass():
    assert evaluate_cn_broad_buy(_cn_broad_pass_gates_ma_up(slope=0.05), buy_only=True)["is_buy"] is True
    assert (
        evaluate_cn_broad_buy(
            {
                **_cn_broad_pass_gates_ma_up(pct_above_low=0.15, slope=0.05),
                "pct_above_low_since_buy": None,
            },
            buy_only=True,
        )["is_buy"]
        is False
    )
    assert "豁免全部买入条件" not in evaluate_cn_broad_buy(
        _cn_broad_pass_gates_ma_up(slope=0.05)
    )["summary"]
    names = {c["name"] for c in evaluate_cn_broad_buy(_cn_broad_pass_gates_ma_up())["criteria"]}
    assert "较前低涨幅≤10%豁免" not in names


def test_cn_broad_display_has_chain_low_exempt_criterion():
    from indicator_registry import display_name

    snap = {**_cn_broad_pass_gates_ma_up(), "pct_above_low_since_buy": 0.05}
    rows = evaluate_cn_broad_buy(snap)["criteria"]
    chain = [c for c in rows if c.get("indicator_id") == "chain_low_exempt"]
    assert len(chain) == 1
    assert display_name("chain_low_exempt") in chain[0]["name"]
    assert chain[0]["passed"] is True
    assert "需≤10%" in chain[0]["detail"]


def test_cyb_waives_ma200_only_after_gates_pass():
    assert evaluate_cyb_signal(_cyb_pass_gates_ma_up())["is_buy"] is True
    snap = {
        **_cyb_pass_gates_ma_up(pct_above_low=0.15),
        "pct_above_low_since_buy": None,
    }
    assert evaluate_cyb_signal(snap)["is_buy"] is False


def test_cn_broad_waives_weekly_when_on_buy_chain_near_low():
    snap = {
        **dict(_cn_broad_pass_gates_ma_up()),
        "code": "000688",
        "pb_percentile": 5.0,
        "pe": 35.0,
        "weekly_pe_pct": 99.0,
        "weekly_pb_pct": 99.0,  # 高于该指数周频 PB 上限 15
        "pct_above_low_since_buy": 0.05,
    }
    assert evaluate_cn_broad_buy(snap, buy_only=True)["is_buy"] is True
    snap["pct_above_low_since_buy"] = None
    assert evaluate_cn_broad_buy(snap, buy_only=True)["is_buy"] is False


def test_cyb_waives_weekly_when_on_buy_chain_near_low():
    snap = {
        **_cyb_pass_gates_ma_up(),
        "weekly_pe_pct": 99.0,
        "weekly_pb_pct": 99.0,
        "pct_above_low_since_buy": 0.05,
    }
    assert evaluate_cyb_signal(snap)["is_buy"] is True
    snap["pct_above_low_since_buy"] = None
    assert evaluate_cyb_signal(snap)["is_buy"] is False


def test_valuation_exempt_only_for_a_share_broad_and_cyb():
    assert valuation_post_buy_low_exempt_eligible("H30269") is False
    assert valuation_post_buy_low_exempt_eligible("NDX") is False
    assert valuation_post_buy_low_exempt_eligible("SPX") is False
    for code in ("399006", "000688", "399330", "000852"):
        assert valuation_post_buy_low_exempt_eligible(code) is True
    assert valuation_post_buy_low_exempt_eligible(None) is True
    snap = {"pct_above_low_since_buy": 0.01, "weekly_pb_pct": 99.0}
    assert post_buy_low_valuation_exempt_active(snap, index_code="H30269") is False
    assert post_buy_low_valuation_exempt_active(snap, index_code="NDX") is False


def test_chain_low_exempt_control_not_injected_for_dividend_or_us():
    from export_advice_sqlite import _ensure_chain_low_exempt_on_card

    for code in ("H30269", "NDX", "SPX"):
        card = {"code": code, "panelIndicators": []}
        _ensure_chain_low_exempt_on_card(card)
        assert card["panelIndicators"] == []
    card = {"code": "000852", "panelIndicators": []}
    _ensure_chain_low_exempt_on_card(card)
    assert [p["id"] for p in card["panelIndicators"]] == ["chain_low_exempt"]


def test_dividend_and_us_no_longer_short_circuit_on_near_low():
    assert (
        is_buy_signal(
            0.01, 10.0, 99.0, "H30269",
            pct_above_low=0.10, pct_below_high=0.01, pb_percentile=99.0,
        )
        is False
    )
    row = {
        "spread_percentile": 10.0,
        "pe_percentile": 99.0,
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


def test_cn_broad_vectorized_mask_near_low_ma_waive():
    panel = pd.DataFrame(
        {
            "pe_percentile": [11.0, 11.0, 11.0, 11.0],
            "pb_percentile": [5.0, 5.0, 5.0, 5.0],
            "spread_percentile": [96.0, 96.0, 96.0, 96.0],
            "year_range_position": [0.30, 0.30, 0.30, 0.30],
            "pct_above_low": [0.01, 0.15, 0.01, np.nan],
            "pct_below_high": [0.30, 0.30, 0.30, 0.30],
            "ma_slope_pct": [0.05, 0.05, 0.05, 0.05],
            "weekly_pe_pct": [10.0, 10.0, 10.0, 10.0],
            "weekly_pb_pct": [5.0, 5.0, 5.0, 5.0],
            "pct_above_low_since_buy": [0.01, np.nan, 0.01, np.nan],
        }
    )
    mask = vectorized_cn_broad_buy_mask(panel, "399330")
    # 链内<10% 全豁免；无链/涨幅超门槛不买；第3行链内豁免可不满足全部门
    expected = [True, False, True, False]
    assert [bool(x) for x in mask] == expected

def test_cn_broad_chain_exempt_buys_despite_all_gates_fail():
    snap = {
        **_cn_broad_fail_snapshot(0.05),
        "pct_above_low_since_buy": 0.05,
        "pe": 99.0,
    }
    assert evaluate_cn_broad_buy(snap, buy_only=True)["is_buy"] is True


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


def test_attach_since_buy_clears_chain_when_exempt_ceiling_hit():
    """链内涨幅触及 10% 上限后结束豁免段，须再次满足全门才能开链。"""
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


def test_exempt_pct_prefers_since_buy_low():
    snap = _cn_broad_pass_gates_ma_up(pct_above_low=0.25)
    assert exempt_pct_above_low(snap) == 0.25
    assert exempt_pct_above_low({**snap, "pct_above_low_since_buy": 0.10}) == 0.10


def test_cn_broad_vectorized_mask_uses_since_buy_low_for_ma_waive():
    rows = []
    for pct_since in [0.10, 0.100001]:
        rows.append(
            {
                **_cn_broad_fail_snapshot(pct_above_low=0.25),
                "ma_slope_pct": 0.05,
                "pct_above_low_since_buy": pct_since,
            }
        )
    panel = pd.DataFrame(rows)
    assert [bool(x) for x in vectorized_cn_broad_buy_mask(panel, "399330")] == [
        True,
        False,
    ]
