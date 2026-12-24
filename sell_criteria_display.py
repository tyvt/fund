"""卖出条件展示：与买入相同的「名称 + 数值/阈值」多行结构。"""

from __future__ import annotations

from signal_format import make_criterion, pct_text


def _num(snapshot, key):
    val = snapshot.get(key) if isinstance(snapshot, dict) else None
    if val is None:
        return None
    try:
        val = float(val)
    except (TypeError, ValueError):
        return None
    return val if val == val else None


def _weak_quant_rows(snapshot, cfg, *, weak: bool, reason: str):
    """趋势转弱：路径A（20日收益）或 路径B（收盘<MA20 且 60日回撤），满足其一即可。"""
    weak_ret20 = float(cfg["sell_momentum_weak_ret20_pct"])
    weak_dd60 = float(cfg["sell_momentum_weak_dd60_pct"])
    ret20 = _num(snapshot, "ret20")
    ma20 = _num(snapshot, "ma20")
    dd60 = _num(snapshot, "dd60")
    close = _num(snapshot, "close")

    ret20_hit = ret20 is not None and ret20 < weak_ret20
    below_ma = close is not None and ma20 is not None and close < ma20
    dd_deep = dd60 is not None and dd60 <= weak_dd60
    alt_hit = below_ma and dd_deep
    if weak and ret20_hit:
        active = "A"
    elif weak and alt_hit:
        active = "B"
    elif ret20_hit:
        active = "A"
    elif alt_hit:
        active = "B"
    elif "转弱" in reason and alt_hit:
        active = "B"
    elif "转弱" in reason and ret20_hit:
        active = "A"
    elif "转弱" in reason:
        active = "B" if (below_ma or dd_deep) else "A"
    else:
        active = None
    combo_ok = weak or ret20_hit or alt_hit or ("转弱" in reason)

    or_rule = (
        f"转弱=路径A或路径B（满足其一即可，未走路径的子项不要求）"
    )
    rows = [
        make_criterion(
            "转弱判定规则",
            combo_ok,
            or_rule,
            applicable=True,
        )
    ]
    if ret20 is not None:
        if active == "B":
            rows.append(
                make_criterion(
                    "路径A·20日收益",
                    True,
                    f"{ret20 * 100:.2f}%（本卖点走路径B，不要求<{weak_ret20 * 100:.2f}%）",
                    applicable=True,
                )
            )
        else:
            rows.append(
                make_criterion(
                    "路径A·20日收益",
                    ret20_hit,
                    f"{ret20 * 100:.2f}%（路径A 需<{weak_ret20 * 100:.2f}%）",
                    applicable=True,
                )
            )
    if close is not None and ma20 is not None:
        if active == "A" and combo_ok:
            rows.append(
                make_criterion(
                    "路径B·收盘vs MA20",
                    True,
                    f"收盘 {close:,.2f}，MA20 {ma20:,.2f}（本卖点走路径A，不要求收盘<MA20）",
                    applicable=True,
                )
            )
        else:
            rows.append(
                make_criterion(
                    "路径B·收盘vs MA20",
                    below_ma,
                    f"收盘 {close:,.2f}，MA20 {ma20:,.2f}（路径B 需收盘<MA20）",
                    applicable=True,
                )
            )
    if dd60 is not None:
        if active == "A" and combo_ok:
            rows.append(
                make_criterion(
                    "路径B·60日回撤",
                    True,
                    f"{dd60 * 100:.2f}%（本卖点走路径A，不要求≤{weak_dd60 * 100:.2f}%）",
                    applicable=True,
                )
            )
        else:
            rows.append(
                make_criterion(
                    "路径B·60日回撤",
                    dd_deep,
                    f"{dd60 * 100:.2f}%（路径B 需≤{weak_dd60 * 100:.2f}% 且同时收盘<MA20）",
                    applicable=True,
                )
            )
    if active == "A":
        summary = "已满足路径A（20日收益转弱）"
    elif active == "B":
        summary = "已满足路径B（收盘<MA20 且 60日回撤达标）"
    elif combo_ok:
        summary = "回测引擎已确认转弱"
    else:
        summary = "路径A、B 均未达阈值"
    rows.append(
        make_criterion(
            "趋势转弱",
            combo_ok,
            summary,
            applicable=True,
        )
    )
    return rows


def pe_clear_sell_criteria_rows(snapshot, *, threshold_pct: float, enabled: bool):
    """双 PE 卖出：拆成「全指 PE 分位」「自身 PE 分位」两行。"""
    if not enabled:
        return []
    threshold = float(threshold_pct)
    market = _num(snapshot, "market_pe_percentile")
    own = _num(snapshot, "pe_percentile")
    rows = []
    if market is not None:
        hit = market > threshold
        rows.append(
            make_criterion(
                "全指PE分位",
                hit,
                f"{pct_text(market)}（触发：>{threshold:.0f}%）",
                applicable=True,
            )
        )
    if own is not None:
        hit = own > threshold
        rows.append(
            make_criterion(
                "自身PE分位",
                hit,
                f"{pct_text(own)}（触发：>{threshold:.0f}%）",
                applicable=True,
            )
        )
    if rows:
        return rows
    return [
        make_criterion(
            "PE分位",
            True,
            f"全指或自身PE分位>{threshold:.0f}%",
            applicable=True,
        )
    ]


def trailing_sell_criteria_rows(detail, cfg):
    """纯移动止盈：按引擎卖出明细展示浮盈、峰值回撤、持有天数三行。"""
    if not isinstance(detail, dict):
        return []
    close = _num(detail, "close")
    cost = _num(detail, "cost_basis")
    peak = _num(detail, "peak_price")
    days = _num(detail, "days_since_buy")
    min_gain = _num(cfg, "sell_min_unrealized_gain_pct")
    trail_dd = _num(cfg, "sell_trailing_drawdown_pct")
    min_hold = _num(cfg, "sell_trailing_min_hold_days")
    rows = []
    if close is not None and cost is not None and cost > 0 and min_gain is not None:
        gain = close / cost - 1
        rows.append(
            make_criterion(
                "浮盈",
                gain >= min_gain,
                f"{gain * 100:.2f}%（触发：≥{min_gain * 100:.0f}%）",
                applicable=True,
            )
        )
    if close is not None and peak is not None and peak > 0 and trail_dd is not None:
        drawdown = close / peak - 1
        rows.append(
            make_criterion(
                "自买入峰值回撤",
                drawdown <= -trail_dd,
                f"{drawdown * 100:.2f}%（触发：≤{-trail_dd * 100:.0f}%）",
                applicable=True,
            )
        )
    if days is not None and min_hold is not None:
        held = int(days)
        need = int(min_hold)
        rows.append(
            make_criterion(
                "持有天数",
                held >= need,
                f"{held}日（触发：≥{need}日）",
                applicable=True,
            )
        )
    return rows


def momentum_sell_criteria_rows(snapshot, result, cfg):
    """宽基估值+转弱止盈：子条件全部量化，仅展示可验证指标。"""
    if not result or not result.get("is_sell"):
        return []
    reason = str(result.get("reason") or "")
    trim = float(cfg["sell_momentum_trim_pe_pct"])
    clear = float(cfg["sell_momentum_clear_pe_pct"])
    confirm_days = int(cfg["sell_momentum_confirm_days"])

    pe = _num(snapshot, "pe_percentile")
    streak = snapshot.get("pe_confirm_streak")
    try:
        streak = int(streak) if streak is not None else None
    except (TypeError, ValueError):
        streak = None

    weak = False
    weak_ret20 = float(cfg["sell_momentum_weak_ret20_pct"])
    weak_dd60 = float(cfg["sell_momentum_weak_dd60_pct"])
    ret20 = _num(snapshot, "ret20")
    ma20 = _num(snapshot, "ma20")
    dd60 = _num(snapshot, "dd60")
    close = _num(snapshot, "close")
    if ret20 is not None and ret20 < weak_ret20:
        weak = True
    elif (
        ma20 is not None
        and dd60 is not None
        and close is not None
        and close < ma20
        and dd60 <= weak_dd60
    ):
        weak = True

    rows: list = []
    need_pe = clear if pe is not None and pe >= clear else trim
    if pe is not None:
        label = (
            f"{pct_text(pe)}（需≥{clear:.0f}%，高档线）"
            if pe >= clear
            else f"{pct_text(pe)}（需≥{trim:.0f}%，估值高位线）"
        )
        rows.append(
            make_criterion(
                "自身PE分位",
                pe >= need_pe,
                label,
                applicable=True,
            )
        )

    if streak is not None or ("连续" in reason and "日" in reason):
        disp = streak if streak is not None else confirm_days
        streak_ok = (
            streak >= confirm_days if streak is not None else bool(reason)
        )
        rows.append(
            make_criterion(
                "PE高位连续确认",
                streak_ok,
                f"连续 {disp} 个交易日≥{trim:.0f}%（需≥{confirm_days} 日）",
                applicable=True,
            )
        )

    rows.extend(_weak_quant_rows(snapshot, cfg, weak=weak, reason=reason))

    peak = _num(snapshot, "peak_since_last_buy") or _num(snapshot, "peak_price")
    trail_dd = float(cfg["sell_momentum_trail_drawdown_pct"])
    if peak is not None and peak > 0 and close is not None and "回撤" in reason:
        dd = close / peak - 1
        rows.append(
            make_criterion(
                "自买入峰值回撤",
                dd <= -trail_dd,
                f"{dd * 100:.2f}%（触发：≤{-trail_dd * 100:.1f}%）",
                applicable=True,
            )
        )

    return rows
