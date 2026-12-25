"""深证100（399330）PE/PB 分位（32/15）与近1年区间 0.55、科创50（000688）距低点 0.12 / 周频 PB 15 买入阈值边界、env 覆盖单测。"""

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


def test_csi_breadth_indices_registered_with_pb_gate_off():
    assert get_cn_broad_signal_config("000300")["buy_pe_percentile_max"] == 25.0
    for code, pb_pct in (
        ("000300", 0.0),
        ("000905", 0.0),
        ("000852", 0.0),
    ):
        cfg = get_cn_broad_signal_config(code)
        assert cfg["buy_pb_percentile_max"] == pb_pct
    # 500/1000 改用绝对 PE/PB + 缩量比硬门（分位 PE 关闸）
    cfg500 = get_cn_broad_signal_config("000905")
    assert cfg500["buy_pe_percentile_max"] == 0.0
    assert cfg500["buy_pe_abs_max"] == 28.0
    assert cfg500["buy_pb_abs_max"] == 1.75
    assert cfg500["buy_volume_ratio_max"] == 1.0
    cfg852 = get_cn_broad_signal_config("000852")
    assert cfg852["buy_pe_percentile_max"] == 0.0
    assert cfg852["buy_pe_abs_max"] == 40.0
    assert cfg852["buy_pb_abs_max"] == 2.0


def test_hs300_long_drawdown_gate_config_and_parity():
    import pandas as pd

    cfg = get_cn_broad_signal_config("000300")
    assert cfg["buy_high_lookback_days"] == 1260
    assert cfg["buy_min_drawdown_from_high_pct"] == 0.38
    assert cfg["buy_max_above_low_pct"] is None
    assert cfg["buy_max_year_range_pct"] == 0.5
    assert cfg["buy_near_year_low_drawdown_waive_pct"] == -0.001
    assert cfg["buy_near_year_low_range_pct"] == 0.0
    assert cfg["buy_near_year_low_pe_relax"] == 0.0
    assert cfg["buy_near_year_low_above_low_relax"] == 0.0
    assert cfg["buy_rescue_enabled"] is True
    assert cfg["buy_rescue_year_range_max"] == 0.0
    assert cfg["buy_rescue_spread_min"] == 90.0
    assert cfg["buy_rescue_dividend_yield_min"] == 0.037
    assert cfg["buy_rescue_pe_abs_max"] == 12.0

    panel = pd.DataFrame(
        [
            # 通过：PE 24<=25 且回撤 0.42>=0.38，年区间 0.25<=0.5
            {"pe_percentile": 24.0, "pct_below_high": 0.42, "year_range_position": 0.25, "pct_above_low": 0.05},
            # 拦截：PE 25.1>25
            {"pe_percentile": 25.1, "pct_below_high": 0.45, "year_range_position": 0.20, "pct_above_low": 0.05},
            # 拦截：回撤 0.37<0.38
            {"pe_percentile": 12.0, "pct_below_high": 0.37, "year_range_position": 0.20, "pct_above_low": 0.05},
            # 通过：边界 PE=25 且回撤=0.38
            {"pe_percentile": 25.0, "pct_below_high": 0.38, "year_range_position": 0.25, "pct_above_low": 0.05},
            # 通过：年区间边界 0.50<=0.5
            {"pe_percentile": 24.0, "pct_below_high": 0.40, "year_range_position": 0.50, "pct_above_low": 0.05},
            # 拦截：年区间 0.51>0.5
            {"pe_percentile": 24.0, "pct_below_high": 0.40, "year_range_position": 0.51, "pct_above_low": 0.05},
        ]
    )
    vec = vectorized_cn_broad_buy_mask(panel, "000300")
    assert [bool(x) for x in vec] == [True, False, False, True, True, False]
    for i, expected in enumerate([True, False, False, True, True, False]):
        row = {**panel.iloc[i].to_dict(), "code": "000300"}
        ev = evaluate_cn_broad_buy(row, buy_only=True)
        assert ev["is_buy"] is expected, f"row {i} mismatch: {ev}"


def test_abs_valuation_and_volume_ratio_gates_scalar_vector_consistent():
    import pandas as pd

    panel = pd.DataFrame(
        {
            "pe": [27.0, 29.0, 27.0],
            "pb": [1.7, 1.7, 2.5],
            "volume_ratio": [0.9, 0.9, 0.9],
            "spread_percentile": [60.0, 60.0, 60.0],
            "year_range_position": [0.20, 0.20, 0.20],
        }
    )
    # 000905: 第一行通过；第二行绝对 PE 超 28 被否；第三行 PB 超 2.0 被否
    m500 = vectorized_cn_broad_buy_mask(panel, "000905")
    assert bool(m500.iloc[0]) is True
    assert bool(m500.iloc[1]) is False
    s0 = evaluate_cn_broad_buy({**panel.iloc[0].to_dict(), "code": "000905"}, buy_only=True)
    s1 = evaluate_cn_broad_buy({**panel.iloc[1].to_dict(), "code": "000905"}, buy_only=True)
    assert s0["is_buy"] is True
    assert s1["is_buy"] is False

    m852 = vectorized_cn_broad_buy_mask(panel, "000852")
    assert bool(m852.iloc[0]) is True
    assert bool(m852.iloc[2]) is False  # pb=2.5 > 2.0


def test_399330_pe_max_override_only_this_index():
    assert get_cn_broad_signal_config("399330")["buy_pe_percentile_max"] == 32.0
    assert get_cn_broad_signal_config("399330")["buy_pb_percentile_max"] == 15.0
    assert get_cn_broad_signal_config("399330")["buy_max_above_low_pct"] is None
    assert get_cn_broad_signal_config("399330")["buy_max_year_range_pct"] == 0.55
    assert get_cn_broad_signal_config("000688")["buy_pe_percentile_max"] == 0.0
    assert get_cn_broad_signal_config("000688")["buy_pb_percentile_max"] == 0.0
    assert get_cn_broad_signal_config("000688")["buy_max_above_low_pct"] == 0.12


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
            "pe_percentile": [25.0, 25.0],
            "pb_percentile": [5.0, 5.0],
            "spread_percentile": [96.0, 96.0],
            "year_range_position": [0.30, 0.30],
            "pct_above_low": [0.01, 0.50],
            "pct_below_high": [0.30, 0.30],
        }
    )
    mask = vectorized_cn_broad_buy_mask(panel, "399330")
    assert list(mask) == [True, True]


def test_399330_year_range_boundary_055():
    """近1年区间位置上限 0.55：<= 放行、> 停投（标量与向量化一致）。"""
    import pandas as pd

    ok = evaluate_cn_broad_buy(_snapshot(year_range_position=0.55))
    assert ok["is_buy"] is True
    yr = next(c for c in ok["criteria"] if "区间" in c["name"])
    assert "需≤55%" in yr["detail"]

    blocked = evaluate_cn_broad_buy(_snapshot(year_range_position=0.551))
    assert blocked["is_buy"] is False
    yr_b = next(c for c in blocked["criteria"] if "区间" in c["name"])
    assert yr_b["passed"] is False

    panel = pd.DataFrame(
        {
            "pe_percentile": [25.0, 25.0],
            "pb_percentile": [5.0, 5.0],
            "spread_percentile": [96.0, 96.0],
            "year_range_position": [0.55, 0.551],
            "pct_above_low": [0.01, 0.01],
            "pct_below_high": [0.30, 0.30],
        }
    )
    assert list(vectorized_cn_broad_buy_mask(panel, "399330")) == [True, False]


def test_000688_above_low_boundary_and_relax():
    """通用近低距低点机制在仍启用该闸的 000688 上保留覆盖。"""
    cfg = get_cn_broad_signal_config("000688")
    assert cfg["buy_max_above_low_pct"] == 0.12
    assert abs(effective_max_above_low_pct(0.12, 0.10, 0.20, 0.04, 0.45, 0.06) - 0.16) < 1e-9
    assert effective_max_above_low_pct(0.12, 0.50, 0.20, 0.04, 0.45, 0.06) == 0.06

    def _688(pct_above_low):
        return {
            "code": "000688",
            "pe": 30.0,
            "weekly_pe_pct": 10.0,
            "weekly_pb_pct": 5.0,
            "pe_percentile": 99.0,
            "pb_percentile": None,
            "market_pe_percentile": 20.0,
            "spread_percentile": 96.0,
            "year_range_position": 0.30,
            "pct_above_low": pct_above_low,
            "pct_below_high": 0.30,
        }

    ok = evaluate_cn_broad_buy(_688(0.12))
    assert ok["is_buy"] is True
    price = next(c for c in ok["criteria"] if "日低点" in c["name"])
    assert "需≤12%" in price["detail"]

    blocked = evaluate_cn_broad_buy(_688(0.121))
    assert blocked["is_buy"] is False
    price_b = next(c for c in blocked["criteria"] if "日低点" in c["name"])
    assert price_b["passed"] is False


def test_000688_absolute_pe_gate_boundary():
    """000688 绝对 PE 硬门（指标库消融）：≤44 放行，>44 拦截；缺失也拦截。"""
    cfg = get_cn_broad_signal_config("000688")
    assert cfg["buy_pe_abs_max"] == 44.0

    def _snap(pe):
        return {
            "code": "000688",
            "pe": pe,
            "weekly_pe_pct": 10.0,
            "weekly_pb_pct": 5.0,
            "pe_percentile": 99.0,
            "pb_percentile": None,
            "market_pe_percentile": 20.0,
            "spread_percentile": 96.0,
            "year_range_position": 0.30,
            "pct_above_low": 0.12,
            "pct_below_high": 0.30,
        }

    ok = evaluate_cn_broad_buy(_snap(44.0))
    assert ok["is_buy"] is True
    gate = next(c for c in ok["criteria"] if c["name"] == "绝对PE")
    assert gate["passed"] is True
    assert "需≤44倍" in gate["detail"]

    blocked = evaluate_cn_broad_buy(_snap(44.1))
    assert blocked["is_buy"] is False
    gate_b = next(c for c in blocked["criteria"] if c["name"] == "绝对PE")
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
    assert get_cn_broad_signal_config("000688")["buy_max_above_low_pct"] == 0.12


def test_399330_pe_boundary_normal_range():
    """非近一年低位：自身 PE 分位上限 32，<= 放行、> 停投。"""
    ok = evaluate_cn_broad_buy(_snapshot(pe_percentile=32.0))
    assert ok["is_buy"] is True
    assert "需≤32%" in _pe_item(ok)["detail"]

    blocked = evaluate_cn_broad_buy(_snapshot(pe_percentile=32.1))
    assert blocked["is_buy"] is False
    assert _pe_item(blocked)["passed"] is False
    assert "需≤32%" in _pe_item(blocked)["detail"]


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
            _snapshot(pe_percentile=37.0, year_range_position=0.10)
        )
        assert ok["is_buy"] is True
        assert "需≤37%" in _pe_item(ok)["detail"]
        blocked = evaluate_cn_broad_buy(
            _snapshot(pe_percentile=37.1, year_range_position=0.10)
        )
        assert blocked["is_buy"] is False
    finally:
        monkeypatch.delenv(key, raising=False)
        get_cn_broad_signal_config.cache_clear()
    assert (
        evaluate_cn_broad_buy(
            _snapshot(pe_percentile=37.0, year_range_position=0.10)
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
    assert get_cn_broad_signal_config("399330")["buy_pe_percentile_max"] == 32.0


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
            "pe_percentile": [32.0, 32.1, float("nan"), 32.0],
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
    snap["pe"] = 30.0
    snap["weekly_pe_pct"] = 10.0
    snap["weekly_pb_pct"] = 5.0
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


def test_daily_criteria_snapshot_and_live_snapshot_include_hard_gate_fields():
    from backtest_buy_signals import _daily_criteria_snapshot
    from cn_broad_data import _fetch_cn_broad_snapshot_uncached
    from sell_trailing import row_field

    row = {"pe": 24.5, "pb": 1.91, "volume_ratio": 0.80, "spread_percentile": 97.6}
    snap = _daily_criteria_snapshot(row, "000852", "cn_broad")
    assert snap["pb"] == 1.91
    assert snap["volume_ratio"] == 0.80
    ev = evaluate_cn_broad_buy(snap, buy_only=True)
    assert ev["is_buy"] is True

    live = _fetch_cn_broad_snapshot_uncached("000852")
    assert live["pb"] == row_field(live["panel"].iloc[-1], "pb")
    assert live["volume_ratio"] == row_field(live["panel"].iloc[-1], "volume_ratio")
    live_ev = evaluate_cn_broad_buy(live)
    hard = [
        c for c in live_ev["criteria"]
        if c["name"] in ("绝对PE", "绝对PB", "成交额缩量比")
    ]
    assert len(hard) == 3
    assert all(c["passed"] for c in hard)


def test_hs300_low_valuation_rescue_branch_parity_and_fail_closed():
    import pandas as pd

    base = {
        "pe_percentile": 49.71,
        "pct_below_high": 0.467,
        "year_range_position": 0.0,
        "pct_above_low": 0.0,
        "spread_percentile": 99.05,
        "dividend_yield": 0.037,
        "pe": 11.09,
    }
    rows = [
        base,  # 2016-01-28 低点：主闸 PE 分位 49.71>25，救援放行
        {**base, "pe_percentile": 24.93, "spread_percentile": 93.36, "dividend_yield": 0.039, "pe": 10.64},  # 2018 低点
        {**base, "dividend_yield": 0.0369},  # 股息率不足
        {**base, "spread_percentile": 89.9},  # 利差分位不足
        {**base, "year_range_position": 0.001},  # 不在滚动低点
        {**base, "pe": 12.01},  # 绝对 PE 超限
        {**base, "dividend_yield": None},  # 缺值 fail-closed
        {**base, "dividend_yield": float("inf")},  # 非有限值 fail-closed
    ]
    expected = [True, True, False, False, False, False, False, False]
    panel = pd.DataFrame(rows)
    vec = vectorized_cn_broad_buy_mask(panel, "000300")
    assert [bool(x) for x in vec] == expected
    for i, want in enumerate(expected):
        snap = {**panel.iloc[i].to_dict(), "code": "000300"}
        assert evaluate_cn_broad_buy(snap, buy_only=True)["is_buy"] is want

    # 未开启救援的指数不受影响
    other = pd.DataFrame([{**base, "code": "000905"}])
    assert bool(vectorized_cn_broad_buy_mask(other, "000905").iloc[0]) is False
    assert evaluate_cn_broad_buy({**base, "code": "000905"}, buy_only=True)["is_buy"] is False
