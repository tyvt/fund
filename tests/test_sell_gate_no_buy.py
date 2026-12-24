"""卖出门禁回归：无新买入不得重复出卖点，实盘重放与引擎口径一致。"""
import pandas as pd

from cn_broad_signal import (
    evaluate_cn_broad_sell,
    evaluate_cn_broad_sell_from_panel,
    get_cn_broad_signal_config,
)
from sell_trailing import BUY_SIGNAL_COL, simulate_trades_trailing


def _panel(closes, buy_flags=None):
    dates = pd.date_range("2026-01-01", periods=len(closes), freq="D")
    flags = buy_flags or [False] * len(closes)
    return pd.DataFrame(
        {
            "date": [d.strftime("%Y-%m-%d") for d in dates],
            "_dt": dates,
            "close": closes,
            BUY_SIGNAL_COL: flags,
        }
    )


def test_engine_no_sell_without_new_buy_after_partial_sell():
    # 只在第 1 天买入；估值卖出函数此后持续返回清仓，不应连续每天记卖点
    panel = _panel([100.0] * 6, [True, False, False, False, False, False])
    calls = []

    def sell_fn(row):
        calls.append(row["cost_basis"])
        if row["cost_basis"] > 0:
            return {"is_sell": True, "fraction": 1.0, "reason": "test"}
        return {"is_sell": False, "fraction": 0.0, "reason": None}

    stats = simulate_trades_trailing(
        panel,
        "2026-01-01",
        amount=100.0,
        buy_fn=lambda row: bool(row[BUY_SIGNAL_COL]),
        valuation_sell_fn=sell_fn,
        trailing_cfg={"trailing_drawdown_pct": None, "stages": []},
    )
    # 仅第 2 天一次清仓卖出；无新买入则后续不再有任何卖点
    assert stats["sell_count"] == 1
    assert stats["sell_dates"] == ["2026-01-02"]
    assert stats["final_units"] == 0
    assert len(stats["sell_details"]) == 1
    assert stats["sell_details"][0]["date"] == "2026-01-02"
    assert calls == [0.0, 100.0, 0.0, 0.0, 0.0, 0.0, 0.0]


def test_live_replay_no_sell_without_new_buy_after_sell():
    cfg = get_cn_broad_signal_config("000688")
    panel = _panel([100.0] * 6, [True, False, False, False, False, False])
    panel["pe_percentile"] = [80.0, 96.0, 96.0, 96.0, 96.0, 96.0]
    panel["ret20"] = [-0.1] * 6
    panel["ma20"] = [99.0] * 6
    panel["dd60"] = [-0.1] * 6
    decision = evaluate_cn_broad_sell_from_panel(
        "000688", panel, BUY_SIGNAL_COL, cfg=cfg
    )
    assert decision["is_sell"] is False
    assert decision["reason"] is None


def test_snapshot_sell_eval_override():
    snap = {"_sell_eval": {"is_sell": True, "fraction": 1.0, "reason": "gate"}}
    out = evaluate_cn_broad_sell(snap)
    assert out["is_sell"] is True
    assert out["sell_summary"] == "触发卖出: gate"
    assert out["sell_criteria"][0]["name"] == "估值转弱止盈"
    assert out["sell_criteria"][0]["passed"] is True
