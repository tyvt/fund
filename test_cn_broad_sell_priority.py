"""宽基信号：PE 清仓卖出优先于同日买入展示（与 simulate_trades 一致）。"""

import unittest
from unittest.mock import patch

from cn_broad_signal import (
    evaluate_cn_broad_buy,
    _resolve_cn_broad_signal_short,
)
from signal_format import SIGNAL_BUY, SIGNAL_SELL


class TestCnBroadSellPriority(unittest.TestCase):
    def test_resolve_signal_short_sell_before_buy(self):
        self.assertEqual(_resolve_cn_broad_signal_short(True, True), SIGNAL_SELL)
        self.assertEqual(_resolve_cn_broad_signal_short(True, False), SIGNAL_BUY)

    @patch("cn_broad_signal.evaluate_cn_broad_sell")
    @patch("sell_trailing.rebuy_allowed_after_take_profit", return_value=True)
    def test_pe_clear_overrides_buy_display(self, _rebuy, mock_sell):
        mock_sell.return_value = {
            "is_sell": True,
            "sell_criteria": [
                {
                    "name": "PE分位清仓卖出",
                    "passed": True,
                    "detail": "自身PE分位 > 90%清仓",
                    "applicable": True,
                }
            ],
            "sell_summary": "触发卖出: 自身PE分位 > 90%清仓",
        }
        snap = {
            "code": "000688",
            "spread_percentile": 95.0,
            "pe_percentile": 92.0,
            "market_pe_percentile": 50.0,
            "pct_above_low": 0.0,
            "pct_below_high": 0.25,
            "year_range_position": 0.1,
            "close": 100.0,
        }
        with patch("cn_broad_signal.get_cn_broad_signal_config") as mock_cfg:
            mock_cfg.return_value = {
                "buy_spread_percentile_min": 50.0,
                "buy_require_spread": False,
                "buy_max_above_low_pct": 0.5,
                "buy_near_year_low_range_pct": 0.15,
                "buy_near_year_low_spread_relax": 0,
                "buy_near_year_low_above_low_relax": 0,
                "buy_mid_range_position_pct": None,
                "buy_mid_range_max_above_low_pct": None,
                "buy_min_drawdown_from_high_pct": 0.0,
                "buy_near_year_low_drawdown_waive_pct": 0.15,
                "buy_min_pass_score_floor": 1,
                "buy_min_applicable_criteria": 1,
                "buy_low_lookback_days": 252,
                "buy_max_year_range_pct": 1.0,
                "buy_range_lookback_days": 252,
                "buy_market_pe_pct_max": 0.0,
                "sell_stages": [],
                "sell_min_unrealized_gain_pct": 0.5,
            }
            ev = evaluate_cn_broad_buy(snap)
        self.assertTrue(ev["is_sell"])
        self.assertFalse(ev["is_buy"])
        self.assertEqual(ev["signal_short"], SIGNAL_SELL)
        names = [c["name"] for c in ev["criteria"]]
        self.assertIn("PE分位清仓卖出", names)


class TestCnBroadSingleSourcePE(unittest.TestCase):
    """统一 PE 数据源：调样日双源反向跳变不得把分位推到 100% 触发清仓。"""

    def test_pe_single_source_uses_rolling_pe(self):
        """官方 PE 缺失时 pe 直接等于 perf 单源 rolling_pe，不引入拼接系数。"""
        import pandas as pd

        from cn_broad_data import build_cn_broad_valuation_history

        perf = pd.DataFrame(
            {
                "date": ["2026-12-11", "2026-12-14"],
                "close": [1000.0, 960.0],
                "rolling_pe": [61.54, 33.49],
                "dividend_yield": [2.0, 2.0],
            }
        )
        bond = pd.DataFrame(
            {"date": ["2026-12-11", "2026-12-14"], "yield": [0.02, 0.02]}
        )
        with patch("cn_broad_data.get_index_perf_history", return_value=perf), patch(
            "cn_broad_data.get_gov_bond_yield_history", return_value=bond
        ), patch("cn_broad_data.read_cn_broad_indicator", return_value=None), patch(
            "cn_broad_data.attach_bond_yield", side_effect=lambda df, bh: df.assign(bond_yield=0.02)
        ), patch("cn_broad_data.calibrate_dividend_ratio", return_value=__import__("pandas").Series([1.0, 1.0])
        ):
            panel = build_cn_broad_valuation_history("000688")
        self.assertIsNotNone(panel)
        self.assertAlmostEqual(float(panel.iloc[-1]["pe"]), 33.49, places=2)

    def test_freeze_holds_pe_and_percentile_on_jump(self):
        """单日 PE 跳变超阈值时沿用前值并给出标注；达上限后接受新值。"""
        import pandas as pd

        from cn_broad_data import _freeze_latest_pe_jump

        panel = pd.DataFrame(
            {
                "pe": [60.0, 61.54, 33.49],
                "pe_percentile": [62.0, 63.4, 100.0],
            }
        )
        cfg = {"pe_jump_freeze_enabled": True, "pe_jump_freeze_pct": 30.0,
               "pe_freeze_max_days": 3}
        note = _freeze_latest_pe_jump(panel, cfg)
        self.assertIsNotNone(note)
        self.assertIn("分位沿用前值", note)
        self.assertAlmostEqual(float(panel.iloc[-1]["pe"]), 61.54, places=2)
        self.assertAlmostEqual(float(panel.iloc[-1]["pe_percentile"]), 63.4, places=2)

    def test_no_sell_after_freeze(self):
        """冻结后自身分位为前值(63.4%)，不再命中 PE 清仓卖出。"""
        from sell_trailing import pe_clear_sell_hit

        hit, _ = pe_clear_sell_hit(50.0, 63.4, 95.0, True)
        self.assertFalse(hit)

    def test_history_freeze_blocks_clear_sell_on_jump_day(self):
        """全序列冻结：跳变日沿用前日分位，evaluate_cn_broad_sell 不触发清仓。"""
        import pandas as pd

        from cn_broad_data import _apply_pe_jump_freeze
        from cn_broad_signal import evaluate_cn_broad_sell

        panel = pd.DataFrame(
            {
                "pe": [61.54, 33.49, 157.54],
                "pe_percentile": [63.4, 100.0, 100.0],
                "spread_percentile": [80.0, 80.0, 80.0],
                "market_pe_percentile": [50.0, 50.0, 50.0],
            }
        )
        cfg = {
            "pe_jump_freeze_enabled": True,
            "pe_jump_freeze_pct": 30.0,
            "pe_freeze_max_days": 3,
        }
        _apply_pe_jump_freeze(panel, cfg, last_only=False)
        row = panel.iloc[-1]
        snap = {
            "code": "000688",
            "pe_percentile": float(row["pe_percentile"]),
            "market_pe_percentile": 50.0,
        }
        with patch("cn_broad_signal.cn_broad_sell_enabled", return_value=True):
            ev = evaluate_cn_broad_sell(snap)
        self.assertFalse(ev["is_sell"])
        self.assertLess(float(row["pe_percentile"]), 90.0)


if __name__ == "__main__":
    unittest.main()
