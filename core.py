# -*- coding: utf-8 -*-
"""红利指数：信号生成与报告构建。"""

import re

from config import (
    format_dividend_gate_pct,
    get_dividend_signal_config,
    select_indices,
)
from drop_to_buy import dividend_drop_to_buy, format_buy_trigger_line
from dividend_data import (
    collect_index_results,
    evaluate_buy_signal,
)
from market_data import get_gov_bond_yield, get_gov_bond_yield_history
from price_position import (
    build_buy_price_ceilings,
    effective_drawdown_threshold,
    effective_max_above_low_pct,
)
from signal_format import (
    SIGNAL_BUY,
    SIGNAL_HOLD,
    SIGNAL_NO_DATA,
    append_signal_block,
    format_data_meta_line,
    join_index_sections,
    log_fetch_done,
)


# 兼容旧缓存中的「价格回撤」，统一展示名为「近252日回撤」；去重口径共用此正则。
_PRICE_ROW_RE = re.compile(r"^[\u2713\u2717]\s*(?:价格回撤|近252日回撤)\s*[:：]")


def build_intraday_warning(buy_eval, gate):
    """红利 B 闸门的盘中预警：判定仍以日频收盘为准，此处仅供参考。

    结论只带盘中独有的近252日回撤（实时价推演的 pct_below_high_live）。
    """
    import pandas as pd

    from config.signal import INTRADAY_WARNING_ENABLED

    if not INTRADAY_WARNING_ENABLED:
        return None

    price_live = buy_eval.get("pct_below_high_live")
    price_valid = price_live is not None and not pd.isna(price_live)
    if buy_eval.get("live_price") and not price_valid:
        price_text = "—（盘中暂无）"
        price_ok = False
    elif price_valid:
        price_text = (
            f"{float(price_live):.1%}（需≥{format_dividend_gate_pct(gate['pct_below_high_floor'])}，盘中推演）"
        )
        price_ok = float(price_live) >= gate["pct_below_high_floor"]
    else:
        return None

    from indicator_registry import display_name as indicator_display_name

    rows = [
        {
            "name": indicator_display_name("dd_intraday_252"),
            "passed": price_ok,
            "detail": price_text,
        },
    ]
    if price_ok:
        conclusion = "盘中近252日回撤已达标，仍需收盘确认后执行"
    else:
        conclusion = f"盘中近252日回撤未达标: {price_text}"
    return {
        "rows": rows,
        "conclusion": conclusion,
        "note": "盘中满足、收盘可能回落，判定以日频收盘口径为准",
        "price_live": float(price_live) if price_valid else None,
    }


def drop_intraday_price_row(text, intraday_warning):
    """收盘判定里去掉「近252日回撤」（兼容旧「价格回撤」）行，改由盘中预警承载，避免同名两条读数打架。

    盘中预警结论只带盘中独有的近252日回撤，不与收盘条目重复。
    """
    if not intraday_warning or intraday_warning.get("price_live") is None:
        return text
    rows = [line for line in str(text or "").splitlines() if not _PRICE_ROW_RE.match(line)]
    return "\n".join(rows)


def format_intraday_warning(intraday_warning) -> list[str]:
    """盘中预警段落文本。

    只输出结论与提示，不重复 ✓/✗ 明细行——面板会把每行 ✓/✗ 渲染成独立条件，
    与收盘判定的近252日回撤同名同阈值，叠加会出现重复条件行。
    """
    if not intraday_warning:
        return []
    lines = ["盘中预警（仅供参考）"]
    conclusion = intraday_warning.get("conclusion")
    if conclusion:
        lines.append(f"- 结论：{conclusion}")
    note = intraday_warning.get("note")
    if note:
        lines.append(f"- 提示：{note}")
    return lines


def build_dividend_signal_eval(index_code, buy_eval):
    from config import describe_dividend_b_gate

    gate = describe_dividend_b_gate(index_code)
    if gate["mode"] != "B":
        return {
            "signal_short": SIGNAL_HOLD,
            "criteria": [],
            "summary": "未满足买入条件",
            "is_buy": False,
            "intraday_warning": None,
        }

    from dividend_data import build_dividend_b_criteria

    for legacy_key in ("pct_above_low", "year_range_position"):
        live_val = buy_eval.get(f"{legacy_key}_live")
        if live_val is not None:
            buy_eval[legacy_key] = live_val
    if buy_eval.get("live_close") is not None:
        buy_eval["close"] = buy_eval["live_close"]

    b_criteria = build_dividend_b_criteria(
        index_code,
        buy_eval.get("pb_percentile"),
        buy_eval.get("pct_below_high"),
    )
    is_buy_b = buy_eval.get("is_buy", False)
    failed_b = [
        c["name"] for c in b_criteria if c["applicable"] and not c["passed"]
    ]
    summary_b = (
        "B 闸门达标"
        if is_buy_b
        else (f"未达标项: {'、'.join(failed_b)}" if failed_b else "未满足买入条件")
    )

    return {
        "signal_short": SIGNAL_BUY if is_buy_b else SIGNAL_HOLD,
        "criteria": b_criteria,
        "summary": summary_b,
        "is_buy": is_buy_b,
        "intraday_warning": build_intraday_warning(buy_eval, gate),
    }


def build_index_section(
    index_code,
    index_name,
    pe,
    bond_yield,
    bond_history=None,
    live_quotes=None,
):
    if not all([pe, bond_yield]):
        no_data_eval = {
            "signal_short": SIGNAL_NO_DATA,
            "criteria": [],
            "summary": "PE 或国债收益率缺失",
        }
        lines = [f"{index_code} {index_name}"]
        append_signal_block(lines, no_data_eval, "dividend")
        return {
            "code": index_code,
            "name": index_name,
            "text": "\n".join(lines),
            "signal_short": SIGNAL_NO_DATA,
        }

    buy_eval = evaluate_buy_signal(
        index_code, pe, bond_yield, bond_history
    )
    buy_eval["code"] = index_code
    buy_eval["name"] = index_name
    from live_snapshot import maybe_apply_live

    buy_eval = maybe_apply_live(buy_eval, live_quotes)

    panel_pe = buy_eval.get("pe")
    if panel_pe is not None:
        pe = panel_pe

    signal_eval = build_dividend_signal_eval(index_code, buy_eval)
    drop, rise_breaks = dividend_drop_to_buy(
        index_code, bond_history, panel=buy_eval.get("panel")
    )
    cfg = get_dividend_signal_config(index_code)
    year_range = buy_eval.get("year_range_position")
    max_above_low = effective_max_above_low_pct(
        cfg.get("buy_max_above_low_pct"),
        year_range,
        cfg.get("buy_near_year_low_range_pct"),
        cfg.get("buy_near_year_low_above_low_relax", 0),
        cfg.get("buy_mid_range_position_pct"),
        cfg.get("buy_mid_range_max_above_low_pct"),
    )
    min_drawdown = effective_drawdown_threshold(
        cfg.get("buy_min_drawdown_from_high_pct"),
        year_range,
        cfg.get("buy_near_year_low_range_pct"),
    )
    price_ceilings = build_buy_price_ceilings(
        buy_eval,
        max_above_low,
        min_drawdown,
        cfg.get("buy_max_year_range_pct"),
        low_lookback_days=cfg.get("buy_low_lookback_days", 60),
        high_lookback_days=cfg.get("buy_high_lookback_days", 252),
    )
    buy_line = format_buy_trigger_line(
        drop,
        is_buy=signal_eval.get("is_buy"),
        rise_breaks_pct=rise_breaks,
        close=buy_eval.get("close"),
        price_ceilings=price_ceilings,
    )
    signal_eval["drop_to_buy"] = drop
    signal_eval["rise_breaks_buy"] = rise_breaks
    signal_eval["drop_to_buy_line"] = buy_line
    signal_eval["buy_trigger_line"] = buy_line

    from buy_amount_config import enrich_signal_buy_amount
    from dividend_data import is_buy_signal_row
    from live_snapshot import format_live_meta_extra
    from signal_enrich import build_section_dict, enrich_signal_eval

    def _div_buy_eval_fn(snap):
        # 判定只认日频键：剔除任何 _live 后缀的盘中推演值。
        # snap 可能是 dict，也可能是回测逐行传入的 namedtuple（Pandas 行），
        # 后者没有 items()，不能直接按字典解包。
        if hasattr(snap, "items") and hasattr(snap, "keys"):
            pairs = list(snap.items())
        else:
            fields = getattr(snap, "_fields", None) or dir(snap)
            pairs = [
                (k, getattr(snap, k))
                for k in fields
                if not k.startswith("_") and not callable(getattr(snap, k, None))
            ]
        daily = {k: v for k, v in pairs if not str(k).endswith("_live")}
        return {"is_buy": is_buy_signal_row(daily, index_code)}

    signal_eval = enrich_signal_eval(
        buy_eval,
        signal_eval,
        buy_eval_fn=_div_buy_eval_fn,
        row_snapshot_fn=lambda row: row,
    )
    signal_eval = enrich_signal_buy_amount(index_code, buy_eval, signal_eval)

    bond_extra = f"国债 {bond_yield:.2%}" if bond_yield is not None else None
    live_extra = format_live_meta_extra(
        buy_eval, quotes_attempted=live_quotes is not None
    )
    meta_extras = [x for x in (bond_extra, live_extra) if x]
    meta_line = format_data_meta_line(
        buy_eval.get("data_date") or buy_eval.get("index_date"),
        buy_eval.get("history_start"),
        buy_eval.get("history_days"),
        extras=meta_extras or None,
    )
    lines = [
        f"{index_code} {index_name}",
        meta_line,
    ]
    append_signal_block(lines, signal_eval, "dividend")
    lines.extend(format_intraday_warning(signal_eval.get("intraday_warning")))
    log_fetch_done(
        index_name,
        code=index_code,
        data_date=buy_eval.get("data_date") or buy_eval.get("index_date"),
        history_start=buy_eval.get("history_start"),
        history_days=buy_eval.get("history_days"),
        extra=live_extra,
    )
    section = build_section_dict(buy_eval, signal_eval, lines)
    intraday = signal_eval.get("intraday_warning")
    # 收盘「近252日回撤」行改由盘中预警承载，避免同名两条读数打架。
    section["text"] = drop_intraday_price_row(section.get("text"), intraday)
    # 盘中预警只走结构化字段：文本行是「结论/提示」，不带 ✓/✗，
    # 面板条件解析会丢弃，需单独透传给卡片渲染。
    section["intraday_warning"] = intraday
    section.update(
        {
            "data_date": buy_eval.get("data_date") or buy_eval.get("index_date"),
            "history_start": buy_eval.get("history_start"),
            "history_days": buy_eval.get("history_days"),
        }
    )
    return section


def build_report(index_results, bond_yield, bond_date, bond_history=None, live_quotes=None):
    sections = [
        build_index_section(
            item["code"],
            item["name"],
            item["pe"],
            bond_yield,
            bond_history,
            live_quotes=live_quotes,
        )
        for item in index_results
    ]

    for item, section in zip(index_results, sections):
        item.update(
            {
                k: section.get(k)
                for k in ("data_date", "history_start", "history_days")
                if k in section
            }
        )

    return join_index_sections(sections), sections


def generate_report(index_codes=None, live_quotes=None):
    """拉取数据并生成红利指数报告。"""
    indices = select_indices(index_codes)
    bond_yield, bond_date = get_gov_bond_yield()
    bond_history = get_gov_bond_yield_history()
    index_results = collect_index_results(indices, bond_history, bond_yield)
    return build_report(
        index_results, bond_yield, bond_date, bond_history, live_quotes=live_quotes
    )
