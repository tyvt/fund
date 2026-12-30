"""H30269 B 闸门（PB分位 + 近252日回撤）单测。"""

import pytest

from config import describe_dividend_b_gate, format_dividend_gate_pct
from core import build_dividend_signal_eval
from dividend_data import build_dividend_b_criteria, is_buy_signal, is_buy_signal_row


DIVIDEND_CODES = ("H30269",)


def _gate_ok_inputs(code):
    """当前默认可买入样例（pb 分位 + 回撤）。"""
    gate = describe_dividend_b_gate(code)
    floor = gate["pct_below_high_floor"]
    return {
        "pb": min(gate["pb_ceil"] - 1.0, gate["pb_ceil"]),
        "pct_below_high": max(floor + 0.05, floor),
    }


def test_b_gate_buy_normal():
    """PB 分位未越界 + 价格回撤达标 -> 买入。"""
    for code in DIVIDEND_CODES:
        s = _gate_ok_inputs(code)
        assert (
            is_buy_signal(
                code,
                pct_below_high=s["pct_below_high"],
                pb_percentile=s["pb"],
            )
            is True
        )


def test_spread_and_pe_percentile_have_no_effect():
    """股债利差分位/PE 分位（含极端值、NaN）不影响 H30269 买入判定与面板结论。"""
    s = _gate_ok_inputs("H30269")
    base_buy = is_buy_signal(
        "H30269", pct_below_high=s["pct_below_high"], pb_percentile=s["pb"]
    )
    for sp, pe in ((0.0, 100.0), (100.0, 0.0), (float("nan"), float("nan"))):
        r = build_dividend_signal_eval(
            "H30269",
            {
                "is_buy": base_buy,
                "pct_below_high": s["pct_below_high"],
                "pb_percentile": s["pb"],
                "spread_percentile": sp,
                "pe_percentile": pe,
            },
        )
        assert r["is_buy"] is base_buy
        assert "股债利差分位" not in r["summary"]
        assert "PE分位" not in r["summary"]
    # row 中残留历史列也不参与判定
    assert is_buy_signal_row(
        {
            "pct_below_high": s["pct_below_high"],
            "pb_percentile": s["pb"],
            "spread_percentile": 0.0,
            "pe_percentile": 100.0,
        },
        "H30269",
    ) is base_buy


@pytest.mark.parametrize("code", DIVIDEND_CODES)
def test_b_gate_nan_and_none_boundaries(code):
    """PB 分位 NaN/None 视为不触发；价格回撤 NaN/None 停投。"""
    s = _gate_ok_inputs(code)
    assert is_buy_signal(code, pct_below_high=s["pct_below_high"], pb_percentile=float("nan")) is True
    assert is_buy_signal(code, pct_below_high=s["pct_below_high"], pb_percentile=None) is True
    assert is_buy_signal(code, pct_below_high=float("nan"), pb_percentile=s["pb"]) is False
    assert is_buy_signal(code, pct_below_high=None, pb_percentile=s["pb"]) is False


def test_chain_high_exempt_and_non_dividend():
    """连续买入高点豁免直接放行；非 B 白名单指数一律不买。"""
    assert is_buy_signal("H30269", pct_below_high=None, chain_high_exempt=True) is True
    assert is_buy_signal("000688", pct_below_high=0.30, pb_percentile=1.0) is False
    assert is_buy_signal_row({"pct_below_high": 0.30, "pb_percentile": 1.0}, "000688") is False


# --- 面板 criteria ↔ 生产闸门严格对齐 ---


def _eval(code, pct_below_high=None, is_buy=None, pb_percentile=None):
    """构造 build_dividend_signal_eval 所需的 buy_eval 并求值。"""
    if is_buy is None:
        is_buy = is_buy_signal(
            code, pct_below_high=pct_below_high, pb_percentile=pb_percentile
        )
    buy_eval = {
        "is_buy": is_buy,
        "pct_below_high": pct_below_high,
        "pb_percentile": pb_percentile,
    }
    return build_dividend_signal_eval(code, buy_eval)


def _names(result):
    return [c["name"] for c in result["criteria"]]


@pytest.mark.parametrize("code", DIVIDEND_CODES)
def test_panel_b_criteria_names_and_constants(code):
    """B 模式面板仅两条口径：PB分位(日频)/近252日回撤。"""
    gate = describe_dividend_b_gate(code)
    assert gate["mode"] == "B"
    assert "spread_floor" not in gate and "pe_ceil" not in gate
    s = _gate_ok_inputs(code)
    result = _eval(code, pct_below_high=s["pct_below_high"], pb_percentile=s["pb"])
    assert _names(result) == ["PB分位(日频)", "近252日回撤"]
    joined = " ".join(c["detail"] for c in result["criteria"])
    assert "股债利差分位" not in joined
    assert "PE分位" not in joined
    assert f"≤{gate['pb_ceil']:.0f}%" in joined
    assert f"≥{format_dividend_gate_pct(gate['pct_below_high_floor'])}" in joined


@pytest.mark.parametrize("code", DIVIDEND_CODES)
@pytest.mark.parametrize(
    "pb_case,dd_case",
    [
        ("ok", "ok"),
        ("high_pb", "ok"),
        ("ok", "low_dd"),
        ("nan_pb", "ok"),
        ("ok", "nan_dd"),
    ],
)
def test_panel_criteria_pass_matches_is_buy(code, pb_case, dd_case):
    """criteria 的 pass/fail 与 is_buy_signal 对同一组输入严格一致。"""
    s = _gate_ok_inputs(code)
    gate = describe_dividend_b_gate(code)
    pb = s["pb"]
    dd = s["pct_below_high"]
    if pb_case == "high_pb":
        pb = gate["pb_ceil"] + 0.1
    elif pb_case == "nan_pb":
        pb = float("nan")
    if dd_case == "low_dd":
        dd = gate["pct_below_high_floor"] - 0.01
    elif dd_case == "nan_dd":
        dd = float("nan")
    is_buy = is_buy_signal(code, pct_below_high=dd, pb_percentile=pb)
    result = _eval(code, pct_below_high=dd, pb_percentile=pb, is_buy=is_buy)
    assert result["is_buy"] is is_buy
    relevant = [c for c in result["criteria"] if c["applicable"]]
    if dd_case == "nan_dd":
        # 回撤 NaN 视为不适用（applicable=False）且生产判定停投
        price_item = next(c for c in result["criteria"] if c["name"] == "近252日回撤")
        assert price_item["applicable"] is False
        assert is_buy is False
    else:
        assert all(c["passed"] for c in relevant) is is_buy


def test_pb_ceil_gate_and_panel_consistency():
    """PB 分位上限纳入判定与面板；NaN 不触发，超限进入未达标项。"""
    for code in DIVIDEND_CODES:
        pb_ceil = describe_dividend_b_gate(code)["pb_ceil"]
        s = _gate_ok_inputs(code)
        assert is_buy_signal(code, pct_below_high=s["pct_below_high"], pb_percentile=pb_ceil) is True
        assert is_buy_signal(code, pct_below_high=s["pct_below_high"], pb_percentile=pb_ceil + 0.1) is False
        assert is_buy_signal(code, pct_below_high=s["pct_below_high"], pb_percentile=None) is True
        assert is_buy_signal(code, pct_below_high=s["pct_below_high"], pb_percentile=float("nan")) is True
        r = _eval(code, pct_below_high=s["pct_below_high"], pb_percentile=pb_ceil + 0.1)
        assert r["is_buy"] is False
        pb_item = next(c for c in r["criteria"] if c["name"] == "PB分位(日频)")
        assert pb_item["passed"] is False
        assert f"≤{pb_ceil:.0f}%" in pb_item["detail"]
        assert "PB分位" in r["summary"]
    assert describe_dividend_b_gate(None) == {"mode": "veto"}


def test_non_b_criteria_empty():
    """非白名单指数不产出 B criteria。"""
    assert build_dividend_b_criteria("000688", 10.0, 0.2) == []
    result = _eval("000688", pct_below_high=0.2, pb_percentile=10.0)
    assert result["criteria"] == []
    assert result["is_buy"] is False


# --- 价格位置闸门（回撤下限默认 10%，可用 env 覆盖）---


@pytest.mark.parametrize("code", DIVIDEND_CODES)
def test_price_gate_stop_below_floor(code):
    """回撤不足各自闸门下限即停投。"""
    s = _gate_ok_inputs(code)
    floor = describe_dividend_b_gate(code)["pct_below_high_floor"]
    assert is_buy_signal(
        code,
        pct_below_high=round(floor - 0.001, 6), pb_percentile=s["pb"],
    ) is False
    assert is_buy_signal(
        code,
        pct_below_high=0.0, pb_percentile=s["pb"],
    ) is False


@pytest.mark.parametrize("code", DIVIDEND_CODES)
def test_price_gate_buy_at_and_above_floor(code):
    """回撤恰好等于各自下限及更深放行。"""
    s = _gate_ok_inputs(code)
    floor = describe_dividend_b_gate(code)["pct_below_high_floor"]
    assert is_buy_signal(
        code,
        pct_below_high=floor, pb_percentile=s["pb"],
    ) is True
    assert is_buy_signal(
        code,
        pct_below_high=max(floor + 0.05, floor), pb_percentile=s["pb"],
    ) is True


def test_price_gate_missing_field_stops():
    """未提供 pct_below_high（None）视为停投，避免无价格数据时误买。"""
    for code in DIVIDEND_CODES:
        assert is_buy_signal(code) is False


def test_price_gate_config_single_source():
    """describe 暴露分指数闸门；未知/None 回退 veto。"""
    from config import DIVIDEND_B_BUY_MIN_PCT_BELOW_HIGH

    assert DIVIDEND_B_BUY_MIN_PCT_BELOW_HIGH == 0.10
    assert describe_dividend_b_gate("H30269")["pct_below_high_floor"] == 0.10
    assert describe_dividend_b_gate("H30269")["pb_ceil"] == 60.0
    assert describe_dividend_b_gate(None) == {"mode": "veto"}
    assert describe_dividend_b_gate("000922") == {"mode": "veto"}
    assert describe_dividend_b_gate("000688") == {"mode": "veto"}


def test_price_gate_panel_criterion_and_failed_summary():
    """面板价格回撤条目与 is_buy 一致，停投时进入未达标项。"""
    result = _eval("H30269", pct_below_high=0.05)
    assert result["is_buy"] is False
    price_item = next(c for c in result["criteria"] if c["name"] == "近252日回撤")
    assert price_item["passed"] is False
    assert "近252日回撤" in result["summary"]


def test_h30269_price_floor_boundary_and_panel_text():
    """H30269 回撤闸门 10%：0.099 停投、0.10 放行；面板文案「需≥10%」。"""
    floor = describe_dividend_b_gate("H30269")["pct_below_high_floor"]
    assert floor == 0.10
    assert is_buy_signal("H30269", pct_below_high=floor - 1e-9) is False
    assert is_buy_signal("H30269", pct_below_high=floor) is True
    below = _eval("H30269", pct_below_high=0.099)
    price_item = next(c for c in below["criteria"] if c["name"] == "近252日回撤")
    assert price_item["passed"] is False
    assert "需≥10%" in price_item["detail"]
    at_floor = _eval("H30269", pct_below_high=0.10)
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

    monkeypatch.setenv("DIVIDEND_H30269_B_BUY_MIN_PCT_BELOW_HIGH", raw)
    assert _env_ratio_or(("DIVIDEND_H30269_B_BUY_MIN_PCT_BELOW_HIGH",), 0.10) == 0.10


def test_env_ratio_or_valid_value(monkeypatch):
    from config.dividend import _env_ratio_or

    monkeypatch.setenv("DIVIDEND_H30269_B_BUY_MIN_PCT_BELOW_HIGH", "0.2")
    assert _env_ratio_or(("DIVIDEND_H30269_B_BUY_MIN_PCT_BELOW_HIGH",), 0.10) == 0.2


def test_h30269_env_price_floor_override_valid_and_invalid(monkeypatch):
    """H30269 回撤下限 env：合法值 0.11 生效，非法/越界/NaN 回退默认 0.10。"""
    from config.dividend import _env_ratio_or

    name = "DIVIDEND_H30269_B_BUY_MIN_PCT_BELOW_HIGH"
    monkeypatch.setenv(name, "0.11")
    assert _env_ratio_or((name,), 0.10) == 0.11
    for raw in ("abc", "0", "-0.1", "1.5", "nan", "inf", ""):
        monkeypatch.setenv(name, raw)
        assert _env_ratio_or((name,), 0.10) == 0.10

