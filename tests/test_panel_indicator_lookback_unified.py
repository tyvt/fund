"""买入门槛面板指标名须与逐日条件/detail 内滚动窗口一致（禁止默认 252 覆盖 120 等）。"""

import re

import pytest

from config.cn_broad import get_cn_broad_signal_config
from cn_broad_signal import evaluate_cn_broad_buy
from backtest_html import _panel_indicators_from_basis
from indicator_registry import lookback_days_from_dynamic_display_name


@pytest.fixture(autouse=True)
def _disable_low_rise_exemption(monkeypatch):
    import config

    monkeypatch.setattr(config, "BUY_LOW_DROP_EXEMPT_MAX_PCT", -1.0)


@pytest.mark.parametrize("name,expected_lb", [
    ("近120日低点涨幅", 120),
    ("近252日低点涨幅", 252),
    ("近1年高点回撤", 252),
    ("近90日高点回撤", 90),
    ("近1年价格区间", 252),
])
def test_lookback_days_from_dynamic_display_name(name, expected_lb):
    assert lookback_days_from_dynamic_display_name(name) == expected_lb


def test_panel_indicator_name_matches_condition_lookback_not_default_252():
    detail = (
        "收盘 1,234.62（近120日低1,151.28，买入需≤1,427.59，"
        "=低点×1.24，较该低点涨幅≤24%）"
    )
    name = "近120日低点涨幅"
    panel = _panel_indicators_from_basis({"conditions": [{"name": name, "detail": detail}]})
    assert len(panel) == 1
    assert panel[0]["name"] == name
    assert "252" not in panel[0]["name"]


def test_000688_criterion_and_panel_low_lookback_unified(monkeypatch):
    monkeypatch.setenv("CN_BROAD_000688_BUY_MAX_ABOVE_LOW_PCT", "0.20")
    get_cn_broad_signal_config.cache_clear()
    try:
        cfg = get_cn_broad_signal_config("000688")
        assert cfg["buy_low_lookback_days"] == 120

        snap = {
            "code": "000688",
            "pe": 28.0,
            "weekly_pe_pct": 99.0,
            "weekly_pb_pct": 5.0,
            "pe_percentile": 10.0,
            "pb_percentile": None,
            "market_pe_percentile": 20.0,
            "spread_percentile": 96.0,
            "year_range_position": 0.30,
            "pct_above_low": 0.12,
            "pct_below_high": 0.30,
            "ma_slope_pct": -0.01,
            "close": 1300.0,
            "lookback_low_price": 1151.28,
        }
        ev = evaluate_cn_broad_buy(snap)
        price = next(c for c in ev["criteria"] if c.get("indicator_id") == "above_low")
        assert price["name"] == "近120日低点涨幅"
        m_detail = re.search(r"近(\d+)日低", price["detail"])
        assert m_detail and int(m_detail.group(1)) == 120

        panel = _panel_indicators_from_basis(
            {"conditions": [{"name": price["name"], "detail": price["detail"]}]}
        )
        assert panel[0]["name"] == price["name"]
        m_name = re.search(r"近(\d+)日", panel[0]["name"])
        assert m_name and int(m_name.group(1)) == int(m_detail.group(1)) == cfg["buy_low_lookback_days"]
    finally:
        monkeypatch.delenv("CN_BROAD_000688_BUY_MAX_ABOVE_LOW_PCT", raising=False)
        get_cn_broad_signal_config.cache_clear()
