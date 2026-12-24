"""创业板买入阈值（PEG≤1.7、蛋卷周频 PE≤20 且 PB≤10）边界单测。"""

from config.cyb import (
    CYB_BUY_PEG_HIST_MAX,
    CYB_BUY_WEEKLY_PE_PCT_MAX,
    CYB_BUY_WEEKLY_PB_PCT_MAX,
)
from cyb_signal import evaluate_cyb_signal


def _snapshot(pe=42.5, weekly_pe_pct=10.0, weekly_pb_pct=5.0):
    return {
        "code": "399006",
        "pe": pe,
        "historical_growth": 0.25,  # 25% > 0.1663 floor，PEG = pe / 25
        "pct_above_low": 0.01,
        "pct_below_high": 0.25,
        "close": 2000.0,
        "lookback_low_price": 1980.0,
        "weekly_pe_pct": weekly_pe_pct,
        "weekly_pb_pct": weekly_pb_pct,
    }


def test_cyb_buy_constants():
    assert CYB_BUY_PEG_HIST_MAX == 1.7
    assert CYB_BUY_WEEKLY_PE_PCT_MAX == 20.0
    assert CYB_BUY_WEEKLY_PB_PCT_MAX == 10.0


def test_cyb_buy_boundary_pass():
    result = evaluate_cyb_signal(_snapshot())
    assert result["is_buy"] is True
    joined = " ".join(c["detail"] for c in result["criteria"])
    assert "需≤1.7" in joined
    assert "需≤20" in joined
    pb = next(c for c in result["criteria"] if c["name"] == "PB分位(周频)")
    assert "需≤10" in pb["detail"]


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
    result = evaluate_cyb_signal(_snapshot(weekly_pb_pct=11.0))
    assert result["is_buy"] is False
    gate = next(c for c in result["criteria"] if c["name"] == "PB分位(周频)")
    assert gate["passed"] is False


def test_cyb_buy_weekly_pb_boundary_pass():
    result = evaluate_cyb_signal(_snapshot(weekly_pb_pct=10.0))
    gate = next(c for c in result["criteria"] if c["name"] == "PB分位(周频)")
    assert gate["passed"] is True
