"""面板/导出 cfg 与 describe_* 闸门单一真源一致。"""

import json

import pandas as pd

from backtest_trade_signals import _format_config_snapshot, _threshold_fragment
from config import describe_dividend_b_gate, get_cn_broad_signal_config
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
    assert describe_dividend_b_gate("H30269")["pct_below_high_floor"] == 0.126


def test_dividend_spread_floor_unified_30():
    for code in DIVIDEND_CODES:
        assert describe_dividend_b_gate(code)["spread_floor"] == 30.0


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
        {"name": "近252日回撤", "detail": "2.1%（需≥12.6%）"},
    ]
    table = pd.DataFrame({
        "date": ["2026-12-23"],
        "cond_json": [json.dumps(conds, ensure_ascii=False)],
    })
    lines = _format_config_snapshot([{"code": "H30269", "name": "中证红利低波动", "table": table}])
    md = "\n".join(lines)
    assert "需≥30%" in md and "需≤60%" in md and "需≥12.6%" in md
    assert "Fwd PE≤87%" not in md and "≥64%" not in md


def test_threshold_fragment_strips_live_reading():
    assert _threshold_fragment("95.6%（需≤60%）") == "需≤60%"
    assert _threshold_fragment("1.52（需≤1.7，增速 16.6%）") == "需≤1.7"
    assert _threshold_fragment(
        "收盘 1,246.21（近120日低 1,151.28，买入需≤1,277.92，=低点×1.11，较该低点涨幅≤11%）"
    ) == "买入需≤1,277.92，=低点×1.11，较该低点涨幅≤11%"
