"""创业板买入阈值（PEG≤1.7、蛋卷周频 PE≤20 且 PB≤16、距30日低点≤14%）边界单测。"""

from config.cyb import (
    CYB_BUY_PEG_HIST_MAX,
    CYB_BUY_WEEKLY_PE_PCT_MAX,
    CYB_BUY_WEEKLY_PB_PCT_MAX,
    CYB_BUY_NEAR_YEAR_LOW_RANGE_PCT,
)
from cyb_signal import evaluate_cyb_signal


def _snapshot(
    pe=42.5,
    weekly_pe_pct=10.0,
    weekly_pb_pct=5.0,
    pct_above_low=0.01,
    year_range_position=0.25,
):
    return {
        "code": "399006",
        "pe": pe,
        "historical_growth": 0.25,  # 25% > 0.1663 floor，PEG = pe / 25
        "pct_above_low": pct_above_low,
        "pct_below_high": 0.25,
        "year_range_position": year_range_position,
        "close": 2000.0,
        "lookback_low_price": 1980.0,
        "weekly_pe_pct": weekly_pe_pct,
        "weekly_pb_pct": weekly_pb_pct,
    }


def test_cyb_buy_constants():
    assert CYB_BUY_PEG_HIST_MAX == 1.7
    assert CYB_BUY_WEEKLY_PE_PCT_MAX == 20.0
    assert CYB_BUY_WEEKLY_PB_PCT_MAX == 16.0
    assert CYB_BUY_NEAR_YEAR_LOW_RANGE_PCT == 0.30


def test_cyb_buy_boundary_pass():
    result = evaluate_cyb_signal(_snapshot())
    assert result["is_buy"] is True
    joined = " ".join(c["detail"] for c in result["criteria"])
    assert "需≤1.7" in joined
    assert "需≤20" in joined
    pb = next(c for c in result["criteria"] if c["name"] == "PB分位(周频)")
    assert "需≤16" in pb["detail"]


def test_cyb_buy_peg_stop():
    result = evaluate_cyb_signal(_snapshot(pe=42.6))  # PEG 1.704 > 1.7
    assert result["is_buy"] is False
    peg = next(c for c in result["criteria"] if c["name"] == "PEG(近5年增速)")
    assert peg["passed"] is False


def test_cyb_buy_weekly_pe_stop():
    result = evaluate_cyb_signal(_snapshot(weekly_pe_pct=21.0))
    assert result["is_buy"] is False
    gate = next(c for c in result["criteria"] if c["name"] == "PE分位(周频)")
    assert gate["passed"] is False


def test_cyb_buy_weekly_pb_stop():
    result = evaluate_cyb_signal(_snapshot(weekly_pb_pct=17.0))
    assert result["is_buy"] is False
    gate = next(c for c in result["criteria"] if c["name"] == "PB分位(周频)")
    assert gate["passed"] is False


def test_cyb_buy_weekly_pb_boundary_pass():
    result = evaluate_cyb_signal(_snapshot(weekly_pb_pct=16.0))
    gate = next(c for c in result["criteria"] if c["name"] == "PB分位(周频)")
    assert gate["passed"] is True


def test_cyb_buy_above_low_boundary_for_each_range_tier():
    """距30日低点：常规≤14%（区间 0.30<x≤0.45）、近一年低位区间 x≤0.30 放宽到 18%、中高位 x>0.45 收紧到 6%。"""
    # 常规段（0.30 < x ≤ 0.45）：上限 14%
    ok = evaluate_cyb_signal(_snapshot(pct_above_low=0.14, year_range_position=0.40))
    assert ok["is_buy"] is True
    price = next(c for c in ok["criteria"] if "日低点" in c["name"])
    assert "较该低点涨幅≤14%" in price["detail"]

    blocked = evaluate_cyb_signal(_snapshot(pct_above_low=0.141, year_range_position=0.40))
    assert blocked["is_buy"] is False
    price_b = next(c for c in blocked["criteria"] if "日低点" in c["name"])
    assert price_b["passed"] is False

    # 近一年低位（区间 ≤ 0.30）：按全局 +0.04 放宽至 18%
    near_ok = evaluate_cyb_signal(_snapshot(pct_above_low=0.18, year_range_position=0.10))
    assert near_ok["is_buy"] is True
    near_price = next(c for c in near_ok["criteria"] if "日低点" in c["name"])
    assert "较该低点涨幅≤18%" in near_price["detail"]
    near_blocked = evaluate_cyb_signal(_snapshot(pct_above_low=0.181, year_range_position=0.10))
    assert near_blocked["is_buy"] is False

    # 中高位（区间 > 0.45）：收紧到 6%
    mid_ok = evaluate_cyb_signal(_snapshot(pct_above_low=0.06, year_range_position=0.46))
    assert mid_ok["is_buy"] is True
    mid_price = next(c for c in mid_ok["criteria"] if "日低点" in c["name"])
    assert "较该低点涨幅≤6%" in mid_price["detail"]
    mid_blocked = evaluate_cyb_signal(_snapshot(pct_above_low=0.061, year_range_position=0.46))
    assert mid_blocked["is_buy"] is False
