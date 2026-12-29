"""美股 C3 趋势熔断定投：判定、文案、金额与回测固定额。"""

from __future__ import annotations

import math

import config
from backtest_buy_signals import _chart_simulate_amount, _index_simulate_amount
from us_index_signal import evaluate_signal, format_section


def _snapshot(below_high, **overrides):
    snap = {
        "code": "NDX",
        "name": "纳斯达克100",
        "pct_below_high": below_high,
        "lookback_high_price": 21000.0,
        "data_date": "2026-12-05",
        "daily_history_days": 250,
    }
    # close 须与 pct_below_high 自洽，否则买入上限通过态与趋势熔断不一致
    snap.setdefault("close", 21000.0 * (1 - below_high) if isinstance(below_high, (int, float)) else 20000.0)
    snap.update(overrides)
    return snap


def test_below_high_thresholds():
    assert evaluate_signal("ndx", _snapshot(0.03))["is_buy"] is False
    assert evaluate_signal("ndx", _snapshot(0.06))["is_buy"] is True
    assert evaluate_signal("ndx", _snapshot(0.05))["is_buy"] is True


def test_missing_and_nan_default_stop_with_alert():
    for value in (None, float("nan"), "bad"):
        result = evaluate_signal("ndx", _snapshot(value))
        assert result["is_buy"] is False
        detail = result["criteria"][0]["detail"]
        assert "数据不足" in detail
        assert "暂缓定投" in detail


def test_single_criterion_and_recovery_line():
    result = evaluate_signal("ndx", _snapshot(0.03))
    assert len(result["criteria"]) == 1
    assert result["total"] == 1
    detail = result["criteria"][0]["detail"]
    # 定投状态由卡片信号标签表达，detail 不再重复“当前定投/当前停投”。
    assert "当前停投" not in detail
    assert "当前定投" not in detail
    assert "3.0%" in detail
    assert result["trend_fuse_recover_price"] == 21000.0 * 0.95

    buying = evaluate_signal("ndx", _snapshot(0.06))
    assert "当前定投" not in buying["criteria"][0]["detail"]


def test_display_rows_render_as_multiple_card_conditions():
    from backtest_html import build_advice_by_code

    snap = _snapshot(0.06)
    result = evaluate_signal("ndx", snap)
    criterion = result["criteria"][0]
    # 判定结构不变；卡片只展示趋势熔断回撤 + 买入上限两行（高点不再单独成行）。
    assert len(result["criteria"]) == 1
    assert result["total"] == 1
    assert "当前定投" not in criterion["detail"]
    assert len(criterion["display_rows"]) == 2

    section = format_section("ndx", snap, result)
    check_lines = [line for line in section["text"].splitlines() if line.startswith("✓")]
    assert len(check_lines) == 2

    conds = build_advice_by_code([section])["NDX"]["conditions"]
    assert len(conds) == 2
    assert conds[0]["name"] == "趋势熔断"
    assert "距近252日高点" in conds[0]["tip"]
    assert conds[1]["name"] == "买入上限"
    assert "收盘≤此价方可定投" in conds[1]["detail"]
    assert "19,950.00" in conds[1]["detail"]
    assert all("收盘" != c["name"] and "定投状态" != c["name"] for c in conds)


def test_buy_ceil_display_row_passed_matches_close():
    high = 7818.9302
    above_ceil = _snapshot(
        0.0496, code="SPX", close=7430.93, lookback_high_price=high,
    )
    res = evaluate_signal("spx", above_ceil)
    assert res["is_buy"] is False
    assert res["criteria"][0]["display_rows"][0][1] == "4.96%（需≥5%）"
    assert res["criteria"][0]["display_rows"][1][2] is False

    below_ceil = _snapshot(
        1 - 7400.0 / high, code="SPX", close=7400.0, lookback_high_price=high,
    )
    res2 = evaluate_signal("spx", below_ceil)
    assert res2["is_buy"] is True
    assert res2["criteria"][0]["display_rows"][1][2] is True


def test_format_section_fixed_amount_and_no_old_gates():
    snap = _snapshot(0.06)
    result = evaluate_signal("ndx", snap)
    section = format_section("ndx", snap, result)
    text = section["text"]
    assert "定投 50 元" in text
    assert "买入金额: **50 元**" in text
    assert "将停投" in text
    for stale in ("Forward PE", "10Y 利率", "年区间"):
        assert stale not in text
    assert section["signal_short"] == "买入"


def test_format_section_stop_shows_recovery_and_drop_pct():
    snap = _snapshot(0.03)
    result = evaluate_signal("ndx", snap)
    section = format_section("ndx", snap, result)
    text = section["text"]
    assert "当前停投" in text
    assert "恢复定投" in text
    assert "距恢复需跌" in text
    assert "买入金额" not in text
    assert section["signal_short"] == "观望"


def test_cooldown_and_strength_do_not_flip_buy_or_amount():
    # 构造处于冷却期/强度分低的快照（旧逻辑会据此把 is_buy 改回 False）
    snap = _snapshot(
        0.06,
        cooldown_ok=False,
        cooldown_days_left=7,
        signal_strength=30,
        strength_tier="偏弱",
        days_since_last_buy=2,
    )
    result = evaluate_signal("ndx", snap)
    section = format_section("ndx", snap, result)
    # 美股 C3 不经过 enrich_signal_eval / enrich_signal_buy_amount
    assert result["is_buy"] is True
    assert section["signal_short"] == "买入"
    assert "50 元" in section["text"]
    assert "冷却期" not in section["text"]


def test_backtest_amount_constant_for_us():
    amounts = {"NDX": 100, "SPX": 100, "change_scale": True, "tier_scheme": True}
    assert _index_simulate_amount("NDX", amounts, None, None, None) == 50
    assert _index_simulate_amount("SPX", amounts, None, None, None) == 50
    assert _chart_simulate_amount("NDX", amounts, None, None, None) == 50
    assert _chart_simulate_amount("SPX", amounts, None, None, None) == 50


def test_other_indices_untouched():
    # 非美股代码仍走原金额分支（不因美股固定额改动而变成 50）
    amounts = {"by_code": {"H30269": 777}}
    assert _index_simulate_amount("H30269", amounts, None, None, None) == 777
    assert config.US_TREND_STOP_NEAR_HIGH_PCT == 0.05
    assert config.US_DAILY_DCA_AMOUNT == 50
