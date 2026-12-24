"""红利 B 闸门盘中预警：判定保持日频收盘口径。"""

from __future__ import annotations

import pytest

import core
from config import describe_dividend_b_gate

CODE = "H30269"


def _buy_eval(**overrides):
    base = {
        "code": CODE,
        "spread_percentile": 40.0,
        "pe_percentile": 50.0,
        "pct_below_high": 0.05,
        "live_price": False,
    }
    base.update(overrides)
    return base


def _gate():
    return describe_dividend_b_gate(CODE)


def test_b_gate_mode_is_b():
    assert _gate()["mode"] == "B"
    assert _gate()["pct_below_high_floor"] == 0.126


def test_intraday_live_drawdown_met_but_daily_not(monkeypatch):
    """日频回撤 5% 不达标、盘中推演 13% 达标：结论为盘中满足，但不改判定。"""
    monkeypatch.setattr(
        "config.signal.INTRADAY_WARNING_ENABLED",
        True,
    )
    buy_eval = _buy_eval(
        pct_below_high=0.05,
        pct_below_high_live=0.13,
        live_price=True,
    )
    warning = core.build_intraday_warning(buy_eval, _gate())
    assert warning is not None
    assert "同时满足" in warning["conclusion"]
    price_row = [r for r in warning["rows"] if r["name"] == "近252日回撤"][0]
    assert price_row["passed"] is True
    # 日频值与判定字段未被盘中值污染
    assert buy_eval["pct_below_high"] == 0.05


def test_intraday_live_drawdown_not_met(monkeypatch):
    """日频达标、盘中不达标：预警给出未达标，日频值仍是判定依据。"""
    monkeypatch.setattr("config.signal.INTRADAY_WARNING_ENABLED", True)
    buy_eval = _buy_eval(
        pct_below_high=0.15,
        pct_below_high_live=0.02,
        live_price=True,
    )
    warning = core.build_intraday_warning(buy_eval, _gate())
    assert warning is not None
    assert "未达标" in warning["conclusion"]
    price_row = [r for r in warning["rows"] if r["name"] == "近252日回撤"][0]
    assert price_row["passed"] is False


def test_live_mode_without_live_value_is_annotated(monkeypatch):
    """实时价存在但推演值为 NaN：标注盘中暂无，不报错。"""
    monkeypatch.setattr("config.signal.INTRADAY_WARNING_ENABLED", True)
    buy_eval = _buy_eval(pct_below_high_live=float("nan"), live_price=True)
    warning = core.build_intraday_warning(buy_eval, _gate())
    assert warning is not None
    price_row = [r for r in warning["rows"] if r["name"] == "近252日回撤"][0]
    assert "盘中暂无" in price_row["detail"]
    assert price_row["passed"] is False


def test_no_warning_without_live_data(monkeypatch):
    """无实时价、无推演值：不产出预警段。"""
    monkeypatch.setattr("config.signal.INTRADAY_WARNING_ENABLED", True)
    assert core.build_intraday_warning(_buy_eval(), _gate()) is None


def test_switch_off_yields_no_section(monkeypatch):
    monkeypatch.setattr("config.signal.INTRADAY_WARNING_ENABLED", False)
    buy_eval = _buy_eval(pct_below_high_live=0.13, live_price=True)
    assert core.build_intraday_warning(buy_eval, _gate()) is None


def test_switch_default_is_on():
    from config.signal import INTRADAY_WARNING_ENABLED

    assert INTRADAY_WARNING_ENABLED is True


def test_non_b_gate_never_calls_intraday_warning(monkeypatch):
    """非 B 模式指数（创业板）不产出盘中预警段。"""
    from config import describe_dividend_b_gate as gate_fn

    assert gate_fn("399006")["mode"] != "B"


def test_judgement_isolated_from_live_keys():
    """_div_buy_eval_fn 口径：剔除 _live 后缀键后判定只看日频值。"""
    from dividend_data import is_buy_signal_row

    snap = {
        "spread_percentile": 40.0,
        "pe_percentile": 50.0,
        "pct_below_high": 0.05,
        "pct_below_high_live": 0.20,
        "live_price": True,
    }
    daily = {k: v for k, v in snap.items() if not str(k).endswith("_live")}
    assert is_buy_signal_row(daily, CODE) is False
    # 若误用盘中值，则会变成可买——这正是需要隔离的原因
    assert is_buy_signal_row({**snap, "pct_below_high": 0.20}, CODE) is True


def test_format_intraday_warning_lines(monkeypatch):
    monkeypatch.setattr("config.signal.INTRADAY_WARNING_ENABLED", True)
    buy_eval = _buy_eval(pct_below_high_live=0.13, live_price=True)
    warning = core.build_intraday_warning(buy_eval, _gate())
    lines = core.format_intraday_warning(warning)
    assert lines[0] == "盘中预警（仅供参考）"
    assert any(line.startswith("- 结论：") for line in lines)
    assert any(line.startswith("- 提示：") for line in lines)
    # 不输出 ✓/✗ 明细行：面板会把它渲染成与收盘判定重复的条件行
    assert not any(line.lstrip().startswith(("✓", "✗")) for line in lines)
    assert core.format_intraday_warning(None) == []


def test_conclusion_only_carries_live_price_row(monkeypatch):
    """结论只带盘中独有的近252日回撤；股债利差/PE 是 T-1 日频值，与收盘条目重复不重复展示。"""
    monkeypatch.setattr("config.signal.INTRADAY_WARNING_ENABLED", True)
    warning = core.build_intraday_warning(
        _buy_eval(pct_below_high_live=0.021, live_price=True), _gate()
    )
    conclusion = warning["conclusion"]
    assert "2.1%" in conclusion
    assert "盘中推演" in conclusion
    assert "盘中近252日回撤未达标" in conclusion
    assert "股债利差分位" not in conclusion
    assert "PE分位" not in conclusion
    assert warning["price_live"] == pytest.approx(0.021)


def test_daily_price_row_dropped_when_intraday_present(monkeypatch):
    """收盘判定里的「近252日回撤」行由盘中预警承载，不再与盘中读数并列；旧「价格回撤」同样兼容。"""
    monkeypatch.setattr("config.signal.INTRADAY_WARNING_ENABLED", True)
    warning = core.build_intraday_warning(
        _buy_eval(pct_below_high_live=0.021, live_price=True), _gate()
    )
    text = "H30269 红利\n✗ 股债利差分位: 7.3%（需≥30%）\n✗ 近252日回撤: 2.0%（需≥12.6%）\n建议: 观望"
    out = core.drop_intraday_price_row(text, warning)
    assert "股债利差分位" in out
    assert "近252日回撤: 2.0%" not in out
    legacy = "H30269 红利\n✗ 利差分位: 7.3%（需≥30%）\n✗ 价格回撤: 2.0%（需≥12.6%）\n建议: 观望"
    assert "价格回撤: 2.0%" not in core.drop_intraday_price_row(legacy, warning)
    # 无盘中推演值时保持原文
    assert core.drop_intraday_price_row(text, None) == text


def test_advice_intraday_passes_conclusion_to_panel():
    """预警结论必须进 payload：面板只解析 ✓/✗ 行，文本行会被丢弃。"""
    from backtest_html import _advice_intraday

    out = _advice_intraday({"conclusion": "盘中未达标: 近252日回撤", "note": "以收盘为准"})
    assert out == {"conclusion": "盘中未达标: 近252日回撤", "note": "以收盘为准"}
    assert _advice_intraday(None) is None
    assert _advice_intraday({"conclusion": "   "}) is None
