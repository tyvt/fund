"""B 闸门（短分位）与三指数白名单单测。"""

import pytest

from config import describe_dividend_b_gate
from core import build_dividend_signal_eval
from dividend_data import is_buy_signal
from signal_format import SIGNAL_BUY, append_signal_block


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
    """B 模式面板三条 B 口径：利差分位/PE分位/回撤加码，无近10年 veto 条目。"""
    gate = describe_dividend_b_gate(code)
    assert gate["mode"] == "B"
    result = _eval(code, 45.0, 30.0, pct_below_high=0.25)
    assert _names(result) == ["利差分位", "PE 分位", "价格回撤", "回撤加码"]
    joined = " ".join(c["detail"] for c in result["criteria"])
    assert "近10年" not in joined
    assert f"≥{gate['spread_floor']:.0f}%" in joined
    assert f"≤{gate['pe_ceil']:.0f}%" in joined
    assert f"≥{gate['pct_below_high_floor']:.0%}" in joined
    assert gate["ladder_text"] in joined
    assert "3倍" in joined or "2倍" in joined


@pytest.mark.parametrize("code", DIVIDEND_CODES)
def test_panel_ladder_text_matches_config(code):
    """ladder_text 与 DIVIDEND_ADDON_LADDER 单一真源一致。"""
    from config import DIVIDEND_ADDON_LADDER

    gate = describe_dividend_b_gate(code)
    expected = "、".join(
        f"回撤>{t:.0%}→{m:g}倍" for t, m in DIVIDEND_ADDON_LADDER[code]
    )
    assert gate["ladder_text"] == expected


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


# --- 回撤加码行显示口径：仅在买入时显示，✓ 仅真加码 ---


def _rendered_lines(result):
    """用生产渲染函数把 signal_eval 打成文本行（HTML 面板即解析这些行）。"""
    lines = []
    append_signal_block(lines, result, "dividend")
    return lines


def _addon_line(lines):
    return next((line for line in lines if "回撤加码" in line), None)


def test_addon_row_hidden_when_not_buying():
    """非买入信号：整行不渲染；criterion 仍保留，评分口径不变。"""
    result = _eval("H30269", 19.9, 30.0, pct_below_high=0.25)
    assert result["is_buy"] is False
    assert _addon_line(_rendered_lines(result)) is None
    addon = next(c for c in result["criteria"] if c["name"] == "回撤加码")
    assert addon["passed"] is True and addon["applicable"] is True


def test_addon_row_failed_at_one_multiplier_when_buying():
    """买入且 1 倍（未加码）：渲染为 ✗。"""
    result = _eval("H30269", 45.0, 30.0, pct_below_high=0.10)
    assert result["is_buy"] is True
    line = _addon_line(_rendered_lines(result))
    assert line.startswith("✗ 回撤加码")
    assert "当前 1倍" in line


def test_addon_row_passed_when_addon_triggered():
    """买入且真加码（2 倍）：渲染为 ✓。"""
    result = _eval("H30269", 45.0, 30.0, pct_below_high=0.15)
    assert result["is_buy"] is True
    line = _addon_line(_rendered_lines(result))
    assert line.startswith("✓ 回撤加码")
    assert "当前 2倍" in line


def test_addon_display_fields_do_not_change_score_or_signal():
    """展示字段不参与评分：is_buy/score/total 与仅含基础字段时等价。"""
    result = _eval("H30269", 45.0, 30.0, pct_below_high=0.25)
    base_criteria = [
        {k: v for k, v in c.items() if k not in ("show_if_buy", "mark_passed")}
        for c in result["criteria"]
    ]
    applicable = [c for c in base_criteria if c.get("applicable", True)]
    assert sum(1 for c in applicable if c["passed"]) == 4
    assert len(applicable) == 4
    assert result["is_buy"] is True
    assert result["signal_short"] == SIGNAL_BUY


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
