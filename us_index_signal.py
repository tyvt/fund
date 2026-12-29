"""美股指数（纳指 100 / 标普 500）C3 趋势熔断定投信号与报告格式化。"""

import math

import config
from price_position import (
    buy_low_drop_exempt,
    format_index_price,
    make_low_drop_exempt_criterion,
)
from signal_format import (
    SIGNAL_BUY,
    SIGNAL_HOLD,
    append_signal_block,
    format_data_meta_line,
    make_criterion,
    pct_text,
)
from signal_format import (
    SIGNAL_BUY,
    SIGNAL_HOLD,
    append_signal_block,
    format_data_meta_line,
    make_criterion,
    pct_text,
)


def _cfg(key: str, suffix: str):
    return getattr(config, f"{key.upper()}_{suffix}")


def resolve_expected_growth(key: str, snapshot):
    explicit = snapshot.get("expected_growth")
    if explicit is not None:
        return explicit
    configured = _cfg(key, "EXPECTED_GROWTH")
    if configured is not None:
        return configured
    return _cfg(key, "FALLBACK_EXPECTED_GROWTH")


def _pct_below_high_valid(value):
    """pct_below_high 是否为可用于 C3 判定的有效数值。"""
    if value is None or isinstance(value, bool):
        return False
    try:
        return not math.isnan(float(value))
    except (TypeError, ValueError):
        return False


def evaluate_signal(key: str, snapshot):
    """美股 C3 趋势熔断定投：唯一判定为「距近252日高点回撤」。

    - pct_below_high >= 阈值（默认 5%）→ 未触顶，定投买入；
    - pct_below_high < 阈值 → 收盘价高于近252日高点×0.95，停投；
    - 数据缺失/NaN → 默认停投并告警，绝不把异常行情当正常买入。
    """
    threshold = config.US_TREND_STOP_NEAR_HIGH_PCT
    below_high = snapshot.get("pct_below_high")
    valid = _pct_below_high_valid(below_high)
    pct = float(below_high) if valid else None
    from price_position import exempt_pct_above_low

    low_drop_exempt = buy_low_drop_exempt(exempt_pct_above_low(snapshot))

    is_buy = low_drop_exempt or (valid and pct >= threshold)
    close = snapshot.get("close")
    high = snapshot.get("lookback_high_price")
    recover_price = high * (1 - threshold) if high is not None else None

    if not valid:
        detail = "近252日高点数据不足，暂缓定投（趋势熔断）"
        fail_reason = "近252日高点数据不足，暂缓定投"
    else:
        parts = [f"距近252日高点 {pct_text(pct * 100)}（需≥{threshold * 100:.0f}%）"]
        if close is not None:
            parts.append(f"收盘 {format_index_price(close)}")
        if high is not None:
            parts.append(f"近252日高点 {format_index_price(high)}")
        if recover_price is not None:
            parts.append(f"买入上限 {format_index_price(recover_price)}（收盘≤此价方可定投）")
        # 信号标签（买入/观望）已表达当前是否定投，detail 不再重复“当前定投/当前停投”。
        detail = "；".join(parts)
        fail_reason = "收盘价高于近252日高点95%，触发趋势熔断停投"

    criterion = make_criterion(
        None,
        is_buy,
        detail,
        fail_reason,
        applicable=True,
        indicator_id="trend_fuse",
    )
    # 卡片分行展示：criterion 的 detail 保持单串（报告/既有断言不变），
    # 另挂 display_rows 供 append_signal_block 输出多条 ✓ 行，风格与其他卡片一致。
    if not valid:
        criterion["display_rows"] = [
            ("趋势熔断", "数据不足，暂缓定投", False),
        ]
    else:
        from indicator_registry import display_name as reg_name

        fuse = reg_name("trend_fuse")
        ceil = reg_name("buy_ceil")
        rows = [
            (
                fuse,
                f"{pct_text(pct * 100)}（需≥{threshold * 100:.0f}%）",
                is_buy,
            )
        ]
        # 近252日高点与买入上限同源于 high（买入上限 = 高点×(1−阈值)），
        # 卡片只展示买入上限一行，高点数值在 detail / ⓘ 说明中体现，避免重复。
        if recover_price is not None:
            rows.append(
                (
                    ceil,
                    f"{format_index_price(recover_price)}（收盘≤此价方可定投）",
                    # 与前端 trend_ceil 同口径：close<=high*(1-threshold)（本分支等价于 is_buy）
                    bool(close is not None and close <= recover_price),
                )
            )
        criterion["display_rows"] = rows
    signal_short = SIGNAL_BUY if is_buy else SIGNAL_HOLD
    criteria = [criterion]
    if low_drop_exempt:
        criteria.append(
            make_low_drop_exempt_criterion(exempt_pct_above_low(snapshot))
        )
    return {
        "is_buy": is_buy,
        "score": 1 if is_buy else 0,
        "total": 1,
        "signal_short": signal_short,
        "criteria": criteria,
        "trend_fuse_recover_price": recover_price,
        "trend_fuse_stop": not is_buy,
    }


def is_buy(key: str, snapshot):
    return evaluate_signal(key, snapshot)["is_buy"]


def format_section(key: str, snapshot, signal_eval):
    """美股 C3 报告段落：不经过冷却/强度门控，金额固定 50 元。"""
    is_buy = bool(signal_eval.get("is_buy"))
    amount = config.US_DAILY_DCA_AMOUNT
    close = snapshot.get("close")
    recover_price = signal_eval.get("trend_fuse_recover_price")

    if is_buy:
        buy_line = f"当前定投：每交易日买入 {amount:.0f} 元"
        if recover_price is not None:
            buy_line += f"；收盘升破 {format_index_price(recover_price)} 将停投"
        hint = "趋势熔断未触发，按计划每交易日定投 50 元。"
    else:
        buy_line = "当前停投"
        if recover_price is not None:
            buy_line += f"（收盘跌至约 {format_index_price(recover_price)} 恢复定投）"
        if close is not None and recover_price is not None and close > 0:
            need_drop = (close - recover_price) / close
            if need_drop > 0:
                buy_line += f"，距恢复需跌 {need_drop * 100:.1f}%"
        if not _pct_below_high_valid(snapshot.get("pct_below_high")):
            buy_line = "当前停投：近252日高点数据不足，暂缓定投"
        hint = "趋势熔断触发或数据不足，暂停定投；跌破近252日高点95%后自动恢复。"

    # buy_line 已直接写入 lines，不再经由 append_signal_block 重复渲染
    signal_eval = {
        **signal_eval,
        "criteria_met": is_buy,
        "buy_trigger_line": None,
        "drop_to_buy_line": None,
        "action_hint": hint,
    }
    if is_buy:
        signal_eval["recommended"] = True
        signal_eval["buy_amount"] = amount
        signal_eval["buy_amount_base"] = amount
        signal_eval["buy_amount_effective"] = amount
        signal_eval["buy_amount_line"] = f"买入金额: **{amount:.0f} 元**"

    from live_snapshot import format_live_meta_extra

    live_extra = format_live_meta_extra(snapshot)
    meta_extras = [live_extra] if live_extra else []
    meta_line = format_data_meta_line(
        snapshot.get("data_date") or snapshot.get("date"),
        snapshot.get("history_start"),
        snapshot.get("daily_history_days", snapshot.get("history_days", 0)),
        extras=meta_extras or None,
    )

    lines = [
        f"{snapshot['code']} {snapshot['name']}",
        meta_line,
        buy_line,
    ]
    from signal_enrich import build_section_dict

    append_signal_block(lines, signal_eval, key)
    return build_section_dict(snapshot, signal_eval, lines)


def format_report(key: str, snapshot, section):
    return section["text"], section
