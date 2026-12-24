"""宽基面板与快照的 PB 分位契约单测。"""

import pandas as pd

import cn_broad_data
import cyb_data


def _panel(with_pb=True, rows=60):
    data = {
        "date": pd.date_range("2026-01-01", periods=rows, freq="B"),
        "close": [100.0 + i for i in range(rows)],
        "pe": [10.0] * rows,
        "dividend_yield": [3.0] * rows,
        "bond_yield": [1.8] * rows,
        "spread": [1.2] * rows,
    }
    if with_pb:
        data["pb"] = [1.0 + i * 0.01 for i in range(rows)]
    return pd.DataFrame(data)


def test_attach_cn_broad_percentiles_adds_pb_percentile():
    panel = cn_broad_data.attach_cn_broad_percentiles(
        _panel(), "399330", window=60, min_days=30
    )
    assert "pb_percentile" in panel.columns
    assert panel["pb_percentile"].iloc[:30].isna().all()
    assert panel["pb_percentile"].iloc[-1] == 100.0
    assert panel["pb_percentile"].iloc[30] == 100.0


def test_attach_cn_broad_percentiles_missing_pb_column():
    panel = cn_broad_data.attach_cn_broad_percentiles(
        _panel(with_pb=False), "399330", window=60, min_days=30
    )
    assert panel["pb_percentile"].isna().all()


def test_fetch_cn_broad_snapshot_includes_pb_percentile(monkeypatch):
    # 默认 percentile_min_days=250，需至少 250 行才能产出分位
    panel = _panel(rows=300)
    monkeypatch.setattr(
        cn_broad_data, "build_cn_broad_valuation_history", lambda *a, **kw: panel
    )
    monkeypatch.setattr(cn_broad_data, "_freeze_latest_pe_jump", lambda *a, **kw: None)
    monkeypatch.setattr(
        cyb_data,
        "_market_pe_percentile_by_date",
        lambda: {d.strftime("%Y-%m-%d"): 20.0 for d in panel["date"]},
    )
    snap = cn_broad_data._fetch_cn_broad_snapshot_uncached("399330", bond_history=object())
    assert snap["pb_percentile"] == 100.0
    assert snap["pe_percentile"] == 0.0
