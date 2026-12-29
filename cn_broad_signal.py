"""A 股宽基指数买入/卖出信号与报告格式化。"""

import math
import numpy as np
import pandas as pd

from buy_amount_config import enrich_signal_buy_amount
from config import (
    DUAL_PE_CLEAR_SELL_ENABLED,
    DUAL_PE_CLEAR_SELL_PCT,
    cn_broad_sell_enabled,
    cn_broad_any_sell_enabled,
    cn_broad_trailing_sell_enabled,
    get_cn_broad_signal_config,
    get_addon_ladder,
)
from drop_to_buy import (
    cn_broad_drop_to_buy,
    cn_broad_sell_trigger,
    format_buy_trigger_line,
    format_sell_trigger_line,
)
from price_position import (
    build_buy_price_ceilings,
    drawdown_from_high_ok,
    effective_drawdown_threshold,
    effective_max_above_low_pct,
    exempt_pct_above_low,
    is_near_year_low,
    make_drawdown_from_high_criterion,
    make_ma200_slope_criterion,
    make_chain_low_exempt_criterion,
    make_price_position_criterion,
    make_year_range_criterion,
    ma200_slope_mask,
    ma200_slope_ok,
    near_low_ma200_waive,
    near_low_ma200_waive_mask,
    price_position_ok,
    chain_buy_exempt_unconstrained_active,
    chain_high_exempt_active,
    post_buy_low_valuation_exempt_active,
    valuation_post_buy_low_exempt_eligible,
    year_range_ok,
)
from sell_trailing import pe_clear_sell_hit
from signal_format import (
    SIGNAL_BUY,
    SIGNAL_HOLD,
    SIGNAL_SELL,
    append_signal_block,
    format_data_meta_line,
    make_criterion,
    pct_text,
    weekly_valuation_gate,
)


def _resolve_cn_broad_signal_short(is_buy, is_sell):
    # 估值清仓等卖出与回测 simulate_trades 一致：同日卖出优先于买入展示
    if is_sell:
        return SIGNAL_SELL
    if is_buy:
        return SIGNAL_BUY
    return SIGNAL_HOLD


_CN_BROAD_EXTREME_TRACKERS = {}
_CN_BROAD_MOMENTUM_TRACKERS = {}


class CnBroadMomentumSellTracker:
    """宽基估值+转弱分层止盈：PE 连续确认且转弱分批/全清，分批后估值守卫回撤清仓。

    回测与实盘共用；同一行重复求值返回缓存结果，避免重复推进 streak/stage。
    """

    def __init__(self, cfg):
        self.trim_pe_pct = float(cfg["sell_momentum_trim_pe_pct"])
        self.clear_pe_pct = float(cfg["sell_momentum_clear_pe_pct"])
        self.confirm_days = int(cfg["sell_momentum_confirm_days"])
        self.trail_floor_pe_pct = float(cfg["sell_momentum_trail_floor_pe_pct"])
        self.trail_drawdown_pct = float(cfg["sell_momentum_trail_drawdown_pct"])
        self.weak_ret20_pct = float(cfg["sell_momentum_weak_ret20_pct"])
        self.weak_dd60_pct = float(cfg["sell_momentum_weak_dd60_pct"])
        self._states = {}

    @staticmethod
    def _num(row, key):
        val = row.get(key) if hasattr(row, "get") else getattr(row, key, None)
        if val is None:
            return None
        try:
            val = float(val)
        except (TypeError, ValueError):
            return None
        return val if val == val else None

    def evaluate(self, code, row):
        empty = {"is_sell": False, "fraction": 0.0, "reason": None}
        close = self._num(row, "close")
        cost = self._num(row, "cost_basis")
        if cost is None:
            cost = self._num(row, "recent_signal_buy_avg")
        # 缺少 close/cost 说明不是卖出评估上下文（如买入信号快照），不推进也不清状态
        if close is None or cost is None:
            return empty
        if close <= 0 or cost <= 0:
            self._states.pop(code, None)
            return empty
        pe = self._num(row, "pe_percentile")
        peak = self._num(row, "peak_since_last_buy")
        if peak is None:
            peak = self._num(row, "peak_price")
        ret20 = self._num(row, "ret20")
        ma20 = self._num(row, "ma20")
        dd60 = self._num(row, "dd60")
        snap_streak = row.get("pe_confirm_streak") if hasattr(row, "get") else None
        key = (close, cost, pe, peak, ret20, ma20, dd60, snap_streak)
        state = self._states.setdefault(
            code, {"stage": 0, "streak": 0, "last_key": None, "last": empty}
        )
        if state["last_key"] == key:
            return state["last"]
        state["last_key"] = key

        def finish(result):
            state["last"] = result
            return result

        if pe is None or pe < self.trim_pe_pct:
            state["streak"] = 0
        else:
            state["streak"] = max(
                state["streak"] + 1,
                int(snap_streak) if snap_streak is not None else 0,
            )
        streak = state["streak"]
        if pe is not None and pe < self.trail_floor_pe_pct:
            state["stage"] = 0

        weak = False
        if ret20 is not None and ret20 < self.weak_ret20_pct:
            weak = True
        elif (
            ma20 is not None
            and dd60 is not None
            and close < ma20
            and dd60 <= self.weak_dd60_pct
        ):
            weak = True

        confirmed = streak >= self.confirm_days
        # 估值+转弱确认后触发卖出
        if pe is not None and pe >= self.trim_pe_pct and weak and confirmed:
            state["stage"] = 0
            state["streak"] = 0
            tier = (
                f"≥{self.clear_pe_pct:.0f}%"
                if pe >= self.clear_pe_pct
                else f"≥{self.trim_pe_pct:.0f}%"
            )
            return finish(
                {
                    "is_sell": True,
                    "fraction": 1.0,
                    "reason": f"自身PE分位{tier}且转弱连续{self.confirm_days}日确认",
                }
            )
        return finish(empty)

    def __call__(self, row):
        return self.evaluate(row.get("code", "") if hasattr(row, "get") else "", row)


def _cn_broad_momentum_tracker(index_code, cfg):
    """按指数 code 缓存估值+转弱 tracker。"""
    tracker = _CN_BROAD_MOMENTUM_TRACKERS.get(index_code)
    if tracker is None:
        tracker = CnBroadMomentumSellTracker(cfg)
        _CN_BROAD_MOMENTUM_TRACKERS[index_code] = tracker
    return tracker


def _cn_broad_extreme_tracker(index_code, cfg):
    """按指数 code 缓存极值止盈 tracker（配置来自该指数信号配置）。"""
    from sell_trailing import ExtremeSellTracker

    tracker = _CN_BROAD_EXTREME_TRACKERS.get(index_code)
    if tracker is None:
        tracker = ExtremeSellTracker(
            enabled=bool(cfg.get("sell_extreme_enabled")),
            pe_split_pct=cfg["sell_extreme_pe_split_pct"],
            pe_clear_pct=cfg["sell_extreme_pe_clear_pct"],
            gain_min_pct=cfg["sell_extreme_gain_min_pct"],
            trail_drawdown_pct=cfg["sell_extreme_trail_drawdown_pct"],
        )
        _CN_BROAD_EXTREME_TRACKERS[index_code] = tracker
    return tracker


def cn_broad_valuation_sell_fn(index_code, snapshot):
    """回测估值卖点：返回 ``{"is_sell", "fraction", "reason"}``。"""
    cfg = get_cn_broad_signal_config(index_code)
    if cfg.get("sell_momentum_confirm_enabled"):
        return _cn_broad_momentum_tracker(index_code, cfg)(
            {**snapshot, "code": index_code}
        )
    if cn_broad_sell_enabled(index_code):
        pe_hit, pe_reason = pe_clear_sell_hit(
            snapshot.get("market_pe_percentile"),
            snapshot.get("pe_percentile"),
            DUAL_PE_CLEAR_SELL_PCT,
            DUAL_PE_CLEAR_SELL_ENABLED,
        )
        if pe_hit:
            return {"is_sell": True, "fraction": 1.0, "reason": pe_reason}
    if not cfg.get("sell_extreme_enabled"):
        return {"is_sell": False, "fraction": 0.0, "reason": None}
    return _cn_broad_extreme_tracker(index_code, cfg)({**snapshot, "code": index_code})


def _evaluate_cn_broad_trailing_sell(snapshot, cfg):
    """高波动指数的分指数移动止盈：参数与回测口径同源。"""
    from sell_trailing import trailing_sell_hit

    min_gain = cfg["sell_min_unrealized_gain_pct"]
    dd = cfg["sell_trailing_drawdown_pct"]
    hold = cfg["sell_trailing_min_hold_days"]
    is_sell = trailing_sell_hit(
        close=snapshot.get("close"),
        cost_basis=snapshot.get("recent_signal_buy_avg"),
        peak_price=snapshot.get("peak_since_last_buy"),
        min_unrealized_gain_pct=min_gain,
        trailing_drawdown_pct=dd,
        min_hold_days=hold,
        days_since_buy=snapshot.get("days_since_last_buy"),
    )
    reason = f"浮盈≥{min_gain:.0%}后自峰值回撤≥{dd:.0%}，移动止盈"
    return {
        "is_sell": bool(is_sell),
        "sell_criteria": [
            make_criterion(
                "移动止盈",
                bool(is_sell),
                reason if is_sell else "浮盈/回撤未达移动止盈",
                "未达移动止盈条件",
                applicable=True,
            )
        ],
        "sell_summary": f"触发卖出: {reason}" if is_sell else None,
    }


def evaluate_cn_broad_sell(snapshot):
    """分层极值止盈：新开关走 tracker，关闭回退旧移动止盈。"""
    index_code = snapshot.get("code")
    if index_code is not None and not cn_broad_any_sell_enabled(index_code):
        return {
            "is_sell": False,
            "sell_criteria": [],
            "sell_summary": None,
        }
    if index_code is not None and cn_broad_trailing_sell_enabled(index_code):
        cfg = get_cn_broad_signal_config(index_code)
        return _evaluate_cn_broad_trailing_sell(snapshot, cfg)

    override = snapshot.get("_sell_eval")
    if override is not None:
        is_sell = bool(override.get("is_sell"))
        reason = override.get("reason") or "自身PE分位+转弱连续确认未达止盈"
        return {
            "is_sell": is_sell,
            "sell_criteria": [
                make_criterion(
                    "估值转弱止盈",
                    is_sell,
                    reason if is_sell else "估值/转弱未达分层止盈",
                    "未达分层止盈条件",
                    applicable=True,
                )
            ],
            "sell_summary": f"触发卖出: {reason}" if is_sell else None,
        }
    from sell_trailing import trailing_sell_hit

    cfg = get_cn_broad_signal_config(index_code)
    if cfg.get("sell_momentum_confirm_enabled"):
        from sell_criteria_display import momentum_sell_criteria_rows

        result = _cn_broad_momentum_tracker(index_code, cfg)(snapshot)
        is_sell = bool(result["is_sell"])
        reason = result["reason"] or "自身PE分位+转弱连续确认未达止盈"
        if is_sell:
            sell_criteria = momentum_sell_criteria_rows(snapshot, result, cfg)
        else:
            sell_criteria = [
                make_criterion(
                    "估值转弱止盈",
                    False,
                    "估值/转弱未达分层止盈",
                    "未达分层止盈条件",
                    applicable=True,
                )
            ]
        return {
            "is_sell": is_sell,
            "sell_criteria": sell_criteria,
            "sell_summary": f"触发卖出: {reason}" if is_sell else None,
        }

    pe_hit, pe_reason = pe_clear_sell_hit(
        snapshot.get("market_pe_percentile"),
        snapshot.get("pe_percentile"),
        DUAL_PE_CLEAR_SELL_PCT,
        DUAL_PE_CLEAR_SELL_ENABLED,
    )
    if pe_hit:
        from sell_criteria_display import pe_clear_sell_criteria_rows

        sell_criteria = pe_clear_sell_criteria_rows(
            snapshot,
            threshold_pct=DUAL_PE_CLEAR_SELL_PCT,
            enabled=DUAL_PE_CLEAR_SELL_ENABLED,
        ) or [
            make_criterion(
                None,
                True,
                pe_reason,
                applicable=True,
                indicator_id="sell_pe_clear",
            )
        ]
        return {
            "is_sell": True,
            "sell_criteria": sell_criteria,
            "sell_summary": f"触发卖出: {pe_reason}",
        }

    if cfg.get("sell_extreme_enabled"):
        result = _cn_broad_extreme_tracker(index_code, cfg)(snapshot)
        is_sell = result["is_sell"]
        reason = result["reason"] or "自身PE分位+浮盈分层止盈"
        sell_criteria = [
            make_criterion(
                "分层止盈卖出",
                bool(is_sell),
                reason if is_sell else "估值/浮盈未达分层止盈",
                "未达分层止盈条件",
                applicable=True,
            )
        ]
        return {
            "is_sell": bool(is_sell),
            "sell_criteria": sell_criteria,
            "sell_summary": f"触发卖出: {reason}" if is_sell else None,
        }

    is_sell = trailing_sell_hit(
        close=snapshot.get("close"),
        cost_basis=snapshot.get("recent_signal_buy_avg"),
        peak_price=snapshot.get("peak_since_last_buy"),
        min_unrealized_gain_pct=0.50,
        trailing_drawdown_pct=0.15,
        min_hold_days=90,
        days_since_buy=snapshot.get("days_since_last_buy"),
    )
    reason = "浮盈≥50%后自峰值回撤≥15%，移动止盈"
    sell_criteria = [
        make_criterion(
            "移动止盈",
            bool(is_sell),
            reason if is_sell else "浮盈/回撤未达移动止盈",
            "未达移动止盈条件",
            applicable=True,
        )
    ]
    return {
        "is_sell": bool(is_sell),
        "sell_criteria": sell_criteria,
        "sell_summary": f"触发卖出: {reason}" if is_sell else None,
    }


def _cn_broad_rescue_buy(snapshot, cfg):
    """低位极端估值救援分支：主闸之外的窄 OR；缺值/非有限值一律 fail-closed。"""
    if not cfg.get("buy_rescue_enabled", False):
        return False
    if (
        float(cfg["buy_rescue_dividend_yield_min"]) <= 0
        or float(cfg["buy_rescue_pe_abs_max"]) <= 0
    ):
        return False

    def _num(key):
        val = snapshot.get(key)
        if val is None or isinstance(val, bool):
            return None
        try:
            num = float(val)
        except (TypeError, ValueError):
            return None
        return num if math.isfinite(num) else None

    yr = _num("year_range_position")
    spread = _num("spread_percentile")
    dy = _num("dividend_yield")
    pe = _num("pe")
    if None in (yr, spread, dy, pe):
        return False
    return (
        yr <= float(cfg["buy_rescue_year_range_max"])
        and spread >= float(cfg["buy_rescue_spread_min"])
        and dy >= float(cfg["buy_rescue_dividend_yield_min"])
        and pe <= float(cfg["buy_rescue_pe_abs_max"])
    )


def evaluate_cn_broad_buy(snapshot, *, buy_only=False):
    """估值分位（自身PE分位或股债利差）+ 价格位置；买入为硬门槛 AND（无评分多数表决）。"""
    index_code = snapshot.get("code")
    cfg = get_cn_broad_signal_config(index_code)

    spread_pct = snapshot.get("spread_percentile")
    pe_pct = snapshot.get("pe_percentile")
    pb_pct = snapshot.get("pb_percentile")
    market_pe_pct = snapshot.get("market_pe_percentile")
    year_range = snapshot.get("year_range_position")
    near_low = is_near_year_low(
        year_range, cfg.get("buy_near_year_low_range_pct")
    )
    spread_min = cfg["buy_spread_percentile_min"]
    if near_low:
        spread_min = max(
            0.0,
            spread_min - cfg.get("buy_near_year_low_spread_relax", 0),
        )
    max_above_low = effective_max_above_low_pct(
        cfg["buy_max_above_low_pct"],
        year_range,
        cfg.get("buy_near_year_low_range_pct"),
        cfg.get("buy_near_year_low_above_low_relax", 0),
        cfg.get("buy_mid_range_position_pct"),
        cfg.get("buy_mid_range_max_above_low_pct"),
    )
    min_drawdown = effective_drawdown_threshold(
        cfg.get("buy_min_drawdown_from_high_pct"),
        year_range,
        cfg.get("buy_near_year_low_drawdown_waive_pct"),
    )

    spread_ok = (
        spread_pct is not None
        and spread_pct >= spread_min
    )

    # 自身 PE 分位口径（>0 启用）：取代股债利差分位作为首条判据与硬门；
    # 阈值<=0 时完全保留原利差逻辑（含 buy_require_spread 回退门）。
    pe_max = cfg.get("buy_pe_percentile_max", 0.0)
    pe_mode = pe_max > 0
    pe_limit = pe_max
    if pe_mode and near_low:
        pe_limit = min(100.0, pe_max + cfg.get("buy_near_year_low_pe_relax", 0.0))
    pe_val = None
    if pe_pct is not None and not isinstance(pe_pct, bool):
        try:
            pe_val = float(pe_pct)
        except (TypeError, ValueError):
            pe_val = None
    pe_applicable = pe_val is not None and pe_val == pe_val  # NaN 与自身不等
    pe_ok = pe_applicable and pe_val <= pe_limit

    # 自身 PB 分位硬门（>0 启用）：与 PE 硬门叠加（AND），缺失/NaN/非数字 fail-closed；
    # 阈值<=0 时关闸，其余指数零影响。
    pb_max = cfg.get("buy_pb_percentile_max", 0.0)
    pb_mode = pb_max > 0
    pb_val = None
    if pb_pct is not None and not isinstance(pb_pct, bool):
        try:
            pb_val = float(pb_pct)
        except (TypeError, ValueError):
            pb_val = None
    pb_applicable = pb_val is not None and pb_val == pb_val  # NaN 与自身不等
    pb_ok = pb_applicable and pb_val <= pb_max

    market_pe_max = cfg.get("buy_market_pe_pct_max", 0.0)
    market_pe_mode = market_pe_max > 0
    market_pe_val = None
    if market_pe_pct is not None and not isinstance(market_pe_pct, bool):
        try:
            market_pe_val = float(market_pe_pct)
        except (TypeError, ValueError):
            market_pe_val = None
    market_pe_applicable = (
        market_pe_val is not None and market_pe_val == market_pe_val
    )
    market_pe_ok = market_pe_applicable and market_pe_val <= market_pe_max

    # 蛋卷周频自身 PE/PB 历史分位双闸门（替代原大盘 000906 PE 分位一票否决）。
    # 阈值<=0 关对应单闸；任一侧或双侧周频分位缺失/未算出则否决买入。
    weekly_pe_limit = cfg.get("buy_weekly_pe_pct_max", 0.0)
    weekly_pb_limit = cfg.get("buy_weekly_pb_pct_max", 0.0)
    pe_gate = weekly_valuation_gate(
        snapshot, "weekly_pe_pct", weekly_pe_limit, indicator_id="weekly_pe"
    )
    pb_gate = weekly_valuation_gate(
        snapshot, "weekly_pb_pct", weekly_pb_limit, indicator_id="weekly_pb"
    )
    weekly_ok = pe_gate["passed"] and pb_gate["passed"]
    pb_low_val_exempt = post_buy_low_valuation_exempt_active(
        snapshot, index_code=index_code
    )

    spread_gate_active = pe_mode or cfg["buy_require_spread"] or spread_min > 0

    if pe_mode:
        first_criterion = make_criterion(
            None,
            pe_ok,
            f"{pct_text(pe_val if pe_applicable else None)}（需≤{pe_limit:g}%）",
            "自身PE分位偏高",
            applicable=pe_applicable,
            indicator_id="pe_pct_self",
        )
    elif spread_gate_active:
        first_criterion = make_criterion(
            None,
            spread_ok,
            f"{pct_text(spread_pct)}（需≥{spread_min:.0f}%）",
            "股息率相对国债优势不足",
            applicable=spread_pct is not None,
            indicator_id="spread_pct",
        )
    else:
        first_criterion = None
    criteria = [first_criterion] if first_criterion else []
    price_criterion = make_price_position_criterion(
        snapshot.get("pct_above_low"),
        max_above_low,
        cfg["buy_low_lookback_days"],
        close=snapshot.get("close"),
        lookback_low=snapshot.get("lookback_low_price"),
    )
    if price_criterion is not None:
        criteria.append(price_criterion)
    drawdown_criterion = make_drawdown_from_high_criterion(
        snapshot.get("pct_below_high"),
        min_drawdown,
        cfg.get("buy_high_lookback_days", 252),
        close=snapshot.get("close"),
        lookback_high=snapshot.get("lookback_high_price"),
    )
    if drawdown_criterion is not None:
        criteria.append(drawdown_criterion)
    year_range_criterion = make_year_range_criterion(
        year_range,
        cfg.get("buy_max_year_range_pct"),
        cfg.get("buy_range_lookback_days", 252),
        close=snapshot.get("close"),
        range_low=snapshot.get("range_low_price"),
        range_high=snapshot.get("range_high_price"),
    )
    if year_range_criterion is not None:
        criteria.append(year_range_criterion)
    if weekly_pe_limit > 0 or weekly_pb_limit > 0:
        criteria.extend([pe_gate, pb_gate])
    if market_pe_mode:
        criteria.append(
            make_criterion(
                None,
                market_pe_ok,
                f"{pct_text(market_pe_val if market_pe_applicable else None)}"
                f"（需≤{market_pe_max:g}%）",
                "大盘PE分位偏高",
                applicable=market_pe_applicable,
                indicator_id="mkt_pe",
            )
        )

    applicable = [c for c in criteria if c["applicable"]]
    score = sum(1 for c in applicable if c["passed"])
    if pb_low_val_exempt and (weekly_pe_limit > 0 or weekly_pb_limit > 0):
        for c in criteria:
            iid = c.get("indicator_id")
            if iid in ("weekly_pe", "weekly_pb") and c.get("applicable"):
                if not c.get("passed"):
                    score += 1
    total = len(applicable)
    # 回撤加码仅展示，不参与评分/买入判定；有阶梯的指数 >20% 起每多跌 10% 加 1 倍。
    # 插在 total 计算之后，避免改变 need/base_buy/is_buy。
    if get_addon_ladder(snapshot.get("code")) is not None:
        from valuation_trend_sell import (
            ADDON_RULE_TEXT,
            drawdown_amount_multiplier,
            format_drawdown_pct,
        )

        _dd_pct = snapshot.get("pct_below_high")
        _dd_mult = drawdown_amount_multiplier(_dd_pct, snapshot.get("code"))
        applicable.append(
            make_criterion(
                None,
                True,
                f"当前回撤 {format_drawdown_pct(_dd_pct)}；"
                f"{ADDON_RULE_TEXT}；当前 {_dd_mult:g}倍",
                show_if_buy=False,
                mark_passed=_dd_mult > 1,
                indicator_id="addon_dd",
            )
        )
    valuation_gate = pe_ok if pe_mode else (spread_ok or not cfg["buy_require_spread"])
    if pb_mode:
        valuation_gate = valuation_gate and pb_ok
    if market_pe_mode:
        valuation_gate = valuation_gate and market_pe_ok
    if pb_low_val_exempt:
        valuation_gate = True
    # 宽基买入不再使用「多数指标 favorable」评分门；估值主闸通过即可进入价格/MA 硬门链。
    base_buy = valuation_gate
    # 绝对 PE/PB 硬门与成交额缩量比硬门（<=0 关闸；不参与评分，仅作 AND 硬门）
    pe_abs_max = cfg.get("buy_pe_abs_max", 0.0)
    pe_abs_ok = True
    if pe_abs_max > 0:
        _pe_abs = snapshot.get("pe")
        try:
            pe_abs_ok = _pe_abs is not None and float(_pe_abs) <= pe_abs_max
        except (TypeError, ValueError):
            pe_abs_ok = False
    pb_abs_max = cfg.get("buy_pb_abs_max", 0.0)
    pb_abs_ok = True
    if pb_abs_max > 0:
        _pb_abs = snapshot.get("pb")
        try:
            pb_abs_ok = _pb_abs is not None and float(_pb_abs) <= pb_abs_max
        except (TypeError, ValueError):
            pb_abs_ok = False
    vr_max = cfg.get("buy_volume_ratio_max", 0.0)
    vr_ok = True
    if vr_max > 0:
        _vr = snapshot.get("volume_ratio")
        try:
            vr_ok = _vr is not None and float(_vr) <= vr_max
        except (TypeError, ValueError):
            vr_ok = False
    gates_before_ma200 = (
        base_buy
        and price_position_ok(snapshot.get("pct_above_low"), max_above_low)
        and drawdown_from_high_ok(snapshot.get("pct_below_high"), min_drawdown)
        and year_range_ok(year_range, cfg.get("buy_max_year_range_pct"))
        and (weekly_ok or pb_low_val_exempt)
        and pe_abs_ok
        and pb_abs_ok
        and vr_ok
    ) or _cn_broad_rescue_buy(snapshot, cfg)
    chain_buy_free = chain_buy_exempt_unconstrained_active(
        snapshot, index_code=index_code
    )
    chain_high_free = chain_high_exempt_active(snapshot)
    ma200_enabled = cfg.get("buy_ma200_slope_enabled", True)
    ma200_ok = (not ma200_enabled) or ma200_slope_ok(snapshot.get("ma_slope_pct"))
    ma_waive = gates_before_ma200 and near_low_ma200_waive(
        exempt_pct_above_low(snapshot)
    )
    is_buy = bool(
        chain_buy_free
        or chain_high_free
        or (gates_before_ma200 and (ma200_ok or ma_waive))
    )

    if is_buy and not buy_only:
        from config import SELL_REBUY_GATE_ENABLED, SELL_REBUY_MAX_GAIN_PCT
        from sell_trailing import rebuy_allowed_after_take_profit

        first_stage = 0.50
        if not rebuy_allowed_after_take_profit(
            close=snapshot.get("close"),
            cost_basis=snapshot.get("recent_signal_buy_avg"),
            peak_price=snapshot.get("peak_since_last_buy"),
            max_gain_pct=SELL_REBUY_MAX_GAIN_PCT,
            first_stage_gain_pct=first_stage,
            gate_enabled=SELL_REBUY_GATE_ENABLED,
        ):
            is_buy = False
    if chain_high_free:
        is_buy = True

    if buy_only:
        return {"is_buy": is_buy}

    sell_eval = evaluate_cn_broad_sell(snapshot)
    is_sell = bool(sell_eval["is_sell"])
    if is_sell:
        is_buy = False

    failed = [c["name"] for c in applicable if not c["passed"]]
    if is_buy:
        summary = (
            "自身PE/PB分位与价格位置处历史有利区间"
            if pb_mode
            else "自身PE分位与价格位置处历史有利区间"
            if pe_mode
            else "股债利差与价格位置处历史有利区间"
        )
    elif is_sell:
        summary = sell_eval["sell_summary"]
    elif pe_mode and not pe_ok:
        summary = "自身PE分位未达买入门槛，是主要制约因素"
    elif pb_mode and not pb_ok:
        summary = "自身PB分位未达买入门槛，是主要制约因素"
    elif not pe_mode and not spread_ok:
        summary = "股债利差未达买入门槛，是主要制约因素"
    elif not weekly_ok:
        summary = "自身周频PE/PB分位未达买入门槛，是主要制约因素"
    elif not pe_abs_ok:
        summary = f"绝对PE({pe_abs_max:g}倍上限)未达买入门槛，是主要制约因素"
    elif not pb_abs_ok:
        summary = f"绝对PB({pb_abs_max:g}倍上限)未达买入门槛，是主要制约因素"
    elif not vr_ok:
        summary = f"成交额未缩量(量比上限{vr_max:g})，是主要制约因素"
    elif not ma200_ok:
        from price_position import ma200_buy_block_summary

        summary = ma200_buy_block_summary(snapshot.get("ma_slope_pct"))
    elif failed:
        summary = f"未达标项: {'、'.join(failed)}"
    else:
        summary = "指标接近但未同时满足买入条件"

    display_criteria = sell_eval["sell_criteria"] if is_sell else applicable
    if pb_mode and not is_sell:
        import danjuan_data

        _pb_ind = (
            "pb_pct_self"
            if snapshot.get("code") in danjuan_data.CN_BROAD_WEEKLY_PB_CODES
            else "pb_pct_self_daily"
        )
        # 硬门展示项：不参与评分/need/total，但进入回测阈值摘要与实时信号区块
        display_criteria = [
            *display_criteria,
            make_criterion(
                None,
                pb_ok,
                f"{pct_text(pb_val if pb_applicable else None)}（需≤{pb_max:g}%）",
                "自身PB分位偏高",
                applicable=True,
                display_only=True,
                indicator_id=_pb_ind,
            ),
        ]
    if not is_sell and (pe_abs_max > 0 or pb_abs_max > 0 or vr_max > 0):
        # 绝对估值 / 缩量硬门展示项（display_only，不参与评分）
        extra_display = []
        if pe_abs_max > 0:
            _pe_v = snapshot.get("pe")
            extra_display.append(
                make_criterion(
                    None,
                    pe_abs_ok,
                    f"{_pe_v if _pe_v is not None else '—'}倍（需≤{pe_abs_max:g}倍）",
                    "绝对PE偏高",
                    applicable=True,
                    display_only=True,
                    indicator_id="pe_abs",
                )
            )
        if pb_abs_max > 0:
            _pb_v = snapshot.get("pb")
            extra_display.append(
                make_criterion(
                    None,
                    pb_abs_ok,
                    f"{_pb_v if _pb_v is not None else '—'}倍（需≤{pb_abs_max:g}倍）",
                    "绝对PB偏高",
                    applicable=True,
                    display_only=True,
                    indicator_id="pb_abs",
                )
            )
        if vr_max > 0:
            _vr_v = snapshot.get("volume_ratio")
            extra_display.append(
                make_criterion(
                    None,
                    vr_ok,
                    f"{_vr_v:.2f}（需≤{vr_max:g}）"
                    if _vr_v is not None
                    else f"—（需≤{vr_max:g}）",
                    "成交额未缩量",
                    applicable=True,
                    display_only=True,
                    indicator_id="vol_ratio",
                )
            )
        display_criteria = [*display_criteria, *extra_display]
    freeze_note = snapshot.get("pe_freeze_note")
    if freeze_note:
        # 调样日口径切换：分位沿用前值，作为展示项标注（不参与评分）。
        display_criteria = [
            *display_criteria,
            make_criterion(
                None,
                True,
                freeze_note,
                applicable=False,
                display_only=True,
                indicator_id="pe_freeze",
            ),
        ]
    if ma200_enabled:
        display_criteria = [
            *display_criteria,
            make_ma200_slope_criterion(
                snapshot.get("ma_slope_pct"),
                passed_override=bool(ma200_ok or ma_waive),
            ),
        ]
    chain_exempt_row = make_chain_low_exempt_criterion(
        snapshot, index_code=index_code
    )
    if chain_exempt_row is not None:
        display_criteria.append(chain_exempt_row)
    scored_criteria = [c for c in display_criteria if not c.get("display_only")]
    display_score = sum(1 for c in scored_criteria if c["passed"])

    return {
        "is_buy": is_buy,
        "is_sell": is_sell,
        "score": display_score,
        "total": len(scored_criteria),
        "signal_short": _resolve_cn_broad_signal_short(is_buy, is_sell),
        "criteria": display_criteria,
        "summary": summary,
        "drop_to_buy": None,
        "drop_to_buy_line": None,
    }


def vectorized_cn_broad_buy_mask(panel, index_code):
    """向量化批量判定买入信号（回测专用，与 evaluate_cn_broad_buy 逻辑一致）。"""
    if panel is None or panel.empty:
        return pd.Series(dtype=bool)

    def _col(name):
        if name not in panel.columns:
            return pd.Series(np.nan, index=panel.index, dtype=float)
        return pd.to_numeric(panel[name], errors="coerce")

    cfg = get_cn_broad_signal_config(index_code)
    pe_pct = _col("pe_percentile")
    spread_pct = _col("spread_percentile")
    pb_pct = _col("pb_percentile")
    market_pe_pct = _col("market_pe_percentile")
    year_range = _col("year_range_position")
    pct_above_low = _col("pct_above_low")
    pct_below_high = _col("pct_below_high")

    near_thr = cfg.get("buy_near_year_low_range_pct", 0.15)
    near_low = year_range.notna() & (year_range <= near_thr)

    pe_max = cfg.get("buy_pe_percentile_max", 0.0)
    pe_mode = pe_max > 0
    if pe_mode:
        pe_relax = cfg.get("buy_near_year_low_pe_relax", 0.0)
        pe_limit_arr = (
            np.where(near_low, min(100.0, pe_max + pe_relax), pe_max)
            if pe_relax
            else pe_max
        )
        first_ok = pe_pct.notna() & (pe_pct.to_numpy() <= pe_limit_arr)
        first_applicable = pe_pct.notna()
    else:
        spread_min = cfg["buy_spread_percentile_min"]
        if cfg.get("buy_near_year_low_spread_relax", 0):
            spread_min_arr = np.where(
                near_low,
                np.maximum(0.0, spread_min - cfg.get("buy_near_year_low_spread_relax", 0)),
                spread_min,
            )
        else:
            spread_min_arr = spread_min
        first_ok = spread_pct.notna() & (spread_pct >= spread_min_arr)
        first_applicable = spread_pct.notna()
        if not cfg["buy_require_spread"] and spread_min <= 0:
            first_ok = pd.Series(True, index=panel.index)
            first_applicable = pd.Series(False, index=panel.index)

    max_above = cfg["buy_max_above_low_pct"]
    if max_above is not None:
        max_above_low = np.full(len(panel), max_above, dtype=float)
        near_relax = cfg.get("buy_near_year_low_above_low_relax", 0)
        if near_relax:
            max_above_low = np.where(near_low, max_above + near_relax, max_above_low)
        mid_thr = cfg.get("buy_mid_range_position_pct", 0.35)
        mid_cap = cfg.get("buy_mid_range_max_above_low_pct", 0.02)
        mid = year_range.notna() & (year_range > mid_thr)
        max_above_low = np.where(mid, np.minimum(max_above_low, mid_cap), max_above_low)
        price_ok = pct_above_low.notna() & (pct_above_low <= max_above_low)
        price_applicable = pct_above_low.notna()
    else:
        price_ok = pd.Series(True, index=panel.index)
        price_applicable = pd.Series(False, index=panel.index)

    min_dd = cfg.get("buy_min_drawdown_from_high_pct")
    if min_dd is not None:
        # 与 evaluate_cn_broad_buy 一致：第三参为 buy_near_year_low_drawdown_waive_pct
        dd_near_thr = cfg.get("buy_near_year_low_drawdown_waive_pct")
        waived = year_range.notna() & (year_range <= dd_near_thr)
        effective_dd = np.where(waived.to_numpy(), np.nan, min_dd)
        dd_ok = waived | (
            pct_below_high.notna() & (pct_below_high.to_numpy() >= effective_dd)
        )
        dd_applicable = (~waived) & pct_below_high.notna()
    else:
        dd_ok = pd.Series(True, index=panel.index)
        dd_applicable = pd.Series(False, index=panel.index)

    yr_max = cfg.get("buy_max_year_range_pct")
    if yr_max is not None:
        yr_ok = year_range.notna() & (year_range <= yr_max)
        yr_applicable = year_range.notna()
    else:
        yr_ok = pd.Series(True, index=panel.index)
        yr_applicable = pd.Series(False, index=panel.index)

    valuation_gate = (
        first_ok
        if pe_mode
        else (
            first_ok
            if cfg["buy_require_spread"]
            else pd.Series(True, index=panel.index)
        )
    )
    pb_max = cfg.get("buy_pb_percentile_max", 0.0)
    if pb_max > 0:
        pb_ok = pb_pct.notna().to_numpy() & (pb_pct.to_numpy() <= pb_max)
        valuation_gate = valuation_gate & pb_ok
    market_pe_max = cfg.get("buy_market_pe_pct_max", 0.0)
    if market_pe_max > 0:
        mkt_ok = market_pe_pct.notna().to_numpy() & (
            market_pe_pct.to_numpy() <= market_pe_max
        )
        valuation_gate = valuation_gate & mkt_ok
    weekly_pe_limit = cfg.get("buy_weekly_pe_pct_max", 0.0)
    weekly_pb_limit = cfg.get("buy_weekly_pb_pct_max", 0.0)
    if weekly_pe_limit > 0 or weekly_pb_limit > 0:
        w_pe = _col("weekly_pe_pct")
        w_pb = _col("weekly_pb_pct")
        w_pe_ok = (weekly_pe_limit <= 0) | (
            w_pe.notna()
            & w_pb.notna()
            & (w_pe.to_numpy() <= weekly_pe_limit)
        )
        w_pb_ok = (weekly_pb_limit <= 0) | (
            w_pe.notna()
            & w_pb.notna()
            & (w_pb.to_numpy() <= weekly_pb_limit)
        )
        valuation_gate = valuation_gate & w_pe_ok & w_pb_ok
    exempt_chain = pd.Series(False, index=panel.index)
    if valuation_post_buy_low_exempt_eligible(index_code):
        from config import BUY_LOW_DROP_EXEMPT_MAX_PCT

        if "pct_above_low_since_buy" in panel.columns:
            sb = _col("pct_above_low_since_buy")
            exempt_chain = sb.notna() & (
                sb.to_numpy() <= BUY_LOW_DROP_EXEMPT_MAX_PCT
            )
    valuation_gate = valuation_gate | exempt_chain
    base_buy = valuation_gate
    pe_abs_max = cfg.get("buy_pe_abs_max", 0.0)
    extra_hard = pd.Series(True, index=panel.index)
    if pe_abs_max > 0:
        pe_abs = _col("pe")
        extra_hard &= pe_abs.notna() & (pe_abs <= pe_abs_max)
    pb_abs_max = cfg.get("buy_pb_abs_max", 0.0)
    if pb_abs_max > 0:
        pb_abs = _col("pb")
        extra_hard &= pb_abs.notna() & (pb_abs <= pb_abs_max)
    vr_max = cfg.get("buy_volume_ratio_max", 0.0)
    if vr_max > 0:
        vr = _col("volume_ratio")
        extra_hard &= vr.notna() & (vr <= vr_max)

    mask = pd.Series(
        base_buy & price_ok.to_numpy() & dd_ok.to_numpy() & yr_ok.to_numpy(),
        index=panel.index,
    ) & extra_hard
    if cfg.get("buy_rescue_enabled", False) and (
        float(cfg["buy_rescue_dividend_yield_min"]) > 0
        and float(cfg["buy_rescue_pe_abs_max"]) > 0
    ):
        yr = _col("year_range_position").to_numpy()
        spread = _col("spread_percentile").to_numpy()
        dy = _col("dividend_yield").to_numpy()
        pe = _col("pe").to_numpy()
        finite = (
            np.isfinite(yr)
            & np.isfinite(spread)
            & np.isfinite(dy)
            & np.isfinite(pe)
        )
        rescue = (
            finite
            & (yr <= float(cfg["buy_rescue_year_range_max"]))
            & (spread >= float(cfg["buy_rescue_spread_min"]))
            & (dy >= float(cfg["buy_rescue_dividend_yield_min"]))
            & (pe <= float(cfg["buy_rescue_pe_abs_max"]))
        )
        mask = mask | pd.Series(rescue, index=panel.index)
    full_gates = mask
    slope = panel["ma_slope_pct"] if "ma_slope_pct" in panel.columns else pd.Series(pd.NA, index=panel.index)
    since_buy_low = (
        _col("pct_above_low_since_buy")
        if "pct_above_low_since_buy" in panel.columns
        else pd.Series(np.nan, index=panel.index)
    )
    ma_ok = (
        ma200_slope_mask(slope)
        if cfg.get("buy_ma200_slope_enabled", True)
        else pd.Series(True, index=panel.index)
    )
    waive = near_low_ma200_waive_mask(since_buy_low)
    mask = (full_gates & (ma_ok | waive)) | exempt_chain
    return mask


def format_cn_broad_section(snapshot, buy_eval, module="cn_broad"):
    cfg = get_cn_broad_signal_config(snapshot["code"])
    year_range = snapshot.get("year_range_position")
    near_low = is_near_year_low(
        year_range, cfg.get("buy_near_year_low_range_pct")
    )
    max_above_low = effective_max_above_low_pct(
        cfg["buy_max_above_low_pct"],
        year_range,
        cfg.get("buy_near_year_low_range_pct"),
        cfg.get("buy_near_year_low_above_low_relax", 0),
        cfg.get("buy_mid_range_position_pct"),
        cfg.get("buy_mid_range_max_above_low_pct"),
    )
    min_drawdown = effective_drawdown_threshold(
        cfg.get("buy_min_drawdown_from_high_pct"),
        year_range,
        cfg.get("buy_near_year_low_drawdown_waive_pct"),
    )
    price_ceilings = build_buy_price_ceilings(
        snapshot,
        max_above_low,
        min_drawdown,
        cfg.get("buy_max_year_range_pct"),
        low_lookback_days=cfg["buy_low_lookback_days"],
        high_lookback_days=cfg.get("buy_high_lookback_days", 252),
        range_lookback_days=cfg.get("buy_range_lookback_days", 252),
    )
    price_floors = {}
    drop, rise_breaks = cn_broad_drop_to_buy(snapshot)
    drop_breaks = (
        cn_broad_sell_trigger(snapshot) if buy_eval.get("is_sell") else None
    )
    buy_line = format_buy_trigger_line(
        drop,
        is_buy=buy_eval.get("is_buy"),
        rise_breaks_pct=rise_breaks,
        close=snapshot.get("close"),
        price_ceilings=price_ceilings,
    )
    sell_line = format_sell_trigger_line(
        is_sell=buy_eval.get("is_sell"),
        drop_breaks_pct=drop_breaks,
        close=snapshot.get("close"),
        price_floors=price_floors,
    )
    buy_eval = {
        **buy_eval,
        "drop_to_buy": drop,
        "rise_breaks_buy": rise_breaks,
        "drop_to_buy_line": buy_line,
        "buy_trigger_line": buy_line,
        "sell_trigger_line": sell_line,
    }
    from signal_enrich import build_section_dict, enrich_signal_eval

    buy_eval = enrich_signal_eval(snapshot, buy_eval)
    buy_eval = enrich_signal_buy_amount(snapshot["code"], snapshot, buy_eval)
    bond = snapshot.get("bond_yield")
    from live_snapshot import format_live_meta_extra

    bond_extra = f"国债 {bond:.2%}" if bond is not None else None
    meta_extras = [x for x in (bond_extra, format_live_meta_extra(snapshot)) if x]
    meta_line = format_data_meta_line(
        snapshot.get("data_date") or snapshot.get("date"),
        snapshot.get("history_start"),
        snapshot.get("history_days"),
        extras=meta_extras or None,
    )
    lines = [
        f"{snapshot['code']} {snapshot['name']}",
        meta_line,
    ]
    append_signal_block(lines, buy_eval, module)
    return build_section_dict(snapshot, buy_eval, lines)


def format_cn_broad_report(snapshot, section, title=None):
    return section["text"], section


def evaluate_cn_broad_sell_from_panel(index_code, panel, buy_col, cfg=None):
    """按历史买信号重放持仓门禁与卖出 tracker，返回末日实盘卖出判定。

    与真实引擎一致：仅当存在尚未卖出的真实买入持仓时才允许触发卖点；
    每次卖出后锁定至下一次买入信号，且立即清空 tracker 的阶段/确认状态。
    """
    empty = {"is_sell": False, "fraction": 0.0, "reason": None}
    if panel is None or panel.empty or buy_col not in panel.columns:
        return empty
    cfg = cfg or get_cn_broad_signal_config(index_code)
    if not cfg.get("sell_momentum_confirm_enabled"):
        return empty
    tracker = CnBroadMomentumSellTracker(cfg)
    lookback = int(cfg.get("sell_cost_lookback_days", 252))
    cols = panel.columns.tolist()

    holding = False
    sell_locked = False
    peak_since_buy = 0.0
    recent_buy_prices = []
    result = empty

    for i, tup in enumerate(panel.itertuples(index=False, name=None)):
        row = dict(zip(cols, tup))
        close = row.get("close")
        try:
            close = float(close)
        except (TypeError, ValueError):
            continue
        is_buy = bool(row.get(buy_col))
        if is_buy:
            recent_buy_prices.append((i, close))
            holding = True
            sell_locked = False
            peak_since_buy = close
            tracker.evaluate(
                index_code,
                {"close": close, "cost_basis": 0.0, "peak_since_last_buy": 0.0},
            )
        recent_buy_prices = [p for p in recent_buy_prices if i - p[0] < lookback]
        avg_cost = (
            sum(p for _, p in recent_buy_prices) / len(recent_buy_prices)
            if recent_buy_prices
            else None
        )
        if holding:
            peak_since_buy = max(peak_since_buy, close)
        can_sell = holding and not sell_locked and avg_cost is not None
        sell_row = {
            "close": close,
            "cost_basis": avg_cost if can_sell else 0.0,
            "recent_signal_buy_avg": avg_cost if can_sell else 0.0,
            "peak_since_last_buy": peak_since_buy if can_sell else 0.0,
            "peak_price": peak_since_buy if can_sell else 0.0,
            "pe_percentile": row.get("pe_percentile"),
            "ret20": row.get("ret20"),
            "ma20": row.get("ma20"),
            "dd60": row.get("dd60"),
        }
        if can_sell:
            decision = tracker.evaluate(index_code, sell_row)
            if decision["is_sell"]:
                result = decision
                sell_locked = True
                if decision["fraction"] >= 1.0:
                    holding = False
                tracker.evaluate(
                    index_code,
                    {"close": close, "cost_basis": 0.0, "peak_since_last_buy": 0.0},
                )
            else:
                result = empty
        else:
            result = empty
            tracker.evaluate(
                index_code,
                {"close": close, "cost_basis": 0.0, "peak_since_last_buy": 0.0},
            )
    return result
