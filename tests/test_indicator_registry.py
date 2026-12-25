"""指标库注册表单测。"""

from indicator_registry import (
    display_name,
    match_dynamic_display_name,
    resolve_indicator_id,
    tip_for,
)


def test_ids_unique_and_resolve_aliases():
    assert resolve_indicator_id("股债利差分位") == "spread_pct"
    assert resolve_indicator_id("绝对PE上限") == "pe_abs"
    assert display_name("pe_abs") == "绝对PE"


def test_dynamic_lookback_names():
    assert display_name("dd_from_high", lookback_days=252) == "近1年高点回撤"
    assert display_name("dd_from_high", lookback_days=1260) == "近1260日高点回撤"
    assert display_name("above_low", lookback_days=120) == "近120日低点涨幅"
    assert display_name("yr_range", lookback_days=252) == "近1年价格区间"


def test_match_dynamic_display_name():
    assert match_dynamic_display_name("近120日低点涨幅") == "above_low"
    assert match_dynamic_display_name("近252日高点回撤") == "dd_from_high"
    assert match_dynamic_display_name("近1年高点回撤") == "dd_from_high"


def test_trend_fuse_tip():
    tip = tip_for("趋势熔断")
    assert tip and "买入上限" in tip
