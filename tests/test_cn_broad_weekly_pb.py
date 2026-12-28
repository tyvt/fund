"""中证1000（000852）PB 由乐咕月频切为蛋卷 SH000852 周频的回归单测。"""

from __future__ import annotations

import importlib.util

import pandas as pd
import pytest

import danjuan_data
import data_sources
from cn_broad_signal import evaluate_cn_broad_buy, vectorized_cn_broad_buy_mask
from data_cache import cache_path


def test_000852_routes_to_danjuan_weekly_pb(monkeypatch):
    monkeypatch.setenv("FUND_OFFLINE", "1")
    assert danjuan_data.CN_BROAD_WEEKLY_PB_CODES == {"000852": "SH000852"}
    assert cache_path("danjuan_SH000852_pb.csv").is_file()
    history = danjuan_data.fetch_cn_broad_pb_history("000852")
    detail = danjuan_data.fetch_cn_broad_pb_detail("000852")
    assert len(history) == 516
    assert str(history["date"].iloc[0].date()) == "2016-12-25"
    assert str(history["date"].iloc[-1].date()) == "2026-12-24"
    assert history["pb"].iloc[-1] == pytest.approx(detail["pb"])
    assert detail["pb"] == pytest.approx(1.861)


def test_align_weekly_pb_14day_tolerance_and_no_lookahead(monkeypatch):
    history = pd.DataFrame(
        {
            "date": pd.to_datetime(["2026-01-05"]),
            "pb": [1.8],
        }
    )
    monkeypatch.setattr(
        danjuan_data, "fetch_cn_broad_pb_history", lambda code, force=False: history
    )
    dates = ["2026-01-02", "2026-01-04", "2026-01-05", "2026-01-16", "2026-01-19", "2026-01-20"]
    aligned = danjuan_data.align_cn_broad_pb("000852", dates)
    # 发布日前不回填（无前视）；11/14 天容忍内取最近已发布值；15 天超期拒买
    assert [None if pd.isna(v) else round(float(v), 4) for v in aligned] == [
        None,
        None,
        1.8,
        1.8,
        1.8,
        None,
    ]


def test_align_cn_broad_pb_only_000852_without_network(monkeypatch):
    def _forbid(code, force=False):
        raise AssertionError(f"非目标指数不得触发取数: {code}")

    monkeypatch.setattr(danjuan_data, "fetch_cn_broad_pb_history", _forbid)
    assert danjuan_data.align_cn_broad_pb("000001", ["2026-12-24"]).isna().all()
    assert danjuan_data.align_cn_broad_pb("000300", ["2026-12-24"]).isna().all()


def test_000852_pb_gate_rejects_missing_or_above_two():
    panel = pd.DataFrame(
        {
            "pe": [24.0, 24.0, 24.0],
            "pb": [1.861, float("nan"), 2.01],
            "volume_ratio": [0.9, 0.9, 0.9],
            "spread_percentile": [60.0] * 3,
            "year_range_position": [0.20] * 3,
            "ma_slope_pct": [-0.01] * 3,
        }
    )
    mask = vectorized_cn_broad_buy_mask(panel, "000852")
    assert [bool(x) for x in mask] == [True, False, False]
    snap = {**panel.iloc[1].to_dict(), "code": "000852"}
    assert evaluate_cn_broad_buy(snap, buy_only=True)["is_buy"] is False


def test_legacy_monthly_pb_source_removed():
    ids = {source["id"] for source in data_sources.DATA_SOURCES}
    assert "legu_index_pb" not in ids
    assert "danjuan_cn_broad_pb" in ids
    assert importlib.util.find_spec("csindex_broad_pb") is None
