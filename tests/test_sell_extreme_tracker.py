"""双创分层极值止盈单测：PE 边界 / 浮盈 / A 后回撤 / 幂等 / 缺失 / 开关回退。"""
from sell_trailing import ExtremeSellTracker, _normalize_sell_result


def _tracker(enabled=True, split=85.0, clear=95.0, gain=0.50, drawdown=0.15):
    return ExtremeSellTracker(
        enabled=enabled,
        pe_split_pct=split,
        pe_clear_pct=clear,
        gain_min_pct=gain,
        trail_drawdown_pct=drawdown,
    )


def _row(close, cost, pe, peak=None, code="T"):
    return {"code": code, "close": close, "recent_signal_buy_avg": cost,
            "pe_percentile": pe, "peak_since_last_buy": peak}


def test_pe_below_split_gain_high_not_sold():
    t = _tracker()
    assert t(_row(close=160.0, cost=100.0, pe=84.0))["is_sell"] is False


def test_pe_split_boundary_85_with_gain_50_sells_half():
    t = _tracker()
    r = t(_row(close=150.0, cost=100.0, pe=85.0))
    assert r["is_sell"] is True and r["fraction"] == 0.5


def test_pe_split_boundary_gain_below_50_not_sold():
    t = _tracker()
    assert t(_row(close=149.0, cost=100.0, pe=90.0))["is_sell"] is False


def test_pe_clear_boundary_95_sells_all():
    t = _tracker()
    r = t(_row(close=150.0, cost=100.0, pe=95.0))
    assert r["is_sell"] is True and r["fraction"] == 1.0


def test_a_peak_drawdown_15_clears_after_split():
    t = _tracker()
    t(_row(close=150.0, cost=100.0, pe=85.0))  # stage=1, A 后峰值=150
    r = t(_row(close=127.5, cost=100.0, pe=80.0, peak=None))  # 回撤 15%
    assert r["is_sell"] is True and r["fraction"] == 1.0


def test_repeated_eval_same_row_is_idempotent():
    t = _tracker()
    row = _row(close=150.0, cost=100.0, pe=85.0)
    first = t(row)
    second = t(row)
    assert first == second
    assert first["fraction"] == 0.5


def test_missing_pe_does_not_trigger():
    t = _tracker()
    assert t(_row(close=150.0, cost=100.0, pe=None))["is_sell"] is False


def test_disabled_tracker_never_sells():
    t = _tracker(enabled=False)
    assert t(_row(close=200.0, cost=100.0, pe=99.0))["is_sell"] is False


def test_normalize_sell_result_shapes():
    assert _normalize_sell_result(None) == (False, 0.0)
    assert _normalize_sell_result(True) == (True, 1.0)
    assert _normalize_sell_result(False) == (False, 0.0)
    assert _normalize_sell_result(
        {"is_sell": True, "fraction": 0.5, "reason": "x"}
    ) == (True, 0.5)
    assert _normalize_sell_result(
        {"is_sell": False, "fraction": 0.5, "reason": None}
    ) == (False, 0.5)
