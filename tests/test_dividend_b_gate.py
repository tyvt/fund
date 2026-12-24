"""B 闸门（短分位）与两指数白名单单测。"""

import pytest

from config import describe_dividend_b_gate, format_dividend_gate_pct
from core import build_dividend_signal_eval
from dividend_data import is_buy_signal


DIVIDEND_CODES = ("H30269", "000922")


def _gate_ok_inputs(code):
    """各指数当前默认可买入样例（spread/pe/pb/回撤）。"""
    gate = describe_dividend_b_gate(code)
    floor = gate["pct_below_high_floor"]
    return {
        "spread": gate["spread_floor"] + 1.0,
        "pe": min(gate["pe_ceil"] - 1.0, gate["pe_ceil"]),
        "pb": min(gate["pb_ceil"] - 1.0, gate["pb_ceil"]),
        "pct_below_high": max(floor + 0.05, floor),
    }


def test_b_gate_buy_normal():
    """分位未越界 + 价格回撤达标 -> 买入（每日定投口径）。"""
    for code in DIVIDEND_CODES:
        s = _gate_ok_inputs(code)
        assert (
            is_buy_signal(
                0.03,
                s["spread"],
                s["pe"],
                code,
                pct_below_high=s["pct_below_high"],
                pb_percentile=s["pb"],
            )
            is True
        )


@pytest.mark.parametrize("code", DIVIDEND_CODES)
def test_b_gate_stop_spread_low(code):
    """spread_percentile 低于各自下限停投。"""
    s = _gate_ok_inputs(code)
    floor = describe_dividend_b_gate(code)["spread_floor"]
    assert (
        is_buy_signal(
            0.03,
            floor - 0.1,
            s["pe"],
            code,
            pct_below_high=s["pct_below_high"],
            pb_percentile=s["pb"],
        )
        is False
    )


@pytest.mark.parametrize("code", DIVIDEND_CODES)
def test_b_gate_stop_pe_high(code):
    """pe_percentile 高于各自上限停投。"""
    s = _gate_ok_inputs(code)
    ceil = describe_dividend_b_gate(code)["pe_ceil"]
    assert (
        is_buy_signal(
            0.03,
            s["spread"],
            ceil + 0.1,
            code,
            pct_below_high=s["pct_below_high"],
            pb_percentile=s["pb"],
        )
        is False
    )


@pytest.mark.parametrize("code", DIVIDEND_CODES)
def test_b_gate_nan_not_trigger(monkeypatch, code):
    """分位 NaN 视为不触发（与回测 stop_b 口径一致）；价格 NaN 停投。"""
    s = _gate_ok_inputs(code)
    assert (
        is_buy_signal(
            0.03, float("nan"), s["pe"], code,
            pct_below_high=s["pct_below_high"], pb_percentile=s["pb"],
        )
        is True
    )
    assert (
        is_buy_signal(
            0.03, s["spread"], float("nan"), code,
            pct_below_high=s["pct_below_high"], pb_percentile=s["pb"],
        )
        is True
    )
    assert (
        is_buy_signal(
            0.03, float("nan"), float("nan"), code,
            pct_below_high=s["pct_below_high"], pb_percentile=s["pb"],
        )
        is True
    )
    assert (
        is_buy_signal(
            0.03, s["spread"], s["pe"], code,
            pct_below_high=float("nan"), pb_percentile=s["pb"],
        )
        is False
    )


def test_b_gate_ignores_spread_absolute():
    """B 规则不看利差绝对值/整组 veto 条件：spread 很小也不因 veto 拒买。"""
    s = _gate_ok_inputs("H30269")
    assert (
        is_buy_signal(
            0.0001, s["spread"], s["pe"], "H30269",
            pct_below_high=s["pct_below_high"], pb_percentile=s["pb"],
        )
        is True
    )


def test_non_dividend_index_uses_veto():
    """非三指数白名单不走 B，保持旧 veto 逻辑（spread_percentile>=40 等）。"""
    # spread_percentile=10 在旧逻辑下不达标 -> 拒买；若误走 B 会因 pe 正常而买入
    assert is_buy_signal(0.03, 10.0, 30.0, "000688") is False


def test_veto_mode_override(monkeypatch):
    """env 显式切 veto 时，红利指数也回到旧逻辑。"""
    monkeypatch.setenv("DIVIDEND_H30269_BUY_GATE_MODE", "veto")
    assert is_buy_signal(0.03, 10.0, 30.0, "H30269") is False


# --- 面板 criteria ↔ 生产闸门严格对齐 ---


def _eval(code, spread_pct, pe_pct, pct_below_high=None, is_buy=None, pb_percentile=None):
    """构造 build_dividend_signal_eval 所需的 buy_eval 并求值。"""
    if is_buy is None:
        is_buy = is_buy_signal(
            0.03, spread_pct, pe_pct, code,
            pct_below_high=pct_below_high, pb_percentile=pb_percentile,
        )
    buy_eval = {
        "is_buy": is_buy,
        "pct_below_high": pct_below_high,
        "pb_percentile": pb_percentile,
    }
    return build_dividend_signal_eval(code, buy_eval, 0.03, spread_pct, pe_pct)


def _names(result):
    return [c["name"] for c in result["criteria"]]


@pytest.mark.parametrize("code", DIVIDEND_CODES)
def test_panel_b_criteria_names_and_constants(code):
    """B 模式面板四条口径：股债利差分位/PE分位/PB分位/近252日回撤。"""
    gate = describe_dividend_b_gate(code)
    assert gate["mode"] == "B"
    s = _gate_ok_inputs(code)
    result = _eval(code, s["spread"], s["pe"], pct_below_high=s["pct_below_high"], pb_percentile=s["pb"])
    assert _names(result) == ["股债利差分位", "PE分位", "PB分位", "近252日回撤"]
    joined = " ".join(c["detail"] for c in result["criteria"])
    assert "近10年" not in joined
    assert "回撤加码" not in joined
    assert f"≥{gate['spread_floor']:.0f}%" in joined
    assert f"≤{gate['pe_ceil']:.0f}%" in joined
    assert f"≤{gate['pb_ceil']:.0f}%" in joined
    assert f"≥{format_dividend_gate_pct(gate['pct_below_high_floor'])}" in joined
    assert "ladder" not in gate


@pytest.mark.parametrize("code", DIVIDEND_CODES)
@pytest.mark.parametrize(
    "spread_pct,pe_pct",
    [
        ("ok", "ok"),
        ("low_spread", "ok"),
        ("ok", "high_pe"),
        ("nan_spread", "ok"),
        ("ok", "nan_pe"),
    ],
)
def test_panel_criteria_pass_matches_is_buy(code, spread_pct, pe_pct):
    """criteria 的 pass/fail 与 is_buy_signal 对同一行判定严格一致。"""
    s = _gate_ok_inputs(code)
    gate = describe_dividend_b_gate(code)
    spread = s["spread"]
    pe = s["pe"]
    if spread_pct == "low_spread":
        spread = gate["spread_floor"] - 0.1
    elif spread_pct == "nan_spread":
        spread = float("nan")
    if pe_pct == "high_pe":
        pe = gate["pe_ceil"] + 0.1
    elif pe_pct == "nan_pe":
        pe = float("nan")
    is_buy = is_buy_signal(
        0.03, spread, pe, code,
        pct_below_high=s["pct_below_high"], pb_percentile=s["pb"],
    )
    result = _eval(
        code, spread, pe, pct_below_high=s["pct_below_high"],
        pb_percentile=s["pb"], is_buy=is_buy,
    )
    # NaN 分位视为不触发（applicable=False），不计入 pass/fail
    relevant = [
        c for c in result["criteria"]
        if c["name"] in ("股债利差分位", "PE分位", "PB分位") and c["applicable"]
    ]
    all_pass = all(c["passed"] for c in relevant)
    assert all_pass is is_buy


def test_panel_pe_nan_detail_marks_not_trigger():
    """PE 分位 NaN 不触发，面板文案明确标注（NaN 不触发）。"""
    result = _eval("H30269", 45.0, float("nan"))
    pe_item = next(c for c in result["criteria"] if c["name"] == "PE分位")
    assert pe_item["applicable"] is False
    assert "NaN 不触发" in pe_item["detail"]


def test_pb_ceil_gate_and_panel_consistency():
    """PB 分位上限纳入判定与面板；NaN 不触发，超限进入未达标项。"""
    for code in DIVIDEND_CODES:
        pb_ceil = describe_dividend_b_gate(code)["pb_ceil"]
        s = _gate_ok_inputs(code)
        assert is_buy_signal(
            0.03, s["spread"], s["pe"], code,
            pct_below_high=s["pct_below_high"], pb_percentile=pb_ceil,
        ) is True
        assert is_buy_signal(
            0.03, s["spread"], s["pe"], code,
            pct_below_high=s["pct_below_high"], pb_percentile=pb_ceil + 0.1,
        ) is False
        assert is_buy_signal(
            0.03, s["spread"], s["pe"], code,
            pct_below_high=s["pct_below_high"], pb_percentile=None,
        ) is True
        assert is_buy_signal(
            0.03, s["spread"], s["pe"], code,
            pct_below_high=s["pct_below_high"], pb_percentile=float("nan"),
        ) is True
        r = _eval(code, s["spread"], s["pe"], pct_below_high=s["pct_below_high"], pb_percentile=pb_ceil + 0.1)
        assert r["is_buy"] is False
        pb_item = next(c for c in r["criteria"] if c["name"] == "PB分位")
        assert pb_item["passed"] is False
        assert f"≤{pb_ceil:.0f}%" in pb_item["detail"]
        assert "PB分位" in r["summary"]
    assert describe_dividend_b_gate(None) == {"mode": "veto"}


def test_veto_mode_panel_keeps_legacy_criteria(monkeypatch):
    """veto 模式面板 criteria 不含 B 三条（不串味）。"""
    monkeypatch.setenv("DIVIDEND_H30269_BUY_GATE_MODE", "veto")
    result = _eval("H30269", 10.0, 30.0)
    assert "股债利差分位" not in _names(result)
    assert "近252日回撤" not in _names(result)
    assert "回撤加码" not in _names(result)


def test_non_dividend_panel_keeps_legacy_criteria():
    """非白名单指数面板 criteria 不含 B 三条。"""
    result = _eval("000688", 10.0, 30.0)
    assert "股债利差分位" not in _names(result)
    assert "近252日回撤" not in _names(result)
    assert "回撤加码" not in _names(result)


# --- 价格位置闸门（两指数回撤下限默认均为 10%，可用 env 覆盖）---


@pytest.mark.parametrize("code", DIVIDEND_CODES)
def test_price_gate_stop_below_floor(code):
    """回撤不足各自闸门下限即停投。"""
    s = _gate_ok_inputs(code)
    floor = describe_dividend_b_gate(code)["pct_below_high_floor"]
    assert is_buy_signal(
        0.03, s["spread"], s["pe"], code,
        pct_below_high=round(floor - 0.001, 6), pb_percentile=s["pb"],
    ) is False
    assert is_buy_signal(
        0.03, s["spread"], s["pe"], code,
        pct_below_high=0.0, pb_percentile=s["pb"],
    ) is False


@pytest.mark.parametrize("code", DIVIDEND_CODES)
def test_price_gate_buy_at_and_above_floor(code):
    """回撤恰好等于各自下限及更深放行。"""
    s = _gate_ok_inputs(code)
    floor = describe_dividend_b_gate(code)["pct_below_high_floor"]
    assert is_buy_signal(
        0.03, s["spread"], s["pe"], code,
        pct_below_high=floor, pb_percentile=s["pb"],
    ) is True
    assert is_buy_signal(
        0.03, s["spread"], s["pe"], code,
        pct_below_high=max(floor + 0.05, floor), pb_percentile=s["pb"],
    ) is True


def test_price_gate_missing_field_stops():
    """未提供 pct_below_high（None）视为停投，避免无价格数据时误买。"""
    for code in DIVIDEND_CODES:
        assert is_buy_signal(0.03, 45.0, 30.0, code) is False


def test_price_gate_config_single_source():
    """describe 暴露分指数闸门；未知/None 回退 veto。"""
    from config import DIVIDEND_B_BUY_MIN_PCT_BELOW_HIGH

    assert DIVIDEND_B_BUY_MIN_PCT_BELOW_HIGH == 0.10
    assert describe_dividend_b_gate("000922")["pct_below_high_floor"] == 0.20
    assert describe_dividend_b_gate("H30269")["pct_below_high_floor"] == 0.10
    assert describe_dividend_b_gate("000922")["spread_floor"] == 95.0
    assert describe_dividend_b_gate("H30269")["spread_floor"] == 30.0
    assert describe_dividend_b_gate("000922")["pe_ceil"] == 25.0
    assert describe_dividend_b_gate("000922")["pb_ceil"] == 40.0
    assert describe_dividend_b_gate(None) == {"mode": "veto"}
    assert describe_dividend_b_gate("000688") == {"mode": "veto"}


def test_price_gate_panel_criterion_and_failed_summary():
    """面板价格回撤条目与 is_buy 一致，停投时进入未达标项。"""
    result = _eval("H30269", 45.0, 30.0, pct_below_high=0.05)
    assert result["is_buy"] is False
    price_item = next(c for c in result["criteria"] if c["name"] == "近252日回撤")
    assert price_item["passed"] is False
    assert "近252日回撤" in result["summary"]


def test_000922_price_floor_boundary_and_panel_text():
    """000922 回撤闸门 20%：低于即停投、等于放行；面板文案保留 1 位小数。"""
    floor = describe_dividend_b_gate("000922")["pct_below_high_floor"]
    assert floor == 0.20
    s = _gate_ok_inputs("000922")
    assert is_buy_signal(
        0.03, s["spread"], s["pe"], "000922",
        pct_below_high=floor - 1e-9, pb_percentile=s["pb"],
    ) is False
    assert is_buy_signal(
        0.03, s["spread"], s["pe"], "000922",
        pct_below_high=floor, pb_percentile=s["pb"],
    ) is True
    result = _eval("000922", s["spread"], s["pe"], pct_below_high=0.199, pb_percentile=s["pb"])
    price_item = next(c for c in result["criteria"] if c["name"] == "近252日回撤")
    assert price_item["passed"] is False
    assert "需≥20%" in price_item["detail"]


def test_h30269_price_floor_boundary_and_panel_text():
    """H30269 回撤闸门 10%：0.099 停投、0.10 放行；面板文案「需≥10%」。"""
    floor = describe_dividend_b_gate("H30269")["pct_below_high_floor"]
    assert floor == 0.10
    assert is_buy_signal(0.03, 45.0, 30.0, "H30269", pct_below_high=floor - 1e-9) is False
    assert is_buy_signal(0.03, 45.0, 30.0, "H30269", pct_below_high=floor) is True
    below = _eval("H30269", 45.0, 30.0, pct_below_high=0.099)
    price_item = next(c for c in below["criteria"] if c["name"] == "近252日回撤")
    assert price_item["passed"] is False
    assert "需≥10%" in price_item["detail"]
    at_floor = _eval("H30269", 45.0, 30.0, pct_below_high=0.10)
    assert next(c for c in at_floor["criteria"] if c["name"] == "近252日回撤")["passed"] is True


def test_format_dividend_gate_pct():
    assert format_dividend_gate_pct(0.10) == "10%"
    assert format_dividend_gate_pct(0.105) == "10.5%"
    assert format_dividend_gate_pct(0.124) == "12.4%"
    assert format_dividend_gate_pct(0.125) == "12.5%"
    assert format_dividend_gate_pct(1.0) == "100%"


@pytest.mark.parametrize("raw", ["abc", "0", "-0.1", "1.5", "nan", "inf", ""])
def test_env_ratio_or_invalid_falls_back(monkeypatch, raw):
    """非法/越界/NaN env 不使闸门失效，回退默认 0.10。"""
    from config.dividend import _env_ratio_or

    monkeypatch.setenv("DIVIDEND_000922_B_BUY_MIN_PCT_BELOW_HIGH", raw)
    assert _env_ratio_or(("DIVIDEND_000922_B_BUY_MIN_PCT_BELOW_HIGH",), 0.10) == 0.10


def test_env_ratio_or_valid_value(monkeypatch):
    from config.dividend import _env_ratio_or

    monkeypatch.setenv("DIVIDEND_000922_B_BUY_MIN_PCT_BELOW_HIGH", "0.2")
    assert _env_ratio_or(("DIVIDEND_000922_B_BUY_MIN_PCT_BELOW_HIGH",), 0.10) == 0.2


def test_h30269_env_price_floor_override_valid_and_invalid(monkeypatch):
    """H30269 回撤下限 env：合法值 0.11 生效，非法/越界/NaN 回退默认 0.10。"""
    from config.dividend import _env_ratio_or

    name = "DIVIDEND_H30269_B_BUY_MIN_PCT_BELOW_HIGH"
    monkeypatch.setenv(name, "0.11")
    assert _env_ratio_or((name,), 0.10) == 0.11
    for raw in ("abc", "0", "-0.1", "1.5", "nan", "inf", ""):
        monkeypatch.setenv(name, raw)
        assert _env_ratio_or((name,), 0.10) == 0.10


def test_h30269_env_pe_ceil_override(monkeypatch):
    """H30269 PE 上限 env：未设回退 60，设为 55 时读回 55。"""
    from config.dividend import _env_float_any

    name = "DIVIDEND_H30269_B_STOP_PE_PCT_CEIL"
    monkeypatch.delenv(name, raising=False)
    assert _env_float_any((name,), 60.0) == 60.0
    monkeypatch.setenv(name, "55")
    assert _env_float_any((name,), 60.0) == 55.0


# --- 分指数 PE 上限覆盖（000922/H30269=60）---


def test_pe_ceil_override_000922_and_h30269():
    """000922 PE 25、H30269 PE 60；未知/None 回退 veto。"""
    assert describe_dividend_b_gate("000922")["pe_ceil"] == 25.0
    assert describe_dividend_b_gate("H30269")["pe_ceil"] == 60.0
    assert describe_dividend_b_gate(None) == {"mode": "veto"}
    assert describe_dividend_b_gate("000688") == {"mode": "veto"}


def test_pe_ceil_override_boundary_and_panel_consistency():
    """分指数 PE 边界与面板文案同源。"""
    s922 = _gate_ok_inputs("000922")
    assert is_buy_signal(
        0.03, s922["spread"], 25.0, "000922",
        pct_below_high=s922["pct_below_high"], pb_percentile=s922["pb"],
    ) is True
    assert is_buy_signal(
        0.03, s922["spread"], 25.1, "000922",
        pct_below_high=s922["pct_below_high"], pb_percentile=s922["pb"],
    ) is False
    r922 = _eval("000922", s922["spread"], 25.1, pct_below_high=s922["pct_below_high"], pb_percentile=s922["pb"])
    assert "≤25%" in next(c for c in r922["criteria"] if c["name"] == "PE分位")["detail"]
    sH = _gate_ok_inputs("H30269")
    assert is_buy_signal(
        0.03, sH["spread"], 60.0, "H30269",
        pct_below_high=sH["pct_below_high"], pb_percentile=sH["pb"],
    ) is True
    assert is_buy_signal(
        0.03, sH["spread"], 60.1, "H30269",
        pct_below_high=sH["pct_below_high"], pb_percentile=sH["pb"],
    ) is False
    rh = _eval("H30269", sH["spread"], 60.1, pct_below_high=sH["pct_below_high"], pb_percentile=sH["pb"])
    assert "≤60%" in next(c for c in rh["criteria"] if c["name"] == "PE分位")["detail"]
