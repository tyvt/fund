"""纯移动止盈明细与卖出指标投影回归。"""

import json

import pandas as pd
import pytest

from backtest_buy_signals import (
    _criterion_name_from_sell_reason,
    _replay_chart_sell_reason,
    _replay_chart_trailing_sell_detail,
    patch_sell_day_cond_json_in_table,
)
from cn_broad_signal import get_cn_broad_signal_config
from sell_criteria_display import (
    momentum_sell_criteria_rows,
    pe_clear_sell_criteria_rows,
    trailing_sell_criteria_rows,
)
from sell_trailing import ExtremeSellTracker, pe_clear_sell_hit

BANNED = ("全部卖出", "全部清仓", "清仓", "卖出比例", "卖出执行", "高档清仓线")


def test_trailing_sell_criteria_rows_use_engine_detail():
    cfg = {
        "sell_min_unrealized_gain_pct": 0.30,
        "sell_trailing_drawdown_pct": 0.15,
        "sell_trailing_min_hold_days": 60,
    }
    detail = {
        "date": "2026-07-28",
        "close": 5959.7959,
        "cost_basis": 4391.4458572590465,
        "peak_price": 7056.2794,
        "days_since_buy": 454,
    }
    rows = trailing_sell_criteria_rows(detail, cfg)
    assert [r["name"] for r in rows] == ["浮盈", "自买入峰值回撤", "持有天数"]
    assert all(r["passed"] is True for r in rows)
    assert rows[0]["detail"].startswith("35.71%")
    assert "≥30%" in rows[0]["detail"]
    assert rows[1]["detail"].startswith("-15.54%")
    assert "≤-15%" in rows[1]["detail"]
    assert rows[2]["detail"] == "454日（触发：≥60日）"


def test_trailing_sell_criteria_rows_empty_without_detail():
    cfg = get_cn_broad_signal_config("399330")
    assert trailing_sell_criteria_rows(None, cfg) == []
    assert trailing_sell_criteria_rows({}, cfg) == []


def test_trailing_sell_template_rows_split_subconditions():
    from sell_criteria_display import trailing_sell_template_rows

    cfg = get_cn_broad_signal_config("000852")
    rows = trailing_sell_template_rows(cfg)
    assert [r["name"] for r in rows] == ["浮盈", "自买入峰值回撤", "持有天数"]
    assert all(r["passed"] is False for r in rows)


def test_momentum_sell_watch_rows_quantified_not_placeholder():
    from sell_criteria_display import momentum_sell_watch_rows

    cfg = get_cn_broad_signal_config("000688")
    snap = {
        "pe_percentile": 72.0,
        "pe_confirm_streak": 1,
        "ret20": 0.05,
        "ma20": 1000.0,
        "dd60": -0.03,
        "close": 980.0,
    }
    rows = momentum_sell_watch_rows(snap, cfg)
    assert rows
    joined = " ".join(r["name"] or "" for r in rows) + " " + " ".join(r["detail"] for r in rows)
    assert "估值转弱止盈" not in joined
    assert "估值/转弱未达" not in joined
    assert any("72" in r["detail"] or "%" in r["detail"] for r in rows)


def test_sell_display_criteria_have_no_default_liquidation_wording():
    pe_rows = pe_clear_sell_criteria_rows(
        {"market_pe_percentile": 91.5, "pe_percentile": 59.7},
        threshold_pct=90.0,
        enabled=True,
    )
    assert [r["name"] for r in pe_rows] == ["全指PE分位(日频)", "自身PE分位(日频)"]

    cfg = get_cn_broad_signal_config("000688")
    snap = {
        "pe_percentile": 99.1,
        "pe_confirm_streak": 3,
        "ret20": 0.1991,
        "ma20": 100.0,
        "dd60": -0.0967,
        "close": 99.0,
        "peak_since_last_buy": 110.0,
    }
    rows = momentum_sell_criteria_rows(
        snap, {"is_sell": True, "reason": "自身PE分位99.1%且转弱连续3日确认"}, cfg
    )
    assert rows
    assert all(r["passed"] for r in rows)
    for row in [*pe_rows, *rows]:
        text = f"{row['name']} {row['detail']}"
        assert all(word not in text for word in BANNED), text


def test_replay_chart_sell_reason_returns_none_when_valuation_fn_missing():
    assert (
        _replay_chart_sell_reason(
            "399330",
            None,
            "cn_broad",
            "2026-07-28",
            start_date="2025-01-01",
            end_date=None,
            amounts={"by_code": {"399330": 100.0}},
            buy_fn=lambda row: False,
        )
        is None
    )


def test_runtime_sell_reasons_and_criterion_names_are_clean():
    reasons = [
        pe_clear_sell_hit(95.0, 10.0, 90.0, True)[1],
        pe_clear_sell_hit(10.0, 95.0, 90.0, True)[1],
    ]
    tracker = ExtremeSellTracker(
        enabled=True,
        pe_split_pct=85.0,
        pe_clear_pct=95.0,
        gain_min_pct=0.50,
        trail_drawdown_pct=0.15,
    )
    result = tracker(
        {
            "code": "T",
            "close": 160.0,
            "recent_signal_buy_avg": 100.0,
            "pe_percentile": 95.0,
            "peak_since_last_buy": 160.0,
        }
    )
    assert result["is_sell"] is True
    reasons.append(result["reason"])
    reasons.extend(
        [
            "浮盈≥30%后自峰值回撤≥15%，移动止盈",
            "自身PE分位≥95%且转弱连续3日确认",
        ]
    )
    for reason in reasons:
        assert all(word not in reason for word in BANNED), reason
        name = _criterion_name_from_sell_reason(reason)
        assert all(word not in name for word in BANNED), name


def test_trailing_replay_detail_reuses_cache_per_interval(monkeypatch):
    calls = []
    fake_details = [
        {"date": "2021-03-08", "close": 6642.5, "cost_basis": 3354.5,
         "peak_price": 8066.46, "days_since_buy": 341},
        {"date": "2026-07-28", "close": 5959.8, "cost_basis": 4391.45,
         "peak_price": 7056.28, "days_since_buy": 454},
    ]

    def fake_sim(*args, **kwargs):
        calls.append(kwargs)
        return {"sell_dates": [d["date"] for d in fake_details], "sell_details": fake_details}

    import backtest_trade_signals
    import config.buy_amount as buy_amount
    import sell_trailing

    monkeypatch.setattr(
        backtest_trade_signals,
        "_cn_broad_trailing_cfg",
        lambda code: {
            "trailing_drawdown_pct": 0.15,
            "min_unrealized_gain_pct": 0.30,
            "min_hold_days": 60,
        },
    )
    monkeypatch.setattr(backtest_trade_signals, "_resolve_trade_amount", lambda *a, **k: 100.0)
    monkeypatch.setattr(buy_amount, "get_chart_buy_amount", lambda code, amounts: 100.0)
    monkeypatch.setattr(sell_trailing, "simulate_trades_trailing", fake_sim)

    cache = {}
    common = dict(
        start_date="2020-01-01",
        end_date="2026-12-23",
        amounts={"by_code": {"399330": 100.0}},
        buy_fn=lambda row: False,
        replay_cache=cache,
    )
    first = _replay_chart_trailing_sell_detail(
        "399330", pd.DataFrame(), "cn_broad", "2021-03-08", **common
    )
    second = _replay_chart_trailing_sell_detail(
        "399330", pd.DataFrame(), "cn_broad", "2026-07-28", **common
    )
    assert first["date"] == "2021-03-08"
    assert second["date"] == "2026-07-28"
    assert len(calls) == 1
    assert calls[0]["valuation_sell_fn"] is None
    assert calls[0]["index_code"] == "399330"


def test_patch_sell_day_replaces_failed_or_empty_projection(monkeypatch, caplog):
    frame = pd.DataFrame(
        {
            "date": ["2026-07-28", "2026-07-29"],
            "sell": ["卖出", ""],
            "cond_json": [
                json.dumps([{"name": "股债利差分位", "passed": False, "detail": "18.3%"}]),
                json.dumps([{"name": "保留买入条件", "passed": True, "detail": "x"}]),
            ],
        }
    )

    def boom(*args, **kwargs):
        raise TypeError("'NoneType' object is not callable")

    monkeypatch.setattr("backtest_buy_signals._sell_criteria_rows_for_chart_sell_day", boom)
    with caplog.at_level("WARNING"):
        out = patch_sell_day_cond_json_in_table(frame, "399330", None, "cn_broad")
    rows = json.loads(out.at[0, "cond_json"])
    assert [r["name"] for r in rows] == ["卖出触发"]
    assert rows[0]["detail"] == "图表当日标记为卖出信号"
    assert "股债利差分位" not in out.at[0, "cond_json"]
    assert "卖出指标投影失败" in caplog.text
    assert json.loads(out.at[1, "cond_json"])[0]["name"] == "保留买入条件"

    monkeypatch.setattr(
        "backtest_buy_signals._sell_criteria_rows_for_chart_sell_day",
        lambda *args, **kwargs: [],
    )
    out2 = patch_sell_day_cond_json_in_table(frame, "399330", None, "cn_broad")
    rows2 = json.loads(out2.at[0, "cond_json"])
    assert [r["name"] for r in rows2] == ["卖出触发"]
    assert json.loads(out2.at[1, "cond_json"])[0]["name"] == "保留买入条件"


def test_patch_replays_trailing_once_and_projects_two_sell_days(monkeypatch):
    calls = []
    fake_details = [
        {"date": "2021-03-08", "close": 6642.5, "cost_basis": 3354.5,
         "peak_price": 8066.46, "days_since_buy": 341},
        {"date": "2026-07-28", "close": 5959.7959, "cost_basis": 4391.445857,
         "peak_price": 7056.2794, "days_since_buy": 454},
    ]

    def fake_sim(*args, **kwargs):
        calls.append(kwargs)
        return {
            "sell_dates": [d["date"] for d in fake_details],
            "sell_details": fake_details,
        }

    import backtest_trade_signals
    import config.buy_amount as buy_amount
    import sell_trailing

    monkeypatch.setattr(
        backtest_trade_signals,
        "_cn_broad_trailing_cfg",
        lambda code: {
            "trailing_drawdown_pct": 0.15,
            "min_unrealized_gain_pct": 0.30,
            "min_hold_days": 60,
        },
    )
    monkeypatch.setattr(backtest_trade_signals, "_resolve_trade_amount", lambda *a, **k: 100.0)
    monkeypatch.setattr(buy_amount, "get_chart_buy_amount", lambda code, amounts: 100.0)
    monkeypatch.setattr(sell_trailing, "simulate_trades_trailing", fake_sim)
    monkeypatch.setattr(
        "config.cn_broad.get_cn_broad_signal_config",
        lambda code: {
            "sell_min_unrealized_gain_pct": 0.30,
            "sell_trailing_drawdown_pct": 0.15,
            "sell_trailing_min_hold_days": 60,
        },
    )

    junk = json.dumps([{"name": "股债利差分位", "passed": False, "detail": "18.3%"}])
    frame = pd.DataFrame(
        {
            "date": ["2021-03-08", "2026-07-28", "2026-07-29"],
            "sell": ["卖出", "卖出", ""],
            "cond_json": [junk, junk, junk],
        }
    )
    out = patch_sell_day_cond_json_in_table(
        frame,
        "399330",
        pd.DataFrame(),
        "cn_broad",
        start_date="2020-01-01",
        end_date="2026-12-23",
        amounts={"by_code": {"399330": 100.0}},
        buy_fn=lambda row: False,
    )

    assert len(calls) == 1
    assert calls[0]["valuation_sell_fn"] is None
    assert calls[0]["index_code"] == "399330"
    for idx in (0, 1):
        rows = json.loads(out.at[idx, "cond_json"])
        assert [r["name"] for r in rows] == ["浮盈", "自买入峰值回撤", "持有天数"]
        assert all(r["passed"] is True for r in rows)
        text = json.dumps(rows, ensure_ascii=False)
        assert "股债利差分位" not in text
        assert all(word not in text for word in BANNED)
    assert "35.71%" in out.at[1, "cond_json"]
    assert json.loads(out.at[2, "cond_json"])[0]["name"] == "股债利差分位"
