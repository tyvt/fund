"""指标库注册表单测。"""

from indicator_registry import (
    STATS_TIPS,
    all_indicator_ids,
    condition_tips,
    display_name,
    get_spec,
    match_dynamic_display_name,
    resolve_indicator_id,
    stats_tip_for,
    tip_for,
)


def test_ids_unique_and_resolve_aliases():
    assert resolve_indicator_id("自身PE分位") == "pe_pct_self"
    assert display_name("pe_pct_self") == "自身PE分位(日频)"
    assert display_name("weekly_pe") == "PE分位(周频)"
    assert resolve_indicator_id("绝对PE上限") == "pe_abs"
    assert resolve_indicator_id("绝对PE") == "pe_abs"
    assert display_name("pe_abs") == "绝对PE(日频)"
    assert resolve_indicator_id("绝对PB上限") == "pb_abs"
    assert resolve_indicator_id("绝对PB") == "pb_abs"
    assert display_name("pb_abs") == "绝对PB(周频)"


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


def test_all_core_and_meta_have_tips():
    for iid in all_indicator_ids():
        spec = get_spec(iid)
        if spec.tier in ("core", "meta", "sell_only", "experimental"):
            assert spec.tip, f"missing tip for {iid}"


def test_dynamic_display_name_tips():
    assert tip_for("近252日高点回撤")
    assert tip_for("近90日低点涨幅")
    assert tip_for("买入上限")
    assert "252" in condition_tips().get("近1年高点回撤", "")


def test_stats_tips_cover_chart_labels():
    for key in ("XIRR", "持仓成本均价", "持仓成本折价率", "最大回撤", "回撤持续", "最大浮亏", "样本", "买入"):
        assert STATS_TIPS.get(key)
        assert stats_tip_for(key) == STATS_TIPS[key]


def test_all_literal_criterion_names_have_tips():
    """所有 make_criterion 字面量条件名均应可调出 ⓘ 说明。"""
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    names = set()
    for path in root.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "make_criterion"
            ):
                if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                    names.add(node.args[0].value)
                for kw in node.keywords:
                    if kw.arg == "name" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                        names.add(kw.value.value)
    assert names
    missing = sorted(n for n in names if not tip_for(n))
    assert not missing, f"missing tips: {missing}"
