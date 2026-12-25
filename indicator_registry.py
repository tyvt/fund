"""买入/展示指标注册表：稳定 indicator_id、canonical 中文名、配置键与 HTML 提示。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class _Spec:
    indicator_id: str
    display_name: str
    tier: str  # core | experimental | sell_only | meta
    config_keys: tuple[str, ...] = ()
    panel_fields: tuple[str, ...] = ()
    tip: str | None = None
    legacy_aliases: tuple[str, ...] = ()
    dynamic: str | None = None  # low_high | year_range | trend_fuse_detail | None


_REGISTRY: dict[str, _Spec] = {}
_ALIASES: dict[str, str] = {}


def _reg(spec: _Spec) -> None:
    _REGISTRY[spec.indicator_id] = spec
    _ALIASES[spec.display_name] = spec.indicator_id
    for alias in spec.legacy_aliases:
        _ALIASES[alias] = spec.indicator_id


_reg(_Spec("spread_pct", "股债利差分位", "core", ("buy_spread_percentile_min",), ("spread_percentile",)))
_reg(_Spec("pe_pct_self", "自身PE分位", "core", ("buy_pe_percentile_max",), ("pe_percentile",)))
_reg(_Spec("pb_pct_self", "自身PB分位", "core", ("buy_pb_percentile_max",), ("pb_percentile",)))
_reg(_Spec("pe_pct", "PE分位", "core", ("buy_pe_percentile_max",), ("pe_percentile",)))
_reg(_Spec("pb_pct", "PB分位", "core", ("buy_pb_percentile_max",), ("pb_percentile",)))
_reg(
    _Spec(
        "pe_abs",
        "绝对PE",
        "core",
        ("buy_pe_abs_max",),
        ("pe",),
        legacy_aliases=("绝对PE上限",),
    )
)
_reg(
    _Spec(
        "pb_abs",
        "绝对PB",
        "core",
        ("buy_pb_abs_max",),
        ("pb",),
        legacy_aliases=("绝对PB上限",),
    )
)
_reg(
    _Spec(
        "vol_ratio",
        "成交额缩量比",
        "core",
        ("buy_volume_ratio_max", "buy_volume_ma_days",),
        ("volume_ratio",),
    )
)
_reg(_Spec("weekly_pe", "PE分位(周频)", "core", ("buy_weekly_pe_pct_max",), ("weekly_pe_pct",)))
_reg(_Spec("weekly_pb", "PB分位(周频)", "core", ("buy_weekly_pb_pct_max",), ("weekly_pb_pct",)))
_reg(_Spec("peg_hist", "PEG(近5年增速)", "core", (), ("peg_historical",)))
_reg(_Spec("mkt_pe", "大盘PE分位", "core", ("buy_market_pe_pct_max",), ("market_pe_percentile",)))
_reg(
    _Spec(
        "dd_intraday_252",
        "近252日回撤",
        "core",
        ("buy_min_drawdown_from_high_pct", "buy_high_lookback_days"),
        ("pct_below_high",),
        legacy_aliases=("价格回撤",),
    )
)
_reg(
    _Spec(
        "dd_from_high",
        "近{n}日高点回撤",
        "core",
        ("buy_min_drawdown_from_high_pct", "buy_high_lookback_days"),
        ("pct_below_high",),
        dynamic="low_high",
        legacy_aliases=("近252日高点",),  # 旧卡片曾用「高点」单行
    )
)
_reg(
    _Spec(
        "above_low",
        "近{n}日低点涨幅",
        "core",
        ("buy_max_above_low_pct", "buy_low_lookback_days"),
        ("pct_above_low",),
        dynamic="low_high",
    )
)
_reg(
    _Spec(
        "yr_range",
        "近{n}年价格区间",
        "core",
        ("buy_max_year_range_pct", "buy_range_lookback_days"),
        ("year_range_position",),
        dynamic="year_range",
        legacy_aliases=("近1年价格区间",),
    )
)
_reg(
    _Spec(
        "trend_fuse",
        "趋势熔断",
        "core",
        (),
        ("pct_below_high",),
        tip="距近252日高点回撤达标即可定投（收盘低于买入上限）",
        dynamic="trend_fuse_detail",
        legacy_aliases=("距近252日高点",),
    )
)
_reg(_Spec("buy_ceil", "买入上限", "meta", (), (), dynamic="buy_ceil"))
_reg(_Spec("addon_dd", "回撤加码", "meta", (), ("pct_below_high",)))
_reg(_Spec("pe_freeze", "调样估值口径保护", "meta", (), ()))
# experimental（消融探索，默认不挂生产卡片除非启用）
_reg(_Spec("div_yield", "股息率", "experimental", (), ("dividend_yield",)))
_reg(_Spec("ret20", "20日涨幅", "experimental", (), ("ret20",)))
_reg(_Spec("dd60", "60日回撤", "experimental", (), ("dd60",)))
# sell_only
_reg(_Spec("sell_trailing", "移动止盈", "sell_only", (), ()))
_reg(_Spec("sell_momentum", "估值转弱止盈", "sell_only", (), ()))
_reg(_Spec("sell_tier", "分层止盈卖出", "sell_only", (), ()))
_reg(_Spec("sell_pe_clear", "PE分位卖出", "sell_only", (), ()))
_reg(_Spec("sell_trend_weak", "趋势转弱", "sell_only", (), ()))
_reg(_Spec("sell_swing", "波段卖出触发", "sell_only", (), ()))


def resolve_indicator_id(name_or_id: str | None) -> str | None:
    if not name_or_id:
        return None
    key = str(name_or_id).strip()
    if key in _REGISTRY:
        return key
    return _ALIASES.get(key)


def get_spec(indicator_id: str) -> _Spec:
    return _REGISTRY[indicator_id]


def display_name(
    indicator_id: str,
    *,
    lookback_days: int | None = None,
) -> str:
    spec = get_spec(indicator_id)
    if spec.dynamic == "year_range":
        lb = lookback_days if lookback_days is not None else 252
        if lb == 252:
            return "近1年价格区间"
        return f"近{lb}日价格区间"
    if spec.dynamic == "low_high":
        lb = lookback_days if lookback_days is not None else 252
        if indicator_id == "dd_from_high":
            if lb == 252:
                return "近1年高点回撤"
            return f"近{lb}日高点回撤"
        if indicator_id == "above_low":
            return f"近{lb}日低点涨幅"
        return spec.display_name.replace("{n}", str(lb))
    return spec.display_name


def tip_for(name_or_id: str) -> str | None:
    iid = resolve_indicator_id(name_or_id)
    if not iid:
        return None
    return _REGISTRY[iid].tip


def condition_tips() -> dict[str, str]:
    out: dict[str, str] = {}
    for spec in _REGISTRY.values():
        if spec.tip:
            out[spec.display_name] = spec.tip
            for alias in spec.legacy_aliases:
                out[alias] = spec.tip
    return out


def all_indicator_ids(*, tier: str | None = None) -> list[str]:
    items = _REGISTRY.values()
    if tier:
        items = [s for s in items if s.tier == tier]
    return sorted(s.indicator_id for s in items)


def match_dynamic_display_name(name: str) -> str | None:
    """解析「近{N}日低点/高点/高点回撤」等动态名，返回 indicator_id。"""
    import re

    n = str(name or "").strip()
    if n in _ALIASES:
        return _ALIASES[n]
    if n == "近1年高点回撤":
        return "dd_from_high"
    if re.fullmatch(r"近\d+日低点涨幅", n) or re.fullmatch(r"近\d+日低点", n):
        return "above_low"
    if re.fullmatch(r"近\d+日高点回撤", n) or re.fullmatch(r"近\d+日高点", n):
        return "dd_from_high"
    if "价格区间" in n:
        return "yr_range"
    return None
