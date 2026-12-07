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
    """双创回撤加码阶梯：>20% -> 2x，>30% -> 3x，严格大于。"""
    for code in ("399006", "000688"):
        assert drawdown_amount_multiplier(0.10, code) == 1.0
        assert drawdown_amount_multiplier(0.20, code) == 1.0  # 严格 >，等于不触发
        assert drawdown_amount_multiplier(0.21, code) == 2.0
        assert drawdown_amount_multiplier(0.30, code) == 2.0  # 严格 >，等于不触发 3x
        assert drawdown_amount_multiplier(0.31, code) == 3.0
        assert drawdown_amount_multiplier(None, code) == 1.0


def test_dividend_addon_ladder_strict_gt():
    """红利三指数阶梯：严格 > 阈值；930955 只到 2x（浅加码）。"""
    # H30269 / 000922：>10% -> 2x，>20% -> 3x
    for code in ("H30269", "000922"):
        assert drawdown_amount_multiplier(0.08, code) == 1.0
        assert drawdown_amount_multiplier(0.10, code) == 1.0  # 严格 >，等于不触发
        assert drawdown_amount_multiplier(0.15, code) == 2.0
        assert drawdown_amount_multiplier(0.20, code) == 2.0  # 严格 >，等于不触发 3x
        assert drawdown_amount_multiplier(0.25, code) == 3.0
    # 930955：>8% -> 2x，无 3x 档
    assert drawdown_amount_multiplier(0.08, "930955") == 1.0
    assert drawdown_amount_multiplier(0.09, "930955") == 2.0
    assert drawdown_amount_multiplier(0.30, "930955") == 2.0
    assert drawdown_amount_multiplier(None, "930955") == 1.0
