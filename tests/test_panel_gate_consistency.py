"""面板/导出 cfg 与 describe_* 闸门单一真源一致。"""

import json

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


DIVIDEND_CODES = ("H30269", "000922")


def test_config_payload_dividend_gates_match_describe():
    cfg = _config_payload()["dividend"]
    for code in DIVIDEND_CODES:
        gate = describe_dividend_b_gate(code)
        assert gate["mode"] == "B"
        row = cfg[code]
        assert row["spread_floor"] == gate["spread_floor"]
        assert row["pe_ceil"] == gate["pe_ceil"]
        assert row["pb_ceil"] == gate["pb_ceil"]
        assert row["pct_below_high_floor"] == gate["pct_below_high_floor"]


def test_h30269_pe_ceil_60():
    assert describe_dividend_b_gate("H30269")["pe_ceil"] == 60.0
    assert describe_dividend_b_gate("H30269")["spread_floor"] == 30.0
    assert describe_dividend_b_gate("H30269")["pct_below_high_floor"] == 0.10


def test_dividend_spread_floor_per_index():
    assert describe_dividend_b_gate("H30269")["spread_floor"] == 30.0
    assert describe_dividend_b_gate("000922")["spread_floor"] == 95.0
    assert describe_dividend_b_gate("000922")["pe_ceil"] == 25.0
    assert describe_dividend_b_gate("000922")["pb_ceil"] == 40.0
    assert describe_dividend_b_gate("000922")["pct_below_high_floor"] == 0.20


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
        {"name": "股债利差分位", "detail": "20.5%（需≥30%）"},
        {"name": "PE分位", "detail": "95.6%（需≤60%）"},
        {"name": "近252日回撤", "detail": "2.1%（需≥10%）"},
    ]
    table = pd.DataFrame({
        "date": ["2026-12-23"],
        "cond_json": [json.dumps(conds, ensure_ascii=False)],
    })
    lines = _format_config_snapshot([{"code": "H30269", "name": "中证红利低波动", "table": table}])
    md = "\n".join(lines)
    assert "需≥30%" in md and "需≤60%" in md and "需≥10%" in md
    assert "Fwd PE≤87%" not in md and "≥64%" not in md


@pytest.mark.parametrize("code", DIVIDEND_CODES)
def test_panel_and_daily_b_criteria_share_single_source(code):
    """左上角 basis 与逐日 cond_by_date 共用 B 闸构造：名称、读数、阈值、通过态逐条一致。"""
    from backtest_buy_signals import _criteria_to_rows, _dividend_daily_criteria

    snap = {
        "spread_percentile": 31.5,
        "pe_percentile": 91.0,
        "pb_percentile": 90.3,
        "pct_below_high": 0.025,
    }
    buy_eval = {
        **snap,
        "is_buy": is_buy_signal(
            0.03, 31.5, 91.0, code,
            pct_below_high=0.025, pb_percentile=90.3,
        ),
    }
    panel_criteria = build_dividend_signal_eval(code, buy_eval, 0.03, 31.5, 91.0)["criteria"]
    daily_criteria = _dividend_daily_criteria(None, code, snap)
    assert _criteria_to_rows(panel_criteria) == _criteria_to_rows(daily_criteria)
    assert [r["name"] for r in _criteria_to_rows(daily_criteria)] == [
        "股债利差分位", "PE分位", "PB分位", "近252日回撤",
    ]
    gate = describe_dividend_b_gate(code)
    assert format_dividend_gate_pct(gate["pct_below_high_floor"]) in _criteria_to_rows(daily_criteria)[-1]["detail"]


def test_drawdown_gate_pct_label_not_rounded_to_integer(monkeypatch):
    """默认 10% 显示为整数；非整数覆盖（如 0.105）不得以整数显示，避免卡片与弹窗不一致。"""
    assert describe_dividend_b_gate("H30269")["pct_below_high_floor"] == 0.10
    assert format_dividend_gate_pct(0.10) == "10%"
    assert describe_dividend_b_gate("000922")["pct_below_high_floor"] == 0.20
    assert format_dividend_gate_pct(0.20) == "20%"
    import config.dividend as cd

    monkeypatch.setitem(cd.DIVIDEND_B_MIN_PCT_BELOW_HIGH_OVERRIDES, "H30269", 0.105)
    assert describe_dividend_b_gate("H30269")["pct_below_high_floor"] == 0.105
    assert format_dividend_gate_pct(describe_dividend_b_gate("H30269")["pct_below_high_floor"]) == "10.5%"
    monkeypatch.undo()
    assert describe_dividend_b_gate("H30269")["pct_below_high_floor"] == 0.10


def test_threshold_fragment_strips_live_reading():
    assert _threshold_fragment("95.6%（需≤60%）") == "需≤60%"
    assert _threshold_fragment("1.52（需≤1.7，增速 16.6%）") == "需≤1.7"
    assert _threshold_fragment(
        "收盘 1,312.46（近120日低 1,151.28，买入需≤1,312.46，=低点×1.14，较该低点涨幅≤14%）"
    ) == "买入需≤1,312.46，=低点×1.14，较该低点涨幅≤14%"
