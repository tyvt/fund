"""深证100（399330）PE/PB 分位（15/15）与近1年区间已关闸、科创50（000688）估值分位闸已关、距低点等硬门边界与 env 覆盖单测。"""

import pytest

from config.cn_broad import get_cn_broad_signal_config
from cn_broad_signal import evaluate_cn_broad_buy, vectorized_cn_broad_buy_mask
from price_position import effective_max_above_low_pct


def _snapshot(
    pe_percentile=11.0,
    pb_percentile=5.0,
    spread_percentile=96.0,
    year_range_position=0.30,
    pct_above_low=0.01,
):
    return {
        "code": "399330",
        "pe_percentile": pe_percentile,
        "pb_percentile": pb_percentile,
        "spread_percentile": spread_percentile,
        "year_range_position": year_range_position,
        "pct_above_low": pct_above_low,
        "pct_below_high": 0.30,
        "close": 4500.0,
        "lookback_low_price": 4400.0,
        "lookback_high_price": 6000.0,
    }


def _pe_item(result):
    return next(c for c in result["criteria"] if c["name"] == "自身PE分位(日频)")


def _pb_item(result):
    return next(c for c in result["criteria"] if c["name"] == "自身PB分位(日频)")


def test_csi_breadth_000852_registered_with_pb_gate_off():
    cfg852 = get_cn_broad_signal_config("000852")
    assert cfg852["buy_pe_percentile_max"] == 0.0
    assert cfg852["buy_pb_percentile_max"] == 0.0
    assert cfg852["buy_pe_abs_max"] == 0.0
    assert cfg852["buy_pb_abs_max"] == 1.9
    assert cfg852["buy_volume_ratio_max"] == 0.0


def test_abs_valuation_and_volume_ratio_gates_scalar_vector_consistent():
    """000852 已关闭绝对PE、成交额缩量比（2026-12-29）：仅绝对PB 硬门继续拦截；MA200 斜率已全指数移除。"""
    import pandas as pd

    panel = pd.DataFrame(
        {
            "pe": [24.0, 25.01, 999.0, 24.0, 24.0, None],
            "pb": [1.7, 1.7, 1.7, 2.5, 1.7, 1.7],
            "volume_ratio": [1.4, 1.41, 5.0, 0.9, 1.41, 0.9],
            "spread_percentile": [60.0] * 6,
            "year_range_position": [0.20] * 6,
        }
    )
    m852 = vectorized_cn_broad_buy_mask(panel, "000852")
    expected = [True, True, True, False, True, True]
    assert [bool(x) for x in m852] == expected
    for i, want in enumerate(expected):
        snap = {**panel.iloc[i].to_dict(), "code": "000852"}
        ev = evaluate_cn_broad_buy(snap)
        assert ev["is_buy"] is want
        names = {c["name"] for c in ev["criteria"]}
        assert not {"绝对PE(日频)", "成交额缩量比"} & names
        assert "绝对PB(周频)" in names


def test_000852_pb_abs_boundary_1_9():
    """000852 绝对PB(周频) 1.9 边界：1.9 放行、1.91 拒绝，标量与向量一致。"""
    import pandas as pd

    panel = pd.DataFrame(
        {
            "pe": [30.0, 30.0],
            "pb": [1.9, 1.91],
            "volume_ratio": [1.0, 1.0],
            "spread_percentile": [60.0, 60.0],
            "year_range_position": [0.20, 0.20],
        }
    )
    assert [bool(x) for x in vectorized_cn_broad_buy_mask(panel, "000852")] == [True, False]
    for pb, want in ((1.9, True), (1.91, False)):
        snap = {**panel.iloc[0].to_dict(), "pb": pb, "code": "000852"}
        assert evaluate_cn_broad_buy(snap)["is_buy"] is want


def test_399330_pe_max_override_only_this_index():
    assert get_cn_broad_signal_config("399330")["buy_pe_percentile_max"] == 15.0
    assert get_cn_broad_signal_config("399330")["buy_pb_percentile_max"] == 15.0
    assert get_cn_broad_signal_config("399330")["buy_max_above_low_pct"] is None
    assert get_cn_broad_signal_config("399330")["buy_max_year_range_pct"] is None
    assert get_cn_broad_signal_config("000688")["buy_pe_percentile_max"] == 0.0
    assert get_cn_broad_signal_config("000688")["buy_pb_percentile_max"] == 0.0
    assert get_cn_broad_signal_config("000688")["buy_weekly_pb_pct_max"] == 0.0
    assert get_cn_broad_signal_config("000688")["buy_max_above_low_pct"] is None


def test_399330_120d_low_gate_removed():
    """近120日低点闸门已移除：距低点涨幅不再限制买入，判据不进展示列表。"""
    assert effective_max_above_low_pct(None, 0.30) is None
    snap = _snapshot(pct_above_low=0.50, year_range_position=0.30)
    snap.pop("close", None)
    snap.pop("lookback_low_price", None)
    ok = evaluate_cn_broad_buy(snap)
    assert ok["is_buy"] is True
    assert all("日低点" not in c["name"] for c in ok["criteria"])
    assert "近120日低点" not in ok["summary"]


def test_399330_vectorized_mask_ignores_above_low():
    import pandas as pd

    panel = pd.DataFrame(
        {
            "pe_percentile": [11.0, 11.0],
            "pb_percentile": [5.0, 5.0],
            "spread_percentile": [96.0, 96.0],
            "year_range_position": [0.30, 0.30],
            "pct_above_low": [0.01, 0.50],
            "pct_below_high": [0.30, 0.30],
        }
    )
    mask = vectorized_cn_broad_buy_mask(panel, "399330")
    assert list(mask) == [True, True]


def test_399330_year_range_gate_removed():
    """近1年区间买入限制已关闸：高区间位置不阻断（标量与向量化一致）。"""
    import pandas as pd

    for yr_pos in (0.55, 0.551, 0.80):
        ok = evaluate_cn_broad_buy(_snapshot(year_range_position=yr_pos))
        assert ok["is_buy"] is True
        yr_items = [c for c in ok["criteria"] if "区间" in c["name"]]
        assert yr_items == []

    panel = pd.DataFrame(
        {
            "pe_percentile": [11.0, 11.0, 11.0],
            "pb_percentile": [5.0, 5.0, 5.0],
            "spread_percentile": [96.0, 96.0, 96.0],
            "year_range_position": [0.55, 0.551, 0.80],
            "pct_above_low": [0.01, 0.01, 0.01],
            "pct_below_high": [0.30, 0.30, 0.30],
        }
    )
    assert list(vectorized_cn_broad_buy_mask(panel, "399330")) == [True, True, True]


def test_000688_above_low_boundary_and_relax_when_enabled_by_env(monkeypatch):
    """通用近低距低点机制在 env 显式开启该闸时仍保留覆盖。"""
    assert abs(effective_max_above_low_pct(0.20, 0.10, 0.20, 0.04, 0.45, 0.06) - 0.24) < 1e-9
    assert effective_max_above_low_pct(0.20, 0.50, 0.20, 0.04, 0.45, 0.06) == 0.06

    def _688(pct_above_low):
        return {
            "code": "000688",
            "pe": 30.0,
            "weekly_pe_pct": 99.0,
            "weekly_pb_pct": 5.0,
            "pe_percentile": 10.0,
            "pb_percentile": None,
            "market_pe_percentile": 20.0,
            "spread_percentile": 96.0,
            "year_range_position": 0.30,
            "pct_above_low": pct_above_low,
            "pct_below_high": 0.30,
        }

    key = "CN_BROAD_000688_BUY_MAX_ABOVE_LOW_PCT"
    monkeypatch.setenv(key, "0.20")
    get_cn_broad_signal_config.cache_clear()
    try:
        ok = evaluate_cn_broad_buy(_688(0.20))
        assert ok["is_buy"] is True
        price = next(c for c in ok["criteria"] if "日低点" in c["name"])
        assert "需≤20%" in price["detail"]

        blocked = evaluate_cn_broad_buy(_688(0.201))
        assert blocked["is_buy"] is False
        price_b = next(c for c in blocked["criteria"] if "日低点" in c["name"])
        assert price_b["passed"] is False
    finally:
        monkeypatch.delenv(key, raising=False)
        get_cn_broad_signal_config.cache_clear()


def test_000688_above_low_gate_removed():
    """科创50 移除近120日低点涨幅门：高涨幅仍可买且不展示低点项。"""
    cfg = get_cn_broad_signal_config("000688")
    assert cfg["buy_max_above_low_pct"] is None
    snap = {
        "code": "000688",
        "pe": 30.0,
        "weekly_pe_pct": 99.0,
        "weekly_pb_pct": 5.0,
        "pe_percentile": 10.0,
        "pb_percentile": None,
        "market_pe_percentile": 20.0,
        "spread_percentile": 96.0,
        "year_range_position": 0.30,
        "pct_above_low": 0.50,
        "pct_below_high": 0.30,
    }
    ev = evaluate_cn_broad_buy(snap)
    assert ev["is_buy"] is True
    assert all(c.get("indicator_id") != "above_low" for c in ev["criteria"])
    assert "日低点" not in ev["summary"]


def test_000688_absolute_pe_gate_boundary():
    """000688 绝对 PE 硬门：≤30 放行，>30 拦截；缺失也拦截。"""
    cfg = get_cn_broad_signal_config("000688")
    assert cfg["buy_pe_abs_max"] == 30.0

    def _snap(pe):
        return {
            "code": "000688",
            "pe": pe,
            "weekly_pe_pct": 99.0,
            "weekly_pb_pct": 5.0,
            "pe_percentile": 10.0,
            "pb_percentile": None,
            "market_pe_percentile": 20.0,
            "spread_percentile": 96.0,
            "year_range_position": 0.30,
            "pct_above_low": 0.12,
            "pct_below_high": 0.30,
        }

    ok = evaluate_cn_broad_buy(_snap(30.0))
    assert ok["is_buy"] is True
    gate = next(c for c in ok["criteria"] if c["name"] == "绝对PE(日频)")
    assert gate["passed"] is True
    assert "需≤30倍" in gate["detail"]

    blocked = evaluate_cn_broad_buy(_snap(30.1))
    assert blocked["is_buy"] is False
    gate_b = next(c for c in blocked["criteria"] if c["name"] == "绝对PE(日频)")
    assert gate_b["passed"] is False

    missing = evaluate_cn_broad_buy(_snap(None))
    assert missing["is_buy"] is False


def test_000688_buy_max_above_low_env_override(monkeypatch):
    key = "CN_BROAD_000688_BUY_MAX_ABOVE_LOW_PCT"
    try:
        monkeypatch.setenv(key, "0.05")
        get_cn_broad_signal_config.cache_clear()
        assert get_cn_broad_signal_config("000688")["buy_max_above_low_pct"] == 0.05
    finally:
        monkeypatch.delenv(key, raising=False)
        get_cn_broad_signal_config.cache_clear()
    assert get_cn_broad_signal_config("000688")["buy_max_above_low_pct"] is None


def test_399330_pe_boundary_normal_range():
    """非近一年低位：自身 PE 分位上限 15，<= 放行、> 停投。"""
    ok = evaluate_cn_broad_buy(_snapshot(pe_percentile=15.0))
    assert ok["is_buy"] is True
    assert "需≤15%" in _pe_item(ok)["detail"]

    blocked = evaluate_cn_broad_buy(_snapshot(pe_percentile=15.1))
    assert blocked["is_buy"] is False
    assert _pe_item(blocked)["passed"] is False
    assert "需≤15%" in _pe_item(blocked)["detail"]


def test_399330_pe_missing_or_invalid_blocks_buy():
    """缺失/None/NaN/非数字均 fail-closed，且该判据不适用（不进入展示列表）。"""
    for value in (None, float("nan"), "bad"):
        ev = evaluate_cn_broad_buy(_snapshot(pe_percentile=value))
        assert ev["is_buy"] is False
        assert all(c["name"] != "自身PE分位(日频)" for c in ev["criteria"])
        assert "自身PE分位" in ev["summary"]


def test_399330_pe_near_year_low_relax_env_override(monkeypatch):
    key = "CN_BROAD_399330_BUY_NEAR_YEAR_LOW_PE_RELAX"
    try:
        monkeypatch.setenv(key, "5")
        get_cn_broad_signal_config.cache_clear()
        assert get_cn_broad_signal_config("399330")["buy_near_year_low_pe_relax"] == 5.0
        ok = evaluate_cn_broad_buy(
            _snapshot(pe_percentile=20.0, year_range_position=0.10)
        )
        assert ok["is_buy"] is True
        assert "需≤20%" in _pe_item(ok)["detail"]
        blocked = evaluate_cn_broad_buy(
            _snapshot(pe_percentile=20.1, year_range_position=0.10)
        )
        assert blocked["is_buy"] is False
    finally:
        monkeypatch.delenv(key, raising=False)
        get_cn_broad_signal_config.cache_clear()
    assert (
        evaluate_cn_broad_buy(
            _snapshot(pe_percentile=20.0, year_range_position=0.10)
        )["is_buy"]
        is False
    )


def test_399330_pe_max_env_override(monkeypatch):
    key = "CN_BROAD_399330_BUY_PE_PERCENTILE_MAX"
    try:
        monkeypatch.setenv(key, "15")
        get_cn_broad_signal_config.cache_clear()
        assert get_cn_broad_signal_config("399330")["buy_pe_percentile_max"] == 15.0
        assert "需≤15%" in _pe_item(evaluate_cn_broad_buy(_snapshot(15.0)))["detail"]
        assert evaluate_cn_broad_buy(_snapshot(15.1))["is_buy"] is False
    finally:
        monkeypatch.delenv(key, raising=False)
        get_cn_broad_signal_config.cache_clear()
    assert get_cn_broad_signal_config("399330")["buy_pe_percentile_max"] == 15.0


def test_399330_pe_zero_falls_back_to_spread_gate(monkeypatch):
    """env 关闭 PE 门后不再使用利差门（消融冗余）；估值门关闭且不要求利差时允许买入。"""
    key = "CN_BROAD_399330_BUY_PE_PERCENTILE_MAX"
    try:
        monkeypatch.setenv(key, "0")
        get_cn_broad_signal_config.cache_clear()
        assert evaluate_cn_broad_buy(
            _snapshot(spread_percentile=96.0, pe_percentile=99.0)
        )["is_buy"] is True
        assert evaluate_cn_broad_buy(
            _snapshot(spread_percentile=95.9, pe_percentile=1.0)
        )["is_buy"] is True
        # 低位（year_range 0.10）会豁免回撤项，适用项只剩 2 条 < 最低通过分 3，与利差无关；
        # 这里用中位区间验证「PE 门关闭后利差 91（低于旧 96 阈值）仍允许买入」。
        assert evaluate_cn_broad_buy(
            _snapshot(spread_percentile=91.0, pe_percentile=99.0, year_range_position=0.30)
        )["is_buy"] is True
    finally:
        monkeypatch.delenv(key, raising=False)
        get_cn_broad_signal_config.cache_clear()


def test_399330_vectorized_mask_matches_scalar_pe():
    import pandas as pd

    panel = pd.DataFrame(
        {
            "pe_percentile": [15.0, 15.1, float("nan"), 15.0],
            "pb_percentile": [5.0, 5.0, 5.0, 5.0],
            "spread_percentile": [96.0, 96.0, 96.0, 96.0],
            "year_range_position": [0.30, 0.30, 0.30, 0.30],
            "pct_above_low": [0.01, 0.01, 0.01, 0.01],
            "pct_below_high": [0.30, 0.30, 0.30, 0.30],
        }
    )
    mask = vectorized_cn_broad_buy_mask(panel, "399330")
    assert list(mask) == [True, False, False, True]


def test_399330_pb_boundary_and_display_only():
    ok = evaluate_cn_broad_buy(_snapshot(pb_percentile=15.0))
    assert ok["is_buy"] is True
    pb = _pb_item(ok)
    assert pb["passed"] is True
    assert "需≤15%" in pb["detail"]
    # applicable=True 使逐日 HTML cond_json 保留该硬门；display_only=True 不参与评分
    assert pb["applicable"] is True and pb["display_only"] is True
    # 展示项不参与评分/need/total：与 PB=5 时的基线一致
    baseline = evaluate_cn_broad_buy(_snapshot(pb_percentile=5.0))
    assert (ok["total"], ok["score"]) == (baseline["total"], baseline["score"])

    blocked = evaluate_cn_broad_buy(_snapshot(pb_percentile=15.1))
    assert blocked["is_buy"] is False
    assert _pb_item(blocked)["passed"] is False
    assert "自身PB分位" in blocked["summary"]


def test_399330_pb_missing_or_invalid_blocks_buy():
    for value in (None, float("nan"), "abc", True):
        ev = evaluate_cn_broad_buy(_snapshot(pb_percentile=value))
        assert ev["is_buy"] is False
        assert _pb_item(ev)["passed"] is False
        assert "自身PB分位" in ev["summary"]


def test_399330_pb_max_env_override(monkeypatch):
    key = "CN_BROAD_399330_BUY_PB_PERCENTILE_MAX"
    try:
        monkeypatch.setenv(key, "10")
        get_cn_broad_signal_config.cache_clear()
        assert get_cn_broad_signal_config("399330")["buy_pb_percentile_max"] == 10.0
        assert evaluate_cn_broad_buy(_snapshot(pb_percentile=10.0))["is_buy"] is True
        assert evaluate_cn_broad_buy(_snapshot(pb_percentile=10.1))["is_buy"] is False
        monkeypatch.setenv(key, "0")
        get_cn_broad_signal_config.cache_clear()
        assert evaluate_cn_broad_buy(_snapshot(pb_percentile=99.0))["is_buy"] is True
        assert all(c["name"] != "自身PB分位(日频)" for c in evaluate_cn_broad_buy(_snapshot())["criteria"])
    finally:
        monkeypatch.delenv(key, raising=False)
        get_cn_broad_signal_config.cache_clear()
    assert get_cn_broad_signal_config("399330")["buy_pb_percentile_max"] == 15.0


def test_000688_valuation_percentile_gates_do_not_block_buy():
    """000688 日频/周频 PE·PB 分位闸关闭：极高分位不单独阻断（其余硬门仍生效）。"""
    snap = {
        "code": "000688",
        "pe": 30.0,
        "weekly_pe_pct": 99.0,
        "weekly_pb_pct": 99.0,
        "pe_percentile": 99.0,
        "pb_percentile": 99.0,
        "market_pe_percentile": 99.0,
        "spread_percentile": 96.0,
        "year_range_position": 0.30,
        "pct_above_low": 0.12,
        "pct_below_high": 0.30,
    }
    ev = evaluate_cn_broad_buy(snap)
    assert ev["is_buy"] is True
    names = {c["name"] for c in ev["criteria"] if c.get("name")}
    assert "自身PE分位" not in names
    assert "PE分位(周频)" not in names
    assert "PB分位(周频)" not in names


def test_399330_vectorized_mask_matches_scalar_pb():
    import pandas as pd

    panel = pd.DataFrame(
        {
            "pe_percentile": [11.0, 11.0, 11.0, 11.0, 11.0],
            "pb_percentile": [15.0, 15.1, float("nan"), "abc", None],
            "spread_percentile": [96.0] * 5,
            "year_range_position": [0.30] * 5,
            "pct_above_low": [0.01] * 5,
            "pct_below_high": [0.30] * 5,
        }
    )
    mask = vectorized_cn_broad_buy_mask(panel, "399330")
    assert list(mask) == [True, False, False, False, False]


def test_daily_criteria_snapshot_and_live_snapshot_include_hard_gate_fields():
    from backtest_buy_signals import _daily_criteria_snapshot
    from cn_broad_data import _fetch_cn_broad_snapshot_uncached
    from sell_trailing import row_field

    row = {
        "pe": 24.5,
        "pb": 1.89,
        "volume_ratio": 0.80,
        "spread_percentile": 97.6,
        "pe_percentile": 10.0,
        "pb_percentile": 5.0,
        "pct_above_low": 0.01,
        "pct_below_high": 0.30,
        "year_range_position": 0.20,
        "close": 1000.0,
        "ma_trend": 1100.0,
    }
    snap = _daily_criteria_snapshot(row, "000852", "cn_broad")
    assert snap["pb"] == 1.89
    assert snap["volume_ratio"] == 0.80
    ev = evaluate_cn_broad_buy(snap, buy_only=True)
    assert ev["is_buy"] is True

    live = _fetch_cn_broad_snapshot_uncached("000852")
    assert live["pb"] == row_field(live["panel"].iloc[-1], "pb")
    assert live["volume_ratio"] == row_field(live["panel"].iloc[-1], "volume_ratio")
    live_ev = evaluate_cn_broad_buy(live)
    hard = [
        c for c in live_ev["criteria"]
        if c["name"] in ("绝对PE(日频)", "绝对PB(周频)", "成交额缩量比")
    ]
    assert [c["name"] for c in hard] == ["绝对PB(周频)"]
