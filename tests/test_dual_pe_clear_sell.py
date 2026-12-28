"""PE 分位 90% 清仓卖出：纯函数 + 000688 入口单测；创业板已改为纯移动止盈。"""
import math

import cyb_signal
import cn_broad_signal
from sell_trailing import pe_clear_sell_hit


# --- 纯函数 ---
def test_pure_market_trigger():
    hit, reason = pe_clear_sell_hit(95.0, 10.0, 90.0, True)
    assert hit is True and "全指" in reason and "90" in reason


def test_pure_self_trigger():
    hit, reason = pe_clear_sell_hit(10.0, 91.0, 90.0, True)
    assert hit is True and "自身" in reason and "90" in reason


def test_pure_one_missing_still_triggers():
    assert pe_clear_sell_hit(95.0, None, 90.0, True)[0] is True
    assert pe_clear_sell_hit(None, 95.0, 90.0, True)[0] is True


def test_pure_both_missing_no_trigger():
    assert pe_clear_sell_hit(None, None, 90.0, True) == (False, None)
    assert pe_clear_sell_hit(float("nan"), float("nan"), 90.0, True) == (False, None)


def test_pure_strictly_greater():
    assert pe_clear_sell_hit(90.0, 90.0, 90.0, True)[0] is False
    assert pe_clear_sell_hit(90.01, None, 90.0, True)[0] is True


def test_pure_disabled():
    assert pe_clear_sell_hit(99.0, 99.0, 90.0, False) == (False, None)


# --- CYB 两入口：仅三条件移动止盈，PE 分位高不触发 ---
def test_cyb_pe_percentile_never_triggers_and_trailing_does():
    from config.backtest_risk import DUAL_PE_CLEAR_SELL_ENABLED, DUAL_PE_CLEAR_SELL_PCT
    assert DUAL_PE_CLEAR_SELL_ENABLED is True and DUAL_PE_CLEAR_SELL_PCT == 90.0

    high_pe = {
        "code": "399006",
        "market_pe_percentile": 99.0,
        "pe_percentile": 99.0,
        "close": 100.0,
    }
    assert cyb_signal.cyb_valuation_sell_decision(high_pe) == (False, [])
    assert cyb_signal.cyb_valuation_sell_fn(high_pe)["is_sell"] is False

    trailing = {
        "code": "399006",
        "market_pe_percentile": 99.0,
        "pe_percentile": 99.0,
        "close": 100.0,
        "cost_basis": 60.0,      # 浮盈 66.7% ≥ 50%
        "peak_price": 120.0,     # 峰值回撤 16.7% ≥ 15%
        "days_since_buy": 120,   # 持有 ≥ 90 日
    }
    is_sell, reasons = cyb_signal.cyb_valuation_sell_decision(trailing)
    assert is_sell is True and reasons == ["移动止盈触发"]
    fn = cyb_signal.cyb_valuation_sell_fn(trailing)
    assert fn["is_sell"] is True and fn["fraction"] == 1.0 and fn["reason"] == "移动止盈触发"


# --- CN broad 两入口（仅 000688）---
def _reset_000688_tracker():
    cn_broad_signal._CN_BROAD_MOMENTUM_TRACKERS.pop("000688", None)


def _weak_snap(pe, *, day=1, close=1700.0, ma20=1800.0, ret20=-0.03, dd60=-0.10, peak=2000.0):
    return {
        "code": "000688",
        "market_pe_percentile": 10.0,
        "pe_percentile": pe,
        "close": close,
        "cost_basis": 900.0,
        "peak_since_last_buy": peak,
        "ma20": ma20,
        "ret20": ret20,
        "dd60": dd60,
        "pe_confirm_streak": day,
    }


def test_cn_broad_pe95_strong_trend_no_sell():
    """2025-09-24 式强趋势：PE95 但趋势未转弱，不得清仓。"""
    _reset_000688_tracker()
    snap = _weak_snap(95.0, day=3, close=1456.47, ma20=1336.11, ret20=0.145, dd60=0.0, peak=1456.47)
    fn = cn_broad_signal.cn_broad_valuation_sell_fn("000688", snap)
    assert fn["is_sell"] is False
    panel = cn_broad_signal.evaluate_cn_broad_sell(snap)
    assert panel["is_sell"] is False


def test_cn_broad_both_entries_confirm_trim_then_clear():
    """连续3日 PE≥90+转弱确认后一次性清仓；两入口一致。"""
    _reset_000688_tracker()
    for day in (1, 2):
        snap = _weak_snap(90.5, day=day)
        assert cn_broad_signal.cn_broad_valuation_sell_fn("000688", snap)["is_sell"] is False
    day3 = _weak_snap(95.0, day=3, close=1994.32, ma20=1996.06, ret20=0.199, dd60=-0.097)
    fn = cn_broad_signal.cn_broad_valuation_sell_fn("000688", day3)
    assert fn["is_sell"] is True and fn["fraction"] == 1.0
    assert "转弱" in fn["reason"] and "清仓" not in fn["reason"]
    # 同日重复调用走行键缓存，不重复推进状态
    assert cn_broad_signal.cn_broad_valuation_sell_fn("000688", day3) == fn
    day4 = _weak_snap(98.2, day=4, close=1924.27, ma20=2017.42, ret20=0.094, dd60=-0.128)
    fn2 = cn_broad_signal.cn_broad_valuation_sell_fn("000688", day4)
    assert fn2["is_sell"] is True and fn2["fraction"] == 1.0
    assert "转弱" in fn2["reason"] and "清仓" not in fn2["reason"]
    _reset_000688_tracker()
    for day in (1, 2, 3):
        snap = _weak_snap(90.5, day=day)
        cn_broad_signal.evaluate_cn_broad_sell(snap)
    panel = cn_broad_signal.evaluate_cn_broad_sell(_weak_snap(95.0, day=3))
    assert panel["is_sell"] is True and "转弱" in panel["sell_summary"]
    assert "清仓" not in panel["sell_summary"]


def test_cn_broad_momentum_trail_floor_and_flat_reset():
    """转弱确认后清仓；空仓清空状态；买入评估缺字段不误清状态。"""
    _reset_000688_tracker()
    cfg = cn_broad_signal.get_cn_broad_signal_config("000688")
    tracker = cn_broad_signal.CnBroadMomentumSellTracker(cfg)
    for day in (1, 2):
        tracker.evaluate("000688", _weak_snap(90.5, day=day))
    res3 = tracker.evaluate("000688", _weak_snap(90.5, day=3))
    assert res3["fraction"] == 1.0 and "转弱" in res3["reason"]
    assert "清仓" not in res3["reason"]
    assert tracker.evaluate("000688", _weak_snap(90.5, day=3)) == res3
    assert tracker.evaluate("000688", {"code": "000688", "pe_percentile": 90.5})["is_sell"] is False
    # 空仓（cost=0）清空状态
    flat = {**_weak_snap(95.0, day=5), "cost_basis": 0.0}
    assert tracker.evaluate("000688", flat)["is_sell"] is False
    assert "000688" not in tracker._states


def test_cn_broad_non_whitelisted_not_trigger(monkeypatch):
    # 白名单外指数：即便 PE 分位 99，新规则也不得触发（原有 config 查询拌住未知码，替身）
    monkeypatch.setattr(cn_broad_signal, "cn_broad_sell_enabled", lambda code: False)
    monkeypatch.setattr(cn_broad_signal, "cn_broad_trailing_sell_enabled", lambda code: False)
    monkeypatch.setattr(cn_broad_signal, "cn_broad_any_sell_enabled", lambda code: False)
    monkeypatch.setattr(
        cn_broad_signal,
        "get_cn_broad_signal_config",
        lambda code: {"sell_extreme_enabled": False},
    )
    snap = {"code": "ZZZ999", "market_pe_percentile": 99.0, "pe_percentile": 99.0}
    fn = cn_broad_signal.cn_broad_valuation_sell_fn("ZZZ999", snap)
    assert fn["is_sell"] is False
    panel = cn_broad_signal.evaluate_cn_broad_sell(snap)
    assert panel["is_sell"] is False
