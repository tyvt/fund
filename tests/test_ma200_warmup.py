"""MA200 斜率真实历史预热：避免面板起点截断导致的 125 日误禁买。"""

import numpy as np
import pandas as pd

from price_position import attach_ma_trend, attach_ma_trend_with_warmup


def test_warmup_uses_earlier_closes_without_changing_panel_rows():
    dates = pd.bdate_range("2015-01-05", periods=400)
    closes = 1000.0 + np.arange(400) * 2.0
    full = pd.DataFrame({"date": dates.strftime("%Y-%m-%d"), "close": closes})
    panel = full.iloc[200:].reset_index(drop=True)

    expected_full = attach_ma_trend(full, ma_days=200, slope_lookback=60)
    truncated = attach_ma_trend(panel, ma_days=200, slope_lookback=60)
    warmed = attach_ma_trend_with_warmup(panel, full, ma_days=200, slope_lookback=60)

    assert len(warmed) == len(panel)
    assert warmed["date"].tolist() == panel["date"].tolist()
    assert pd.isna(truncated["ma_slope_pct"].iloc[0])
    assert not pd.isna(warmed["ma_slope_pct"].iloc[0])
    np.testing.assert_allclose(
        warmed["ma_slope_pct"].to_numpy(dtype=float),
        expected_full["ma_slope_pct"].iloc[200:].to_numpy(dtype=float),
        rtol=1e-12,
        atol=1e-12,
    )
    np.testing.assert_allclose(
        warmed["ma_trend"].to_numpy(dtype=float),
        expected_full["ma_trend"].iloc[200:].to_numpy(dtype=float),
        rtol=1e-12,
        atol=1e-12,
    )


def test_warmup_does_not_invent_history_when_no_earlier_prices():
    dates = pd.bdate_range("2020-07-23", periods=200)
    full = pd.DataFrame({"date": dates.strftime("%Y-%m-%d"), "close": np.linspace(1000, 1200, 200)})
    panel = full.iloc[:30].reset_index(drop=True)

    warmed = attach_ma_trend_with_warmup(panel, full, ma_days=200, slope_lookback=60)
    assert warmed["ma_slope_pct"].isna().all()
    assert warmed["ma_trend"].isna().all()


def test_backtest_panels_fill_ma200_slope_from_real_history():
    """399330/000852/399006 有更早真实收盘价，起点即应有 MA200 斜率；000688 无预热数据仍留空。"""
    from backtest_buy_signals import BacktestPanels

    panels = BacktestPanels()
    for code in ("399330", "000852", "399006"):
        panel = panels.cn_broad_panel(code) if code != "399006" else panels.cyb_panel()
        assert panel is not None and not panel.empty
        first = panel.iloc[0]
        assert pd.notna(first["ma_slope_pct"]), f"{code} 起点 MA200 斜率仍缺失"
        assert pd.notna(first["ma_trend"]), f"{code} 起点 MA200 仍缺失"

    kc = panels.cn_broad_panel("000688")
    assert kc is not None and pd.isna(kc.iloc[0]["ma_slope_pct"])
