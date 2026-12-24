from valuation_trend_sell import drawdown_amount_multiplier


def test_drawdown_bands():
    assert drawdown_amount_multiplier(0.20) == 1.0
    assert drawdown_amount_multiplier(0.31) == 1.5
    assert drawdown_amount_multiplier(0.45) == 2.0
    assert drawdown_amount_multiplier(None) == 1.0


def test_drawdown_bands_legacy_explicit_index():
    """非红利/非双创指数传 index_code 走 legacy，保持向后兼容。"""
    assert drawdown_amount_multiplier(0.31, "NDX") == 1.5
    assert drawdown_amount_multiplier(0.45, "NDX") == 2.0


def test_dual_innovation_addon_ladder_strict_gt():
    """双创与深证100 回撤加码阶梯：>20% 起每多跌 10% 加 1 倍，严格大于。"""
    for code in ("399006", "000688", "399330"):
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
    """红利三指数回撤加码已移除：任意回撤深度买入倍数恒 1×。"""
    for code in ("H30269", "000922", "930955"):
        for drawdown in (0.0, 0.08, 0.10, 0.15, 0.20, 0.25, 0.35, 0.50):
            assert drawdown_amount_multiplier(drawdown, code) == 1.0
        assert drawdown_amount_multiplier(None, code) == 1.0
