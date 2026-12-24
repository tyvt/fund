"""创业板指估值信号与报告格式化（PEG + 价格位置 + 趋势）。"""

from buy_amount_config import enrich_signal_buy_amount
from config import (
    BUY_NEAR_YEAR_LOW_ABOVE_LOW_RELAX,
    BUY_RANGE_LOOKBACK_DAYS,
    CYB_BUY_LOW_LOOKBACK_DAYS,
    CYB_BUY_MAX_ABOVE_LOW_PCT,
    CYB_BUY_MID_RANGE_MAX_ABOVE_LOW_PCT,
    CYB_BUY_MID_RANGE_POSITION_PCT,
    CYB_BUY_MARKET_PE_PCT_MAX,
    CYB_BUY_NEAR_YEAR_LOW_RANGE_PCT,
    CYB_BUY_PEG_HIST_MAX,
    CYB_SELL_ENABLED,
    CYB_SELL_EXTREME_ENABLED,
    CYB_SELL_EXTREME_GAIN_MIN_PCT,
    CYB_SELL_EXTREME_PE_CLEAR_PCT,
    CYB_SELL_EXTREME_PE_SPLIT_PCT,
    CYB_SELL_EXTREME_TRAIL_DRAWDOWN_PCT,
    DUAL_PE_CLEAR_SELL_ENABLED,
    DUAL_PE_CLEAR_SELL_PCT,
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
    make_price_position_criterion,
    price_position_ok,
)
from sell_trailing import (
    ExtremeSellTracker,
    pe_clear_sell_hit,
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
)


def compute_peg(pe, growth_rate):
    """PEG = PE / 净利润增速（百分比）。"""
    if pe is None or growth_rate is None or growth_rate <= 0:
        return None
    return pe / (growth_rate * 100)


def _snapshot_first(snapshot, *names):
    """按优先级取快照字段，兼容实盘与回测两套键名。"""
    for name in names:
        value = snapshot.get(name)
        if value is not None:
            return value
    return None


_CYB_EXTREME_TRACKER = ExtremeSellTracker(
    enabled=CYB_SELL_EXTREME_ENABLED,
    pe_split_pct=CYB_SELL_EXTREME_PE_SPLIT_PCT,
    pe_clear_pct=CYB_SELL_EXTREME_PE_CLEAR_PCT,
    gain_min_pct=CYB_SELL_EXTREME_GAIN_MIN_PCT,
    trail_drawdown_pct=CYB_SELL_EXTREME_TRAIL_DRAWDOWN_PCT,
)


def cyb_valuation_sell_decision(snapshot):
    """创业板卖出判定：新开关走分层极值止盈，关闭时回退旧移动止盈。

    返回 ``(is_sell, sell_reasons)``。
    """
    if not CYB_SELL_ENABLED:
        return False, []

    pe_hit, pe_reason = pe_clear_sell_hit(
        _snapshot_first(snapshot, "market_pe_percentile"),
        _snapshot_first(snapshot, "pe_percentile"),
        DUAL_PE_CLEAR_SELL_PCT,
        DUAL_PE_CLEAR_SELL_ENABLED,
    )
    if pe_hit:
        return True, [pe_reason]

    result = _CYB_EXTREME_TRACKER(snapshot)
    if result["is_sell"]:
        return True, [result["reason"]]

    if not CYB_SELL_EXTREME_ENABLED:
        trail_hit = trailing_sell_hit(
            close=snapshot.get("close"),
            cost_basis=_snapshot_first(snapshot, "cost_basis", "recent_signal_buy_avg"),
            peak_price=_snapshot_first(snapshot, "peak_price", "peak_since_last_buy"),
            min_unrealized_gain_pct=0.50,
            trailing_drawdown_pct=0.15,
            min_hold_days=90,
            days_since_buy=_snapshot_first(
                snapshot, "days_since_buy", "days_since_last_buy"
            ),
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
    pe_hit, pe_reason = pe_clear_sell_hit(
        _snapshot_first(snapshot, "market_pe_percentile"),
        _snapshot_first(snapshot, "pe_percentile"),
        DUAL_PE_CLEAR_SELL_PCT,
        DUAL_PE_CLEAR_SELL_ENABLED,
    )
    if pe_hit:
        return {"is_sell": True, "fraction": 1.0, "reason": pe_reason}
    return _CYB_EXTREME_TRACKER(snapshot)


def evaluate_cyb_signal(snapshot):
    """买入：PEG(近5年增速) + 价格位置 + MA 趋势。"""
    from cyb_data import resolve_cyb_historical_growth

    pe = snapshot.get("pe")
    hist_growth = resolve_cyb_historical_growth(
        panel=snapshot.get("panel"), snapshot=snapshot
    )
    peg_historical = compute_peg(pe, hist_growth)

    year_range = snapshot.get("year_range_position")
    max_above_low = effective_max_above_low_pct(
        CYB_BUY_MAX_ABOVE_LOW_PCT,
        year_range,
        CYB_BUY_NEAR_YEAR_LOW_RANGE_PCT,
        BUY_NEAR_YEAR_LOW_ABOVE_LOW_RELAX,
        CYB_BUY_MID_RANGE_POSITION_PCT,
        CYB_BUY_MID_RANGE_MAX_ABOVE_LOW_PCT,
    )

    peg_hist_ok = peg_historical is not None and peg_historical <= CYB_BUY_PEG_HIST_MAX

    # 大盘绝对估值闸门（000906 中证全指 PE 分位一票否决）。
    # 阈值<=0 视为关闸：完全跳过否决，criterion 不适用（passed=true），
    # 避免「缺列→缺值→全否决」回退陷阱。
    market_limit = CYB_BUY_MARKET_PE_PCT_MAX
    market_pct = snapshot.get("market_pe_percentile")
    if market_limit <= 0:
        market_ok = True
        market_detail = f"闸门关闭（阈值 {market_limit:g}）"
        market_applicable = False
    else:
        try:
            market_val = float(market_pct)
        except (TypeError, ValueError):
            market_val = None
        market_ok = (
            market_val is not None
            and market_val == market_val  # NaN 与自身不等，借此排除 NaN
            and market_val <= market_limit
        )
        market_detail = (
            f"{market_val:.1f}（需≤{market_limit:g}）"
            if market_val is not None and market_val == market_val
            else "缺失/无效"
        )
        market_applicable = True

    buy_criteria = [
        make_criterion(
            "PEG(近5年增速)",
            peg_hist_ok,
            (
                f"{peg_historical:.2f}（需≤{CYB_BUY_PEG_HIST_MAX:.1f}，"
                f"增速 {hist_growth * 100:.1f}%）"
                if peg_historical is not None and hist_growth is not None
                else "—"
            ),
            "估值相对历史盈利增速偏贵",
            applicable=peg_historical is not None,
        ),
    ]
    price_criterion = make_price_position_criterion(
        snapshot.get("pct_above_low"),
        max_above_low,
        CYB_BUY_LOW_LOOKBACK_DAYS,
        close=snapshot.get("close"),
        lookback_low=snapshot.get("lookback_low_price"),
    )
    if price_criterion is not None:
        buy_criteria.append(price_criterion)
    buy_criteria.append(
        make_criterion(
            "大盘PE分位",
            market_ok,
            market_detail,
            "全市场估值偏贵，非系统性底部",
            applicable=market_applicable,
        )
    )

    criteria = [c for c in buy_criteria if c["applicable"]]
    score = sum(1 for c in criteria if c["passed"])
    # 回撤加码仅展示，不参与评分/买入判定；双创 >20% 起每多跌 10% 加 1 倍
    if snapshot.get("code") in ("399006", "000688"):
        from valuation_trend_sell import (
            ADDON_RULE_TEXT,
            drawdown_amount_multiplier,
            format_drawdown_pct,
        )

        _dd_pct = snapshot.get("pct_below_high")
        _dd_mult = drawdown_amount_multiplier(_dd_pct, snapshot.get("code"))
        criteria.append(
            make_criterion(
                "回撤加码",
                True,
                f"当前回撤 {format_drawdown_pct(_dd_pct)}；"
                f"{ADDON_RULE_TEXT}；当前 {_dd_mult:g}倍",
                show_if_buy=True,
                mark_passed=_dd_mult > 1,
            )
        )
    is_buy = (
        peg_hist_ok
        and price_position_ok(snapshot.get("pct_above_low"), max_above_low)
        and market_ok
    )

    if is_buy and not rebuy_allowed_after_take_profit(
        close=snapshot.get("close"),
        cost_basis=snapshot.get("recent_signal_buy_avg"),
        peak_price=snapshot.get("peak_since_last_buy"),
        max_gain_pct=SELL_REBUY_MAX_GAIN_PCT,
        first_stage_gain_pct=0.50,
        gate_enabled=SELL_REBUY_GATE_ENABLED,
    ):
        is_buy = False

    is_sell, sell_reasons = cyb_valuation_sell_decision(
        {**snapshot, "peg_historical": peg_historical}
    )
    if is_sell:
        is_buy = False

    sell_criteria = []
    if is_sell and sell_reasons:
        reason_text = "；".join(sell_reasons)
        if "PE分位" in reason_text or "全指PE" in reason_text:
            from sell_criteria_display import pe_clear_sell_criteria_rows

            sell_criteria = pe_clear_sell_criteria_rows(
                snapshot,
                threshold_pct=DUAL_PE_CLEAR_SELL_PCT,
                enabled=DUAL_PE_CLEAR_SELL_ENABLED,
            )
        if not sell_criteria:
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
        summary = "PEG(5年) 可接受，且价格/趋势达标"
        display_criteria = criteria
    else:
        signal_short = SIGNAL_HOLD
        failed = [c["name"] for c in criteria if not c["passed"]]
        summary = f"未达标项: {'、'.join(failed)}" if failed else "指标接近但未同时满足买入条件"
        display_criteria = criteria

    return {
        "peg_historical": peg_historical,
        "historical_growth": hist_growth,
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
        CYB_BUY_MID_RANGE_POSITION_PCT,
        CYB_BUY_MID_RANGE_MAX_ABOVE_LOW_PCT,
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
