"""蛋卷周频 PE/PB 分位双闸门与 asof 对齐单测。"""

import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import danjuan_data
from config.cn_broad import get_cn_broad_signal_config
from signal_format import weekly_valuation_gate, weekly_valuation_ok


def _snap(pe=None, pb=None):
    return {"weekly_pe_pct": pe, "weekly_pb_pct": pb}


def test_weekly_gate_disabled_when_limit_non_positive():
    gate = weekly_valuation_gate(_snap(99.0, 99.0), "weekly_pe_pct", 0.0, "PE分位(周频)")
    assert gate["applicable"] is False
    assert gate["passed"] is True
    assert weekly_valuation_ok(_snap(99.0, 99.0), 0.0, 0.0) is True


def test_weekly_gate_both_missing_fails_closed():
    gate = weekly_valuation_gate(_snap(None, None), "weekly_pe_pct", 20.0, "PE分位(周频)")
    assert gate["applicable"] is True
    assert gate["passed"] is False
    assert "分位未算出" in gate["detail"]
    assert "需≤" in gate["detail"]
    assert weekly_valuation_ok(_snap(None, None), 20.0, 10.0) is False


def test_weekly_gate_single_side_missing_fails_closed():
    gate = weekly_valuation_gate(_snap(5.0, None), "weekly_pb_pct", 10.0, "PB分位(周频)")
    assert gate["applicable"] is True
    assert gate["passed"] is False
    assert "需≤" in gate["detail"]
    assert weekly_valuation_ok(_snap(5.0, None), 20.0, 10.0) is False


def test_weekly_gate_nan_and_threshold_boundary():
    assert weekly_valuation_ok(_snap(float("nan"), 5.0), 20.0, 10.0) is False
    assert weekly_valuation_ok(_snap(20.0, 10.0), 20.0, 10.0) is True
    assert weekly_valuation_ok(_snap(20.1, 10.0), 20.0, 10.0) is False
    assert weekly_valuation_ok(_snap(10.0, 10.1), 20.0, 10.0) is False


def test_000688_valuation_percentile_gates_disabled():
    cfg_688 = get_cn_broad_signal_config("000688")
    assert cfg_688["buy_weekly_pe_pct_max"] == 0.0
    assert cfg_688["buy_pe_percentile_max"] == 0.0
    assert cfg_688["buy_weekly_pb_pct_max"] == 0.0
    for code in ("399330",):
        cfg = get_cn_broad_signal_config(code)
        assert cfg["buy_weekly_pe_pct_max"] == 0.0
        assert cfg["buy_weekly_pb_pct_max"] == 0.0


def test_attach_weekly_valuation_percentiles_asof_no_leakage(monkeypatch):
    """合成周频序列：仅用过去窗口分位，超 14 天容忍留 NaN，接口失败直接抛出。"""
    dates = pd.date_range("2024-01-01", periods=60, freq="7D")
    pe = pd.DataFrame({"date": dates, "pe": [float(i % 10 + 1) for i in range(60)]})
    pb = pd.DataFrame({"date": dates, "pb": [float(i % 5 + 1) for i in range(60)]})

    def _fake_fetch(code, kind, *, force=False):
        assert code == "399006"
        return pe.copy() if kind == "pe" else pb.copy()

    monkeypatch.setattr(danjuan_data, "fetch_danjuan_weekly_valuation", _fake_fetch)
    panel = pd.DataFrame(
        {
            "date": pd.to_datetime(
                ["2024-02-05", "2024-02-20", "2024-12-31", "2026-01-01"]
            )
        }
    )
    out = danjuan_data.attach_weekly_valuation_percentiles(
        panel, "399006", window=20, min_periods=5
    )
    assert list(out.columns[-2:]) == ["weekly_pe_pct", "weekly_pb_pct"]
    assert out["weekly_pe_pct"].notna().iloc[:3].all()
    assert pd.isna(out["weekly_pe_pct"].iloc[3])  # 超出 14 天容忍

    # 接口失败必须抛出，不静默跳过
    def _fail_fetch(code, kind, *, force=False):
        raise RuntimeError("danjuan api down")

    monkeypatch.setattr(danjuan_data, "fetch_danjuan_weekly_valuation", _fail_fetch)
    with pytest.raises(RuntimeError, match="danjuan api down"):
        danjuan_data.attach_weekly_valuation_percentiles(panel, "399006")
