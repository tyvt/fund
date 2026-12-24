"""深证100（399330）自身 PE/PB 分位买入阈值（PE≤25、PB≤15）边界与 env 覆盖单测。"""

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
    return next(c for c in result["criteria"] if c["name"] == "自身PE分位")


def _pb_item(result):
    return next(c for c in result["criteria"] if c["name"] == "自身PB分位")


def test_399330_pe_max_override_only_this_index():
    assert get_cn_broad_signal_config("399330")["buy_pe_percentile_max"] == 25.0
    assert get_cn_broad_signal_config("399330")["buy_pb_percentile_max"] == 15.0
    assert get_cn_broad_signal_config("399330")["buy_max_above_low_pct"] == 0.037
    assert get_cn_broad_signal_config("000688")["buy_pe_percentile_max"] == 0.0
    assert get_cn_broad_signal_config("000688")["buy_pb_percentile_max"] == 0.0
    assert get_cn_broad_signal_config("000688")["buy_max_above_low_pct"] == 0.07


def test_399330_above_low_boundary_normal_range():
    """常规区间：距低点上限 3.7%。"""
    snap = _snapshot(pct_above_low=0.037, year_range_position=0.30)
    snap.pop("close", None)
    snap.pop("lookback_low_price", None)
    ok = evaluate_cn_broad_buy(snap)
    assert ok["is_buy"] is True
    price = next(c for c in ok["criteria"] if "日低点" in c["name"])
    assert "需≤3.7%" in price["detail"]

    snap2 = _snapshot(pct_above_low=0.038, year_range_position=0.30)
    snap2.pop("close", None)
    snap2.pop("lookback_low_price", None)
    blocked = evaluate_cn_broad_buy(snap2)
    assert blocked["is_buy"] is False
    price_b = next(c for c in blocked["criteria"] if "日低点" in c["name"])
    assert price_b["passed"] is False


def test_399330_above_low_boundary_near_year_low():
    """近一年低位：0.037 + 放松 0.04 = 7.7%。"""
    cfg = get_cn_broad_signal_config("399330")
    limit = effective_max_above_low_pct(
        cfg["buy_max_above_low_pct"],
        0.10,
        cfg.get("buy_near_year_low_range_pct"),
        cfg.get("buy_near_year_low_above_low_relax", 0),
        cfg.get("buy_mid_range_position_pct"),
        cfg.get("buy_mid_range_max_above_low_pct"),
    )
    assert abs(limit - 0.077) < 1e-9

    ok = evaluate_cn_broad_buy(
        {
            **_snapshot(year_range_position=0.10),
            "pct_above_low": limit,
        }
    )
    assert ok["is_buy"] is True
    price_detail = next(
        c for c in ok["criteria"] if "日低点" in c["name"]
    )["detail"]
    assert "7.7%" in price_detail

    blocked = evaluate_cn_broad_buy(
        {
            **_snapshot(year_range_position=0.10),
            "pct_above_low": limit + 0.001,
        }
    )
    assert blocked["is_buy"] is False


def test_399330_above_low_mid_range_caps_at_base():
    """中区间上限取 min(0.037, 0.06)=0.037。"""
    cfg = get_cn_broad_signal_config("399330")
    limit = effective_max_above_low_pct(
        cfg["buy_max_above_low_pct"],
        0.50,
        cfg.get("buy_near_year_low_range_pct"),
        cfg.get("buy_near_year_low_above_low_relax", 0),
        cfg.get("buy_mid_range_position_pct"),
        cfg.get("buy_mid_range_max_above_low_pct"),
    )
    assert limit == 0.037


def test_399330_vectorized_mask_matches_scalar_above_low():
    import pandas as pd

    panel = pd.DataFrame(
        {
            "pe_percentile": [25.0, 25.0],
            "pb_percentile": [5.0, 5.0],
            "spread_percentile": [96.0, 96.0],
            "year_range_position": [0.30, 0.30],
            "pct_above_low": [0.037, 0.038],
            "pct_below_high": [0.30, 0.30],
        }
    )
    mask = vectorized_cn_broad_buy_mask(panel, "399330")
    assert mask.iloc[0]
    assert not mask.iloc[1]


def test_399330_buy_max_above_low_env_override(monkeypatch):
    key = "CN_BROAD_399330_BUY_MAX_ABOVE_LOW_PCT"
    try:
        monkeypatch.setenv(key, "0.05")
        get_cn_broad_signal_config.cache_clear()
        assert get_cn_broad_signal_config("399330")["buy_max_above_low_pct"] == 0.05
    finally:
        monkeypatch.delenv(key, raising=False)
        get_cn_broad_signal_config.cache_clear()
    assert get_cn_broad_signal_config("399330")["buy_max_above_low_pct"] == 0.037


def test_399330_pe_boundary_normal_range():
    """非近一年低位：自身 PE 分位上限 25，<= 放行、> 停投。"""
    ok = evaluate_cn_broad_buy(_snapshot(pe_percentile=25.0))
    assert ok["is_buy"] is True
    assert "需≤25%" in _pe_item(ok)["detail"]

    blocked = evaluate_cn_broad_buy(_snapshot(pe_percentile=25.1))
    assert blocked["is_buy"] is False
    assert _pe_item(blocked)["passed"] is False
    assert "需≤25%" in _pe_item(blocked)["detail"]


def test_399330_pe_missing_or_invalid_blocks_buy():
    """缺失/None/NaN/非数字均 fail-closed，且该判据不适用（不进入展示列表）。"""
    for value in (None, float("nan"), "bad"):
        ev = evaluate_cn_broad_buy(_snapshot(pe_percentile=value))
        assert ev["is_buy"] is False
        assert all(c["name"] != "自身PE分位" for c in ev["criteria"])
        assert "自身PE分位" in ev["summary"]


def test_399330_pe_near_year_low_relax_env_override(monkeypatch):
    key = "CN_BROAD_399330_BUY_NEAR_YEAR_LOW_PE_RELAX"
    try:
        monkeypatch.setenv(key, "5")
        get_cn_broad_signal_config.cache_clear()
        assert get_cn_broad_signal_config("399330")["buy_near_year_low_pe_relax"] == 5.0
        ok = evaluate_cn_broad_buy(
            _snapshot(pe_percentile=30.0, year_range_position=0.10)
        )
        assert ok["is_buy"] is True
        assert "需≤30%" in _pe_item(ok)["detail"]
        blocked = evaluate_cn_broad_buy(
            _snapshot(pe_percentile=30.1, year_range_position=0.10)
        )
        assert blocked["is_buy"] is False
    finally:
        monkeypatch.delenv(key, raising=False)
        get_cn_broad_signal_config.cache_clear()
    assert (
        evaluate_cn_broad_buy(
            _snapshot(pe_percentile=30.0, year_range_position=0.10)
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
    assert get_cn_broad_signal_config("399330")["buy_pe_percentile_max"] == 25.0


def test_399330_pe_zero_falls_back_to_spread_gate(monkeypatch):
    """env 关闭 PE 门后精确回退原利差≥96（近一年低位 91）硬门。"""
    key = "CN_BROAD_399330_BUY_PE_PERCENTILE_MAX"
    try:
        monkeypatch.setenv(key, "0")
        get_cn_broad_signal_config.cache_clear()
        assert evaluate_cn_broad_buy(
            _snapshot(spread_percentile=96.0, pe_percentile=99.0)
        )["is_buy"] is True
        assert evaluate_cn_broad_buy(
            _snapshot(spread_percentile=95.9, pe_percentile=1.0)
        )["is_buy"] is False
        assert evaluate_cn_broad_buy(
            _snapshot(spread_percentile=91.0, pe_percentile=99.0, year_range_position=0.10)
        )["is_buy"] is True
    finally:
        monkeypatch.delenv(key, raising=False)
        get_cn_broad_signal_config.cache_clear()


def test_399330_vectorized_mask_matches_scalar_pe():
    import pandas as pd

    panel = pd.DataFrame(
        {
            "pe_percentile": [25.0, 25.1, float("nan"), 25.0],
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
        monkeypatch.setenv(key, "20")
        get_cn_broad_signal_config.cache_clear()
        assert get_cn_broad_signal_config("399330")["buy_pb_percentile_max"] == 20.0
        assert evaluate_cn_broad_buy(_snapshot(pb_percentile=20.0))["is_buy"] is True
        assert evaluate_cn_broad_buy(_snapshot(pb_percentile=20.1))["is_buy"] is False
        monkeypatch.setenv(key, "0")
        get_cn_broad_signal_config.cache_clear()
        assert evaluate_cn_broad_buy(_snapshot(pb_percentile=99.0))["is_buy"] is True
        assert all(c["name"] != "自身PB分位" for c in evaluate_cn_broad_buy(_snapshot())["criteria"])
    finally:
        monkeypatch.delenv(key, raising=False)
        get_cn_broad_signal_config.cache_clear()
    assert get_cn_broad_signal_config("399330")["buy_pb_percentile_max"] == 15.0


def test_other_cn_broad_index_pb_gate_disabled():
    snap = _snapshot(
        pe_percentile=99.0,
        pb_percentile=None,
        spread_percentile=96.0,
    )
    snap["code"] = "000688"
    snap["market_pe_percentile"] = 20.0
    assert evaluate_cn_broad_buy(snap)["is_buy"] is True
    assert all(c["name"] != "自身PB分位" for c in evaluate_cn_broad_buy(snap)["criteria"])


def test_399330_vectorized_mask_matches_scalar_pb():
    import pandas as pd

    panel = pd.DataFrame(
        {
            "pe_percentile": [25.0, 25.0, 25.0, 25.0, 25.0],
            "pb_percentile": [15.0, 15.1, float("nan"), "abc", None],
            "spread_percentile": [96.0] * 5,
            "year_range_position": [0.30] * 5,
            "pct_above_low": [0.01] * 5,
            "pct_below_high": [0.30] * 5,
        }
    )
    mask = vectorized_cn_broad_buy_mask(panel, "399330")
    assert list(mask) == [True, False, False, False, False]
