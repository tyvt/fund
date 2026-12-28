"""月频/周频清理后的边界：仅保留实际参与判定的数据，并保持信号口径。"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import cyb_data
import danjuan_data
import data_sources
import drop_to_buy
import duckdb_cache
import signal_enrich
import signal_scoring
import us_index_data
from us_index_signal import evaluate_signal, format_section

ROOT = Path(__file__).resolve().parent.parent


def _us_sources(n=320):
    dates = pd.bdate_range("2024-01-02", periods=n)
    prices = pd.DataFrame(
        {"date": dates, "close": np.linspace(100.0, 140.0, n) + np.sin(np.arange(n) / 12.0)}
    )
    us10y = pd.DataFrame({"date": dates, "us10y": np.linspace(3.5, 4.5, n)})
    return prices, us10y


def _us_snapshot(monkeypatch, key="ndx"):
    prices, us10y = _us_sources()
    monkeypatch.setattr(
        us_index_data,
        "_load_us_valuation_sources",
        lambda _key: (prices.copy(), us10y.copy()),
    )
    monkeypatch.setattr(us_index_data, "fetch_dividend_yield_proxy", lambda _key: None)
    return us_index_data._fetch_snapshot_uncached(key)


def test_removed_sources_not_registered_and_gate_sources_kept():
    ids = {source["id"] for source in data_sources.DATA_SOURCES}
    removed = {
        "legu_index_pe",
        "hom_ndx_forward_pe",
        "hom_spx_forward_pe",
        "shiller_sp",
        "multpl_sp500_pe",
        "yardeni_forward_pe",
        "barrons_forward_pe",
    }
    assert ids.isdisjoint(removed)
    assert {"danjuan_cn_broad_pb", "danjuan_cyb_pe", "danjuan_cyb_pb", "danjuan_dividend_pb", "fred_us10y"} <= ids
    assert "legulegu_pe" in ids and "legulegu_pb" in ids  # 仅作历史参考，已不在 used_by
    assert not hasattr(__import__("config"), "NDX_FORWARD_PE_URL")
    assert not hasattr(__import__("config"), "SHILLER_IE_DATA_URL")


def test_us_panel_and_snapshot_have_no_removed_pe_fields(monkeypatch):
    snap = _us_snapshot(monkeypatch)
    panel = snap["panel"]
    stale_panel = {
        "forward_pe",
        "trailing_pe",
        "forward_pe_percentile",
        "trailing_pe_percentile",
        "implied_growth",
        "historical_growth",
    }
    assert stale_panel.isdisjoint(panel.columns)
    assert {"date", "close", "us10y", "us10y_percentile", "us10y_slope"} <= set(panel.columns)
    assert snap["history_days"] == snap["daily_history_days"] == len(panel) == 320
    stale_snapshot = stale_panel | {"trailing_history_days"}
    assert stale_snapshot.isdisjoint(snap)
    assert snap["us10y"] is not None


def test_us_signal_and_drop_to_buy_only_need_price_fields(monkeypatch):
    snap = _us_snapshot(monkeypatch)
    panel = snap["panel"]
    latest = panel.iloc[-1]
    pure_price_snapshot = {
        "code": "NDX",
        "name": "纳斯达克100",
        "pct_below_high": float(latest["pct_below_high"]),
        "close": float(latest["close"]),
        "lookback_high_price": float(latest["close"] / (1 - latest["pct_below_high"])),
        "history_days": len(panel),
        "daily_history_days": len(panel),
        "date": latest["date"].date(),
    }
    assert evaluate_signal("ndx", {**pure_price_snapshot, "pct_below_high": 0.06})["is_buy"] is True
    assert evaluate_signal("ndx", {**pure_price_snapshot, "pct_below_high": 0.03})["is_buy"] is False

    result = drop_to_buy.us_index_drop_to_buy("ndx", {"panel": panel})
    assert isinstance(result, tuple) and len(result) == 2
    drop_pct, rise_breaks_pct = result
    assert drop_pct is not None and 0.0 <= drop_pct <= 0.35
    assert rise_breaks_pct is None or 0.0 <= rise_breaks_pct <= 0.35


def test_us_report_text_and_section_dict_drop_pe_display(monkeypatch):
    snap = _us_snapshot(monkeypatch)
    result = evaluate_signal("ndx", {**snap, "pct_below_high": 0.06})
    section = format_section("ndx", {**snap, "pct_below_high": 0.06}, result)
    text = section["text"]
    for stale in ("Forward PE", "TTM PE", "FPE", "TTM"):
        assert stale not in text
    assert "趋势熔断" in text
    rebuilt = signal_enrich.build_section_dict({**snap, "pct_below_high": 0.06}, result, [text])
    json.dumps(rebuilt, ensure_ascii=False, default=str)


def test_cyb_weekly_pb_only_keeps_weighted_field(monkeypatch):
    assert "cyb_pb" not in duckdb_cache._CYB_MAPPINGS
    assert "cyb_pe_szse" not in duckdb_cache._CYB_MAPPINGS
    dates = pd.bdate_range("2025-01-02", periods=160)
    panel = pd.DataFrame(
        {
            "date": dates,
            "pe": np.linspace(30.0, 20.0, len(dates)),
            "pb": np.linspace(4.0, 3.0, len(dates)),
            "dividend_yield": np.linspace(1.0, 1.5, len(dates)),
        }
    )
    monkeypatch.setattr(cyb_data, "_market_pe_percentile_by_date", lambda: {})
    monkeypatch.setattr(
        danjuan_data,
        "attach_weekly_valuation_percentiles",
        lambda out, _code, **_kwargs: out.assign(weekly_pe_pct=20.0, weekly_pb_pct=30.0),
    )
    out = cyb_data.attach_percentiles(panel, window=20, div_window=20, min_days=5)
    assert "pb" in out.columns and "pb_percentile" in out.columns
    pd.testing.assert_series_equal(out["pb"], panel["pb"])
    assert out["pb_percentile"].notna().sum() > 0
    for stale in ("pb_equal", "pb_equal_percentile", "pb_median", "pb_median_percentile"):
        assert stale not in out.columns


def test_cyb_drop_to_buy_still_works_without_monthly_pb_gate(monkeypatch):
    dates = pd.bdate_range("2025-01-02", periods=160)
    panel = pd.DataFrame(
        {
            "date": dates,
            "close": np.linspace(100.0, 140.0, len(dates)),
            "pe": np.linspace(30.0, 20.0, len(dates)),
            "pb": np.linspace(4.0, 3.0, len(dates)),
        }
    )
    result = drop_to_buy.cyb_drop_to_buy({"panel": panel})
    assert isinstance(result, tuple) and len(result) == 2
    drop_pct, rise_breaks_pct = result
    assert drop_pct is None or 0.0 <= drop_pct <= 0.35
    assert rise_breaks_pct is None or 0.0 <= rise_breaks_pct <= 0.35


def test_danjuan_roe_removed_but_weekly_pe_pb_kept(monkeypatch):
    with pytest.raises(ValueError, match="不支持的估值类型"):
        danjuan_data.fetch_danjuan_history("SZ399330", "roe")

    dates = pd.bdate_range("2026-01-05", periods=10)
    prices = pd.DataFrame({"date": dates, "close": np.linspace(100.0, 110.0, len(dates))})
    weekly_dates = pd.to_datetime(["2026-01-02", "2026-01-09", "2026-01-16"])
    calls = []

    def fake_history(code, kind):
        calls.append((code, kind))
        values = {"pe": [10.0, 11.0, 12.0], "pb": [1.0, 1.1, 1.2]}[kind]
        return pd.DataFrame({"date": weekly_dates, kind: values})

    monkeypatch.setattr(danjuan_data, "fetch_danjuan_price_history", lambda _code: prices.copy())
    monkeypatch.setattr(danjuan_data, "attach_bond_yield", lambda frame, _bond: frame.assign(bond_yield=2.0))
    monkeypatch.setattr(danjuan_data, "fetch_danjuan_history", fake_history)
    monkeypatch.setattr(danjuan_data, "fetch_danjuan_detail", lambda _code: {"yeild": 0.02, "pe": 10.0})
    out = danjuan_data.build_danjuan_valuation_history(
        "SZ399330", start_date="2026-01-01", end_date="2026-01-31", bond_history=object()
    )
    assert calls == [("SZ399330", "pe"), ("SZ399330", "pb")]
    assert "roe" not in out.columns and "val_roe" not in out.columns
    assert {"pe", "pb", "dividend_yield", "spread"} <= set(out.columns)
    assert len(out) == len(prices)


def test_weekly_pe_pb_percentiles_remain_available(monkeypatch):
    weekly_dates = pd.date_range("2026-01-02", periods=20, freq="W-FRI")
    values = {"pe": np.linspace(10.0, 29.0, len(weekly_dates)), "pb": np.linspace(1.0, 3.0, len(weekly_dates))}
    monkeypatch.setattr(
        danjuan_data,
        "fetch_danjuan_weekly_valuation",
        lambda _code, kind: pd.DataFrame({"date": weekly_dates, kind: values[kind]}),
    )
    panel = pd.DataFrame({"date": weekly_dates[-5:].copy()})
    out = danjuan_data.attach_weekly_valuation_percentiles(
        panel, "399006", window=5, min_periods=2, max_stale_days=14
    )
    assert {"weekly_pe_pct", "weekly_pb_pct"} <= set(out.columns)
    assert out["weekly_pe_pct"].notna().all() and out["weekly_pb_pct"].notna().all()


def test_cyb_panel_weekly_asof_no_lookahead(monkeypatch):
    dates = pd.bdate_range("2016-12-19", "2017-01-20")
    prices = pd.DataFrame({"date": dates, "close": np.linspace(100.0, 130.0, len(dates))})
    dividend = pd.DataFrame({"date": dates, "dividend_yield": 0.01})
    weekly = pd.DataFrame(
        {
            "date": pd.to_datetime(
                ["2016-12-22", "2016-12-29", "2017-01-05", "2017-01-12", "2017-01-12"]
            ),
            "pe": [30.0, np.nan, 31.0, 32.0, 32.5],
            "pb": [3.0, np.nan, 3.1, 3.2, 3.25],
        }
    )
    monkeypatch.setattr(cyb_data, "fetch_cyb_price_history", lambda: prices.copy())
    monkeypatch.setattr(cyb_data, "fetch_cyb_dividend_history", lambda: dividend.copy())
    monkeypatch.setattr(cyb_data, "fetch_cyb_pe_history", lambda: weekly[["date", "pe"]].copy())
    monkeypatch.setattr(cyb_data, "fetch_cyb_pb_history", lambda: weekly[["date", "pb"]].copy())

    panel = cyb_data.build_cyb_valuation_panel()
    by_date = panel.set_index(pd.to_datetime(panel["date"]))

    # 2016-12-22 首发，之前无已发布周频点，不能取到未来值
    assert pd.Timestamp("2016-12-21") not in by_date.index
    assert pd.Timestamp("2016-12-22") in by_date.index
    # 14 天容忍窗内取最近已发布值；发布日前一天不得提前取到该周值
    assert by_date.loc["2017-01-04", "pe"] == 30.0
    assert by_date.loc["2017-01-05", "pe"] == 31.0
    # 重复日期取最后一条，面板 PE/PB 严格等于周频源值（无收盘价折算）
    assert by_date.loc["2017-01-12", "pe"] == 32.5
    assert by_date.loc["2017-01-12", "pb"] == 3.25
    assert by_date.loc["2017-01-20", "pe"] == 32.5
    assert (panel["pe"] == panel["pe"].round(2)).all()


def test_unified_data_start_truncates_panels():
    from backtest_buy_signals import BacktestPanels
    from config import DATA_START_DATE

    assert DATA_START_DATE == "2016-12-22"
    panel = pd.DataFrame(
        {
            "date": pd.to_datetime(["2016-12-21", "2016-12-22", "2017-01-03"]),
            "pe": [1.0, 2.0, 3.0],
        }
    )
    out = BacktestPanels._from_data_start(panel)
    assert len(out) == 2
    assert pd.to_datetime(out["date"]).min() == pd.Timestamp(DATA_START_DATE)


def test_strength_without_forward_pe_matches_python_and_node():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node 不可用")
    snapshot = {
        "pe_percentile": 20.0,
        "pb_percentile": 35.0,
        "us10y_percentile": 60.0,
        "year_range_position": 0.3,
        "pct_above_low": 0.1,
        "pct_below_high": 0.12,
        "ma_slope_pct": 0.005,
    }
    conditions = [
        {"name": "估值", "passed": True},
        {"name": "趋势", "passed": False},
    ]
    signal_eval = {"score": 1, "total": 2, "criteria": conditions}
    python_strength = signal_scoring.compute_signal_strength(snapshot, signal_eval)
    assert isinstance(python_strength, int) and 0 <= python_strength <= 100
    assert python_strength == 59

    script = "\n".join(
        [
            "const fs=require('fs'), vm=require('vm');",
            "const p=JSON.parse(fs.readFileSync(0,'utf8'));",
            "let src=fs.readFileSync(p.file,'utf8');",
            "const marker='  window.AdviceEngine = {';",
            "if(!src.includes(marker)) throw new Error('marker not found');",
            "src=src.replace(marker,'  window.__testComputeStrength = computeStrength;\\n'+marker);",
            "const sandbox={window:{},document:{readyState:'loading',addEventListener:function(){}}};",
            "vm.runInNewContext(src,sandbox,{filename:'advice_engine.js'});",
            "const result=sandbox.window.__testComputeStrength(p.base,p.conditions,null,p.decision);",
            "process.stdout.write(JSON.stringify({strength:result,exported:typeof sandbox.window.AdviceEngine==='object'}));",
        ]
    )
    payload = {
        "file": str(ROOT / "web" / "advice_engine.js"),
        "base": {"conditions": conditions},
        "conditions": conditions,
        "decision": {"snapshot": snapshot, "score": 1, "total": 2},
    }
    proc = subprocess.run(
        [node, "-e", script],
        input=json.dumps(payload, ensure_ascii=False),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    result = json.loads(proc.stdout)
    assert result["exported"] is True
    assert result["strength"] == python_strength
