"""面板/导出 cfg 与 describe_* 闸门单一真源一致。"""

import json
import pathlib
import re
import sys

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
        assert row["spread_floor"] == gate["spread_floor"]
        assert row["pe_ceil"] == gate["pe_ceil"]
        assert row["pb_ceil"] == gate["pb_ceil"]
        assert row["pct_below_high_floor"] == gate["pct_below_high_floor"]


def test_h30269_pe_ceil_80():
    assert describe_dividend_b_gate("H30269")["pe_ceil"] == 80.0
    assert describe_dividend_b_gate("H30269")["spread_floor"] == 30.0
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
        {"name": "股债利差分位(日频)", "detail": "20.5%（需≥30%）"},
        {"name": "PE分位(日频)", "detail": "95.6%（需≤60%）"},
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
        "股债利差分位(日频)", "PE分位(日频)", "PB分位(日频)", "近252日回撤",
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


CHAIN_EXEMPT_FIXTURE = "tests/fixtures/chain_exempt_advice_consistency.json"


def _chain_exempt_fixture_payload():
    """按与生产同一链路重建悬停逐日条件与左上角 basis 条件。"""
    import config
    from backtest_html import build_advice_by_date
    from export_advice_sqlite import _condition_payload
    from price_position import make_chain_low_exempt_criterion

    date = "2026-12-29"
    pe = {
        "name": "PE分位(日频)", "passed": True, "detail": "20.0%（需≤80%）",
        "indicator_id": "pe_percentile",
    }
    specs = [
        ("on_chain_pass", "399006", 2194.403, {"pct_above_low_since_buy": 0.002, "lookback_low_price": 2183.584}, 0.1),
        ("on_chain_fail", "000688", 1151.28, {"pct_above_low_since_buy": 0.155, "lookback_low_price": 1100.0}, 0.1),
        ("off_chain", "000852", 1151.28, {"lookback_low_price": 1100.0}, 0.1),
        ("custom_threshold", "399330", 2194.403, {"pct_above_low_since_buy": 0.102, "lookback_low_price": 2183.584}, 0.105),
    ]
    cases = []
    for label, code, close, extra, limit in specs:
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(config, "BUY_LOW_DROP_EXEMPT_MAX_PCT", limit)
            mp.setattr(sys.modules["config"], "BUY_LOW_DROP_EXEMPT_MAX_PCT", limit)
            snap = {"code": code, "close": close, "low_lookback_days": 90, **extra}
            chain = make_chain_low_exempt_criterion(snap, index_code=code)
            conds = [pe, chain]
            section = {"code": code, "snapshot": snap}
            basis = {
                "code": code, "name": code, "baseClose": close,
                "conditions": [_condition_payload(section, c) for c in conds],
                "buyConditions": [],
            }
            chart = {code: {
                "dates": [date], "closes": [close], "buys": [False], "sells": [False],
                "cond_by_date": {date: conds},
            }}
            hover = build_advice_by_date(chart, basis)[code][date]["conditions"]
            cases.append({
                "label": label, "code": code, "date": date, "close": close,
                "thresholdPct": limit * 100, "basis": basis, "hoverRows": hover,
            })
    return {"config": _config_payload(), "cases": cases}


def test_chain_exempt_hover_and_card_rows_strictly_consistent():
    """悬停弹窗逐日条件与左上角卡片重算基准严格一致（上链/未上链/自定义阈值）。"""
    fixture = json.loads(pathlib.Path(CHAIN_EXEMPT_FIXTURE).read_text(encoding="utf-8"))
    generated = _chain_exempt_fixture_payload()
    assert generated["cases"] == fixture["cases"]
    for case in fixture["cases"]:
        cond = case["basis"]["conditions"][-1]
        assert cond["indicator_id"] == "chain_low_exempt"
        rc = cond["recompute"]
        assert rc["kind"] == "chain_exempt"
        assert rc["threshold"] == case["thresholdPct"]
        assert rc["on_chain"] is (case["label"] != "off_chain")
        # 未上链时不得下发滚动低点，避免前端重算伪造「近N日低」读数
        if not rc["on_chain"]:
            assert rc["low"] is None
        assert case["hoverRows"][-1]["detail"] in ("0.2%（需≤10%）", "15.5%（需≤10%）", "—（需≤10%；未在买入链）", "10.2%（需≤10.5%）")


def test_chain_exempt_recompute_meta_by_display_name_without_id():
    """旧条目缺 indicator_id 时按展示名仍分流为 chain_exempt，不被滚动低点分支吞掉。"""
    from export_advice_sqlite import _recompute_meta
    from indicator_registry import display_name

    meta = _recompute_meta(
        {"snapshot": {"close": 1000.0, "lookback_low_price": 900.0}},
        {"name": display_name("chain_low_exempt")},
    )
    assert meta["kind"] == "chain_exempt"
    assert meta["on_chain"] is False
    assert meta["low"] is None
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
