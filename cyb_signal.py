"""创业板指估值信号与报告格式化（价格位置 + 周频估值 + 趋势）。"""

from buy_amount_config import enrich_signal_buy_amount
from config import (
    BUY_NEAR_YEAR_LOW_ABOVE_LOW_RELAX,
    BUY_RANGE_LOOKBACK_DAYS,
    CYB_BUY_LOW_LOOKBACK_DAYS,
    CYB_BUY_MAX_ABOVE_LOW_PCT,
    CYB_BUY_NEAR_YEAR_LOW_RANGE_PCT,
    CYB_BUY_WEEKLY_PE_PCT_MAX,
    CYB_BUY_WEEKLY_PB_PCT_MAX,
    CYB_SELL_ENABLED,
    SELL_REBUY_GATE_ENABLED,
    SELL_REBUY_MAX_GAIN_PCT,
)
from drop_to_buy import (
    cyb_drop_to_buy,
    format_buy_trigger_line,
    format_sell_trigger_line,
)
from price_position import (
    build_buy_price_ceilings,
    effective_max_above_low_pct,
    exempt_pct_above_low,
    make_chain_low_exempt_criterion,
    make_ma200_slope_criterion,
    make_price_position_criterion,
    ma200_slope_ok,
    near_low_ma200_waive,
    price_position_ok,
    chain_buy_exempt_unconstrained_active,
    chain_high_exempt_active,
    post_buy_low_valuation_exempt_active,
)
from sell_trailing import (
    rebuy_allowed_after_take_profit,
    trailing_sell_hit,
)
from signal_format import (
    SIGNAL_BUY,
    SIGNAL_HOLD,
    SIGNAL_SELL,
    append_signal_block,
    format_data_meta_line,
    make_criterion,
    weekly_valuation_gate,
)


def _snapshot_first(snapshot, *names):
    """按优先级取快照字段，兼容实盘与回测两套键名。"""
    for name in names:
        value = snapshot.get(name)
        if value is not None:
            return value
    return None


def cyb_valuation_sell_decision(snapshot):
    """创业板卖出判定：浮盈≥50%（相对持仓平均成本）、峰值回撤≥15% 的移动止盈。

    返回 ``(is_sell, sell_reasons)``。
    """
    if not CYB_SELL_ENABLED:
        return False, []

    trail_hit = trailing_sell_hit(
        close=snapshot.get("close"),
        cost_basis=_snapshot_first(snapshot, "cost_basis", "recent_signal_buy_avg"),
        peak_price=_snapshot_first(snapshot, "peak_price", "peak_since_last_buy"),
        min_unrealized_gain_pct=0.50,
        trailing_drawdown_pct=0.15,
        min_hold_days=None,
        days_since_buy=None,
    )
    if trail_hit:
        return True, ["移动止盈触发"]
    return False, []


def cyb_valuation_sell_fn(snapshot):
    """回测估值卖点函数：``snapshot(row) -> dict``。

    直接传给 ``simulate_trades_trailing(valuation_sell_fn=...)``；
    返回 ``{"is_sell", "fraction", "reason"}``，卖出即全部清仓（fraction=1.0）。
    """
    if not CYB_SELL_ENABLED:
        return {"is_sell": False, "fraction": 0.0, "reason": None}
    is_sell, reasons = cyb_valuation_sell_decision(snapshot)
    return {
        "is_sell": is_sell,
        "fraction": 1.0 if is_sell else 0.0,
        "reason": "；".join(reasons) if is_sell else None,
    }


def evaluate_cyb_signal(snapshot):
    """买入：价格位置 + 周频估值分位 + MA 趋势。"""

    year_range = snapshot.get("year_range_position")
    max_above_low = effective_max_above_low_pct(
        CYB_BUY_MAX_ABOVE_LOW_PCT,
        year_range,
        CYB_BUY_NEAR_YEAR_LOW_RANGE_PCT,
        BUY_NEAR_YEAR_LOW_ABOVE_LOW_RELAX,
        None,
        None,
    )

    # 蛋卷周频自身 PE/PB 历史分位双闸门（替代原大盘 000906 PE 分位一票否决）。
    # 阈值<=0 关对应单闸；任一侧或双侧周频分位缺失/未算出则否决买入。
    pe_gate = weekly_valuation_gate(
        snapshot, "weekly_pe_pct", CYB_BUY_WEEKLY_PE_PCT_MAX, indicator_id="weekly_pe"
    )
    pb_gate = weekly_valuation_gate(
        snapshot, "weekly_pb_pct", CYB_BUY_WEEKLY_PB_PCT_MAX, indicator_id="weekly_pb"
    )
    weekly_ok = pe_gate["passed"] and pb_gate["passed"]
    pb_low_val_exempt = post_buy_low_valuation_exempt_active(snapshot)

    buy_criteria = []
    price_criterion = make_price_position_criterion(
        snapshot.get("pct_above_low"),
        max_above_low,
        CYB_BUY_LOW_LOOKBACK_DAYS,
        close=snapshot.get("close"),
        lookback_low=snapshot.get("lookback_low_price"),
    )
    if price_criterion is not None:
        buy_criteria.append(price_criterion)
    buy_criteria.extend([pe_gate, pb_gate])

    criteria = [c for c in buy_criteria if c["applicable"]]
    score = sum(1 for c in criteria if c["passed"])
    # 回撤加码仅展示，不参与评分/买入判定；双创 >20% 起每多跌 10% 加 1 倍
    from config import get_addon_ladder

    if get_addon_ladder(snapshot.get("code")) is not None:
        from valuation_trend_sell import (
            ADDON_RULE_TEXT,
            drawdown_amount_multiplier,
            format_drawdown_pct,
        )

        _dd_pct = snapshot.get("pct_below_high")
        _dd_mult = drawdown_amount_multiplier(_dd_pct, snapshot.get("code"))
        criteria.append(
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
    gates_before_ma200 = price_position_ok(
        snapshot.get("pct_above_low"), max_above_low
    ) and (weekly_ok or pb_low_val_exempt)
    chain_buy_free = chain_buy_exempt_unconstrained_active(snapshot)
    chain_high_free = chain_high_exempt_active(snapshot)
    ma200_ok = ma200_slope_ok(snapshot.get("ma_slope_pct"))
    ma_waive = gates_before_ma200 and near_low_ma200_waive(
        exempt_pct_above_low(snapshot)
    )
    is_buy = bool(
        chain_buy_free
        or chain_high_free
        or (gates_before_ma200 and (ma200_ok or ma_waive))
    )
    criteria.append(
        make_ma200_slope_criterion(
            snapshot.get("ma_slope_pct"),
            passed_override=bool(ma200_ok or ma_waive),
        )
    )
    chain_exempt_row = make_chain_low_exempt_criterion(
        snapshot, index_code=snapshot.get("code") or "399006"
    )
    if chain_exempt_row is not None:
        criteria.append(chain_exempt_row)

    if is_buy and not rebuy_allowed_after_take_profit(
        close=snapshot.get("close"),
        cost_basis=snapshot.get("recent_signal_buy_avg"),
        peak_price=snapshot.get("peak_since_last_buy"),
        max_gain_pct=SELL_REBUY_MAX_GAIN_PCT,
        first_stage_gain_pct=0.50,
        gate_enabled=SELL_REBUY_GATE_ENABLED,
    ):
        is_buy = False
    if chain_high_free:
        is_buy = True

    is_sell, sell_reasons = cyb_valuation_sell_decision(snapshot)
    if is_sell:
        is_buy = False

    sell_criteria = []
    if is_sell and sell_reasons:
        reason_text = "；".join(sell_reasons)
        sell_criteria = [
            make_criterion(
                "波段卖出触发",
                True,
                reason_text,
                applicable=True,
            )
        ]
    elif is_sell:
        sell_criteria = [
            make_criterion(
                "波段卖出触发",
                True,
                "满足回测卖出规则",
                applicable=True,
            )
        ]

    if is_sell:
        signal_short = SIGNAL_SELL
        summary = "触发波段卖出: " + "；".join(sell_reasons)
        display_criteria = sell_criteria
    elif is_buy:
        signal_short = SIGNAL_BUY
        summary = "价格/趋势与周频估值达标"
        display_criteria = criteria
    elif not ma200_ok and all(c["passed"] for c in criteria if not c.get("display_only")):
        signal_short = SIGNAL_HOLD
        from price_position import ma200_buy_block_summary

        summary = ma200_buy_block_summary(snapshot.get("ma_slope_pct"))
        display_criteria = criteria
    else:
        signal_short = SIGNAL_HOLD
        failed = [c["name"] for c in criteria if not c["passed"]]
        summary = f"未达标项: {'、'.join(failed)}" if failed else "指标接近但未同时满足买入条件"
        display_criteria = criteria

    return {
        "is_buy": is_buy,
        "is_sell": is_sell,
        "score": score,
        "signal_short": signal_short,
        "criteria": display_criteria,
        "summary": summary,
    }


def format_cyb_section(snapshot, signal_eval):
    year_range = snapshot.get("year_range_position")
    max_above_low = effective_max_above_low_pct(
        CYB_BUY_MAX_ABOVE_LOW_PCT,
        year_range,
        CYB_BUY_NEAR_YEAR_LOW_RANGE_PCT,
        BUY_NEAR_YEAR_LOW_ABOVE_LOW_RELAX,
        None,
        None,
    )
    price_ceilings = build_buy_price_ceilings(
        snapshot,
        max_above_low,
        min_drawdown_pct=None,
        max_year_range_pct=None,
        low_lookback_days=CYB_BUY_LOW_LOOKBACK_DAYS,
        high_lookback_days=None,
        range_lookback_days=BUY_RANGE_LOOKBACK_DAYS,
    )
    drop, rise_breaks = cyb_drop_to_buy(snapshot)
    buy_line = format_buy_trigger_line(
        drop,
        is_buy=signal_eval.get("is_buy"),
        rise_breaks_pct=rise_breaks,
        close=snapshot.get("close"),
        price_ceilings=price_ceilings,
    )
    sell_line = format_sell_trigger_line(
        is_sell=signal_eval.get("is_sell"),
        drop_breaks_pct=None,
        close=snapshot.get("close"),
    )
    signal_eval = {
        **signal_eval,
        "drop_to_buy": drop,
        "rise_breaks_buy": rise_breaks,
        "drop_to_buy_line": buy_line,
        "buy_trigger_line": buy_line,
        "sell_trigger_line": sell_line,
    }
    from signal_enrich import build_section_dict, enrich_signal_eval

    signal_eval = enrich_signal_eval(snapshot, signal_eval)
    from live_snapshot import format_live_meta_extra

    live_extra = format_live_meta_extra(snapshot)
    meta_line = format_data_meta_line(
        snapshot.get("data_date") or snapshot.get("date"),
        snapshot.get("history_start"),
        snapshot.get("history_days"),
        extras=[live_extra] if live_extra else None,
    )

    lines = [
        f"{snapshot['code']} {snapshot['name']}",
        meta_line,
    ]
    signal_eval = enrich_signal_buy_amount(snapshot["code"], snapshot, signal_eval)
    append_signal_block(lines, signal_eval, "cyb")
    return build_section_dict(snapshot, signal_eval, lines)


def format_cyb_report(snapshot, section):
    return section["text"], section
