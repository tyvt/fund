"""非红利 A 股 MA200 点位高于均线禁买硬门单测。"""

import numpy as np
import pandas as pd
import pytest

from backtest_buy_signals import _evaluate_day_buy_python
from cn_broad_signal import evaluate_cn_broad_buy, vectorized_cn_broad_buy_mask
from cyb_signal import evaluate_cyb_signal
from indicator_registry import display_name, get_spec
from price_position import (
    ma200_point_mask,
    ma200_point_ok,
    make_ma200_point_criterion,
    ma200_point_block_summary,
)

def _cn_snap(slope=-0.01, close=4500.0, ma_trend=4600.0, code="399330"):
    return {
        **{
            "code": code,
            "pe_percentile": 11.0,
            "pb_percentile": 5.0,
            "spread_percentile": 96.0,
            "year_range_position": 0.30,
            "pct_above_low": 0.01,
            "pct_below_high": 0.30,
            "close": close,
            "ma_trend": ma_trend,
            "lookback_low_price": 4400.0,
            "lookback_high_price": 6000.0,
        },
    }


def _cyb_snap(slope=-0.01, close=2000.0, ma_trend=2100.0):
    return {
        "code": "399006",
        "pe": 40.0,
        "pct_above_low": 0.01,
        "pct_below_high": 0.25,
        "year_range_position": 0.25,
        "close": close,
        "lookback_low_price": 1980.0,
        "weekly_pe_pct": 10.0,
        "weekly_pb_pct": 5.0,
        "ma_trend": ma_trend,
    }


def test_registry_has_ma200_point_label():
    assert display_name("ma200_point") == "MA200点位"
    assert get_spec("ma200_point").config_keys == ("buy_ma200_point_enabled",)


def test_ma200_point_ok_edge():
    assert ma200_point_ok(4500.0, 4600.0) is True
    assert ma200_point_ok(4600.0, 4500.0) is False
    assert ma200_point_ok(4500.0, 4500.0) is True
    assert ma200_point_ok(None, 4500.0) is False
    assert ma200_point_ok(4500.0, None) is False


def test_chart_baseline_ma200_point_gate():
    rows = [
        {"name": "MA200点位", "indicator_id": "ma200_point", "passed": False,
         "metric": {"k": "compare", "v": 110.0, "t": 100.0}},
    ]
    # 收盘 110 > MA200 100：无豁免，仍受 MA200 点位门约束
    assert _evaluate_day_buy_python(rows, {"is_buy": True}, close=110.0) is False
    passed = [{**rows[0], "passed": True, "metric": {"k": "compare", "v": 90.0, "t": 100.0}}]
    assert _evaluate_day_buy_python(passed, {"is_buy": True}, close=90.0) is True


def test_ma200_point_mask_vector():
    close = pd.Series([100.0, 110.0, np.nan])
    ma = pd.Series([105.0, 105.0, 105.0])
    assert list(ma200_point_mask(close, ma)) == [True, False, False]


def test_cn_broad_point_gate_blocks_above_ma():
    snap = _cn_snap(close=4700.0, ma_trend=4600.0)
    ev = evaluate_cn_broad_buy(snap)
    assert ev["is_buy"] is False
    assert "MA200点位" in ev["summary"] or "高于" in ev["summary"]
    gate = next(c for c in ev["criteria"] if c["name"] == "MA200点位")
    assert gate["display_only"] is True
    assert gate["passed"] is False


def test_cn_broad_point_at_ma_allows_buy():
    snap = _cn_snap(close=4600.0, ma_trend=4600.0)
    assert evaluate_cn_broad_buy(snap, buy_only=True)["is_buy"] is True


def test_cyb_point_gate_blocks_above_ma():
    snap = _cyb_snap(close=2200.0, ma_trend=2100.0)
    ev = evaluate_cyb_signal(snap)
    assert ev["is_buy"] is False


def test_snapshot_without_ma_trend_key_skips_point_gate():
    snap = _cn_snap(close=5000.0, ma_trend=4000.0)
    del snap["ma_trend"]
    assert evaluate_cn_broad_buy(snap, buy_only=True)["is_buy"] is True


def test_point_disabled_via_config(monkeypatch):
    from config import get_cn_broad_signal_config as real_cfg

    def fake_cfg(code):
        cfg = dict(real_cfg(code))
        if code == "399330":
            cfg["buy_ma200_point_enabled"] = False
        return cfg

    monkeypatch.setattr("cn_broad_signal.get_cn_broad_signal_config", fake_cfg)
    snap = _cn_snap(close=5000.0, ma_trend=4000.0)
    assert evaluate_cn_broad_buy(snap, buy_only=True)["is_buy"] is True


def test_make_ma200_point_criterion_detail():
    c = make_ma200_point_criterion(4500.0, 4600.0)
    assert "MA200" in c["detail"]
    assert "需≤" in c["detail"]


def test_vectorized_mask_respects_point_gate():
    n = 3
    panel = pd.DataFrame(
        {
            "pct_above_low": [0.01] * n,
            "pct_below_high": [0.3] * n,
            "year_range_position": [0.3] * n,
            "pe_percentile": [11.0] * n,
            "pb_percentile": [5.0] * n,
            "spread_percentile": [96.0] * n,
            "close": [4500.0, 4700.0, 4500.0],
            "ma_trend": [4600.0, 4600.0, np.nan],
        }
    )
    mask = vectorized_cn_broad_buy_mask(panel, "399330")
    assert [bool(x) for x in mask] == [True, False, False]


def test_dividend_unaffected():
    from dividend_data import is_buy_signal_row

    row = {"pb_percentile": 50.0, "pct_below_high": 0.20}
    assert is_buy_signal_row(row, "H30269") is True


def test_block_summary():
    assert "高于" in ma200_point_block_summary(5000.0, 4000.0)
    assert "数据不足" in ma200_point_block_summary(None, 4000.0)
    assert ma200_point_block_summary(4000.0, 5000.0) == ""


def test_cyb_chart_buy_fn_respects_ma_trend():
    """图表回测 buy_fn 必须带 ma_trend，否则与逐日判据及 JS 基线产生买点偏差。"""
    from backtest_trade_signals import _cyb_signals

    row = pd.Series({
        "pe": 40.0,
        "pb": 4.0,
        "pe_percentile": 10.0,
        "pb_percentile": 10.0,
        "market_pe_percentile": 20.0,
        "weekly_pe_pct": 10.0,
        "weekly_pb_pct": 5.0,
        "pct_above_low": 0.01,
        "pct_above_low_since_buy": 0.01,
        "pct_below_high": 0.25,
        "year_range_position": 0.25,
        "below_ma": True,
        "ma_trend": 1500.0,
        "close": 2000.0,
        "recent_signal_buy_avg": np.nan,
        "peak_since_last_buy": np.nan,
        "days_since_last_buy": np.nan,
    })
    assert _cyb_signals(row)[0] is False
    assert _cyb_signals({**row, "ma_trend": 2050.0})[0] is True
