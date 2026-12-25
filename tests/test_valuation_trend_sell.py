from valuation_trend_sell import drawdown_amount_multiplier


def test_drawdown_bands_without_ladder_index_is_one():
    assert drawdown_amount_multiplier(0.31, "ZZZ") == 1.0
    assert drawdown_amount_multiplier(0.45, "ZZZ") == 1.0
    assert drawdown_amount_multiplier(None) == 1.0


def test_us_and_dividend_no_addon():
    """美股与红利恒 1×，不走加码阶梯。"""
    for code in ("NDX", "SPX", "H30269"):
        assert drawdown_amount_multiplier(0.45, code) == 1.0
        assert drawdown_amount_multiplier(0.91, code) == 1.0


def test_dual_innovation_addon_ladder_strict_gt():
    """宽基+创业板回撤加码阶梯：>20% 起每多跌 10% 加 1 倍，严格大于。"""
    for code in (
        "399006",
        "000688",
        "399330",
        "000300",
        "000905",
        "000852",
    ):
        assert drawdown_amount_multiplier(0.10, code) == 1.0
        assert drawdown_amount_multiplier(0.20, code) == 1.0  # 严格 >，等于不触发
        assert drawdown_amount_multiplier(0.21, code) == 2.0
        assert drawdown_amount_multiplier(0.30, code) == 2.0  # 严格 >，等于不触发 3x
        assert drawdown_amount_multiplier(0.31, code) == 3.0
        assert drawdown_amount_multiplier(0.40, code) == 3.0  # 严格 >，等于不触发 4x
        assert drawdown_amount_multiplier(0.42, code) == 4.0
        assert drawdown_amount_multiplier(0.50, code) == 4.0
        assert drawdown_amount_multiplier(0.51, code) == 5.0
        assert drawdown_amount_multiplier(0.61, code) == 6.0
        assert drawdown_amount_multiplier(0.71, code) == 7.0
        assert drawdown_amount_multiplier(0.81, code) == 8.0
        assert drawdown_amount_multiplier(0.91, code) == 9.0
        assert drawdown_amount_multiplier(1.0, code) == 9.0
        assert drawdown_amount_multiplier(None, code) == 1.0


def test_dividend_addon_removed_multiplier_is_one():
    """红利两指数回撤加码已移除：任意回撤深度买入倍数恒 1×。"""
    for code in ("H30269",):
        for drawdown in (0.0, 0.08, 0.10, 0.15, 0.20, 0.25, 0.35, 0.50):
            assert drawdown_amount_multiplier(drawdown, code) == 1.0
        assert drawdown_amount_multiplier(None, code) == 1.0
