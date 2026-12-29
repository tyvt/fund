"""HTML 嵌入 series.buys 与 cond_json/buy_meta 默认口径一致（Python + Node）。"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pandas as pd
import pytest

from backtest_buy_signals import (
    BacktestRange,
    CN_BROAD_BACKTEST_INDICES,
    CYB_INDEX,
    US_INDEX_META,
    US_INDEX_KEYS,
    _iter_backtest_configs,
    build_daily_table_range,
    chart_series_baseline_mismatch,
    daily_conditions_by_code,
    vectorized_cn_broad_buy_mask,
    _cn_broad_buy_snapshot,
)
from backtest_html import build_chart_payload, render_backtest_html
from cn_broad_signal import evaluate_cn_broad_buy


ROOT = Path(__file__).resolve().parents[1]
PROBE = ROOT / "tests" / "indicator_engine_baseline_probe.js"


def _cn_broad_panel_mini():
    return pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-06-03", "2024-06-04", "2024-06-05"]),
            "close": [3000.0, 3100.0, 2900.0],
            "pe": [20.0, 21.0, 22.0],
            "pb": [1.5, 1.5, 1.5],
            "volume_ratio": [1.0, 1.0, 1.0],
            "spread_percentile": [60.0, 60.0, 60.0],
            "year_range_position": [0.20, 0.20, 0.20],
            "ma_slope_pct": [-0.01, -0.01, -0.01],
            "pe_percentile": [10.0, 10.0, 10.0],
            "pb_percentile": [5.0, 5.0, 5.0],
            "pct_above_low": [0.01, 0.01, 0.01],
            "pct_below_high": [0.30, 0.30, 0.30],
        }
    )


def _table_with_conditions(code, panel, kind, buy_mask_fn, buy_fn):
    cond = daily_conditions_by_code(code, panel, kind, date_col="date")
    return build_daily_table_range(
        panel,
        "2024-06-03",
        "2024-06-05",
        buy_fn,
        date_col="date",
        price_col="close",
        buy_mask_fn=buy_mask_fn,
        index_code=code,
        cond_by_date=cond,
    )


def test_python_and_node_baseline_mismatch_zero_000852():
    code = "000852"
    panel = _cn_broad_panel_mini()
    table = _table_with_conditions(
        code,
        panel,
        "cn_broad",
        lambda p, c=code: vectorized_cn_broad_buy_mask(p, c),
        lambda r, c=code: _cn_broad_buy_snapshot(r, c)["is_buy"],
    )
    assert "cond_json" in table.columns
    payload = build_chart_payload([{"code": code, "name": "中证1000", "table": table}])
    series = payload[code]
    assert series["cond_by_date"]
    assert series["buy_meta_by_date"]
    assert chart_series_baseline_mismatch(series) == 0
    node = shutil.which("node")
    if node is None:
        pytest.skip("node 不可用")
    proc = subprocess.run(
        [node, str(PROBE)],
        input=json.dumps([series], ensure_ascii=False),
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(ROOT),
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_evaluate_cn_broad_buy_matches_vectorized_mask_on_mini_panel():
    panel = _cn_broad_panel_mini()
    mask = vectorized_cn_broad_buy_mask(panel, "000852")
    for i in range(len(panel)):
        snap = {**panel.iloc[i].to_dict(), "code": "000852"}
        want = bool(mask.iloc[i])
        assert evaluate_cn_broad_buy(snap, buy_only=True)["is_buy"] is want


class _MiniPanels:
    """仅覆盖 _iter_backtest_configs 所需的三个 panel 槽。"""

    def __init__(self, cn_by_code, cyb_panel, us_by_key):
        self._cn = cn_by_code
        self._cyb = cyb_panel
        self._us = us_by_key

    def cn_broad_panel(self, code):
        return self._cn[code]

    def cyb_panel(self):
        return self._cyb

    def us_index_panel(self, key):
        return self._us[key]


def _cyb_mini_panel():
    return pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-06-03"]),
            "close": [1800.0],
            "pe_percentile": [15.0],
            "spread_percentile": [40.0],
            "year_range_position": [0.25],
            "pct_above_low": [0.02],
            "pct_below_high": [0.20],
            "ma_slope_pct": [-0.01],
        }
    )


def _us_mini_panel():
    return pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-06-03"]),
            "close": [5000.0],
            "us10y_percentile": [50.0],
            "us10y_slope": [0.0],
            "pct_above_low": [0.05],
            "pct_below_high": [0.15],
            "year_range_position": [0.30],
            "ma_slope_pct": [0.01],
        }
    )


def test_iter_backtest_configs_each_code_emits_cond_json_on_collect_path():
    """各 cfg 走 collect_daily_tables 同源逻辑时表内必有 cond_json。"""
    from backtest_buy_signals import collect_daily_tables

    cn = {item["code"]: _cn_broad_panel_mini() for item in CN_BROAD_BACKTEST_INDICES}
    us = {k: _us_mini_panel() for k in US_INDEX_KEYS}
    panels = _MiniPanels(cn, _cyb_mini_panel(), us)
    dr = BacktestRange(start="2024-06-03", end="2024-06-05", label="t")
    tables = collect_daily_tables(dr, panels=panels)
    assert tables, "至少应收集到非空表"
    for item in tables:
        t = item["table"]
        assert "cond_json" in t.columns, item["code"]
        assert t["cond_json"].str.len().gt(2).any(), item["code"]
        payload = build_chart_payload([item])
        series = payload[item["code"]]
        assert chart_series_baseline_mismatch(series) == 0, item["code"]


def test_render_html_all_data_has_cond_by_date():
    code = "000852"
    panel = _cn_broad_panel_mini()
    table = _table_with_conditions(
        code,
        panel,
        "cn_broad",
        lambda p, c=code: vectorized_cn_broad_buy_mask(p, c),
        lambda r, c=code: evaluate_cn_broad_buy(
            {**r.to_dict(), "code": c}, buy_only=True
        )["is_buy"],
    )
    html = render_backtest_html("基线", [{"code": code, "name": "T", "table": table}])
    assert "cond_by_date" in html
    assert "buy_meta_by_date" in html
