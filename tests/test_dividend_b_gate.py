"""B 闸门（短分位）与三指数白名单单测。"""

import pytest

from dividend_data import is_buy_signal


DIVIDEND_CODES = ("H30269", "000922", "930955")


def test_b_gate_buy_normal():
    """分位未越界 -> 买入（每日定投口径）。"""
    for code in DIVIDEND_CODES:
        assert is_buy_signal(0.03, 45.0, 30.0, code) is True


@pytest.mark.parametrize("code", DIVIDEND_CODES)
def test_b_gate_stop_spread_low(code):
    """spread_percentile < 20 停投。"""
    assert is_buy_signal(0.03, 19.9, 30.0, code) is False


@pytest.mark.parametrize("code", DIVIDEND_CODES)
def test_b_gate_stop_pe_high(code):
    """pe_percentile > 90 停投。"""
    assert is_buy_signal(0.03, 45.0, 90.1, code) is False


@pytest.mark.parametrize("code", DIVIDEND_CODES)
def test_b_gate_nan_not_trigger(monkeypatch, code):
    """NaN 视为不触发（与回测 stop_b 口径一致）。"""
    assert is_buy_signal(0.03, float("nan"), 30.0, code) is True
    assert is_buy_signal(0.03, 45.0, float("nan"), code) is True
    assert is_buy_signal(0.03, float("nan"), float("nan"), code) is True


def test_b_gate_ignores_spread_absolute():
    """B 规则不看利差绝对值/整组 veto 条件：spread 很小也不因 veto 拒买。"""
    assert is_buy_signal(0.0001, 45.0, 30.0, "H30269") is True


def test_non_dividend_index_uses_veto():
    """非三指数白名单不走 B，保持旧 veto 逻辑（spread_percentile>=40 等）。"""
    # spread_percentile=10 在旧逻辑下不达标 -> 拒买；若误走 B 会因 pe 正常而买入
    assert is_buy_signal(0.03, 10.0, 30.0, "000688") is False


def test_veto_mode_override(monkeypatch):
    """env 显式切 veto 时，红利指数也回到旧逻辑。"""
    monkeypatch.setenv("DIVIDEND_H30269_BUY_GATE_MODE", "veto")
    assert is_buy_signal(0.03, 10.0, 30.0, "H30269") is False
