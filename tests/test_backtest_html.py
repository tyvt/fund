"""backtest_html 当日建议区块与刷新逻辑单测。"""

import calendar
import json
import os
import pathlib
import re
import shutil
import subprocess
from datetime import datetime, timezone

import pandas as pd
import pytest

from backtest_html import (
    ADVICE_ENGINE_END,
    ADVICE_ENGINE_START,
    DAILY_ADVICE_END,
    DAILY_ADVICE_START,
    _advice_change_and_amount,
    _panel_sell_indicators_from_cfg,
    panel_sell_indicators_merged,
    _parse_conditions,
    _resolve_cn_broad_sell_mode,
    _sell_metrics_from_conditions,
    _sell_panel_cfg_keys_for_mode,
    _table_to_series,
    _write_block,
    build_advice_by_code,
    build_advice_by_date,
    render_backtest_html,
    render_daily_advice_block,
)


def test_panel_sell_indicators_trailing_excludes_momentum_pe_rows():
    from config import get_cn_broad_signal_config

    code = "000852"
    cfg = dict(get_cn_broad_signal_config(code))
    cfg["DUAL_PE_CLEAR_SELL_PCT"] = 95.0
    assert _resolve_cn_broad_sell_mode(code, cfg) == "trailing"
    names = [x["name"] for x in _panel_sell_indicators_from_cfg(code, cfg)]
    assert "减仓PE分位" not in names
    assert "清仓PE分位" not in names
    assert "高位确认天数" not in names
    assert "双PE清仓线" not in names
    assert names == ["自买入峰值回撤", "浮盈", "持有天数"]


def test_panel_sell_indicators_momentum_includes_weak_and_trail_rows(monkeypatch):
    monkeypatch.setattr(
        "config.DUAL_PE_CLEAR_SELL_ENABLED",
        False,
        raising=False,
    )
    from config import get_cn_broad_signal_config

    code = "000688"
    cfg = dict(get_cn_broad_signal_config(code))
    cfg["DUAL_PE_CLEAR_SELL_PCT"] = 90.0
    sell_mode = _resolve_cn_broad_sell_mode(code, cfg)
    assert sell_mode == "momentum", sell_mode
    names = [x["name"] for x in _panel_sell_indicators_from_cfg(code, cfg)]
    assert "自身PE分位(日频)·估值高位线" in names
    assert "PE高位连续确认" in names
    assert "路径A·20日收益" in names
    assert "自身PE分位(日频)·高档清仓线" not in names
    assert "自买入峰值回撤" not in names
    assert "路径B·60日回撤" not in names
    merged = panel_sell_indicators_merged(
        code,
        cfg,
        [{"name": "转弱判定规则", "detail": "路径A或路径B", "passed": False}],
    )
    assert all(x.get("role") != "info" for x in merged)
    assert not any(x.get("name") == "转弱判定规则" for x in merged)


def test_sell_panel_cfg_keys_for_mode_pe_clear_only_dual_pe():
    assert _sell_panel_cfg_keys_for_mode("pe_clear") == frozenset({"DUAL_PE_CLEAR_SELL_PCT"})
    assert _sell_panel_cfg_keys_for_mode("extreme") == frozenset()


def test_build_advice_by_code_parses_realtime():
    section = {
        "code": "399006",
        "name": "创业板指",
        "signal_short": "买入",
        "text": "\n实时 2,292.20 -1.20% 093000",
    }
    by = build_advice_by_code([section])
    assert "399006" in by
    assert by["399006"]["signal"] == "买入"
    assert by["399006"]["tencentSymbol"] == "sz399006"
    assert by["399006"]["amount"] == 56


def test_build_advice_by_code_structured_criteria_keeps_price_pullback():
    """结构化 criteria 保留 B 闸「价格回撤」项，顶栏 signal 恒等 signal_short。"""
    section = {
        "code": "H30269",
        "name": "中证红利低波动",
        "signal_short": "观望",
        "text": "H30269\n✓ 利差分位: 35%（需≥30%）\n✓ PE 分位: 25%（需≤60%）",
        "criteria": [
            {"name": "利差分位", "passed": True, "detail": "35%（需≥30%）", "applicable": True},
            {"name": "PE 分位", "passed": True, "detail": "25%（需≤60%）", "applicable": True},
            {"name": "价格回撤", "passed": False, "detail": "5.0%（需≥10%）", "applicable": True},
            {"name": "不适用项", "passed": False, "detail": "—", "applicable": False},
        ],
    }
    by = build_advice_by_code([section])
    card = by["H30269"]
    assert card["signal"] == "观望"  # 顶栏恒用 Python 权威信号
    names = [c["name"] for c in card["conditions"]]
    assert "价格回撤" in names  # 文本被 strip 的项由结构化 criteria 补回
    assert "不适用项" not in names  # applicable=false 不当失败、不漏展示
    pullback = next(c for c in card["conditions"] if c["name"] == "价格回撤")
    assert pullback["passed"] is False


def test_build_advice_by_code_criteria_flattens_display_rows():
    """结构化 criteria 的 display_rows 展平为多条条件，与 append_signal_block 一致。"""
    section = {
        "code": "NDX",
        "name": "纳斯达克100",
        "signal_short": "买入",
        "text": "",
        "criteria": [{
            "name": "趋势熔断", "passed": True, "detail": "距高点 -8%", "applicable": True,
            "display_rows": [
                ("近252高点回撤", "-8%", True),
                ("收盘低于买入上限", "是", True),
            ],
        }],
    }
    names = [c["name"] for c in build_advice_by_code([section])["NDX"]["conditions"]]
    assert names == ["近252高点回撤", "收盘低于买入上限"]


def test_build_advice_by_code_criteria_fallback_to_text():
    """无结构化 criteria 时回退文本解析，保持旧行为。"""
    section = {
        "code": "399006",
        "name": "创业板指",
        "signal_short": "买入",
        "text": "✓ 距250日低点: 5%（需≥3%）",
    }
    card = build_advice_by_code([section])["399006"]
    assert [c["name"] for c in card["conditions"]] == ["距250日低点"]


def test_conditions_from_criteria_marks_aux():
    """仅展示/辅助条件打 aux，不参与盘中顶栏门槛判定。"""
    from backtest_html import _conditions_from_criteria

    section = {
        "is_buy": True,
        "criteria": [
            {"name": "趋势熔断", "passed": True, "detail": "10.7%（需≥5%）",
             "display_rows": [("趋势熔断", "10.7%（需≥5%）", True),
                              ("买入上限", "29,663.25（收盘≤此价方可定投）", True)]},
            {"name": "回撤加码", "passed": True, "detail": "当前 3倍", "show_if_buy": True},
            {"name": "调样估值口径保护", "passed": True, "detail": "仅展示", "display_only": True},
            {"name": "近30日低点", "passed": True, "detail": "买入需≤2,401.94"},
        ],
    }
    conds = {c["name"]: c for c in _conditions_from_criteria(section)}
    assert conds["买入上限"].get("aux") is True
    assert conds["回撤加码"].get("aux") is True
    assert conds["调样估值口径保护"].get("aux") is True
    assert conds["调样估值口径保护"].get("hard_gate") is True
    assert "aux" not in conds["近30日低点"]
    assert "hard_gate" not in conds["近30日低点"]


def test_build_advice_by_code_keeps_buy_only_rows_for_live_display():
    """回撤加码常驻基础条件；其他 show_if_buy 仍进 buyConditions。"""
    criteria = [
        {"name": "利差分位", "passed": True, "detail": "80.2%（需≥54%）"},
        {"name": "回撤加码", "passed": True, "detail": "当前 3倍",
         "show_if_buy": False, "mark_passed": True},
        {"name": "仅买入行", "passed": True, "detail": "x",
         "show_if_buy": True},
    ]
    section = {
        "code": "000688", "name": "科创50", "signal_short": "观望",
        "is_buy": False, "text": "", "criteria": criteria,
    }
    card = build_advice_by_code([section])["000688"]
    assert [c["name"] for c in card["conditions"]] == ["利差分位", "回撤加码"]
    assert [c["name"] for c in card["buyConditions"]] == ["仅买入行"]

    bought = build_advice_by_code([{**section, "signal_short": "买入", "is_buy": True}])
    card = bought["000688"]
    names = [c["name"] for c in card["conditions"]]
    assert names == ["利差分位", "回撤加码", "仅买入行"]
    assert card["buyConditions"] == []


def test_export_hidden_buy_conditions_with_recompute_meta():
    """回撤加码随普通条件导出并带实时重算模板。"""
    from export_advice_sqlite import _build_payload

    section = {
        "code": "000688", "name": "科创50", "signal_short": "观望",
        "is_buy": False, "text": "",
        "snapshot": {
            "close": 1280.35, "lookback_high_price": 2207.86,
            "high_lookback_days": 252, "pct_below_high": 0.42,
        },
        "criteria": [
            {"name": "股债利差分位", "passed": True, "detail": "80.2%（需≥54%）"},
            {"name": "回撤加码", "passed": True, "detail": "当前 3倍",
             "show_if_buy": False, "mark_passed": True},
        ],
        "live_decision": {
            "mode": "enriched", "is_sell": False, "cooldown_ok": True,
            "strength": 70, "score": 4, "total": 5, "strong_min": 60,
            "eligible_min": 40, "near_buy_margin": 5.0,
            "snapshot": {"close": 1280.35, "lookback_high_price": 2207.86},
        },
    }
    by_code, _ = _build_payload([section])
    card = by_code["000688"]
    rows = {c["name"]: c for c in card["conditions"]}
    assert "股债利差分位" in rows and "回撤加码" in rows
    assert rows["回撤加码"]["recompute"] == {
        "kind": "addon", "lookback": 252, "high": 2207.86,
        "ladder": [
            [0.9, 9.0], [0.8, 8.0], [0.7, 7.0], [0.6, 6.0],
            [0.5, 5.0], [0.4, 4.0], [0.3, 3.0], [0.2, 2.0],
        ],
        "ruleText": ">20%起每多跌10%加1倍（严格大于）",
    }


@pytest.mark.parametrize("drawdown_name", ["近252日回撤", "价格回撤"])
def test_export_recompute_meta_and_decision_payload(drawdown_name):
    """红利价格回撤、双创回撤加码、美股买入上限均带重算元数据与决策参数。"""
    from export_advice_sqlite import _build_payload, _recompute_meta

    section = {
        "code": "H30269",
        "snapshot": {
            "close": 11279.21, "lookback_high_price": 11616.0,
            "high_lookback_days": 252, "spread_percentile": 24.6,
        },
        "live_decision": {
            "mode": "dividend_b", "is_sell": False, "cooldown_ok": None,
            "strength": None, "score": 1, "total": 3,
            "strong_min": 60, "eligible_min": 40, "near_buy_margin": 5.0,
            "snapshot": {"spread_percentile": 24.6, "close": 11279.21},
        },
    }
    cond = {"name": drawdown_name, "passed": False, "detail": "2.9%（需≥10%）"}
    assert _recompute_meta(section, cond) == {
        "kind": "drawdown", "lookback": 252, "high": 11616.0, "threshold": 0.10
    }
    addon = _recompute_meta({**section, "code": "000688"},
                            {"name": "回撤加码", "passed": True, "detail": "当前 3倍"})
    assert addon["kind"] == "addon" and addon["high"] == 11616.0
    ceil = _recompute_meta(section, {"name": "买入上限", "passed": True, "detail": "29,663.25"})
    assert ceil["kind"] == "trend_ceil" and ceil["high"] == 11616.0
    from backtest_html import _advice_recompute_condition
    addon_out = _advice_recompute_condition(
        {"name": "回撤加码", "passed": True, "detail": "", "recompute": addon},
        [11616.0, 2000.0, 1275.17], 1275.17,
    )
    assert addon_out["passed"] is True and "当前 8倍" in addon_out["detail"]
    assert ">20%起每多跌10%加1倍（严格大于）" in addon_out["detail"]

    by_code, _ = _build_payload(sections=[{
        **section,
        "text": "✓ 利差分位: 34.6%（需≥30%）\n✗ 价格回撤: 2.9%（需≥10%）",
        "signal_short": "观望",
        "criteria": [
            {"name": "利差分位", "passed": False, "detail": "24.6%（需≥30%）"},
            {"name": "价格回撤", "passed": False, "detail": "2.9%（需≥10%）"},
        ],
    }])
    assert by_code["H30269"]["decision"]["mode"] == "dividend_b"
    assert by_code["H30269"]["conditions"][1]["recompute"]["kind"] == "drawdown"


def _live_decision_fixture():
    """构造 7 指数盘中决策测试载荷（基准读数与当前内联面板一致）。"""
    def c(name, passed, detail, recompute=None, aux=False, show_if_buy=False):
        out = {"name": name, "passed": passed, "detail": detail}
        if recompute:
            out["recompute"] = recompute
        if aux:
            out["aux"] = True
        if show_if_buy:
            out["showIfBuy"] = True
        return out

    def dec(mode, snap=None, **kw):
        out = {
            "mode": mode, "is_sell": False, "cooldown_ok": None,
            "strength": None, "score": None, "total": None,
            "strong_min": 60, "eligible_min": 40, "near_buy_margin": 5.0,
            "snapshot": snap or {},
        }
        out.update(kw)
        return out

    basis = {
        "H30269": {
            "signal": "观望", "signalClass": "sig-hold", "baseClose": 11279.21,
            "conditions": [
                c("利差分位", False, "24.6%（需≥30%）"),
                c("PE 分位", False, "93.7%（需≤60%）"),
                c("价格回撤", False, "2.9%（需≥10%）",
                  {"kind": "drawdown", "lookback": 252, "high": 11616.0, "threshold": 0.10}),
            ],
            "decision": dec("dividend_b"),
        },
        "000688": {
            "signal": "观望", "signalClass": "sig-hold", "baseClose": 1280.35,
            "conditions": [
                c("股债利差分位", True, "80.2%（需≥54%）"),
                c("近120日低点", False, "收盘 1,280.35（近120日低 1,151.28，买入需≤1,277.92，=低点×1.11，较该低点涨幅≤11%）",
                  {"kind": "low", "lookback": 120, "low": 1151.28}),
                c("近252日高点", True, "收盘 1,280.35（近252日高 2,207.86，买入需≤1,898.76，=高点×0.86，距该高点回撤≥14%）",
                  {"kind": "high", "lookback": 252, "high": 2207.86}),
                c("近1年价格区间", True, "收盘 1,280.35（区间 1,151.28–2,207.86，买入需≤1,552.78，=区间低+38%×区间跨度）",
                  {"kind": "range", "lookback": 252, "low": 1151.28, "high": 2207.86}),
                c("大盘PE分位(日频)", True, "47.2（需≤50）"),
            ],
            "buyConditions": [
                c("回撤加码", True, "当前回撤 42.0%；>20%起每多跌10%加1倍（严格大于）；当前 4倍",
                  {"kind": "addon", "lookback": 252, "high": 2207.86,
                   "ladder": [[0.9, 9], [0.8, 8], [0.7, 7], [0.6, 6],
                              [0.5, 5], [0.4, 4], [0.3, 3], [0.2, 2]]},
                  aux=True, show_if_buy=True),
            ],
            "decision": dec("enriched", cooldown_ok=True, score=4, total=5,
                            snapshot={"pe_percentile": 47.2, "spread_percentile": 80.2,
                                      "lookback_low_price": 1151.28, "lookback_high_price": 2207.86,
                                      "range_low_price": 1151.28, "range_high_price": 2207.86,
                                      "close": 1280.35}),
        },
        "399006": {
            "signal": "买入", "signalClass": "sig-buy", "baseClose": 2284.842,
            "conditions": [
                c("PEG(近5年增速)", True, "1.55（需≤2.0，增速 16.6%）"),
                c("近30日低点", True, "收盘 2,284.84（近30日低 2,183.58，买入需≤2,401.94，=低点×1.10，较该低点涨幅≤10%）",
                  {"kind": "low", "lookback": 30, "low": 2183.584}),
                c("大盘PE分位(日频)", True, "47.2（需≤60）"),
                c("回撤加码", True, "当前回撤 47.7%；>20%起每多跌10%加1倍（严格大于）；当前 4倍",
                  {"kind": "addon", "lookback": 252, "high": 4372.0,
                   "ladder": [[0.9, 9], [0.8, 8], [0.7, 7], [0.6, 6],
                              [0.5, 5], [0.4, 4], [0.3, 3], [0.2, 2]]},
                  aux=True, show_if_buy=True),
            ],
            "decision": dec("enriched", cooldown_ok=True, score=4, total=4,
                            snapshot={"pe_percentile": 47.2, "lookback_high_price": 4372.0,
                                      "pct_below_high": 0.477, "close": 2284.842}),
        },
        "NDX": {
            "signal": "买入", "signalClass": "sig-buy", "baseClose": 27897.916,
            "conditions": [
                c("趋势熔断", True, "10.7%（需≥5%）",
                  {"kind": "trend", "lookback": 252, "high": 31224.4727, "threshold": 0.05}),
                c("买入上限", True, "29,663.25（收盘≤此价方可定投）",
                  {"kind": "trend_ceil", "lookback": 252, "high": 31224.4727, "threshold": 0.05}, aux=True),
            ],
            "decision": dec("us"),
        },
        "SPX": {
            "signal": "买入", "signalClass": "sig-buy", "baseClose": 7301.3301,
            "conditions": [
                c("趋势熔断", True, "6.6%（需≥5%）",
                  {"kind": "trend", "lookback": 252, "high": 7818.93, "threshold": 0.05}),
                c("买入上限", True, "7,427.98（收盘≤此价方可定投）",
                  {"kind": "trend_ceil", "lookback": 252, "high": 7818.93, "threshold": 0.05}, aux=True),
            ],
            "decision": dec("us"),
        },
    }
    quotes = {
        "H30269": {"base": 11279.21, "live": 10440.0},
        "000688": {"base": 1280.35, "live": 1275.17},
        "399006": {"base": 2284.842, "live": 2450.0},
        "NDX": {"base": 27897.916, "live": 30000.0},
        "SPX": {"base": 7301.3301, "live": 7600.0},
    }
    return {"basis": basis, "config": {"BUY_AMOUNT_DEFAULT": 50,
                                       "US_TREND_STOP_NEAR_HIGH_PCT": 0.05},
            "quotes": quotes}


def test_advice_engine_live_decisions_all_indices(tmp_path):
    """盘中实时价驱动全部 5 指数顶栏信号（含 base 复现、升格与降格）。"""
    root = pathlib.Path(__file__).resolve().parents[1]
    payload = _live_decision_fixture()
    payload_path = tmp_path / "payload.json"
    payload_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    harness = tmp_path / "harness.cjs"
    harness.write_text(
        "var fs=require('fs');\n"
        "var p=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));\n"
        "global.window={}; global.document={readyState:'complete',"
        "getElementById:function(){return null;},addEventListener:function(){},"
        "body:{appendChild:function(){}}};\n"
        "eval(fs.readFileSync(process.argv[3],'utf8'));\n"
        "window.AdviceEngine._state.basis=p.basis; window.AdviceEngine._state.config=p.config;\n"
        "var out={}; var addons={};\n"
        "Object.keys(p.basis).forEach(function(code){\n"
        "  var base=p.basis[code];\n"
        "  out[code]={base:window.AdviceEngine.computeCard(code,{price:p.quotes[code].base,pct:0}).signal,"
        "live:window.AdviceEngine.computeCard(code,{price:p.quotes[code].live,pct:0}).signal};\n"
        "  addons[code]={};\n"
        "  ['base','live'].forEach(function(kind){\n"
        "    var card=window.AdviceEngine.computeCard(code,{price:p.quotes[code][kind],pct:0});\n"
        "    var rows=card.conditions.filter(function(c){return c.name==='回撤加码';});\n"
        "    addons[code][kind]=rows.length?rows[0].detail:null;\n"
        "  });\n"
        "});\n"
        "out._addons=addons;\n"
        "var generic=JSON.parse(JSON.stringify(p.basis['000688'])); generic.code='GENERIC';\n"
        "window.AdviceEngine._state.basis.GENERIC=generic;\n"
        "out._genericAddon=window.AdviceEngine.computeCard('GENERIC',{price:1275.17,pct:0})"
        ".conditions.some(function(c){return c.name==='回撤加码';});\n"
        "console.log(JSON.stringify(out));\n",
        encoding="utf-8",
    )
    node_env = dict(os.environ)
    node_env.pop("NODE_OPTIONS", None)  # DSH 的 --import bootstrap 会把 eval 当 ESM
    proc = subprocess.run(
        ["node", str(harness), str(payload_path), str(root / "web" / "advice_engine.js")],
        capture_output=True, text=True, encoding="utf-8", check=True, env=node_env,
    )
    got = json.loads(proc.stdout)
    addons = got.pop("_addons")
    assert got.pop("_genericAddon") is True
    assert got == {
            "H30269": {"base": "观望", "live": "观望"},
            "000688": {"base": "观望", "live": "买入"},
            "399006": {"base": "买入", "live": "观望"},
            "NDX": {"base": "买入", "live": "观望"},
            "SPX": {"base": "买入", "live": "观望"},
        }
    assert "当前回撤 42.0%" in addons["000688"]["base"]
    assert "当前 4倍" in addons["000688"]["base"]
    assert "当前回撤 42.2%" in addons["000688"]["live"]
    assert "当前 4倍" in addons["000688"]["live"]
    assert ">20%起每多跌10%加1倍（严格大于）" in addons["000688"]["live"]
    assert "当前回撤 47.7%" in addons["399006"]["base"]
    assert "当前 4倍" in addons["399006"]["base"]
    assert "当前回撤" in addons["399006"]["live"]
    assert "当前 4倍" in addons["399006"]["live"]
    for code in ("H30269", "NDX", "SPX"):
        assert addons[code] == {"base": None, "live": None}


def test_advice_amount_and_multiplier():
    up = _advice_change_and_amount({"text": "实时 1,221.19 +0.62% 20261117"})
    down = _advice_change_and_amount({"text": "实时 2,292.20 -1.20% 20261117"})
    missing = _advice_change_and_amount({"text": "无实时数据"})
    assert round(up[1], 2) == 0.94 and up[2] == 47
    assert round(down[1], 2) == 1.12 and down[2] == 56
    assert missing[1] == 1.0 and missing[2] == 50


def _html(with_advice=True, twice=False):
    block = render_daily_advice_block()
    advice = (block + block) if twice else (block if with_advice else "")
    return (
        "<!DOCTYPE html><html><body>"
        f"{advice}"
        '<div id="chart"></div><script>const ALL_DATA = {{"000688": {{}}}};</script>'
        "</body></html>"
    )


def test_render_block_has_unique_markers():
    block = render_daily_advice_block()
    assert block.count(DAILY_ADVICE_START) == 1
    assert block.count(DAILY_ADVICE_END) == 1
    assert 'id="daily-advice"' in block


def test_write_block_replace_marker(tmp_path):
    path = tmp_path / "a.html"
    original = _html()
    path.write_text(original, encoding="utf-8")
    new_block = render_daily_advice_block([{"code": "000688", "name": "科创50", "signal_short": "买入", "text": "买入文本"}])
    _write_block(path, new_block, strict=False, original=original)
    out = path.read_text(encoding="utf-8")
    assert out.count(DAILY_ADVICE_START) == 1
    assert "科创50" in out
    assert "const ALL_DATA" in out


def test_write_block_insert_when_missing(tmp_path):
    path = tmp_path / "b.html"
    original = _html(with_advice=False)
    path.write_text(original, encoding="utf-8")
    new_block = render_daily_advice_block()
    _write_block(path, new_block, strict=False, original=original)
    out = path.read_text(encoding="utf-8")
    assert out.index(DAILY_ADVICE_START) < out.index('<div id="chart"></div>')
    assert "const ALL_DATA" in out


def test_write_block_syncs_legacy_and_marked_advice_engine(tmp_path):
    path = tmp_path / "engine.html"
    legacy = (
        '<script>/* 纯前端建议重算引擎：旧版本 */\n'
        'window.AdviceEngine = { old: true };</script>'
    )
    original = _html().replace("</body>", legacy + "</body>")
    path.write_text(original, encoding="utf-8")

    _write_block(path, render_daily_advice_block(), strict=False, original=original)
    first = path.read_text(encoding="utf-8")
    assert first.count(ADVICE_ENGINE_START) == 1
    assert first.count(ADVICE_ENGINE_END) == 1
    assert "base.buyConditions" in first
    assert "old: true" not in first
    assert "const ALL_DATA" in first

    # 第二次刷新命中新标记，不重复嵌入；同时仍可换入最新引擎。
    _write_block(path, render_daily_advice_block(), strict=False)
    second = path.read_text(encoding="utf-8")
    assert second.count(ADVICE_ENGINE_START) == 1
    assert second.count(ADVICE_ENGINE_END) == 1
    assert "base.buyConditions" in second


def test_write_block_abort_on_duplicate_markers(tmp_path):
    path = tmp_path / "c.html"
    original = _html(twice=True)
    path.write_text(original, encoding="utf-8")
    try:
        _write_block(path, render_daily_advice_block(), strict=False, original=original)
    except RuntimeError:
        pass
    else:
        raise AssertionError("多标记应抛错中止")
    assert path.read_text(encoding="utf-8") == original


def test_nested_content_preserved(tmp_path):
    path = tmp_path / "d.html"
    original = _html()
    path.write_text(original, encoding="utf-8")
    nested = render_daily_advice_block([{"code": "X", "name": "带嵌套", "signal_short": "观望", "text": "<section>nested</section>"}])
    _write_block(path, nested, strict=False, original=original)
    out = path.read_text(encoding="utf-8")
    assert "带嵌套" in out
    assert "const ALL_DATA" in out


def _rendered_html():
    """渲染一份含最小 table 与 advice section 的 HTML（不落盘）。"""
    sections = [{
        "code": "000688", "name": "科创50", "signal_short": "观望",
        "text": "实时 4,000.00 +0.10% 100000", "tencentSymbol": "sh000688",
    }]
    return render_backtest_html(
        "test", [{"code": "000688", "name": "科创50", "table": None}],
        daily_sections=sections,
    )


def test_refresh_interval_and_label():
    html = _rendered_html()
    assert "setInterval(liveRefresh, 5000)" in html
    assert "setInterval(liveRefresh, 60000)" not in html
    assert "交易时段每 5s 刷新行情" not in html
    assert "约 60s 刷新行情" not in html
    assert "自基准日指数买卖回测" not in html
    assert "固定基准金额" not in html
    assert "单次基准" not in html
    assert "<h2>当日买卖建议</h2>" not in html
    assert "isRefreshing" in html
    assert "isTradingTime" in html


def test_default_period_is_ytd():
    html = _rendered_html()
    # 默认区间为"当年"：下拉选中 ytd，all 不再带 selected
    assert "<option value=\"all\">全量</option>" in html
    assert "<option value=\"ytd\" selected>当年</option>" in html
    assert "const DEFAULT_PERIOD = 'ytd';" in html
    # 默认起始为当年 1/1（空数据兜底亦为当年 1/1）
    m = re.search(r"const DEFAULT_START = \"(\d{4}-01-01)\";", html)
    assert m, f"默认起始不是当年 1/1：{html[html.find('const DEFAULT_START'):html.find('const DEFAULT_START')+80]}"
    assert m.group(1).endswith("-01-01")


def test_holding_avg_cost_metric():
    html = _rendered_html()
    # result 初始化含 avgCost 字段，与折价率字段并列
    assert "avgCost: null, avgCostDiscountPct: null," in html
    # 计算并写入 result.avgCost，且与折价率共用同一 avgCost
    assert "result.avgCost = avgCost;" in html
    assert "const avgCost = totalBought / totalUnitsBought;" in html
    assert "result.avgCostDiscountPct = (marketAvg - avgCost) / marketAvg * 100;" in html
    # 指标区展示「持仓成本均价」，空值显示破折号
    assert "statMetricHtml('持仓成本均价'" in html
    assert "Math.round(stats.avgCost).toLocaleString('zh-CN') + ' 点' : '—'" in html


def test_buy_amount_and_total_profit_metrics():
    html = _rendered_html()
    assert "buyAmountTotal: null, totalProfit: null," in html
    assert "result.buyAmountTotal = totalBought;" in html
    assert "result.totalProfit = terminal - totalBought;" in html
    assert "statMetricHtml('买入金额', buyAmtVal)" in html
    assert "statMetricHtml('总收益', profitVal)" in html
    assert '"买入金额":' in html or "'买入金额':" in html
    assert '"总收益":' in html or "'总收益':" in html


def test_capital_metrics():
    html = _rendered_html()
    # result 初始化含三项资金指标字段，除零/空序列保持 null
    assert "navMultiple: null, capitalUtilPct: null, maxFloatLoss: null," in html
    # 绝对收益净值 = 期末市值 ÷ 累计投入
    assert "result.navMultiple = (cash + units * lastClose) / totalBought;" in html
    # 资金使用率 = 平均持仓市值 ÷ 累计投入（持仓市值排除已兑现现金）
    assert "holdings.push(units * c);" in html
    assert "result.capitalUtilPct = holdSum / holdings.length / totalBought * 100;" in html
    # 最大浮亏 = 持仓期最大(成本 − 市值)，按真实买入金额；展示为负金额
    assert "const floatLoss = costBasis - units * c;" in html
    assert "if (floatLoss > maxFloatLoss) maxFloatLoss = floatLoss;" in html
    assert "result.maxFloatLoss = maxFloatLoss;" in html
    assert "parts.push('夏普 " not in html
    assert "parts.push('卡玛 " not in html
    assert "parts.push('Ulcer " not in html
    assert "parts.push('绝对收益净值 " not in html
    assert "parts.push('资金使用率 " not in html
    assert "Math.round(stats.maxFloatLoss).toLocaleString('zh-CN') + ' 元' : '—'" in html


def _extract_is_trading_time(html):
    m = re.search(r"function isTradingTime\(now\) \{.*?\n    \}", html, re.S)
    assert m, "未找到 isTradingTime 函数"
    return m.group(0)


def _utc_ms(y, mo, d, h, mi):
    return calendar.timegm(datetime(y, mo, d, h, mi, tzinfo=timezone.utc).timetuple()) * 1000


@pytest.mark.skipif(shutil.which("node") is None, reason="node 不可用")
def test_is_trading_time_boundaries(tmp_path):
    html = _rendered_html()
    fn = _extract_is_trading_time(html)
    # (label, UTC 时刻, 期望)：北京时间 = UTC+8；周一至周五 9:30-11:30 / 13:00-15:00
    cases = [
        ("周一 09:29 开盘前", _utc_ms(2026, 12, 7, 1, 29), False),
        ("周一 09:30 开盘", _utc_ms(2026, 12, 7, 1, 30), True),
        ("周一 11:30 上午收盘", _utc_ms(2026, 12, 7, 3, 30), True),
        ("周一 11:31 午休", _utc_ms(2026, 12, 7, 3, 31), False),
        ("周一 12:59 午休", _utc_ms(2026, 12, 7, 4, 59), False),
        ("周一 13:00 下午开盘", _utc_ms(2026, 12, 7, 5, 0), True),
        ("周一 15:00 收盘", _utc_ms(2026, 12, 7, 7, 0), True),
        ("周一 15:01 收盘后", _utc_ms(2026, 12, 7, 7, 1), False),
        ("周六 10:00", _utc_ms(2026, 12, 5, 2, 0), False),
        ("周日 10:00", _utc_ms(2026, 12, 6, 2, 0), False),
    ]
    js = (
        "const RealDate = Date;\n"
        + fn + "\n"
        + "const cases = " + json.dumps([
            {"label": c[0], "ms": c[1], "expect": c[2]} for c in cases
        ]) + ";\n"
        + "for (const c of cases) {\n"
        + "  const got = isTradingTime(new RealDate(c.ms));\n"
        + "  if (got !== c.expect) { console.error(c.label + ' got ' + got + ' want ' + c.expect); process.exit(1); }\n"
        + "}\n"
        + "console.log('OK');\n"
    )
    script = tmp_path / "check.js"
    script.write_text(js, encoding="utf-8")
    env = os.environ.copy()
    env["TZ"] = "Asia/Shanghai"
    proc = subprocess.run(
        [shutil.which("node"), str(script)],
        capture_output=True, text=True, timeout=30, env=env,
    )
    assert proc.returncode == 0, proc.stderr
    assert "OK" in proc.stdout


def _extract_parse_tencent_line(html):
    m = re.search(r"function parseTencentLine\(text\) \{.*?\n    \}", html, re.S)
    assert m, "未找到 parseTencentLine 函数"
    return m.group(0)


def _tencent_quote_text(ts):
    fields = [""] * 31
    fields[1] = "科创50"
    fields[3] = "4000.00"
    fields[4] = "3996.00"
    fields[30] = ts
    return 'v_sh000688="' + "~".join(fields) + '"'


@pytest.mark.skipif(shutil.which("node") is None, reason="node 不可用")
def test_parse_tencent_line_time_format(tmp_path):
    fn = _extract_parse_tencent_line(_rendered_html())
    cases = [
        {"text": _tencent_quote_text("20261204135236"), "expect": "2026-12-04 13:52:36"},
        {"text": _tencent_quote_text(""), "expect": ""},
        {"text": _tencent_quote_text("093000"), "expect": "093000"},
        {"text": _tencent_quote_text("20261204135236000"), "expect": "20261204135236000"},
        {"text": _tencent_quote_text("abcd12efghijkl"), "expect": "abcd12efghijkl"},
    ]
    js = (
        fn + "\n"
        + "const cases = " + json.dumps(cases) + ";\n"
        + "for (const c of cases) {\n"
        + "  const p = parseTencentLine(c.text);\n"
        + "  if (!p) { console.error('parse failed: ' + c.text); process.exit(1); }\n"
        + "  if (p.time !== c.expect) { console.error('got ' + p.time + ' want ' + c.expect); process.exit(1); }\n"
        + "}\n"
        + "console.log('OK');\n"
    )
    script = tmp_path / "check_time.js"
    script.write_text(js, encoding="utf-8")
    proc = subprocess.run(
        [shutil.which("node"), str(script)],
        capture_output=True, text=True, timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert "OK" in proc.stdout


def test_advice_card_renders_conditions():
    """建议卡逐条渲染条件（✓/✗ + 名称 + 当前读数 + 信号徽标），旧金额/理由行已移除。"""
    html = _rendered_html()
    assert "advice-conditions" in html
    assert "advice-card-row" in html
    assert "cond-row" in html
    assert "cond-mark" in html
    assert "cond-name" in html
    assert "cond-detail" in html
    assert "advice-signal" in html
    assert "advice-status" not in html
    assert "advice-badge" not in html
    assert "advice-amount" not in html
    assert "advice-reason" not in html
    assert "BUY_INTENT_SIGNALS" not in html
    assert "statusDetail" not in html
    assert "formatAmountLine" not in html


def test_advice_card_css_no_horizontal_scroll_overflow():
    """建议卡不应使用 overflow-x:auto，避免悬停 tip 时出现横向滚动条。"""
    html = _rendered_html()
    assert "overflow-x: auto" not in html
    assert "overflow: visible" in html
    assert "#daily-advice .cond-row" in html
    assert "white-space: nowrap" in html


def test_parse_conditions_from_text():
    """从 section 文本解析逐条判定：✓/✗ 名称: 当前读数（含阈值）。"""
    text = chr(10).join([
        "实时 2,292.20 -1.20% 093000",
        "✓ 全指PE分位: 2.35%（需>0.50%）",
        "✗ PE 分位：85%（需<70%）",
        "噪声行不解析",
    ])
    conds = _parse_conditions(text)
    assert conds == [
        {
            "name": "全指PE分位", "passed": True, "detail": "2.35%（需>0.50%）",
            "tip": "全市场宽基 PE 历史分位（日频）；与自身 PE 分位配合判断系统性高估。",
        },
        {"name": "PE 分位", "passed": False, "detail": "85%（需<70%）"},
    ]


def test_build_advice_by_code_has_conditions():
    """byCode 每条建议带 conditions 字段，供卡片逐条渲染。"""
    section = {
        "code": "H30269", "name": "中证红利低波动", "signal_short": "买入",
        "text": "✓ 全指PE分位: 2.35%（需>0.50%）",
    }
    by = build_advice_by_code([section])
    assert by["H30269"]["conditions"] == [
        {
            "name": "全指PE分位", "passed": True, "detail": "2.35%（需>0.50%）",
            "tip": "全市场宽基 PE 历史分位（日频）；与自身 PE 分位配合判断系统性高估。",
        },
    ]


def _daily_frame(closes):
    """构造逐日表：closes 为收盘价列表，日期按自然日递增。"""
    from datetime import date, timedelta

    base = date(2020, 1, 1)
    return pd.DataFrame({
        "date": [(base + timedelta(days=i)).isoformat() for i in range(len(closes))],
        "close": closes,
        "buy": [""] * len(closes),
        "sell": [""] * len(closes),
    })


def test_table_to_series_ma200_values():
    """ma200 与 closes 等长；前 199 日为 None；第 200 项为前 200 日均值。"""
    closes = [float(i + 1) for i in range(205)]
    s = _table_to_series(_daily_frame(closes))
    assert len(s["ma200"]) == len(s["closes"]) == 205
    assert all(v is None for v in s["ma200"][:199])
    assert s["ma200"][199] == pytest.approx(sum(closes[:200]) / 200)
    # 第 200 日（下标 200）滚动窗口为 closes[1:201]
    assert s["ma200"][200] == pytest.approx(sum(closes[1:201]) / 200)


def test_table_to_series_ma200_short_and_empty():
    """不足 200 日时 ma200 全为 None；空表返回空 ma200。"""
    short = _table_to_series(_daily_frame([10.0, 11.0, 12.0]))
    assert short["ma200"] == [None, None, None]
    empty = _table_to_series(None)
    assert empty["ma200"] == []


def test_table_to_series_optional_valuation_close():
    """valuation_close 可选：有列则输出估值序列，无列返回空列表（前端回退 close）。"""
    plain = _table_to_series(_daily_frame([10.0, 11.0, 12.0]))
    assert plain["valuation_closes"] == []
    df = _daily_frame([10.0, 11.0, 12.0])
    df["valuation_close"] = [20.0, 22.0, 24.0]
    s = _table_to_series(df)
    assert s["closes"] == [10.0, 11.0, 12.0]
    assert s["valuation_closes"] == [20.0, 22.0, 24.0]


def test_table_to_series_cond_json_wrapper_and_buy_meta():
    """新版 cond_json {rows,buy_meta} 解析与旧版 list 兼容。"""
    import json

    from backtest_buy_signals import _cond_json_blob

    rows = [{"name": "PE分位(日频)", "passed": True, "detail": "20%（需≤80%）"}]
    meta = {"is_buy": True, "score": 3, "total": 4}
    df = _daily_frame([10.0])
    df["cond_json"] = [json.dumps(_cond_json_blob(rows, meta), ensure_ascii=False)]
    s = _table_to_series(df)
    date_key = df["date"].iloc[0]
    assert s["cond_by_date"][date_key][0]["name"] == "PE分位(日频)"
    assert s["buy_meta_by_date"][date_key] == meta
    df2 = _daily_frame([11.0])
    df2["cond_json"] = [json.dumps(rows, ensure_ascii=False)]
    s2 = _table_to_series(df2)
    assert s2["buy_meta_by_date"] == {}


def _extract_js_function(script: str, name: str) -> str:
    start = script.index(f"function {name}(")
    brace = script.index("{", start)
    depth = 0
    for i in range(brace, len(script)):
        if script[i] == "{":
            depth += 1
        elif script[i] == "}":
            depth -= 1
            if depth == 0:
                return script[start : i + 1]
    raise AssertionError(f"unbalanced braces for {name}")


@pytest.mark.skipif(shutil.which("node") is None, reason="node 不可用")
def test_simulate_trade_stats_valuation_close_fallback(tmp_path):
    """JS simulateTradeStats：优先用估值列计算；估值列缺失/无效时回退收盘价。"""
    html = render_backtest_html(
        "测试", [{"name": "T", "code": "T", "table": _daily_frame([10.0 + i for i in range(30)])}]
    )
    script = html.split("<script>")[-1].split("</script>")[0]
    pieces = [
        "const RISK_FREE_RATE = 0.024;",
        "const TRADING_DAYS = 252;",
        _extract_js_function(script, "computeXirrPct"),
        _extract_js_function(script, "computeSharpe"),
        _extract_js_function(script, "simulateTradeStats"),
    ]
    closes = [100.0]
    for i in range(1, 40):
        closes.append(closes[-1] * (1.01 if i < 20 else 0.98))
    n = len(closes)
    buys = [i % 5 == 0 for i in range(n)]
    base = {
        "dates": [f"2024-{(i // 28) + 1:02d}-{(i % 28) + 1:02d}" for i in range(n)],
        "closes": closes,
        "buys": buys,
        "sells": [False] * n,
        "buy_amounts": [100.0 if b else 0.0 for b in buys],
        "valuation_closes": [],
    }
    same_scaled = {**base, "valuation_closes": [c * 2 for c in closes]}
    offset_val = [c + 20.0 * (1 if i > 22 else -1) for i, c in enumerate(closes)]
    with_offset_val = {**base, "valuation_closes": offset_val}
    partial_null = {**base, "valuation_closes": [None] * n}
    wrong_len = {**base, "valuation_closes": [c * 2 for c in closes[:-2]]}
    cases = {
        "base": base,
        "same_scaled": same_scaled,
        "with_offset_val": with_offset_val,
        "partial_null": partial_null,
        "wrong_len": wrong_len,
    }
    harness = tmp_path / "sim.js"
    harness.write_text(
        "\n".join(pieces)
        + "\nconst input = JSON.parse(process.argv[2]);\n"
        + "const out = {};\n"
        + "for (const [k, v] of Object.entries(input)) out[k] = simulateTradeStats(v);\n"
        + "process.stdout.write(JSON.stringify(out));\n",
        encoding="utf-8",
    )
    node_env = dict(os.environ)
    node_env.pop("NODE_OPTIONS", None)
    proc = subprocess.run(
        ["node", str(harness), json.dumps(cases)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        env=node_env,
    )
    out = json.loads(proc.stdout)
    for key in ("maxDrawdownPct", "sharpe", "calmar", "ulcerIndex"):
        assert out["same_scaled"][key] == pytest.approx(out["base"][key])
        assert out["with_offset_val"][key] != pytest.approx(out["base"][key])
        assert out["partial_null"][key] == pytest.approx(out["base"][key])
        assert out["wrong_len"][key] == pytest.approx(out["base"][key])


def test_render_html_has_ma200_data_and_renderer():
    """生成 HTML 内联 ma200 数据，且 SelfChart 含均线绘制代码。"""
    frame = _daily_frame([float(i + 1) for i in range(210)])
    html = render_backtest_html(
        title="测试",
        daily_tables=[{"code": "000001", "name": "测试指数", "table": frame}],
    )
    assert '"ma200":' in html
    assert "ma200" in html  # render() 将 ma200 传入 setOption
    assert "MA200" in html  # 图例与 tooltip 文案
    assert "fa8c16" in html  # 均线颜色


def _legacy_hop1_render_html_advice_tooltip_hooks():
    """HTML 内联建议卡片 tooltip 链路：tipLines 回调 / getCurrentCard / buildAdviceTipLines。"""
    frame = _daily_frame([float(i + 1) for i in range(5)])
    html = render_backtest_html(
        title="测试",
        daily_tables=[{"code": "399006", "name": "创业板指", "table": frame}],
    )
    # render() 传入 tipLines 回调，按当前 code 取建议行
    assert "tipLines: function ()" in html
    assert "buildAdviceTipLines(code)" in html
    # buildAdviceTipLines 读 AdviceEngine.getCurrentCard()
    assert "function buildAdviceTipLines(code)" in html
    assert "AE.getCurrentCard" in html
    # 涨跌幅实时、条件逐行、仅双创追加建议倍数
    assert "涨跌幅" in html
    assert "c.passed ? '✓' : '✗'" in html
    assert "code === '399006' || code === '000688'" in html
    assert "建议倍数" in html
    # 多行渲染：pre-line + join('\n') + 越界收敛
    assert "white-space:pre-line" in html
    assert "tipLines.join('\\n')" in html

    # advice_engine.js 暴露 getCurrentCard，renderCard 保存 lastCard
    # 注：hop1 实时口径断言已作废，见下方 test_render_html_advice_tooltip_hooks_by_date
    assert "getCurrentCard" in html
    assert "state.lastCard = data || null" in html


def test_build_advice_by_date_per_day():
    """逐日快照：涨跌幅按 D 日算，倍投取当日回撤加码 detail，非双创无倍投，日期串为键。"""
    from backtest_html import build_chart_payload

    payload = build_chart_payload([
        {"code": "399006", "name": "创业板指", "table": _daily_frame([100.0, 110.0, 99.0])},
        {"code": "000001", "name": "上证指数", "table": _daily_frame([100.0, 110.0, 99.0])},
    ])
    inline = {"399006": {"conditions": []}, "000001": {"conditions": []}}
    out = build_advice_by_date(payload, inline)
    dates = payload["399006"]["dates"]
    # 首日无 D-1：涨跌幅 None；第二日 +10%；第三日 -10%
    assert out["399006"][dates[0]]["changePct"] is None
    assert out["399006"][dates[1]]["changePct"] == pytest.approx(0.10)
    assert out["399006"][dates[2]]["changePct"] == pytest.approx(-0.10)
    # 小数 mult 已整体移除：任何一天都不再有 mult 字段
    assert all("mult" not in out["399006"][d] for d in dates)
    assert all("mult" not in out["000001"][d] for d in dates)
    # 非双创无 addonMult 字段
    assert all("addonMult" not in out["000001"][d] for d in dates)
    assert set(out["399006"]) == set(dates)


def test_build_advice_by_date_addon_mult_from_detail():
    """双创倍投：仅从当日「回撤加码」detail 取整数倍数，>1 才落 addonMult；异常/缺失降级。"""
    from backtest_html import build_chart_payload

    frame = _daily_frame([100.0, 90.0, 80.0, 85.0, 95.0])
    frame["cond_json"] = [
        json.dumps([{"name": "回撤加码", "passed": True,
                     "detail": "当前回撤 10%；>20%起每多跌10%加1倍（严格大于）；当前 1倍"}]),
        json.dumps([{"name": "回撤加码", "passed": True,
                     "detail": "当前回撤 25%；>20%起每多跌10%加1倍（严格大于）；当前 2倍"}]),
        json.dumps([{"name": "回撤加码", "passed": True,
                     "detail": "当前回撤 35%；>20%起每多跌10%加1倍（严格大于）；当前 3倍"}]),
        json.dumps([{"name": "回撤加码", "passed": True,
                     "detail": "当前回撤 45%；>20%起每多跌10%加1倍（严格大于）；当前 4倍"}]),
        json.dumps([{"name": "回撤加码", "passed": False, "detail": "无读数"}]),
    ]
    payload = build_chart_payload([{"code": "000688", "name": "科创50", "table": frame}])
    out = build_advice_by_date(payload, {})
    dates = payload["000688"]["dates"]
    assert "addonMult" not in out["000688"][dates[0]]  # 1倍不落字段
    assert out["000688"][dates[1]]["addonMult"] == 2.0
    assert out["000688"][dates[2]]["addonMult"] == 3.0
    assert out["000688"][dates[3]]["addonMult"] == 4.0
    assert "addonMult" not in out["000688"][dates[4]]  # detail 无读数降级


def test_build_advice_by_date_recompute_and_lookback():
    """回退口径：无逐日真实条件时，价格类条件按截至 D 的窗口滚动重算。"""
    from backtest_html import build_chart_payload

    closes = [100.0, 90.0, 80.0, 95.0]
    payload = build_chart_payload([
        {"code": "000001", "name": "上证指数", "table": _daily_frame(closes)}
    ])
    conds = [
        {"name": "近2日低点", "passed": False, "detail": "买入需≤90.00",
         "recompute": {"kind": "low", "lookback": 2, "low": 90.0}},
    ]
    out = build_advice_by_date(payload, {"000001": {"conditions": conds}})
    dates = payload["000001"]["dates"]
    d1 = out["000001"][dates[1]]["conditions"][0]
    d2 = out["000001"][dates[2]]["conditions"][0]
    assert "近2日低" in d2["detail"] and "80" in d2["detail"]
    assert d1["detail"] != d2["detail"]  # 窗口随日期变化


def test_build_advice_by_date_uses_daily_conditions():
    """逐日真实条件优先：detail/passed 随日期变化、买入日达标。"""
    from backtest_html import build_chart_payload

    closes = [100.0, 110.0, 99.0]
    frame = _daily_frame(closes)
    frame["cond_json"] = [
        json.dumps([{"name": "股债利差分位", "passed": False, "detail": "15%（需≥80%）"}]),
        json.dumps([{"name": "股债利差分位", "passed": False, "detail": "30%（需≥80%）"}]),
        json.dumps([{"name": "股债利差分位", "passed": True, "detail": "85%（需≥80%）"}]),
    ]
    payload = build_chart_payload([
        {"code": "000001", "name": "上证指数", "table": frame},
    ])
    # inline 给一个不同的静态条件，确认逐日 cond_json 优先。
    inline = {"000001": {"conditions": [
        {"name": "静态", "passed": False, "detail": "今天值"},
    ]}}
    out = build_advice_by_date(payload, inline)
    dates = payload["000001"]["dates"]
    c0 = out["000001"][dates[0]]["conditions"][0]
    c1 = out["000001"][dates[1]]["conditions"][0]
    c2 = out["000001"][dates[2]]["conditions"][0]
    assert c0["name"] == "股债利差分位"  # 逐日条件覆盖静态
    assert c0["detail"] != c1["detail"]  # 读数随日期变化
    assert c0["passed"] is False and c2["passed"] is True  # 买入日达标
    assert "85" in c2["detail"]


def test_build_advice_by_date_sell_signal_and_metrics():
    """卖出日：isSell/signal/sellMetrics 落盘；买入日不带卖出投影。"""
    from backtest_html import build_chart_payload

    frame = _daily_frame([100.0, 110.0, 120.0])
    frame.loc[2, "sell"] = "卖出"
    frame["cond_json"] = [
        json.dumps([]),
        json.dumps([]),
        json.dumps([
            {"name": "止盈回落", "passed": True, "detail": "已触发"},
            {"name": "PE 分位", "passed": False, "detail": "60%"},
        ]),
    ]
    payload = build_chart_payload([
        {"code": "399006", "name": "创业板指", "table": frame},
    ])
    out = build_advice_by_date(payload, {})
    dates = payload["399006"]["dates"]
    assert out["399006"][dates[0]]["isSell"] is False
    day2 = out["399006"][dates[2]]
    assert day2["isSell"] is True
    assert day2["signal"] == "卖出"
    assert day2["signalClass"] == "sig-sell"
    names = [m["name"] for m in day2["sellMetrics"]]
    assert "止盈回落" in names


def test_sell_metrics_from_conditions_fallback():
    """卖出日只投影条件行，不再附加默认全仓说明。"""
    conds = [{"name": "PE 分位", "passed": True, "detail": "x"}]
    rows = _sell_metrics_from_conditions(conds, is_sell=True)
    assert [r["name"] for r in rows] == ["PE 分位"]
    assert all("全部清仓" not in str(r["detail"]) for r in rows)

    rows2 = _sell_metrics_from_conditions([], is_sell=True)
    assert [r["name"] for r in rows2] == ["卖出触发"]


def test_render_html_advice_tooltip_hooks_by_date():
    """HTML 逐日 tooltip 链路：ADVICE_BY_DATE / 带参 tipLines / 多行渲染。"""
    frame = _daily_frame([float(i + 1) for i in range(5)])
    html = render_backtest_html(
        title="测试",
        daily_tables=[{"code": "399006", "name": "创业板指", "table": frame}],
    )
    assert "const ADVICE_BY_DATE =" in html
    assert "tipLines: function (date, close, isBuy, isSell)" in html
    assert "buildAdviceTipLines(code, date, close, isBuy, isSell)" in html
    assert "function buildAdviceTipLines(code, date, close, isBuy, isSell)" in html
    assert "function buildHistoricalAdviceCard(code, date)" in html
    assert "chartDaySelection" in html
    assert "onSelectDay: function (date)" in html
    assert "dates: filtered.dates," in html
    assert "—— 卖出指标 ——" not in html
    assert "indicatorSellPanel" in html
    assert "recomputeSells" in html
    assert 'class="advice-head-brief"' not in html
    assert 'class="advice-buy-brief"' not in html
    assert 'class="advice-sell-brief"' not in html
    assert "card.isSell" in html or "card.sellMetrics" in html
    assert "if (isChartDaySelected()) return;" in html
    assert "AE.getCurrentCard" not in html
    # 首两行日期+点位，涨跌幅与逐行条件保留
    assert "lines.push('日期  ' + date)" in html
    assert "lines.push('点位  '" in html
    assert "closes[idx2]" in html  # chart_canvas.js 透传当日点位
    assert "涨跌幅" in html
    # 买卖信号由右上角徽标展示；回撤加码在历史卡片与 tooltip 中常驻
    assert "this.tipSignal = document.createElement('span')" in html
    assert "top:5px;right:8px" in html
    assert "#52c41a" in html and "#ff4d4f" in html and "#fa8c16" in html
    assert "this.tipBody.textContent = tipLines.join('\\n')" in html
    assert "lines.push('信号  ' + signal)" not in html
    assert "if (!isBuy && c.name === '回撤加码') continue;" not in html
    assert "buys: filtered.buys," in html and "sells: filtered.sells," in html
    assert "this.tipLines(labels[idx2], closes[idx2], isBuy, isSell)" in html
    assert "c.passed ? '✓' : '✗'" in html
    # 小数建议倍数与独立倍投行均已移除；倍数只在「回撤加码」明细的「当前 N倍」中展示
    assert "建议倍数" not in html
    assert "倍投  " not in html
    assert "card.addonMult" not in html
    assert "倍投仅双创" not in html
    assert "white-space:pre-line" in html


def test_render_html_tooltip_badge_and_filter_applies_to_all_codes():
    """所有指数共用同一右上角买卖徽标；回撤加码不再在非买入日过滤。"""
    daily_tables = [
        {"code": code, "name": name, "table": _daily_frame([100.0, 95.0, 90.0, 96.0, 110.0])}
        for code, name in (("399006", "创业板指"), ("000688", "科创50"), ("000852", "中证1000"))
    ]
    html = render_backtest_html(title="测试", daily_tables=daily_tables)
    # 单图表按 indexSelect.value 切换 code，所有指数共用同一徽标与条件过滤链路
    assert "const code = indexSelect.value;" in html
    assert html.count("tipLines: function (date, close, isBuy, isSell)") == 1
    assert "buys: filtered.buys," in html and "sells: filtered.sells," in html
    assert "var byCode = ADVICE_BY_DATE[code];" in html
    assert "if (!isBuy && c.name === '回撤加码') continue;" not in html
    assert "this.tipSignal.textContent = badge;" in html
    for code in ("399006", "000688", "000852"):
        assert f'"{code}": {{' in html


def test_indicator_panel_excludes_addon_even_when_basis_includes_it():
    """买入门槛控制面板移除「回撤加码」，建议条件卡与倍投字段保持不变。"""
    html = render_backtest_html(
        title="测试",
        daily_tables=[
            {"code": "399006", "name": "创业板指",
             "table": _daily_frame([100.0, 95.0, 90.0, 96.0, 110.0])}
        ],
    )
    panel_start = html.index("function buildIndicatorControls()")
    panel_end = html.index("function syncIndexCards()", panel_start)
    panel_js = html[panel_start:panel_end]
    assert "delete defs['回撤加码'];" in panel_js
    assert "card.conditions" in html
    assert "c.name === '回撤加码'" in html


def _run_indicator_panel_harness(tmp_path, html, inline_basis, codes):
    """在 Node 中执行页面生成的 buildIndicatorControls，返回各指数实际渲染的控件。"""
    root = pathlib.Path(__file__).resolve().parents[1]
    panel_start = html.index("function buildIndicatorControls()")
    panel_end = html.index("function syncIndexCards()", panel_start)
    fn_path = tmp_path / "panel_fn.js"
    fn_path.write_text(html[panel_start:panel_end], encoding="utf-8")
    payload_path = tmp_path / "panel_payload.json"
    payload_path.write_text(
        json.dumps({"basis": inline_basis, "codes": codes}, ensure_ascii=False),
        encoding="utf-8",
    )
    harness = tmp_path / "panel_harness.cjs"
    harness.write_text(
        "var fs=require('fs');\n"
        "var payload=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));\n"
        "var Engine=require(process.argv[3]);\n"
        "var window={__ADVICE_INLINE__:{basis:payload.basis},IndicatorEngine:Engine};\n"
        "var IndicatorEngine=Engine;\n"
        "function makeEl(){return {className:'',title:'',innerHTML:'',\n"
        "  classList:{toggle:function(){}},addEventListener:function(){},\n"
        "  appendChild:function(){},querySelector:function(){return {checked:false,value:'',\n"
        "  addEventListener:function(){},classList:{toggle:function(){}},\n"
        "  checkValidity:function(){return true;}};}};}\n"
        "var children=[];\n"
        "var indicatorPanel={_html:'',get innerHTML(){return this._html;},\n"
        "  set innerHTML(v){this._html=v;},appendChild:function(c){children.push(c);}};\n"
        "var ALL_DATA={}; payload.codes.forEach(function(c){ALL_DATA[c]={name:c};});\n"
        "var indexSelect={value:payload.codes[0]};\n"
        "var escapeHtml=function(s){return String(s);};\n"
        "var getOverrideMap=function(){return {};};\n"
        "var document={createElement:function(){return makeEl();}};\n"
        "var render=function(){};\n"
        "eval(fs.readFileSync(process.argv[4],'utf8'));\n"
        "var out={};\n"
        "payload.codes.forEach(function(code){\n"
        "  indexSelect.value=code; children.length=0; indicatorPanel._html='';\n"
        "  buildIndicatorControls();\n"
        "  out[code]=children.map(function(c){\n"
        "    var m=/class=\"ind-name\">([^<]*)</.exec(c.innerHTML);\n"
        "    return {name:m?m[1]:'',cls:c.className};\n"
        "  });\n"
        "});\n"
        "console.log(JSON.stringify(out));\n",
        encoding="utf-8",
    )
    node_env = dict(os.environ)
    node_env.pop("NODE_OPTIONS", None)
    proc = subprocess.run(
        [
            "node", str(harness), str(payload_path),
            str(root / "web" / "indicator_engine.js"), str(fn_path),
        ],
        capture_output=True, text=True, encoding="utf-8", check=True, env=node_env,
    )
    return json.loads(proc.stdout)


def test_indicator_panel_hides_us_buy_ceiling_only(tmp_path):
    """两个美股的买入门槛面板不渲染只读「买入上限」，趋势熔断、开关与其它指数保持不变。"""
    us_panel = [
        {"name": "趋势熔断", "role": "gate", "kind": "compare", "op": "≥",
         "threshold": 5, "unit": "%", "hint": "需≥5%"},
        {"name": "买入上限", "role": "info", "detail": "27,477.54（收盘≤此价方可定投）",
         "tip": "由近252日高点与熔断阈值换算"},
        {"name": "上次连续买入最高点", "role": "toggle", "kind": "chain_high",
         "op": "<", "unit": "点", "hint": "低于上次连续买入最高点"},
    ]
    cn_panel = [
        {"name": "近30日低点涨幅", "role": "gate", "kind": "low_pct", "op": "≤",
         "threshold": 14, "unit": "%", "hint": "需≤14%"},
        {"name": "买入上限", "role": "info", "detail": "对照项",
         "tip": "仅用于验证隐藏范围不越过两个美股"},
        {"name": "上次连续买入最高点", "role": "toggle", "kind": "chain_high",
         "op": "<", "unit": "点", "hint": "低于上次连续买入最高点"},
    ]
    inline_basis = {
        "NDX": {"panelIndicators": us_panel},
        "SPX": {"panelIndicators": us_panel},
        "399006": {"panelIndicators": cn_panel},
    }
    html = render_backtest_html(
        title="测试",
        daily_tables=[
            {"code": code, "name": name,
             "table": _daily_frame([100.0, 95.0, 90.0, 96.0, 110.0])}
            for code, name in (
                ("NDX", "纳斯达克100"),
                ("SPX", "标普500"),
                ("399006", "创业板指"),
            )
        ],
        inline_by_code=inline_basis,
    )
    out = _run_indicator_panel_harness(
        tmp_path, html, inline_basis, ["NDX", "SPX", "399006"]
    )
    for code in ("NDX", "SPX"):
        assert [x["name"] for x in out[code]] == ["趋势熔断", "上次连续买入最高点"]
        assert all(x["cls"].startswith("ind-item") for x in out[code])
    assert [x["name"] for x in out["399006"]] == [
        "近30日低点涨幅", "买入上限", "上次连续买入最高点",
    ]


def test_save_backtest_html_rebuilds_stale_advice_basis(monkeypatch, tmp_path):
    """旧建议区块 basis 与图表代码不一致时重建内联基准，避免切换指数卡片回退。"""
    import json as _json

    import report

    from backtest_html import (
        DAILY_ADVICE_END,
        DAILY_ADVICE_START,
        _DAILY_ADVICE_RE,
        save_backtest_html,
    )

    daily_tables = [
        {"code": code, "name": name, "table": _daily_frame([100.0, 95.0, 90.0, 96.0, 110.0])}
        for code, name in (("000688", "科创50"), ("399330", "深证100"))
    ]
    path = tmp_path / "backtest.html"
    initial = render_backtest_html("测试", daily_tables)
    stale_block = (
        f"{DAILY_ADVICE_START}\n"
        '<script>window.__ADVICE_INLINE__={"basis":{"000688":{"code":"000688"}}};</script>'
        f'<section id="daily-advice">旧卡片</section>\n{DAILY_ADVICE_END}'
    )
    path.write_text(_DAILY_ADVICE_RE.sub(lambda _m: stale_block, initial, count=1), encoding="utf-8")
    before = path.read_text(encoding="utf-8")

    def fake_generate(modules):
        assert modules == ["all"]
        return {}, [
            {"code": code, "name": name, "signal_short": "买入", "text": "实时 100.00 +0.10% 150000"}
            for code, name in (("000688", "科创50"), ("399330", "深证100"))
        ]

    monkeypatch.setattr(report, "generate_reports", fake_generate)
    save_backtest_html(path, "测试", daily_tables)
    out = path.read_text(encoding="utf-8")
    m = re.search(r"window\.__ADVICE_INLINE__=(\{.*?\});</script>", out, re.DOTALL)
    assert m
    assert set(_json.loads(m.group(1))["basis"]) == {"000688", "399330"}
    assert "旧卡片" not in out
    assert ADVICE_ENGINE_START in out and ADVICE_ENGINE_END in out
    assert out != before


def test_save_backtest_html_removes_stale_card_when_rebuild_fails(monkeypatch, tmp_path):
    """重建建议区失败时移除旧卡片并抛错，避免页面残留与悬停不一致的过期判据。"""
    import report

    from backtest_html import (
        DAILY_ADVICE_END,
        DAILY_ADVICE_START,
        _DAILY_ADVICE_RE,
        save_backtest_html,
    )

    daily_tables = [
        {"code": code, "name": name, "table": _daily_frame([100.0, 95.0])}
        for code, name in (("000688", "科创50"), ("399330", "深证100"))
    ]
    path = tmp_path / "backtest.html"
    initial = render_backtest_html("测试", daily_tables)
    stale_block = (
        f"{DAILY_ADVICE_START}\n"
        '<script>window.__ADVICE_INLINE__={"basis":{"000688":{}},"config":{}};</script>'
        f'<section id="daily-advice">旧卡片</section>\n{DAILY_ADVICE_END}'
    )
    path.write_text(_DAILY_ADVICE_RE.sub(lambda _m: stale_block, initial, count=1), encoding="utf-8")

    def boom(modules):
        raise RuntimeError("重建失败")

    monkeypatch.setattr(report, "generate_reports", boom)
    with pytest.raises(RuntimeError, match="重建失败"):
        save_backtest_html(path, "测试", daily_tables)
    out = path.read_text(encoding="utf-8")
    assert "旧卡片" not in out
    assert "生成失败：重建失败" in out
    assert "window.__ADVICE_INLINE__=" not in out


def _weekly_advice_sections():
    return [
        {
            "code": code,
            "name": name,
            "signal_short": "观望",
            "text": "",
            "criteria": [
                {"name": "PE分位(周频)", "passed": True, "detail": "14.3（需≤60）", "applicable": True},
                {"name": "PB分位(周频)", "passed": False, "detail": "90.5（需≤10）", "applicable": True},
            ],
        }
        for code, name in (("000688", "科创50"), ("399330", "深证100"))
    ]


@pytest.mark.parametrize(
    "stale_kind",
    ["stale_config", "missing_config", "parse_error", "stale_source_hash", "missing_weekly"],
)
def test_save_backtest_html_rebuilds_stale_advice_block(monkeypatch, tmp_path, stale_kind):
    """旧建议区块配置/源码指纹/判据过期或无法解析时重建，保证左上角与悬停一致。"""
    import copy
    import json as _json

    import report

    from backtest_html import (
        DAILY_ADVICE_END,
        DAILY_ADVICE_START,
        _DAILY_ADVICE_RE,
        save_backtest_html,
    )
    from export_advice_sqlite import _config_payload

    daily_tables = [
        {"code": code, "name": name, "table": _daily_frame([100.0, 95.0, 90.0, 96.0, 110.0])}
        for code, name in (("000688", "科创50"), ("399330", "深证100"))
    ]
    path = tmp_path / "backtest.html"
    initial = render_backtest_html("测试", daily_tables)
    cfg = copy.deepcopy(_config_payload())
    basis = {
        code: {
            "code": code,
            "signal": "观望",
            "conditions": [
                {"name": "PE分位(周频)", "passed": True, "detail": "x"},
                {"name": "PB分位(周频)", "passed": False, "detail": "y"},
            ],
        }
        for code in ("000688", "399330")
    }
    payload = {"generated_at": "2026-12-24 16:23:38", "basis": basis, "config": cfg}
    if stale_kind == "stale_config":
        payload["config"]["cyb"].pop("CYB_BUY_WEEKLY_PE_PCT_MAX", None)
    elif stale_kind == "missing_config":
        payload.pop("config")
    elif stale_kind == "stale_source_hash":
        payload["config"]["source_hash"] = "deadbeef"
    elif stale_kind == "missing_weekly":
        basis["000688"]["conditions"] = [{"name": "股债利差分位(日频)", "passed": True, "detail": "80%"}]
        cfg.setdefault("cn_broad", {}).setdefault("000688", {})["buy_weekly_pe_pct_max"] = 20.0
        cfg["cn_broad"]["000688"]["buy_weekly_pb_pct_max"] = 15.0
    inline = "not-json" if stale_kind == "parse_error" else _json.dumps(payload, ensure_ascii=False)
    stale_block = (
        f"{DAILY_ADVICE_START}\n"
        f"<script>window.__ADVICE_INLINE__={inline};</script>"
        f'<section id="daily-advice">旧卡片</section>\n{DAILY_ADVICE_END}'
    )
    path.write_text(_DAILY_ADVICE_RE.sub(lambda _m: stale_block, initial, count=1), encoding="utf-8")

    calls = []

    def fake_generate(modules):
        calls.append(modules)
        return {}, _weekly_advice_sections()

    monkeypatch.setattr(report, "generate_reports", fake_generate)
    save_backtest_html(path, "测试", daily_tables)
    assert calls == [["all"]]
    out = path.read_text(encoding="utf-8")
    assert "旧卡片" not in out
    m = re.search(r"window\.__ADVICE_INLINE__=(\{.*?\});</script>", out, re.DOTALL)
    assert m
    rebuilt = _json.loads(m.group(1))
    assert rebuilt["config"] == _config_payload()
    for code in ("000688", "399330"):
        names = {c["name"] for c in rebuilt["basis"][code]["conditions"]}
        assert {"PE分位(周频)", "PB分位(周频)"}.issubset(names)
    by_date = re.search(r"const ADVICE_BY_DATE = (\{.*?\});\n", out, re.DOTALL)
    assert by_date
    assert "PE分位(周频)" in by_date.group(1) and "PB分位(周频)" in by_date.group(1)


def test_save_backtest_html_keeps_fresh_advice_block(monkeypatch, tmp_path):
    """配置、源码指纹与周频判据均一致时复用旧建议区块，保持幂等。"""
    import copy
    import json as _json

    import report

    from backtest_html import (
        DAILY_ADVICE_END,
        DAILY_ADVICE_START,
        _DAILY_ADVICE_RE,
        save_backtest_html,
    )
    from export_advice_sqlite import _config_payload

    daily_tables = [
        {"code": code, "name": name, "table": _daily_frame([100.0, 95.0, 90.0, 96.0, 110.0])}
        for code, name in (("000688", "科创50"), ("399330", "深证100"))
    ]
    path = tmp_path / "backtest.html"
    initial = render_backtest_html("测试", daily_tables)
    cfg = copy.deepcopy(_config_payload())
    basis = {
        code: {
            "code": code,
            "signal": "观望",
            "conditions": [
                {"name": "PE分位(周频)", "passed": True, "detail": "x"},
                {"name": "PB分位(周频)", "passed": False, "detail": "y"},
            ],
        }
        for code in ("000688", "399330")
    }
    fresh_block = (
        f"{DAILY_ADVICE_START}\n"
        f'<script>window.__ADVICE_INLINE__={_json.dumps({"generated_at": "2026-12-24 16:23:38", "basis": basis, "config": cfg}, ensure_ascii=False)};</script>'
        f'<section id="daily-advice">新卡片</section>\n{DAILY_ADVICE_END}'
    )
    path.write_text(_DAILY_ADVICE_RE.sub(lambda _m: fresh_block, initial, count=1), encoding="utf-8")

    def boom(modules):
        raise AssertionError("不应重建建议区")

    monkeypatch.setattr(report, "generate_reports", boom)
    save_backtest_html(path, "测试", daily_tables)
    out = path.read_text(encoding="utf-8")
    assert '"generated_at": "2026-12-24 16:23:38"' in out
    assert "新卡片" in out


def test_render_backtest_html_includes_stats_tips():
    from indicator_registry import STATS_TIPS

    daily_tables = [
        {"code": "NDX", "name": "纳斯达克100", "table": _daily_frame([100.0, 95.0, 90.0, 96.0, 110.0])}
    ]
    html = render_backtest_html("测试", daily_tables)
    assert 'const STATS_TIPS = ' in html
    for key, tip in STATS_TIPS.items():
        assert f'"{key}"' in html
        assert tip[:12] in html
    assert "statsEl.innerHTML = statsHtml" in html
    assert "buildStatsHtml(stats)" in html
    assert "statsEl.textContent" not in html
    # 实时卖点判据与卖点重算必须基于全量买入链 fullBuys，不能用区间截断的 rec.buys
    assert "IndicatorEngine.recomputeSellCriteria(series, fullBuys, sellOv)" in html
    assert "IndicatorEngine.recomputeSells(series, fullBuys, sellOv, start, end)" in html


def test_parse_indicator_metric_variants():
    from backtest_html import _parse_indicator_metric

    assert _parse_indicator_metric("PEG", "1.70（需≤1.7，增速 16.6%）") == {
        "k": "compare", "v": 1.7, "t": 1.7, "o": "≤", "u": "", "l": None, "h": None, "c": None,
    }
    assert _parse_indicator_metric("绝对PE(日频)", "90.7倍（需≤44倍）") == {
        "k": "compare", "v": 90.7, "t": 44.0, "o": "≤", "u": "倍", "l": None, "h": None, "c": None,
    }
    assert _parse_indicator_metric("股债利差分位", "66.7%（需≥30%）") == {
        "k": "compare", "v": 66.7, "t": 30.0, "o": "≥", "u": "%", "l": None, "h": None, "c": None,
    }
    assert _parse_indicator_metric("近30日低点涨幅",
        "收盘 1,377.30（近30日低 1,349.78，买入需≤1,592.74，=低点×1.18，较该低点涨幅≤18%）") == {
        "k": "low_pct", "v": None, "t": 18.0, "o": "≤", "u": "%",
        "l": 1349.78, "h": None, "c": 1377.30,
    }
    assert _parse_indicator_metric("近1年价格区间",
        "收盘 3,000.00（区间 2,000.00–4,000.00，买入需≤3,100.00，=区间低+55%×区间跨度）") == {
        "k": "range_pct", "v": None, "t": 55.0, "o": "≤", "u": "%",
        "l": 2000.0, "h": 4000.0, "c": 3000.0,
    }
    assert _parse_indicator_metric("近1年高点回撤",
        "收盘 3,400.00（近1年高 4,000.00，买入需≤3,440.00，距该高点回撤≥14%）") == {
        "k": "high_dd", "v": None, "t": 14.0, "o": "≥", "u": "%",
        "l": None, "h": 4000.0, "c": 3400.0,
    }
    assert _parse_indicator_metric("买入链内低点涨幅", "+3.2%（需≤10%）")["k"] == "compare"
    assert _parse_indicator_metric("PE高位连续确认", "连续 3 个交易日≥90%（需≥3 日）") == {
        "k": "compare", "v": None, "t": 3.0, "o": "≥", "u": "", "l": None, "h": None, "c": None,
    }
    assert _parse_indicator_metric("买入上限", "收盘 5,000.00（买入需≤5,000.00）") is None
    assert _parse_indicator_metric("路径A", "触发：20日收益 ≥ 5%，买入需≤100") is None
    assert _parse_indicator_metric("回撤加码", "当前 2 倍") is None


def test_render_backtest_html_includes_indicator_controls_and_compare():
    frame = _daily_frame([100.0, 98.0, 95.0])
    html = render_backtest_html(
        "测试",
        [{"code": "000001", "name": "测试指数", "table": frame}],
    )
    assert "<!-- INDICATOR_ENGINE_START -->" in html
    assert "<!-- INDICATOR_ENGINE_END -->" in html
    assert 'id="indicatorPanel"' in html
    assert 'id="indexCards"' in html
    assert "removedPoints" in html and "addedPoints" in html
    assert "compareSeries" in html
    assert "IndicatorEngine.recomputeBuys" in html
    assert "overflow-x: auto" not in html
    assert '<script src=' not in html
    assert '<link rel="stylesheet"' not in html


def test_save_result_always_writes_html(monkeypatch, tmp_path):
    import backtest_html
    import backtest_trade_signals

    monkeypatch.setattr(backtest_trade_signals, "BACKTEST_DIR", tmp_path)
    calls = []

    def fake_save(path, title, daily_tables, **kwargs):
        calls.append(path)
        pathlib.Path(path).write_text("<html></html>", encoding="utf-8")
        return str(path)

    monkeypatch.setattr(backtest_html, "save_backtest_html", fake_save)
    daily_tables = [
        {"code": "000922", "name": "中证红利", "table": _daily_frame([100.0])}
    ]
    md_path, html_path = backtest_trade_signals.save_result(
        "# 回测", filename="result.md", daily_tables=daily_tables, title="测试"
    )
    assert md_path == tmp_path / "result.md"
    assert calls == [tmp_path / "result.html"]
    assert html_path == str(tmp_path / "result.html")


def test_panel_indicators_follow_basis_order_and_roles():
    """面板清单与卡片 conditions 同序；core 可调，meta 原样只读，重名去重。"""
    from backtest_html import _panel_indicators_from_basis

    basis = {"conditions": [
        {"name": "自身PE分位", "detail": "5.8%（需≤32%）"},
        {"name": "近1年价格区间",
         "detail": "收盘 4,338.95（区间 4,338.95–7,056.28，买入需≤5,833.48，=区间低+55%×区间跨度）"},
        {"name": "回撤加码", "detail": "当前回撤 38.5%；>20%起每多跌10%加1倍（严格大于）；当前 3倍",
         "show_if_buy": False},
        {"name": "自身PB分位", "detail": "14.8%（需≤20%）"},
        {"name": "自身PB分位", "detail": "重复项应忽略"},
    ], "buyConditions": [
        {"name": "自身PE分位", "detail": "重复项应忽略"},
        {"name": "成交额缩量比", "detail": "0.84（需≤1）"},
    ]}
    items = _panel_indicators_from_basis(basis)
    assert [x["name"] for x in items] == [
        "自身PE分位(日频)", "近1年价格区间", "回撤加码", "自身PB分位(周频)", "成交额缩量比",
    ]
    assert [x["role"] for x in items] == ["gate", "gate", "info", "gate", "gate"]
    pe, yr, addon, pb, vol = items
    assert pe == {
        "id": "pe_pct_self", "name": "自身PE分位(日频)", "role": "gate", "kind": "compare",
        "op": "≤", "threshold": 32.0, "unit": "%", "hint": "需≤32%",
        "detail": "5.8%（需≤32%）", "tip": pe["tip"],
    }
    assert yr["kind"] == "range_pct" and yr["threshold"] == 55.0
    assert yr["op"] == "≤" and yr["unit"] == "%" and yr["hint"] == "需≤55%"
    assert addon["detail"].startswith("当前回撤 38.5%；") and "threshold" not in addon
    assert pb["threshold"] == 20.0 and pb["hint"] == "需≤20%"
    assert vol["threshold"] == 1.0 and vol["unit"] == "" and vol["hint"] == "需≤1"


@pytest.mark.parametrize("name,detail,kind,threshold,op,unit", [
    ("PE分位(日频)", "96.2%（需≤80%）", "compare", 80.0, "≤", "%"),
    ("PB分位(日频)", "90.1%（需≤60%）", "compare", 60.0, "≤", "%"),
    ("近252日回撤", "2.0%（需≥10%）", "compare", 10.0, "≥", "%"),
    ("近120日低点涨幅",
     "收盘 1,234.62（近120日低1,151.28，买入需≤1,427.59，=低点×1.24，较该低点涨幅≤24%）",
     "low_pct", 24.0, "≤", "%"),
    ("PE分位(周频)", "14.3（需≤60）", "compare", 60.0, "≤", ""),
    ("PB分位(周频)", "90.5（需≤15）", "compare", 15.0, "≤", ""),
    ("绝对PE(日频)", "30.72倍（需≤44倍）", "compare", 44.0, "≤", "倍"),
    ("自身PE分位(日频)", "5.8%（需≤32%）", "compare", 32.0, "≤", "%"),
    ("近1年价格区间",
     "收盘 4,338.95（区间 4,338.95–7,056.28，买入需≤5,833.48，=区间低+55%×区间跨度）",
     "range_pct", 55.0, "≤", "%"),
    ("自身PB分位(周频)", "14.8%（需≤20%）", "compare", 20.0, "≤", "%"),
    ("绝对PE(日频)", "24.0倍（需≤40倍）", "compare", 40.0, "≤", "倍"),
    ("绝对PB(周频)", "1.87倍（需≤2倍）", "compare", 2.0, "≤", "倍"),
    ("成交额缩量比", "0.84（需≤1）", "compare", 1.0, "≤", ""),
    ("近30日低点涨幅",
     "收盘 2,189.33（近30日低2183.58，买入需≤2,576.63，=低点×1.18，较该低点涨幅≤18%）",
     "low_pct", 18.0, "≤", "%"),
    ("PB分位(周频)", "19.0（需≤20）", "compare", 20.0, "≤", ""),
    ("趋势熔断", "10.3%（需≥5%）", "compare", 5.0, "≥", "%"),
    ("趋势熔断", "4.96%（需≥5%）", "compare", 5.0, "≥", "%"),
])
def test_panel_indicators_all_real_core_formats_are_gates(name, detail, kind, threshold, op, unit):
    """当前 7 指数 basis 的 17 条 core 行全部可调，不降级。"""
    from backtest_html import _panel_indicators_from_basis

    items = _panel_indicators_from_basis({"conditions": [{"name": name, "detail": detail}]})
    assert len(items) == 1
    item = items[0]
    assert item["role"] == "gate" and not item.get("degraded")
    assert (item["kind"], item["threshold"], item["op"], item["unit"]) == (kind, threshold, op, unit)
    assert item["hint"] == f"需{op}{threshold:g}{unit}"
    assert item["detail"] == detail


def test_panel_indicators_info_sell_degrade_and_bad_input(capsys):
    from backtest_html import _panel_indicators_from_basis

    items = _panel_indicators_from_basis({"conditions": [
        {"name": "买入上限", "detail": "29,663.46（收盘≤此价方可定投）"},
        {"name": "移动止盈", "detail": "卖出侧指标不应出现在买入面板"},
        {"name": "某未知新指标", "detail": "未知读数"},
        {"name": "绝对PE(日频)", "detail": "暂不可用"},
        None,
        {"name": ""},
    ]})
    assert [x["name"] for x in items] == ["买入上限", "某未知新指标", "绝对PE(日频)"]
    assert all(x["role"] == "info" for x in items)
    assert items[0]["id"] == "buy_ceil" and items[0]["detail"].startswith("29,663.46")
    assert items[1]["id"] is None and items[1]["detail"] == "未知读数"
    assert items[2].get("degraded") is True and items[2]["detail"] == "暂不可用"
    captured = capsys.readouterr()
    assert "指标清单降级为只读：绝对PE(日频)" in (captured.out + captured.err)
    assert _panel_indicators_from_basis(None) == []
    assert _panel_indicators_from_basis({}) == []
    assert _panel_indicators_from_basis({"conditions": "bad"}) == []


def test_panel_indicators_ma200_point_is_toggle_not_spinbutton():
    from backtest_html import _panel_indicators_from_basis

    items = _panel_indicators_from_basis({
        "conditions": [
            {
                "name": "MA200点位",
                "detail": "收盘 4,067.65（MA200 4,263.31，需≤4,263.31点）",
                "tip": "收盘低于MA200买点",
            },
        ],
    })
    assert len(items) == 1
    item = items[0]
    assert item["id"] == "ma200_point"
    assert item["role"] == "toggle"
    assert item["kind"] == "ma200_point"
    assert item["threshold"] is None
    assert "逐日" in item["hint"]


def test_panel_indicators_no_chain_low_exempt_gate():
    from backtest_html import _panel_indicators_from_basis

    items = _panel_indicators_from_basis({
        "conditions": [
            {"name": "买入链内低点涨幅", "detail": "5.0%（需≤10%）", "tip": "链内说明"},
        ],
    })
    assert len(items) == 1
    assert items[0]["id"] is None
    assert items[0]["role"] == "info"


def test_build_inline_payload_attaches_panel_indicators(monkeypatch):
    import export_advice_sqlite as eas

    basis = {
        "399330": {"code": "H30269", "conditions": [
            {"name": "自身PE分位", "detail": "5.8%（需≤32%）"},
            {"name": "回撤加码", "detail": "当前回撤 38.5%；>20%起每多跌10%加1倍（严格大于）；当前 3倍"},
        ]},
        "BROKEN": None,
    }
    monkeypatch.setattr(eas, "_build_payload", lambda sections=None: (basis, {"demo": True}))
    payload = eas.build_inline_payload()
    assert payload["config"] == {"demo": True}
    assert [x["name"] for x in payload["basis"]["399330"]["panelIndicators"]] == [
        "自身PE分位(日频)", "回撤加码", "上次连续买入最高点",
    ]
    assert [x["role"] for x in payload["basis"]["399330"]["panelIndicators"]] == [
        "gate", "info", "toggle",
    ]
    assert payload["basis"]["BROKEN"] is None


def test_advice_engine_addon_rule_text_comes_from_basis(tmp_path):
    """回撤加码规则文案由 basis.recompute.ruleText 下发，前端只做缺失兜底。"""
    root = pathlib.Path(__file__).resolve().parents[1]
    payload = _live_decision_fixture()
    rows = payload["basis"]["399006"]["conditions"]
    addon = next(c for c in rows if c["name"] == "回撤加码")
    custom = ">20%起每多跌10%加1倍（严格大于）｜口径来自后端"
    addon["recompute"]["ruleText"] = custom
    payload_path = tmp_path / "payload.json"
    payload_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    harness = tmp_path / "harness.cjs"
    harness.write_text(
        "var fs=require('fs');\n"
        "var p=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));\n"
        "global.window={}; global.document={readyState:'complete',"
        "getElementById:function(){return null;},addEventListener:function(){},"
        "body:{appendChild:function(){}}};\n"
        "eval(fs.readFileSync(process.argv[3],'utf8'));\n"
        "window.AdviceEngine._state.basis=p.basis; window.AdviceEngine._state.config=p.config;\n"
        "var card=window.AdviceEngine.computeCard('399006',{price:p.quotes['399006'].live,pct:0});\n"
        "var row=card.conditions.filter(function(c){return c.name==='回撤加码';})[0];\n"
        "console.log(JSON.stringify(row.detail));\n",
        encoding="utf-8",
    )
    node_env = dict(os.environ)
    node_env.pop("NODE_OPTIONS", None)
    proc = subprocess.run(
        ["node", str(harness), str(payload_path), str(root / "web" / "advice_engine.js")],
        capture_output=True, text=True, encoding="utf-8", check=True, env=node_env,
    )
    detail = json.loads(proc.stdout)
    assert detail.startswith("当前回撤 ") and detail.endswith(f"；{custom}；当前 4倍")


def test_advice_engine_manual_overrides_update_card_text_and_signal(tmp_path):
    """面板改阈值或停用门槛后，建议卡必须用同一份 override 重算文字与信号。"""
    root = pathlib.Path(__file__).resolve().parents[1]
    payload = _live_decision_fixture()
    payload_path = tmp_path / "payload.json"
    payload_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    harness = tmp_path / "harness.cjs"
    harness.write_text(
        "var fs=require('fs');\n"
        "var p=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));\n"
        "global.window={}; global.document={readyState:'complete',"
        "getElementById:function(){return null;},addEventListener:function(){},"
        "body:{appendChild:function(){}}};\n"
        "eval(fs.readFileSync(process.argv[3],'utf8'));\n"
        "window.AdviceEngine._state.basis=p.basis; window.AdviceEngine._state.config=p.config;\n"
        "function pick(code,price,ov,name){\n"
        "  var card=window.AdviceEngine.computeCard(code,{price:price,pct:0},ov);\n"
        "  var row=card.conditions.filter(function(c){return c.name===name;})[0];\n"
        "  return {signal:card.signal,passed:row.passed,detail:row.detail,"
        "names:card.conditions.map(function(c){return c.name;})};\n"
        "}\n"
        "var out={};\n"
        "out.static=pick('H30269',11279.21,{'PE 分位':{threshold:95}},'PE 分位');\n"
        "out.off=pick('H30269',11279.21,{'PE 分位':{enabled:false}},'PE 分位');\n"
        "out.low=pick('000688',1280.35,{'近120日低点':{threshold:5}},'近120日低点');\n"
        "out.range=pick('000688',1280.35,{'近1年价格区间':{threshold:50}},'近1年价格区间');\n"
        "out.dd=pick('H30269',11279.21,{'价格回撤':{threshold:2}},'价格回撤');\n"
        "out.trend=pick('NDX',30000,{'趋势熔断':{threshold:12}},'趋势熔断');\n"
        "out.ceil=pick('NDX',30000,{'趋势熔断':{threshold:12}},'买入上限');\n"
        "out.trendOff=pick('NDX',30000,{'趋势熔断':{enabled:false}},'趋势熔断');\n"
        "out.fail=pick('399006',2284.842,{'PEG(近5年增速)':{threshold:1}},'PEG(近5年增速)');\n"
        "out.pass=pick('399006',2284.842,{'PEG(近5年增速)':{threshold:1.6}},'PEG(近5年增速)');\n"
        "out.offPass=pick('399006',2284.842,{'PEG(近5年增速)':{enabled:false}},'PEG(近5年增速)');\n"
        "out.def=pick('000688',1280.35,{},'近120日低点');\n"
        "out.reset=pick('000688',1280.35,{'近120日低点':{threshold:null}},'近120日低点');\n"
        "window.getIndicatorOverrides=function(code){return code==='000688'?{'近120日低点':{threshold:20}}:null;};\n"
        "out.auto=pick('000688',1280.35,undefined,'近120日低点');\n"
        "console.log(JSON.stringify(out));\n",
        encoding="utf-8",
    )
    node_env = dict(os.environ)
    node_env.pop("NODE_OPTIONS", None)
    proc = subprocess.run(
        ["node", str(harness), str(payload_path), str(root / "web" / "advice_engine.js")],
        capture_output=True, text=True, encoding="utf-8", check=True, env=node_env,
    )
    got = json.loads(proc.stdout)
    assert got["static"]["detail"] == "93.7%（需≤95%）" and got["static"]["passed"] is True
    assert got["off"]["detail"] == "93.7%（需≤60%）（已停用）" and got["off"]["passed"] is True
    assert got["low"]["detail"] == "近120日低 1,151.28（买入需≤1,208.84，=低点×1.05，较该低点涨幅≤5%）"
    assert got["low"]["passed"] is False
    assert got["range"]["detail"] == "区间 1,151.28–2,207.86（买入需≤1,679.57，=区间低+50%×区间跨度）"
    assert got["range"]["passed"] is True
    assert got["dd"]["detail"] == "2.9%（需≥2%）" and got["dd"]["passed"] is True
    assert got["trend"]["detail"] == "3.9%（需≥12%）" and got["trend"]["passed"] is False
    assert got["trend"]["signal"] == "观望"
    assert got["ceil"]["detail"] == "27,477.54（收盘≤此价方可定投）"
    assert got["ceil"]["passed"] is False
    assert got["trendOff"]["passed"] is True and got["trendOff"]["signal"] == "买入"
    assert got["trendOff"]["detail"].endswith("（需≥5%）（已停用）")
    assert got["fail"]["detail"] == "1.55（需≤1，增速 16.6%）" and got["fail"]["passed"] is False
    assert got["fail"]["signal"] == "观望"
    assert got["pass"]["detail"] == "1.55（需≤1.6，增速 16.6%）" and got["pass"]["passed"] is True
    assert got["pass"]["signal"] == "买入"
    assert got["offPass"]["passed"] is True and got["offPass"]["signal"] == "买入"
    assert got["offPass"]["detail"].endswith("（已停用）")
    assert got["reset"] == got["def"]
    assert got["auto"]["detail"].startswith("近120日低 1,151.28（买入需≤1,381.54，=低点×1.2，")
    assert got["auto"]["passed"] is True
    assert got["auto"]["names"] == got["def"]["names"]


def test_trailing_sell_fallback_rows_and_advice_projection():
    from backtest_html import (
        _trailing_sell_fallback_rows_by_date,
        build_advice_by_date,
    )

    series = {
        "dates": ["2024-01-01", "2024-01-02", "2024-01-03"],
        "closes": [100.0, 120.0, 116.0],
        "buys": [True, False, False],
        "sells": [False, False, True],
        "cond_by_date": {
            "2024-01-03": [
                {"name": "卖出触发", "passed": True, "detail": "图表当日标记为卖出信号"}
            ]
        },
    }
    basis = {
        "000852": {
            "panelSellIndicators": [
                {"name": "自买入峰值回撤", "role": "gate", "cfgKey": "sell_trailing_drawdown_pct", "threshold": 3.0},
                {"name": "浮盈", "role": "gate", "cfgKey": "sell_min_unrealized_gain_pct", "threshold": 10.0},
                {"name": "持有天数", "role": "gate", "cfgKey": "sell_trailing_min_hold_days", "threshold": 1},
            ]
        }
    }
    rows = _trailing_sell_fallback_rows_by_date(series, basis["000852"])
    assert [r["name"] for r in rows["2024-01-03"]] == [
        "浮盈", "自买入峰值回撤", "持有天数"
    ]
    assert rows["2024-01-03"][0]["detail"] == "16.00%（触发：≥10%）"
    assert rows["2024-01-03"][1]["detail"] == "-3.33%（触发：≤-3%）"
    assert rows["2024-01-03"][2]["detail"] == "2日（触发：≥1日）"
    advice = build_advice_by_date({"000852": series}, basis)
    sell_m = advice["000852"]["2024-01-03"]["sellMetrics"]
    assert [r["name"] for r in sell_m] == [
        "自买入峰值回撤", "浮盈", "持有天数"
    ]
    by_name = {r["name"]: r for r in sell_m}
    for name, row in {r["name"]: r for r in rows["2024-01-03"]}.items():
        assert by_name[name]["detail"] == row["detail"]

    # 与 JS recomputeSellCriteria 同源：同一买入链/收盘序列下数值格式一致
    import json
    import subprocess
    from pathlib import Path

    script = (
        "const E=require('./web/indicator_engine.js');"
        "const s=" + json.dumps(
            {**series, "sell_indicators": basis["000852"]["panelSellIndicators"]},
            ensure_ascii=False,
        )
        + ";process.stdout.write(JSON.stringify(E.recomputeSellCriteria(s,s.buys,{})));"
    )
    proc = subprocess.run(
        ["node", "-e", script], cwd=Path(__file__).resolve().parents[1],
        capture_output=True, text=True, encoding="utf-8", check=True,
    )
    assert json.loads(proc.stdout)["2024-01-03"] == rows["2024-01-03"]
