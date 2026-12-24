# -*- coding: utf-8 -*-
"""红利指数：信号生成与报告构建。"""

import re

from config import (
    DIVIDEND_SPREAD_HIGH_PERCENTILE_MIN,
    format_dividend_gate_pct,
    get_dividend_signal_config,
    select_indices,
)
from drop_to_buy import dividend_drop_to_buy, format_buy_trigger_line
from dividend_data import (
    assess_spread_10y_level,
    collect_index_results,
    evaluate_buy_signal,
)
from market_data import get_gov_bond_yield, get_gov_bond_yield_history
from price_position import (
    build_buy_price_ceilings,
    effective_drawdown_threshold,
    effective_max_above_low_pct,
    make_drawdown_from_high_criterion,
    make_price_position_criterion,
)
from signal_format import (
    SIGNAL_BUY,
    SIGNAL_HOLD,
    SIGNAL_NO_DATA,
    append_signal_block,
    format_data_meta_line,
    join_index_sections,
    log_fetch_done,
    make_criterion,
    pct_text,
)


# 兼容旧缓存中的「价格回撤」，统一展示名为「近252日回撤」；去重口径共用此正则。
_PRICE_ROW_RE = re.compile(r"^[\u2713\u2717]\s*(?:价格回撤|近252日回撤)\s*[:：]")


def build_intraday_warning(buy_eval, gate):
    """红利 B 闸门的盘中预警：判定仍以日频收盘为准，此处仅供参考。

    股债利差分位 / PE分位取 T-1 日频值，与收盘条目完全一致，不进结论；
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

    spread_pct = buy_eval.get("spread_percentile")
    pe_pct = buy_eval.get("pe_percentile")
    spread_valid = spread_pct is not None and not pd.isna(spread_pct)
    pe_valid = pe_pct is not None and not pd.isna(pe_pct)
    spread_ok = spread_valid and float(spread_pct) >= gate["spread_floor"]
    pe_ok = pe_valid and float(pe_pct) <= gate["pe_ceil"]

    rows = [
        {
            "name": "股债利差分位",
            "passed": spread_ok,
            "detail": (
                f"{pct_text(spread_pct)}（需≥{gate['spread_floor']:.0f}%，T-1 日频）"
                if spread_valid
                else "—（T-1 日频缺失）"
            ),
        },
        {
            "name": "PE分位",
            "passed": pe_ok,
            "detail": (
                f"{pct_text(pe_pct)}（需≤{gate['pe_ceil']:.0f}%，T-1 日频）"
                if pe_valid
                else "—（T-1 日频缺失）"
            ),
        },
        {
            "name": "近252日回撤",
            "passed": price_ok,
            "detail": price_text,
        },
    ]
    all_ok = spread_ok and pe_ok and price_ok
    if all_ok:
        conclusion = "盘中三项同时满足，仍需收盘确认后执行"
    elif not price_ok:
        # 只带盘中独有的近252日回撤读数：股债利差/PE 是 T-1 日频值，与收盘条目重复。
        conclusion = f"盘中近252日回撤未达标: {price_text}"
    else:
        conclusion = "盘中近252日回撤已达标，收盘判定另看股债利差分位与 PE分位"
    return {
        "rows": rows,
        "conclusion": conclusion,
        "note": "盘中满足、收盘可能回落，判定以日频收盘口径为准",
        "price_live": float(price_live) if price_valid else None,
    }


def drop_intraday_price_row(text, intraday_warning):
    """收盘判定里去掉「近252日回撤」（兼容旧「价格回撤」）行，改由盘中预警承载，避免同名两条读数打架。

    股债利差分位/PE分位是 T-1 日频值，与收盘条目完全相同，故不进盘中预警结论。
    """
    if not intraday_warning or intraday_warning.get("price_live") is None:
        return text
    rows = [line for line in str(text or "").splitlines() if not _PRICE_ROW_RE.match(line)]
    return "\n".join(rows)


def format_intraday_warning(intraday_warning) -> list[str]:
    """盘中预警段落文本。

    只输出结论与提示，不重复 ✓/✗ 明细行——面板会把每行 ✓/✗ 渲染成独立条件，
    与收盘判定的三项同名同阈值，叠加会出现重复条件行。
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


def build_dividend_signal_eval(index_code, buy_eval, spread, spread_pct, pe_pct):
    from config import (
        DIVIDEND_BUY_MAX_YIELD_SPIKE,
        DIVIDEND_BUY_MIN_PE,
        DIVIDEND_SUSTAINABILITY_ENABLED,
        DIVIDEND_YIELD_SPIKE_LOOKBACK_DAYS,
        DIVIDEND_YIELD_SPIKE_WAIVE_RANGE_PCT,
    )
    from dividend_data import dividend_sustainability_ok

    cfg = get_dividend_signal_config(index_code)
    pct_above_low = buy_eval.get("pct_above_low")
    max_above_low = cfg.get("buy_max_above_low_pct")
    year_range = buy_eval.get("year_range_position")
    spread_10y_pct = buy_eval.get("spread_10y_percentile")
    spread_10y_ok, spread_10y_verdict = assess_spread_10y_level(spread_10y_pct)
    spread_pct_ok = (
        spread_pct is not None
        and spread_pct >= cfg["buy_spread_percentile_min"]
    )
    spread_abs_ok = spread is not None and spread > cfg["buy_spread_min"]
    pe_ok = pe_pct is not None and pe_pct <= cfg["buy_pe_percentile_max"]
    pe_val = buy_eval.get("pe")
    spike = buy_eval.get("div_yield_spike")
    sustain_ok = dividend_sustainability_ok(
        pe_val, spike, year_range_position=year_range
    )

    from config import describe_dividend_b_gate

    gate = describe_dividend_b_gate(index_code)
    if gate["mode"] == "B":
        import pandas as pd

        # 旧逻辑（非 B 模式）按实时价重算价格位置类字段；B 模式不覆盖，
        # 判定必须保持日频收盘口径。
        for legacy_key in ("pct_above_low", "year_range_position"):
            live_val = buy_eval.get(f"{legacy_key}_live")
            if live_val is not None:
                buy_eval[legacy_key] = live_val
        if buy_eval.get("live_close") is not None:
            buy_eval["close"] = buy_eval["live_close"]

        spread_valid = spread_pct is not None and not pd.isna(spread_pct)
        pe_valid = pe_pct is not None and not pd.isna(pe_pct)
        pb_pct = buy_eval.get("pb_percentile")
        pb_valid = pb_pct is not None and not pd.isna(pb_pct)
        spread_ok_b = spread_valid and spread_pct >= gate["spread_floor"]
        pe_ok_b = pe_valid and pe_pct <= gate["pe_ceil"]
        pb_ok_b = pb_valid and pb_pct <= gate["pb_ceil"]
        price_below = buy_eval.get("pct_below_high")
        price_valid = price_below is not None and not pd.isna(price_below)
        price_ok_b = price_valid and float(price_below) >= gate["pct_below_high_floor"]
        b_criteria = [
            make_criterion(
                "股债利差分位",
                spread_ok_b,
                (
                    f"{pct_text(spread_pct)}（需≥{gate['spread_floor']:.0f}%）"
                    if spread_valid
                    else "—（NaN 不触发）"
                ),
                "股债利差分位低于闸门下限",
                applicable=spread_valid,
            ),
            make_criterion(
                "PE分位",
                pe_ok_b,
                (
                    f"{pct_text(pe_pct)}（需≤{gate['pe_ceil']:.0f}%）"
                    if pe_valid
                    else "—（NaN 不触发）"
                ),
                "PE分位高于闸门上限",
                applicable=pe_valid,
            ),
            make_criterion(
                "PB分位",
                pb_ok_b,
                (
                    f"{pct_text(pb_pct)}（需≤{gate['pb_ceil']:.0f}%）"
                    if pb_valid
                    else "—（NaN 不触发）"
                ),
                "PB分位高于闸门上限",
                applicable=pb_valid,
            ),
            make_criterion(
                "近252日回撤",
                price_ok_b,
                (
                    f"{float(price_below):.1%}（需≥{format_dividend_gate_pct(gate['pct_below_high_floor'])}）"
                    if price_valid
                    else "—（NaN 停投）"
                ),
                "距252日高点回撤不足",
                applicable=price_valid,
            ),
        ]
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

    buy_criteria = [
        make_criterion(
            "股息-国债利差",
            spread_abs_ok,
            f"{spread:.2%}（需>{cfg['buy_spread_min']:.2%}）" if spread is not None else "—",
            "股息率相对国债优势不足",
            applicable=spread is not None,
        ),
        make_criterion(
            "利差历史分位",
            spread_pct_ok,
            f"{pct_text(spread_pct)}（需≥{cfg['buy_spread_percentile_min']:.0f}%）",
            "利差处于历史中低位",
            applicable=spread_pct is not None,
        ),
        make_criterion(
            "近10年利差分位",
            spread_10y_ok if spread_10y_ok is not None else True,
            (
                f"{pct_text(spread_10y_pct)}（偏高线≥{DIVIDEND_SPREAD_HIGH_PERCENTILE_MIN:.0f}%）"
                if spread_10y_pct is not None
                else "—"
            ),
            "股债利差处于近10年偏高位置",
            applicable=spread_10y_pct is not None,
        ),
        make_criterion(
            "PE分位",
            pe_ok,
            f"{pct_text(pe_pct)}（需≤{cfg['buy_pe_percentile_max']:.0f}%）",
            "市盈率处于历史中高位",
            applicable=pe_pct is not None,
        ),
    ]
    if DIVIDEND_SUSTAINABILITY_ENABLED:
        waive_spike = (
            year_range is not None
            and year_range <= DIVIDEND_YIELD_SPIKE_WAIVE_RANGE_PCT
        )
        if waive_spike:
            spike_text = (
                f"{spike:.2f}×（近1年区间≤{DIVIDEND_YIELD_SPIKE_WAIVE_RANGE_PCT * 100:.0f}% 已豁免飙升检查）"
                if spike is not None
                else f"近1年区间≤{DIVIDEND_YIELD_SPIKE_WAIVE_RANGE_PCT * 100:.0f}% 已豁免飙升检查"
            )
        else:
            spike_text = (
                f"{spike:.2f}×（需≤{DIVIDEND_BUY_MAX_YIELD_SPIKE:.2f}×，"
                f"{DIVIDEND_YIELD_SPIKE_LOOKBACK_DAYS}日）"
                if spike is not None
                else "—"
            )
        pe_floor_text = (
            f"PE {pe_val:.1f}（需≥{DIVIDEND_BUY_MIN_PE:.0f}）"
            if pe_val is not None
            else "—"
        )
        buy_criteria.append(
            make_criterion(
                "股息可持续性",
                sustain_ok,
                f"{pe_floor_text}；股息率同比 {spike_text}",
                "股息率暴涨或 PE 过低，警惕盈利恶化",
                applicable=True,
            )
        )
    if max_above_low is not None:
        lookback = cfg.get("buy_low_lookback_days", 60)
        price_criterion = make_price_position_criterion(
            pct_above_low,
            max_above_low,
            lookback,
            close=buy_eval.get("close"),
            lookback_low=buy_eval.get("lookback_low_price"),
        )
        if price_criterion is not None:
            buy_criteria.append(price_criterion)

    min_drawdown = effective_drawdown_threshold(
        cfg.get("buy_min_drawdown_from_high_pct"),
        year_range,
        cfg.get("buy_near_year_low_range_pct"),
    )
    high_lookback = cfg.get("buy_high_lookback_days", 252)
    drawdown_criterion = make_drawdown_from_high_criterion(
        buy_eval.get("pct_below_high"),
        min_drawdown,
        high_lookback,
        close=buy_eval.get("close"),
        lookback_high=buy_eval.get("lookback_high_price"),
    )
    if drawdown_criterion is not None:
        buy_criteria.append(drawdown_criterion)

    is_buy = buy_eval.get("is_buy", False)
    signal_short = SIGNAL_BUY if is_buy else SIGNAL_HOLD

    if is_buy:
        summary = "股息率相对国债有足够优势，且估值处于历史偏低区间"
    else:
        failed = [c["name"] for c in buy_criteria if c["applicable"] and not c["passed"]]
        summary = f"未达标项: {'、'.join(failed)}" if failed else "未满足买入条件"

    return {
        "signal_short": signal_short,
        "criteria": buy_criteria,
        "summary": summary,
        "is_buy": is_buy,
    }


def build_index_section(
    index_code,
    index_name,
    pe,
    dividend_yield,
    bond_yield,
    bond_history=None,
    live_quotes=None,
):
    if not all([pe, dividend_yield, bond_yield]):
        no_data_eval = {
            "signal_short": SIGNAL_NO_DATA,
            "criteria": [],
            "summary": "PE、股息率或国债收益率缺失",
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
        index_code, pe, dividend_yield, bond_yield, bond_history
    )
    buy_eval["code"] = index_code
    buy_eval["name"] = index_name
    from live_snapshot import maybe_apply_live

    buy_eval = maybe_apply_live(buy_eval, live_quotes)

    panel_pe = buy_eval.get("pe")
    panel_div = buy_eval.get("dividend_yield")
    if panel_pe is not None:
        pe = panel_pe
    if panel_div is not None:
        dividend_yield = panel_div

    spread = buy_eval.get("spread")
    if spread is None:
        spread = dividend_yield - bond_yield

    spread_pct = buy_eval.get("spread_percentile")
    pe_pct = buy_eval.get("pe_percentile")

    signal_eval = build_dividend_signal_eval(
        index_code, buy_eval, spread, spread_pct, pe_pct
    )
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
            item["dividend_yield"],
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
