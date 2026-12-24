"""B 闸门（短分位）与三指数白名单单测。"""

import pytest

from config import describe_dividend_b_gate
from core import build_dividend_signal_eval
from dividend_data import is_buy_signal


DIVIDEND_CODES = ("H30269", "000922", "930955")


PRICE_OK = 0.25  # 距252日高点回撤 25%，满足统一 10% 价格闸门


def test_b_gate_buy_normal():
    """分位未越界 + 价格回撤达标 -> 买入（每日定投口径）。"""
    for code in DIVIDEND_CODES:
        assert is_buy_signal(0.03, 45.0, 30.0, code, pct_below_high=PRICE_OK) is True


@pytest.mark.parametrize("code", DIVIDEND_CODES)
def test_b_gate_stop_spread_low(code):
    """spread_percentile < 20 停投。"""
    assert is_buy_signal(0.03, 19.9, 30.0, code, pct_below_high=PRICE_OK) is False


@pytest.mark.parametrize("code", DIVIDEND_CODES)
def test_b_gate_stop_pe_high(code):
    """pe_percentile > 90 停投。"""
    assert is_buy_signal(0.03, 45.0, 90.1, code, pct_below_high=PRICE_OK) is False


@pytest.mark.parametrize("code", DIVIDEND_CODES)
def test_b_gate_nan_not_trigger(monkeypatch, code):
    """分位 NaN 视为不触发（与回测 stop_b 口径一致）；价格 NaN 停投。"""
    assert is_buy_signal(0.03, float("nan"), 30.0, code, pct_below_high=PRICE_OK) is True
    assert is_buy_signal(0.03, 45.0, float("nan"), code, pct_below_high=PRICE_OK) is True
    assert is_buy_signal(0.03, float("nan"), float("nan"), code, pct_below_high=PRICE_OK) is True
    assert is_buy_signal(0.03, 45.0, 30.0, code, pct_below_high=float("nan")) is False


def test_b_gate_ignores_spread_absolute():
    """B 规则不看利差绝对值/整组 veto 条件：spread 很小也不因 veto 拒买。"""
    assert is_buy_signal(0.0001, 45.0, 30.0, "H30269", pct_below_high=PRICE_OK) is True


def test_non_dividend_index_uses_veto():
    """非三指数白名单不走 B，保持旧 veto 逻辑（spread_percentile>=40 等）。"""
    # spread_percentile=10 在旧逻辑下不达标 -> 拒买；若误走 B 会因 pe 正常而买入
    assert is_buy_signal(0.03, 10.0, 30.0, "000688") is False


def test_veto_mode_override(monkeypatch):
    """env 显式切 veto 时，红利指数也回到旧逻辑。"""
    monkeypatch.setenv("DIVIDEND_H30269_BUY_GATE_MODE", "veto")
    assert is_buy_signal(0.03, 10.0, 30.0, "H30269") is False


# --- 面板 criteria ↔ 生产闸门严格对齐 ---


def _eval(code, spread_pct, pe_pct, pct_below_high=None, is_buy=None):
    """构造 build_dividend_signal_eval 所需的 buy_eval 并求值。"""
    if is_buy is None:
        is_buy = is_buy_signal(0.03, spread_pct, pe_pct, code, pct_below_high=pct_below_high)
    buy_eval = {"is_buy": is_buy, "pct_below_high": pct_below_high}
    return build_dividend_signal_eval(code, buy_eval, 0.03, spread_pct, pe_pct)


def _names(result):
    return [c["name"] for c in result["criteria"]]


@pytest.mark.parametrize("code", DIVIDEND_CODES)
def test_panel_b_criteria_names_and_constants(code):
    """B 模式面板三条口径：利差分位/PE分位/价格回撤，无回撤加码与近10年 veto 条目。"""
    gate = describe_dividend_b_gate(code)
    assert gate["mode"] == "B"
    result = _eval(code, 45.0, 30.0, pct_below_high=0.25)
    assert _names(result) == ["利差分位", "PE 分位", "价格回撤"]
    joined = " ".join(c["detail"] for c in result["criteria"])
    assert "近10年" not in joined
    assert "回撤加码" not in joined
    assert f"≥{gate['spread_floor']:.0f}%" in joined
    assert f"≤{gate['pe_ceil']:.0f}%" in joined
    assert f"≥{gate['pct_below_high_floor']:.0%}" in joined
    assert "ladder" not in gate


@pytest.mark.parametrize("code", DIVIDEND_CODES)
@pytest.mark.parametrize(
    "spread_pct,pe_pct",
    [
        (45.0, 30.0),   # 正常买入
        (19.9, 30.0),   # 利差分位不足
        (45.0, 90.1),   # PE 分位过高
        (float("nan"), 30.0),  # 利差 NaN 不触发
        (45.0, float("nan")),  # PE NaN 不触发
    ],
)
def test_panel_criteria_pass_matches_is_buy(code, spread_pct, pe_pct):
    """criteria 的 pass/fail 与 is_buy_signal 对同一行判定严格一致。"""
    is_buy = is_buy_signal(0.03, spread_pct, pe_pct, code, pct_below_high=PRICE_OK)
    result = _eval(code, spread_pct, pe_pct, pct_below_high=PRICE_OK, is_buy=is_buy)
    # NaN 分位视为不触发（applicable=False），不计入 pass/fail
    relevant = [
        c for c in result["criteria"]
        if c["name"] in ("利差分位", "PE 分位") and c["applicable"]
    ]
    all_pass = all(c["passed"] for c in relevant)
    assert all_pass is is_buy


def test_panel_pe_nan_detail_marks_not_trigger():
    """PE 分位 NaN 不触发，面板文案明确标注（NaN 不触发）。"""
    result = _eval("H30269", 45.0, float("nan"))
    pe_item = next(c for c in result["criteria"] if c["name"] == "PE 分位")
    assert pe_item["applicable"] is False
    assert "NaN 不触发" in pe_item["detail"]


def test_veto_mode_panel_keeps_legacy_criteria(monkeypatch):
    """veto 模式面板 criteria 不含 B 三条（不串味）。"""
    monkeypatch.setenv("DIVIDEND_H30269_BUY_GATE_MODE", "veto")
    result = _eval("H30269", 10.0, 30.0)
    assert "利差分位" not in _names(result)
    assert "回撤加码" not in _names(result)


def test_non_dividend_panel_keeps_legacy_criteria():
    """非白名单指数面板 criteria 不含 B 三条。"""
    result = _eval("000688", 10.0, 30.0)
    assert "利差分位" not in _names(result)
    assert "回撤加码" not in _names(result)


# --- 价格位置闸门（三指数统一回撤≥10%）---


@pytest.mark.parametrize("code", DIVIDEND_CODES)
def test_price_gate_stop_below_floor(code):
    """回撤不足 10% 停投（三指数统一，不差异化）。"""
    assert is_buy_signal(0.03, 45.0, 30.0, code, pct_below_high=0.099) is False
    assert is_buy_signal(0.03, 45.0, 30.0, code, pct_below_high=0.0) is False


@pytest.mark.parametrize("code", DIVIDEND_CODES)
def test_price_gate_buy_at_and_above_floor(code):
    """回撤恰好 10% 及更深放行。"""
    assert is_buy_signal(0.03, 45.0, 30.0, code, pct_below_high=0.10) is True
    assert is_buy_signal(0.03, 45.0, 30.0, code, pct_below_high=0.20) is True


def test_price_gate_missing_field_stops():
    """未提供 pct_below_high（None）视为停投，避免无价格数据时误买。"""
    for code in DIVIDEND_CODES:
        assert is_buy_signal(0.03, 45.0, 30.0, code) is False


def test_price_gate_config_single_source():
    """describe 暴露统一 floor，三指数同值 0.10。"""
    from config import DIVIDEND_B_BUY_MIN_PCT_BELOW_HIGH

    assert DIVIDEND_B_BUY_MIN_PCT_BELOW_HIGH == 0.10
    for code in DIVIDEND_CODES:
        assert describe_dividend_b_gate(code)["pct_below_high_floor"] == 0.10


def test_price_gate_panel_criterion_and_failed_summary():
    """面板价格回撤条目与 is_buy 一致，停投时进入未达标项。"""
    result = _eval("H30269", 45.0, 30.0, pct_below_high=0.05)
    assert result["is_buy"] is False
    price_item = next(c for c in result["criteria"] if c["name"] == "价格回撤")
    assert price_item["passed"] is False
    assert "价格回撤" in result["summary"]


# --- 分指数 PE 上限覆盖（2026-12-24：000922 由 90 收紧至 60）---


def test_pe_ceil_override_only_000922():
    """仅 000922 使用 PE 分位上限 60；H30269/930955 仍为 90；未知/None 安全回退。"""
    assert describe_dividend_b_gate("000922")["pe_ceil"] == 60.0
    for code in ("H30269", "930955"):
        assert describe_dividend_b_gate(code)["pe_ceil"] == 90.0
    assert describe_dividend_b_gate(None) == {"mode": "veto"}
    assert describe_dividend_b_gate("000688") == {"mode": "veto"}


def test_pe_ceil_override_boundary_and_panel_consistency():
    """000922 PE 分位 60 放行、60.1 停投；H30269 60.1 仍放行；面板文案同源。"""
    assert is_buy_signal(0.03, 45.0, 60.0, "000922", pct_below_high=PRICE_OK) is True
    assert is_buy_signal(0.03, 45.0, 60.1, "000922", pct_below_high=PRICE_OK) is False
    assert is_buy_signal(0.03, 45.0, 60.1, "H30269", pct_below_high=PRICE_OK) is True
    result = _eval("000922", 45.0, 60.1, pct_below_high=PRICE_OK)
    assert result["is_buy"] is False
    pe_item = next(c for c in result["criteria"] if c["name"] == "PE 分位")
    assert pe_item["passed"] is False
    assert "≤60%" in pe_item["detail"]
    hz = _eval("H30269", 45.0, 60.1, pct_below_high=PRICE_OK)
    assert "≤90%" in next(c for c in hz["criteria"] if c["name"] == "PE 分位")["detail"]
