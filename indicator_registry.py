"""买入/展示指标注册表：稳定 indicator_id、canonical 中文名、配置键与 HTML 提示。"""

from __future__ import annotations

from dataclasses import dataclass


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


_reg(
    _Spec(
        "spread_pct",
        "股债利差分位(日频)",
        "core",
        ("buy_spread_percentile_min", "buy_rescue_spread_min"),
        ("spread_percentile",),
        tip="股债收益率利差在历史样本中的分位；越高表示股票相对债券越有吸引力，宽基买入评分核心项之一。",
        legacy_aliases=("股债利差分位",),
    )
)
_reg(
    _Spec(
        "pe_pct_self",
        "自身PE分位(日频)",
        "core",
        ("buy_pe_percentile_max",),
        ("pe_percentile",),
        tip="本指数市盈率(TTM)在近约10年交易日窗口中的历史分位；越低相对自身历史越便宜。",
        legacy_aliases=("自身PE分位",),
    )
)
_reg(
    _Spec(
        "pb_pct_self",
        "自身PB分位(周频)",
        "core",
        ("buy_pb_percentile_max",),
        ("pb_percentile",),
        tip="蛋卷周频 PB 对齐日面板后在交易日窗口中的历史分位（如中证1000）；与 PE 分位配合。",
        legacy_aliases=("自身PB分位",),
    )
)
_reg(
    _Spec(
        "pb_pct_self_daily",
        "自身PB分位(日频)",
        "core",
        ("buy_pb_percentile_max",),
        ("pb_percentile",),
        tip="本指数市净率在交易日窗口中的历史分位；与 PE 分位配合衡量估值高低。",
    )
)
_reg(
    _Spec(
        "pe_pct",
        "PE分位(日频)",
        "core",
        ("buy_pe_percentile_max",),
        ("pe_percentile",),
        tip="市盈率(TTM)历史分位；须不超过策略配置的买入上限分位。",
        legacy_aliases=("PE分位",),
    )
)
_reg(
    _Spec(
        "pb_pct",
        "PB分位(日频)",
        "core",
        ("buy_pb_percentile_max",),
        ("pb_percentile",),
        tip="市净率历史分位；须不超过策略配置的买入上限分位。",
        legacy_aliases=("PB分位",),
    )
)
_reg(
    _Spec(
        "pe_abs",
        "绝对PE(日频)",
        "core",
        ("buy_pe_abs_max", "buy_rescue_pe_abs_max"),
        ("pe",),
        legacy_aliases=("绝对PE上限", "绝对PE"),
        tip="市盈率绝对值硬闸（日频 rolling_pe）：超过配置上限则不买，与分位闸门互补。",
    )
)
_reg(
    _Spec(
        "pb_abs",
        "绝对PB(周频)",
        "core",
        ("buy_pb_abs_max",),
        ("pb",),
        legacy_aliases=("绝对PB上限", "绝对PB"),
        tip="市净率绝对值硬闸（蛋卷周频 PB 前向对齐日面板）：超过配置上限则不买。",
    )
)
_reg(
    _Spec(
        "vol_ratio",
        "成交额缩量比",
        "core",
        ("buy_volume_ratio_max", "buy_volume_ma_days"),
        ("volume_ratio",),
        tip="当日成交额相对均量的比值；高于上限视为放量，用于过滤情绪追高。",
    )
)
_reg(
    _Spec(
        "weekly_pe",
        "PE分位(周频)",
        "core",
        ("buy_weekly_pe_pct_max",),
        ("weekly_pe_pct",),
        tip="蛋卷周频 PE 分位闸门；与日线分位双轨校验，缺失覆盖时按规则放行或 fail-closed。",
    )
)
_reg(
    _Spec(
        "weekly_pb",
        "PB分位(周频)",
        "core",
        ("buy_weekly_pb_pct_max",),
        ("weekly_pb_pct",),
        tip="蛋卷周频 PB 分位闸门；与周频 PE 同时满足才放行。",
    )
)
_reg(
    _Spec(
        "mkt_pe",
        "大盘PE分位(日频)",
        "core",
        ("buy_market_pe_pct_max",),
        ("market_pe_percentile",),
        tip="全市场或参考宽基 PE 分位，用于在系统性高估时收紧买入。",
        legacy_aliases=("大盘PE分位",),
    )
)
_reg(
    _Spec(
        "mkt_pe_global",
        "全指PE分位(日频)",
        "sell_only",
        (),
        ("market_pe_percentile",),
        tip="全市场宽基 PE 历史分位（日频）；与自身 PE 分位配合判断系统性高估。",
        legacy_aliases=("全指PE分位",),
    )
)
_reg(
    _Spec(
        "dd_intraday_252",
        "近252日回撤",
        "core",
        ("buy_min_drawdown_from_high_pct", "buy_high_lookback_days"),
        ("pct_below_high",),
        legacy_aliases=("价格回撤",),
        tip="收盘价相对近252日高点的回撤(1−收盘/高点)；回撤够深才允许左侧布局。",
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
        legacy_aliases=("近252日高点",),
        tip="收盘价相对近 N 日高点回撤；N 随指数配置（默认252交易日≈1年），须达到最低回撤门槛。",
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
        tip="收盘价相对近 N 日低点的涨幅；限制反弹途中追高（须低于配置上限）。",
    )
)
_reg(
    _Spec(
        "chain_low_exempt",
        "买入链内低点涨幅",
        "core",
        (),
        ("pct_above_low_since_buy",),
        tip="自按完整买门开仓起维护买入链；链内相对新低涨幅≤该上限时可连续买入（不受其它买门约束）；"
        "超上限当日结束豁免段。红利指数不适用。",
    )
)
_reg(
    _Spec(
        "chain_high_exempt",
        "上次连续买入最高点",
        "core",
        (),
        ("last_buy_chain_high",),
        tip="所有指数通用：当前收盘低于本轮未清仓连续买入链中买入日的最高收盘时，豁免其它买门直接买入；"
        "卖出清仓后链重置。",
    )
)
_reg(
    _Spec(
        "yr_range",
        "近{n}年价格区间",
        "core",
        ("buy_max_year_range_pct", "buy_range_lookback_days", "buy_rescue_year_range_max"),
        ("year_range_position",),
        dynamic="year_range",
        legacy_aliases=("近1年价格区间",),
        tip="收盘价在近 N 日高低区间中的位置(0=最低、100%=最高)；过高表示处于区间高位。",
    )
)
_reg(
    _Spec(
        "ma200_slope",
        "MA200斜率",
        "core",
        ("buy_ma200_slope_max_pct", "buy_trend_ma_days", "buy_trend_slope_lookback_days"),
        ("ma_slope_pct",),
        tip="MA200 相对 60 个交易日前的斜率；非红利 A 股斜率向上(>0)时禁止买入，需≤0%。",
    )
)
_reg(
    _Spec(
        "trend_fuse",
        "趋势熔断",
        "core",
        (),
        ("pct_below_high",),
        tip="距近252日高点回撤≥阈值(默认5%)方可定投；未达标则停投。买入上限=高点×(1−阈值)，收盘须≤此价。",
        dynamic="trend_fuse_detail",
        legacy_aliases=("距近252日高点",),
    )
)
_reg(
    _Spec(
        "buy_ceil",
        "买入上限",
        "meta",
        (),
        (),
        dynamic="buy_ceil",
        tip="由近252日高点与熔断阈值换算：收盘高于此价不买入/停投（美股定投与熔断展示共用）。",
    )
)
_reg(
    _Spec(
        "addon_dd",
        "回撤加码",
        "meta",
        (),
        ("pct_below_high",),
        tip="距高点回撤越深，买入或定投金额按档位放大（如双创指数回撤阶梯倍投）。",
    )
)
_reg(
    _Spec(
        "pe_freeze",
        "调样估值口径保护",
        "meta",
        (),
        (),
        tip="指数成分调样前后短期冻结极端估值读数，避免口径跳变误触发买卖。",
    )
)
_reg(
    _Spec(
        "div_yield",
        "股息率",
        "core",
        ("buy_rescue_dividend_yield_min",),
        ("dividend_yield",),
        tip="股息率(TTM)；红利类指数在极端低估时的救援买入条件之一。",
    )
)
_reg(
    _Spec(
        "ret20",
        "20日涨幅",
        "experimental",
        (),
        ("ret20",),
        tip="近20个交易日价格涨跌幅；卖出动量判定的路径A参考。",
    )
)
_reg(
    _Spec(
        "dd60",
        "60日回撤",
        "experimental",
        (),
        ("dd60",),
        tip="近60日高点以来的回撤幅度；卖出动量路径B常与收盘<MA20 联用。",
    )
)
_reg(
    _Spec(
        "sell_trailing",
        "移动止盈",
        "sell_only",
        (),
        (),
        tip="浮盈达到最低门槛后，自持仓峰值回撤达到阈值则分批或清仓止盈。",
    )
)
_reg(
    _Spec(
        "sell_momentum",
        "估值转弱止盈",
        "sell_only",
        (),
        (),
        tip="估值与价格动量转弱时止盈；可走20日收益路径或 MA20+60日回撤路径。",
    )
)
_reg(
    _Spec(
        "sell_tier",
        "分层止盈卖出",
        "sell_only",
        (),
        (),
        tip="按浮盈分档(如50%、80%)依次卖出固定仓位比例，余仓进入移动止盈。",
    )
)
_reg(
    _Spec(
        "sell_pe_clear",
        "PE分位卖出(日频)",
        "sell_only",
        (),
        (),
        tip="自身或全指 PE 分位超过卖出阈值时触发减仓或清仓。",
        legacy_aliases=("PE分位卖出",),
    )
)
_reg(
    _Spec(
        "sell_trend_weak",
        "趋势转弱",
        "sell_only",
        (),
        (),
        tip="路径A：20日收益低于阈值；或路径B：收盘<MA20 且 60日回撤达标；满足其一即视为转弱。",
    )
)
_reg(
    _Spec(
        "sell_swing",
        "波段卖出触发",
        "sell_only",
        (),
        (),
        tip="波段策略专用卖出条件（与长持估值卖点独立）。",
    )
)

# 非注册行/细分卖出条件展示名（同样展示 ⓘ）
CONDITION_EXTRA_TIPS: dict[str, str] = {
    "PE高位连续确认": "PE 分位连续多个交易日处于高位才确认卖出，避免单日尖峰误触发。",
    "全指PE分位(日频)": "全市场宽基 PE 历史分位（日频）；与自身 PE 分位配合判断系统性高估。",
    "全指PE分位": "全市场宽基 PE 历史分位（日频）；与自身 PE 分位配合判断系统性高估。",
    "利差历史分位(日频)": "股债利差在历史样本中的分位（日频）；用于估值打分与救援买入判断。",
    "利差历史分位": "股债利差在历史样本中的分位（日频）；用于估值打分与救援买入判断。",
    "近10年利差分位(日频)": "股债利差在近10年样本中的历史分位（日频），越高股票相对债券越便宜。",
    "近10年利差分位": "股债利差在近10年样本中的历史分位（日频），越高股票相对债券越便宜。",
    "卖出触发": "卖出引擎给出的触发摘要（移动止盈、估值转弱或波段卖点之一）。",
    "持有天数": "自最近一次买入至当前/卖出日的交易日数；移动止盈需满足最短持有期。",
    "浮盈": "当前价相对持仓成本价的涨幅；移动止盈需先达到最低浮盈门槛。",
    "股息-国债利差": "股息率减去10年期国债收益率；衡量红利资产相对无风险收益的补偿。",
    "股息可持续性": "红利指数成分派息的可持续程度，避免高股息陷阱影响救援买入。",
    "自买入峰值回撤": "当前价相对本轮买入后最高价的回撤；移动止盈据此锁定利润。",
    "转弱判定规则": "趋势转弱=路径A或路径B，满足其一即可，未走路径的子项不要求。",
    "路径A·20日收益": "近20个交易日价格涨跌幅；低于阈值即满足趋势转弱路径A。",
    "路径B·60日回撤": "近60日高点以来的回撤幅度；路径B还需同时满足收盘<MA20。",
    "路径B·收盘vs MA20": "收盘价与20日均线比较；路径B需收盘<MA20 且 60日回撤达标。",
}

STATS_TIPS: dict[str, str] = {
    "XIRR": "内部收益率：将每次买入注资与期末按市值一次性变现构成现金流，求解等价年化回报。",
    "持仓成本均价": "筛选区间内历次买入的加权平均成交价（点数）；无买入时显示破折号。",
    "持仓成本折价率": "(区间收盘价均值−持仓成本均价)/区间均价；正值表示持仓均价低于区间均价。",
    "最大回撤": "剔除现金流后的单位化净值，相对历史峰值的最大跌幅。",
    "回撤持续": "自最大回撤谷底收复前峰值所需的交易日数；至样本末仍未收复则标注未收复。",
    "最大浮亏": "持仓期间成本减市值的最大缺口(元)，按真实买入金额含回撤加码计算。",
    "买入金额": "当前筛选区间内历次实际买入金额合计(元)，含涨跌缩放与回撤加码等倍投；无买入为破折号。",
    "总收益": "区间内累计买入对应期末市值与已实现卖出现金之和，减累计买入(元)；与 XIRR 同口径现金流终值。",
    "样本": "当前图表日期筛选内的交易日数量。",
    "买入": "当前筛选区间内触发买入信号的次数。",
}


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
    key = str(name_or_id or "").strip()
    if not key:
        return None
    if key in CONDITION_EXTRA_TIPS:
        return CONDITION_EXTRA_TIPS[key]
    iid = resolve_indicator_id(key) or match_dynamic_display_name(key)
    if not iid:
        return None
    return _REGISTRY[iid].tip


def stats_tip_for(label_fragment: str) -> str | None:
    text = str(label_fragment or "").strip()
    if not text:
        return None
    for key in sorted(STATS_TIPS, key=len, reverse=True):
        if text == key or text.startswith(key):
            return STATS_TIPS[key]
    return None


def condition_tips() -> dict[str, str]:
    out: dict[str, str] = {}
    for spec in _REGISTRY.values():
        if spec.tip:
            out[spec.display_name] = spec.tip
            for alias in spec.legacy_aliases:
                out[alias] = spec.tip
    for spec in _REGISTRY.values():
        if not spec.tip or spec.dynamic not in ("low_high", "year_range"):
            continue
        for days in (90, 252, 1260):
            dn = display_name(spec.indicator_id, lookback_days=days)
            out.setdefault(dn, spec.tip)
        if spec.indicator_id == "dd_from_high":
            out.setdefault("近1年高点回撤", spec.tip)
    out.update(CONDITION_EXTRA_TIPS)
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


def lookback_days_from_dynamic_display_name(name: str) -> int | None:
    """从条件展示名解析滚动窗口天数（与 detail 内「近N日低/高」一致）。"""
    import re

    n = str(name or "").strip()
    if n in ("近1年价格区间", "近1年高点回撤"):
        return 252
    m = re.fullmatch(r"近(\d+)日低点涨幅", n)
    if m:
        return int(m.group(1))
    m = re.fullmatch(r"近(\d+)日低点", n)
    if m:
        return int(m.group(1))
    m = re.fullmatch(r"近(\d+)日高点回撤", n)
    if m:
        return int(m.group(1))
    m = re.fullmatch(r"近(\d+)日高点", n)
    if m:
        return int(m.group(1))
    if n.startswith("近") and "价格区间" in n:
        m = re.match(r"近(\d+)日", n)
        if m:
            return int(m.group(1))
    return None
