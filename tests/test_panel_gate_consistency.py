"""面板/导出 cfg 与 describe_* 闸门单一真源一致。"""

import json
import pathlib
import re

import pandas as pd
import pytest

from backtest_trade_signals import _format_config_snapshot, _threshold_fragment
from config import (
    describe_dividend_b_gate,
    format_dividend_gate_pct,
    get_cn_broad_signal_config,
)
from core import build_dividend_signal_eval
from dividend_data import is_buy_signal
from export_advice_sqlite import _config_payload


DIVIDEND_CODES = ("H30269",)


def test_config_payload_dividend_gates_match_describe():
    cfg = _config_payload()["dividend"]
    for code in DIVIDEND_CODES:
        gate = describe_dividend_b_gate(code)
        assert gate["mode"] == "B"
        row = cfg[code]
        assert "spread_floor" not in row and "pe_ceil" not in row
        assert row["pb_ceil"] == gate["pb_ceil"]
        assert row["pct_below_high_floor"] == gate["pct_below_high_floor"]


def test_h30269_gate_thresholds():
    assert describe_dividend_b_gate("H30269")["pb_ceil"] == 60.0
    assert describe_dividend_b_gate("H30269")["pct_below_high_floor"] == 0.10


def test_cn_broad_configs_export_numeric():
    cfg = _config_payload()["cn_broad"]
    for code in ("000688", "399330"):
        assert code in cfg
        py_cfg = get_cn_broad_signal_config(code)
        for key, val in cfg[code].items():
            if key == "addon_ladder":
                continue
            assert py_cfg.get(key) == val


def test_markdown_threshold_snapshot_uses_live_criteria():
    """报告阈值表直接取回测 criteria，不含旧字段的过时阈值。"""
    conds = [
        {"name": "PB分位(日频)", "detail": "45.5%（需≤60%）"},
        {"name": "近252日回撤", "detail": "2.1%（需≥10%）"},
    ]
    table = pd.DataFrame({
        "date": ["2026-12-23"],
        "cond_json": [json.dumps(conds, ensure_ascii=False)],
    })
    lines = _format_config_snapshot([{"code": "H30269", "name": "中证红利低波动", "table": table}])
    md = "\n".join(lines)
    assert "需≤60%" in md and "需≥10%" in md
    assert "Fwd PE≤87%" not in md and "≥64%" not in md


@pytest.mark.parametrize("code", DIVIDEND_CODES)
def test_panel_and_daily_b_criteria_share_single_source(code):
    """左上角 basis 与逐日 cond_by_date 共用 B 闸构造：名称、读数、阈值、通过态逐条一致。"""
    from backtest_buy_signals import _criteria_to_rows, _dividend_daily_criteria

    snap = {
        "pb_percentile": 90.3,
        "pct_below_high": 0.025,
    }
    buy_eval = {
        **snap,
        "is_buy": is_buy_signal(
            code,
            pct_below_high=0.025, pb_percentile=90.3,
        ),
    }
    panel_criteria = build_dividend_signal_eval(code, buy_eval)["criteria"]
    daily_criteria = _dividend_daily_criteria(None, code, snap)
    assert _criteria_to_rows(panel_criteria) == _criteria_to_rows(daily_criteria)
    assert [r["name"] for r in _criteria_to_rows(daily_criteria)] == [
        "PB分位(日频)", "近252日回撤",
    ]
    gate = describe_dividend_b_gate(code)
    assert format_dividend_gate_pct(gate["pct_below_high_floor"]) in _criteria_to_rows(daily_criteria)[-1]["detail"]


def test_drawdown_gate_pct_label_not_rounded_to_integer(monkeypatch):
    """默认 10% 显示为整数；非整数覆盖（如 0.105）不得以整数显示，避免卡片与弹窗不一致。"""
    assert describe_dividend_b_gate("H30269")["pct_below_high_floor"] == 0.10
    assert format_dividend_gate_pct(0.10) == "10%"
    import config.dividend as cd

    monkeypatch.setitem(cd.DIVIDEND_B_MIN_PCT_BELOW_HIGH_OVERRIDES, "H30269", 0.105)
    assert describe_dividend_b_gate("H30269")["pct_below_high_floor"] == 0.105
    assert format_dividend_gate_pct(describe_dividend_b_gate("H30269")["pct_below_high_floor"]) == "10.5%"
    monkeypatch.undo()
    assert describe_dividend_b_gate("H30269")["pct_below_high_floor"] == 0.10


def test_threshold_fragment_strips_live_reading():
    assert _threshold_fragment("95.6%（需≤60%）") == "需≤60%"


def test_inline_payload_has_no_chain_low_exempt():
    """买入链内低点涨幅豁免已全指数移除；上次连续买入最高点豁免保留。"""
    from export_advice_sqlite import build_inline_payload
    from export_advice_sqlite import _recompute_meta

    payload = build_inline_payload()
    assert "BUY_LOW_DROP_EXEMPT_MAX_PCT" not in payload["config"]
    assert "chain_exempt_codes" not in payload["config"]
    for card in payload["basis"].values():
        panel = card.get("panelIndicators") or []
        assert all(p.get("id") != "chain_low_exempt" for p in panel)
        assert any(p.get("id") == "chain_high_exempt" for p in panel)
    old_meta = _recompute_meta(
        {"snapshot": {"close": 1000.0, "lookback_low_price": 900.0}},
        {"name": "买入链内低点涨幅"},
    )
    assert old_meta["kind"] != "chain_exempt"
    assert old_meta.get("on_chain") is None
    assert _threshold_fragment("1.52（需≤1.7，增速 16.6%）") == "需≤1.7"
    assert _threshold_fragment(
        "收盘 1,312.46（近120日低 1,151.28，买入需≤1,312.46，=低点×1.14，较该低点涨幅≤14%）"
    ) == "买入需≤1,312.46，=低点×1.14，较该低点涨幅≤14%"


def test_generated_html_hover_matches_basis_all_indices():
    """回测 HTML 中 7 指数末日悬停条件与左上角 basis 严格一致。"""
    html = pathlib.Path("output/backtest/trade_inception_present.html")
    if not html.exists():
        pytest.skip("回测 HTML 未生成")
    text = html.read_text(encoding="utf-8")
    inline = json.loads(re.search(r"window\.__ADVICE_INLINE__=(\{.*?\});</script>", text, re.S).group(1))
    by_date = json.loads(re.search(r"const ADVICE_BY_DATE = (\{.*?\});\s*\n", text, re.S).group(1))
    assert set(by_date) == set(inline["basis"])

    def as_line(c):
        return ("✓" if c["passed"] else "✗") + " " + c["name"] + "  " + str(c.get("detail") or "")

    for code, dates in by_date.items():
        last_date = sorted(dates)[-1]
        basis = inline["basis"][code].get("conditions") or []
        basis_names = {c["name"] for c in basis}
        hover = [as_line(c) for c in (dates[last_date].get("conditions") or []) if c["name"] in basis_names]
        assert hover == [as_line(c) for c in basis], f"{code} {last_date} 悬停与建议卡必须逐行严格一致"


def _sell_panel_gate_names(card):
    return {
        str(p.get("name") or "").strip()
        for p in (card.get("panelSellIndicators") or [])
        if p.get("role") == "gate" and p.get("name")
    }


def test_inline_sell_panel_names_subset_of_sell_conditions():
    from backtest_html import project_sell_display_rows
    from config import get_cn_broad_signal_config
    from backtest_html import panel_sell_indicators_merged, _template_sell_conditions_for_section
    from export_advice_sqlite import _condition_payload

    code = "000688"
    section = {
        "code": code,
        "snapshot": {
            "pe_percentile": 72.0,
            "pe_confirm_streak": 1,
            "ret20": 0.05,
            "ma20": 1000.0,
            "dd60": -0.03,
            "close": 980.0,
        },
    }
    sell_rows = [
        _condition_payload(section, c)
        for c in (_template_sell_conditions_for_section(section) or [])
    ]
    cfg = dict(get_cn_broad_signal_config(code))
    panel = panel_sell_indicators_merged(code, cfg, sell_rows)
    card = {"sellConditions": sell_rows, "panelSellIndicators": panel}
    payload = {"basis": {code: card}}
    for code, card in payload["basis"].items():
        sell_rows = card.get("sellConditions") or []
        panel = card.get("panelSellIndicators") or []
        gate_names = _sell_panel_gate_names(card)
        if not gate_names:
            continue
        sell_names = {str(c.get("name") or "").strip() for c in sell_rows}
        for g in gate_names:
            assert g in sell_names or any(
                g.startswith("自身PE分位") and "自身PE分位" in n for n in sell_names
            ), f"{code} panel gate {g!r} 无对应 sellConditions 行"
        projected = project_sell_display_rows(sell_rows, panel)
        assert [c["name"] for c in projected] == [
            p["name"] for p in panel if p.get("role") == "gate"
        ], f"{code} 投影顺序须与 panel gate 一致"


def test_generated_html_last_day_sell_card_matches_panel_and_hover():
    """末日卖出侧：basis 投影与悬停 sellMetrics 与 panelSellIndicators gate 逐行一致。"""
    from backtest_html import project_sell_display_rows

    html = pathlib.Path("output/backtest/trade_inception_present.html")
    if not html.exists():
        pytest.skip("回测 HTML 未生成")
    text = html.read_text(encoding="utf-8")
    inline = json.loads(re.search(r"window\.__ADVICE_INLINE__=(\{.*?\});</script>", text, re.S).group(1))
    by_date = json.loads(re.search(r"const ADVICE_BY_DATE = (\{.*?\});\s*\n", text, re.S).group(1))

    def as_line(c):
        return ("✓" if c["passed"] else "✗") + " " + c["name"] + "  " + str(c.get("detail") or "")

    for code, dates in by_date.items():
        basis_card = inline["basis"].get(code) or {}
        panel = basis_card.get("panelSellIndicators") or []
        gate_names = _sell_panel_gate_names(basis_card)
        if not gate_names:
            continue
        last_date = sorted(dates)[-1]
        expected = project_sell_display_rows(
            basis_card.get("sellConditions") or [], panel
        )
        expected_lines = [as_line(c) for c in expected]
        day = dates[last_date]
        sell_hover = [as_line(c) for c in (day.get("sellMetrics") or [])]
        if day.get("isSell") and sell_hover:
            assert sell_hover == expected_lines, f"{code} {last_date} 卖出悬停"
