"""创业板买入阈值（PEG≤1.7、大盘PE分位≤52）边界单测。"""

from config.cyb import CYB_BUY_MARKET_PE_PCT_MAX, CYB_BUY_PEG_HIST_MAX
from cyb_signal import evaluate_cyb_signal


def _snapshot(pe=42.5, market_pe_percentile=52.0):
    return {
        "code": "399006",
        "pe": pe,
        "historical_growth": 0.25,  # 25% > 0.1663 floor，PEG = pe / 25
        "pct_above_low": 0.01,
        "market_pe_percentile": market_pe_percentile,
        "pct_below_high": 0.25,
        "close": 2000.0,
        "lookback_low_price": 1980.0,
    }


def test_cyb_buy_constants():
    assert CYB_BUY_PEG_HIST_MAX == 1.7
    assert CYB_BUY_MARKET_PE_PCT_MAX == 52.0


def test_cyb_buy_boundary_pass():
    result = evaluate_cyb_signal(_snapshot())
    assert result["is_buy"] is True
    joined = " ".join(c["detail"] for c in result["criteria"])
    assert "需≤1.7" in joined
    assert "需≤52" in joined


def test_cyb_buy_peg_stop():
    result = evaluate_cyb_signal(_snapshot(pe=42.6))  # PEG 1.704 > 1.7
    assert result["is_buy"] is False
    peg = next(c for c in result["criteria"] if c["name"] == "PEG(近5年增速)")
    assert peg["passed"] is False


def test_cyb_buy_market_pe_stop():
    result = evaluate_cyb_signal(_snapshot(market_pe_percentile=53.0))
    assert result["is_buy"] is False
    market = next(c for c in result["criteria"] if c["name"] == "大盘PE分位")
    assert market["passed"] is False
