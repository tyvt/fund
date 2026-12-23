"""双创 PE 分位 90% 清仓卖出：纯函数 + 四入口关键分支单测。"""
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


# --- CYB 两入口 ---
def test_cyb_both_entries_market_trigger(monkeypatch):
    snap = {"code": "399006", "market_pe_percentile": 95.0, "pe_percentile": 10.0}
    is_sell, reasons = cyb_signal.cyb_valuation_sell_decision(snap)
    assert is_sell is True and "全指" in reasons[0]
    fn = cyb_signal.cyb_valuation_sell_fn(snap)
    assert fn["is_sell"] is True and fn["fraction"] == 1.0 and "全指" in fn["reason"]


def test_cyb_entries_disabled_no_trigger(monkeypatch):
    monkeypatch.setattr(cyb_signal, "DUAL_PE_CLEAR_SELL_ENABLED", False)
    snap = {"code": "399006", "market_pe_percentile": 99.0, "pe_percentile": 99.0}
    # 极值 tracker 未配置成本，走不到卖出；确认新规则被开关关掉
    assert cyb_signal.cyb_valuation_sell_decision(snap)[0] is False
    assert cyb_signal.cyb_valuation_sell_fn(snap)["is_sell"] is False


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
    """连续3日 PE≥90+转弱首档卖1/3，次日 PE≥95+转弱全清；两入口一致。"""
    _reset_000688_tracker()
    for day in (1, 2):
        snap = _weak_snap(90.5, day=day)
        assert cn_broad_signal.cn_broad_valuation_sell_fn("000688", snap)["is_sell"] is False
    day3 = _weak_snap(95.0, day=3, close=1994.32, ma20=1996.06, ret20=0.199, dd60=-0.097)
    fn = cn_broad_signal.cn_broad_valuation_sell_fn("000688", day3)
    assert fn["is_sell"] is True and abs(fn["fraction"] - 1 / 3) < 1e-9 and "1/3" in fn["reason"]
    # 同日重复调用走行键缓存，不重复推进状态
    assert cn_broad_signal.cn_broad_valuation_sell_fn("000688", day3) == fn
    day4 = _weak_snap(98.2, day=4, close=1924.27, ma20=2017.42, ret20=0.094, dd60=-0.128)
    fn2 = cn_broad_signal.cn_broad_valuation_sell_fn("000688", day4)
    assert fn2["is_sell"] is True and fn2["fraction"] == 1.0 and "清仓" in fn2["reason"]
    _reset_000688_tracker()
    for day in (1, 2, 3):
        snap = _weak_snap(90.5, day=day)
        cn_broad_signal.evaluate_cn_broad_sell(snap)
    panel = cn_broad_signal.evaluate_cn_broad_sell(_weak_snap(95.0, day=3))
    assert panel["is_sell"] is True and "清仓" in panel["sell_summary"]


def test_cn_broad_momentum_trail_floor_and_flat_reset():
    """分批后仅 PE≥80 才允许回撤清仓；空仓清空状态；买入评估缺字段不误清状态。"""
    _reset_000688_tracker()
    cfg = cn_broad_signal.get_cn_broad_signal_config("000688")
    tracker = cn_broad_signal.CnBroadMomentumSellTracker(cfg)
    for day in (1, 2):
        tracker.evaluate("000688", _weak_snap(90.5, day=day))
    assert tracker.evaluate("000688", _weak_snap(90.5, day=3))["fraction"] == 1 / 3
    # 同一行重复求值返回缓存，不重复推进
    assert tracker.evaluate("000688", _weak_snap(90.5, day=3))["fraction"] == 1 / 3
    # 买入信号评估快照无 close/cost：不得清掉 stage
    assert tracker.evaluate("000688", {"code": "000688", "pe_percentile": 90.5})["is_sell"] is False
    guarded = _weak_snap(82.0, day=1, close=1600.0, peak=2000.0, ret20=-0.20, dd60=-0.20)
    res = tracker.evaluate("000688", guarded)
    assert res["is_sell"] is True and res["fraction"] == 1.0 and "回撤" in res["reason"]
    # PE 跌破 80 估值守卫地板：解除 stage（再回 82% 不得残留旧 stage 直接回撤清仓）
    low_pe = _weak_snap(75.0, day=2, close=1600.0, peak=2000.0, ret20=-0.20, dd60=-0.20)
    assert tracker.evaluate("000688", low_pe)["is_sell"] is False
    assert tracker.evaluate("000688", _weak_snap(82.0, day=3, close=1600.0, peak=2000.0, ret20=-0.20, dd60=-0.20))["is_sell"] is False
    # 空仓（cost=0）清空状态
    flat = {**_weak_snap(95.0, day=5), "cost_basis": 0.0}
    assert tracker.evaluate("000688", flat)["is_sell"] is False
    assert "000688" not in tracker._states


def test_cn_broad_non_whitelisted_not_trigger(monkeypatch):
    # 白名单外指数：即便 PE 分位 99，新规则也不得触发（原有 config 查询拌住未知码，替身）
    monkeypatch.setattr(cn_broad_signal, "cn_broad_sell_enabled", lambda code: False)
    monkeypatch.setattr(
        cn_broad_signal,
        "get_cn_broad_signal_config",
        lambda code: {"sell_extreme_enabled": False},
    )
    snap = {"code": "000300", "market_pe_percentile": 99.0, "pe_percentile": 99.0}
    fn = cn_broad_signal.cn_broad_valuation_sell_fn("000300", snap)
    assert fn["is_sell"] is False
    panel = cn_broad_signal.evaluate_cn_broad_sell(snap)
    assert panel["is_sell"] is False
