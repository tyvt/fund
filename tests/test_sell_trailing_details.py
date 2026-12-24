"""纯移动止盈引擎卖出口径回归。"""

import pandas as pd

from sell_trailing import simulate_trades_trailing

CFG = {
    "min_unrealized_gain_pct": 0.30,
    "trailing_drawdown_pct": 0.15,
    "min_hold_days": 60,
}


def _panel(prices, buy_days=()):
    dates = pd.date_range("2020-01-01", periods=len(prices), freq="D")
    return pd.DataFrame(
        {
            "date": dates.strftime("%Y-%m-%d"),
            "close": prices,
            "buy": [i in set(buy_days) for i in range(len(prices))],
        }
    )


def _run(prices, buy_days=()):
    return simulate_trades_trailing(
        _panel(prices, buy_days),
        "2020-01-01",
        "2020-12-31",
        amount=100.0,
        buy_fn=lambda row: bool(row["buy"]),
        trailing_cfg=CFG,
    )


def test_trailing_single_sell_returns_real_detail_and_keeps_metrics():
    prices = [100 + 100 * i / 70 for i in range(71)]
    prices += [200.0] * 9 + [160.0]
    stats = _run(prices, buy_days=(0,))
    expected_date = pd.Timestamp("2020-01-01") + pd.Timedelta(days=80)

    assert stats["sell_details"] == [
        {
            "date": expected_date.strftime("%Y-%m-%d"),
            "close": 160.0,
            "cost_basis": 100.0,
            "peak_price": 200.0,
            "days_since_buy": 80,
        }
    ]
    assert stats["sell_dates"] == [stats["sell_details"][0]["date"]]
    assert stats["buy_count"] == 1
    assert stats["sell_count"] == 1
    assert stats["total_bought"] == 100.0
    assert stats["total_sold"] == 160.0
    assert stats["final_units"] == 0.0
    assert stats["profit"] == 60.0
    assert stats["return_pct"] == 60.0


def test_trailing_buy_only_or_insufficient_gain_has_empty_details():
    stats = _run([100.0, 110.0, 120.0], buy_days=(0,))
    assert stats["sell_count"] == 0
    assert stats["sell_dates"] == []
    assert stats["sell_details"] == []
    assert stats["total_bought"] == 100.0
    assert stats["final_units"] == 1.0


def test_trailing_no_trades_or_empty_sample_returns_empty_details():
    stats = _run([100.0, 101.0, 102.0], buy_days=())
    assert stats["buy_count"] == 0
    assert stats["sell_count"] == 0
    assert stats["buy_dates"] == []
    assert stats["sell_dates"] == []
    assert stats["sell_details"] == []
    assert stats["total_bought"] == 0.0
    assert stats["total_sold"] == 0.0
    assert stats["final_units"] == 0.0

    empty = simulate_trades_trailing(
        _panel([100.0, 101.0]),
        "2030-01-01",
        "2030-12-31",
        amount=100.0,
        buy_fn=lambda row: True,
        trailing_cfg=CFG,
    )
    assert empty is None


def test_trailing_multiple_sells_each_record_own_cost_peak_and_days():
    prices = [100 + 100 * i / 70 for i in range(71)]
    prices += [200.0] * 9 + [160.0]
    prices += [160 - 60 * j / 10 for j in range(1, 11)]
    prices += [100 + 100 * i / 60 for i in range(1, 61)]
    prices += [200.0] * 9 + [160.0]
    prices += [160.0] * 9
    assert len(prices) == 170

    stats = _run(prices, buy_days=(0, 90))
    start = pd.Timestamp("2020-01-01")
    expected = [
        {
            "date": (start + pd.Timedelta(days=80)).strftime("%Y-%m-%d"),
            "close": 160.0,
            "cost_basis": 100.0,
            "peak_price": 200.0,
            "days_since_buy": 80,
        },
        {
            "date": (start + pd.Timedelta(days=160)).strftime("%Y-%m-%d"),
            "close": 160.0,
            "cost_basis": 100.0,
            "peak_price": 200.0,
            "days_since_buy": 70,
        },
    ]
    assert stats["sell_details"] == expected
    assert stats["sell_dates"] == [d["date"] for d in expected]
    assert stats["buy_dates"] == [
        start.strftime("%Y-%m-%d"),
        (start + pd.Timedelta(days=90)).strftime("%Y-%m-%d"),
    ]
    assert stats["buy_count"] == 2
    assert stats["sell_count"] == 2
    assert stats["total_bought"] == 200.0
    assert stats["total_sold"] == 320.0
    assert stats["final_units"] == 0.0
    assert stats["profit"] == 120.0
    assert stats["return_pct"] == 60.0


def test_ablation_metrics_ignore_extra_sell_details_key():
    from scripts.ablation_new_indices import _metrics

    stats = {
        "buy_count": 2,
        "sell_count": 2,
        "return_pct": 60.0,
        "xirr_pct": 18.5,
        "profit": 120.0,
        "total_bought": 200.0,
        "sell_dates": ["2020-03-21", "2020-06-09"],
        "sell_details": [
            {"date": "2020-03-21", "close": 160.0, "cost_basis": 100.0,
             "peak_price": 200.0, "days_since_buy": 80}
        ],
    }
    out = _metrics(stats)
    assert out["buy_count"] == 2
    assert out["sell_count"] == 2
    assert out["return_pct"] == 60.0
    assert out["xirr_pct"] == 18.5
    assert out["profit"] == 120.0
    assert out["total_bought"] == 200.0
    assert out["sharpe_ratio"] is None
    assert out["max_drawdown_pct"] is None
    assert "sell_details" not in out
