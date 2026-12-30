"""创业板买入阈值（蛋卷周频 PB≤15、PE 周频闸关闭；近30日低点涨幅门已移除）边界单测。"""

import config.cyb as cyb_config
from config.cyb import (
    CYB_BUY_WEEKLY_PE_PCT_MAX,
    CYB_BUY_WEEKLY_PB_PCT_MAX,
    CYB_BUY_NEAR_YEAR_LOW_RANGE_PCT,
)
from cyb_signal import evaluate_cyb_signal


def _snapshot(
    pe=40.0,
    weekly_pe_pct=10.0,
    weekly_pb_pct=5.0,
    pct_above_low=0.01,
    year_range_position=0.25,
):
    return {
        "code": "399006",
        "pe": pe,
        "pct_above_low": pct_above_low,
        "pct_below_high": 0.25,
        "year_range_position": year_range_position,
        "close": 2000.0,
        "lookback_low_price": 1980.0,
        "weekly_pe_pct": weekly_pe_pct,
        "weekly_pb_pct": weekly_pb_pct,
    }


def test_cyb_buy_constants():
    assert not hasattr(cyb_config, "CYB_BUY_PEG_HIST_MAX")
    assert not hasattr(cyb_config, "CYB_HISTORICAL_GROWTH")
    assert CYB_BUY_WEEKLY_PE_PCT_MAX == 0.0
    assert CYB_BUY_WEEKLY_PB_PCT_MAX == 15.0
    assert CYB_BUY_NEAR_YEAR_LOW_RANGE_PCT == 0.30


def test_cyb_buy_boundary_pass():
    result = evaluate_cyb_signal(_snapshot())
    assert result["is_buy"] is True
    joined = " ".join(c["detail"] for c in result["criteria"])
    assert "PEG" not in joined and "PEG" not in result["summary"]
    assert "PE分位(周频)" not in joined or next(
        c for c in result["criteria"] if c["name"] == "PE分位(周频)"
    )["applicable"] is False
    pb = next(c for c in result["criteria"] if c["name"] == "PB分位(周频)")
    assert "需≤15" in pb["detail"]


def test_cyb_buy_ignores_pe_without_growth():
    """PEG 移除后，仅有 PE 不再否决买入。"""
    result = evaluate_cyb_signal(_snapshot(pe=1000.0))
    assert result["is_buy"] is True
    assert "peg_historical" not in result and "historical_growth" not in result


def test_cyb_buy_weekly_pe_stop():
    result = evaluate_cyb_signal(_snapshot(weekly_pe_pct=21.0))
    assert result["is_buy"] is True


def test_cyb_buy_weekly_pb_stop():
    result = evaluate_cyb_signal(_snapshot(weekly_pb_pct=15.1))
    assert result["is_buy"] is False
    gate = next(c for c in result["criteria"] if c["name"] == "PB分位(周频)")
    assert gate["passed"] is False


def test_cyb_buy_weekly_pb_boundary_pass():
    result = evaluate_cyb_signal(_snapshot(weekly_pb_pct=15.0))
    gate = next(c for c in result["criteria"] if c["name"] == "PB分位(周频)")
    assert gate["passed"] is True


def test_cyb_buy_no_above_low_criterion():
    """近30日低点涨幅门关闭后，判据列表不含「日低点」行，高点涨幅不单独否决买入。"""
    blocked_by_pb = evaluate_cyb_signal(_snapshot(weekly_pb_pct=15.1))
    assert blocked_by_pb["is_buy"] is False
    assert not any("日低点" in (c.get("name") or "") for c in blocked_by_pb["criteria"])

    high_above_low = evaluate_cyb_signal(
        _snapshot(pct_above_low=0.50, year_range_position=0.40)
    )
    assert high_above_low["is_buy"] is True
    assert not any("日低点" in (c.get("name") or "") for c in high_above_low["criteria"])
