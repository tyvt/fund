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
def test_cn_broad_both_entries_self_trigger():
    snap = {"code": "000688", "market_pe_percentile": 10.0, "pe_percentile": 95.0}
    fn = cn_broad_signal.cn_broad_valuation_sell_fn("000688", snap)
    assert fn["is_sell"] is True and fn["fraction"] == 1.0 and "自身" in fn["reason"]
    panel = cn_broad_signal.evaluate_cn_broad_sell(snap)
    assert panel["is_sell"] is True and "自身" in panel["sell_summary"]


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
