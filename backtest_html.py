"""回测 HTML 折线图：收盘价走势 + 买入/卖出标记，支持时间范围筛选。"""

import json
import os
import re
import tempfile
from datetime import date, datetime
from html import escape
from pathlib import Path

import pandas as pd

from config import (
    BUY_AMOUNT_CHANGE_MAX_MULT,
    BUY_AMOUNT_CHANGE_MIN_MULT,
    BUY_AMOUNT_CHANGE_SENSITIVITY,
    BUY_AMOUNT_DEFAULT,
    get_addon_ladder,
)
from valuation_trend_sell import ADDON_RULE_TEXT

DAILY_ADVICE_START = "<!--DAILY_ADVICE_START-->"
DAILY_ADVICE_END = "<!--DAILY_ADVICE_END-->"
ADVICE_ENGINE_START = "<!--ADVICE_ENGINE_START-->"
ADVICE_ENGINE_END = "<!--ADVICE_ENGINE_END-->"
INDICATOR_ENGINE_START = "<!-- INDICATOR_ENGINE_START -->"
INDICATOR_ENGINE_END = "<!-- INDICATOR_ENGINE_END -->"


def _render_indicator_engine_block() -> str:
    js = (Path(__file__).parent / "web" / "indicator_engine.js").read_text(encoding="utf-8")
    return f"{INDICATOR_ENGINE_START}\n<script>{js}</script>\n{INDICATOR_ENGINE_END}"


def _render_advice_engine_block() -> str:
    js = (Path(__file__).parent / "web" / "advice_engine.js").read_text(encoding="utf-8")
    return f"{ADVICE_ENGINE_START}\n<script>{js}</script>\n{ADVICE_ENGINE_END}"


_ADVICE_ENGINE_RE = re.compile(
    re.escape(ADVICE_ENGINE_START) + r".*?" + re.escape(ADVICE_ENGINE_END),
    re.DOTALL,
)
_LEGACY_ADVICE_ENGINE_RE = re.compile(
    r"<script>\s*/\* 纯前端建议重算引擎.*?</script>", re.DOTALL
)


def _sync_advice_engine(src: str) -> str:
    """刷新内嵌引擎，避免只换内联数据却继续运行旧版重算/显隐逻辑。"""
    block = _render_advice_engine_block()
    for pattern in (_ADVICE_ENGINE_RE, _LEGACY_ADVICE_ENGINE_RE):
        matches = pattern.findall(src)
        if len(matches) > 1:
            raise RuntimeError("HTML 中存在多个建议重算引擎，拒绝写入")
        if matches:
            return pattern.sub(lambda _m: block, src, count=1)
    return src

_DAILY_ADVICE_CSS = """
  #daily-advice { margin-bottom: 18px; }
  #daily-advice h2 { font-size: 1.05rem; margin: 0 0 8px; }
  #daily-advice .advice-meta { color: #666; font-size: 0.8rem; margin-bottom: 10px; }
  #daily-advice .advice-grid { display: grid; gap: 12px; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); }
  #daily-advice .advice-card { border-radius: 8px; background: #fff; box-shadow: 0 1px 3px rgba(0,0,0,.08);
    width: 100%; max-width: min(480px, 100%); min-width: 0; overflow: visible; box-sizing: border-box;
    border-left: 5px solid #9ca3af; align-self: start; }
  #daily-advice .sig-buy { border-left-color: #16a34a; }
  #daily-advice .sig-sell { border-left-color: #dc2626; }
  #daily-advice .sig-hold { border-left-color: #9ca3af; }
  #daily-advice .advice-head { display: flex; align-items: center; gap: 8px; padding: 10px 12px;
    border-bottom: 1px solid #eef0f2; flex-wrap: wrap; }
  #daily-advice .advice-head-brief { display: flex; flex-wrap: wrap; align-items: flex-start; gap: 8px 12px;
    width: 100%; padding: 0 12px 8px; border-bottom: 1px solid #eef0f2; }
  #daily-advice .advice-buy-brief { flex: 1 1 160px; min-width: 0; font-size: 0.72rem; line-height: 1.35; color: #166534; }
  #daily-advice .advice-title { font-weight: 600; font-size: 0.9rem; flex: 0 0 auto; }
  #daily-advice .advice-sell-brief { margin-left: auto; flex: 1 1 140px; min-width: 0;
    text-align: right; font-size: 0.72rem; line-height: 1.35; color: #991b1b; white-space: normal; }
  #daily-advice .advice-sell-brief .sell-brief-line { display: block; }
  #daily-advice .advice-signal { margin-left: 0; font-size: 0.78rem; font-weight: 600; flex: 0 0 auto;
    padding: 2px 8px; border-radius: 10px; background: #f0f0f2; color: #555; }
  #daily-advice .sig-buy .advice-signal { background: #dcfce7; color: #16a34a; }
  #daily-advice .sig-sell .advice-signal { background: #fee2e2; color: #dc2626; }
  #daily-advice .advice-score { margin-left: auto; font-size: 0.75rem; color: #666; }
  #daily-advice .advice-conditions { list-style: none; margin: 0; padding: 4px 12px 10px; }
  #daily-advice #advice-card-host .advice-card-row { display: flex; flex-wrap: wrap; gap: 12px;
    align-items: stretch; width: 100%; }
  #daily-advice #advice-card-host .advice-card-row .advice-card { flex: 1 1 320px; max-width: 100%; }
  #daily-advice .advice-intraday { margin: 0; padding: 6px 12px 10px; font-size: 0.8rem;
    line-height: 1.4; border-top: 1px dashed #eef0f2; color: #555; }
  #daily-advice .advice-intraday .intraday-label { color: #b45309; font-weight: 600;
    margin-right: 6px; }
  #daily-advice .cond-row { display: flex; align-items: flex-start; gap: 6px; padding: 5px 0;
    border-bottom: 1px dashed #eef0f2; font-size: 0.82rem; line-height: 1.4;
    white-space: normal; flex-wrap: wrap; row-gap: 2px; }
  #daily-advice .cond-row:last-child { border-bottom: none; }
  #daily-advice .cond-mark { font-weight: 700; flex: 0 0 auto; }
  #daily-advice .cond-ok .cond-mark { color: #16a34a; }
  #daily-advice .cond-fail .cond-mark { color: #dc2626; }
  #daily-advice .cond-name { flex: 0 0 auto; color: #333; font-weight: 600; }
  #daily-advice .cond-detail { color: #666; flex: 1 1 100%; min-width: 0;
    overflow-wrap: anywhere; word-break: break-word; }
  #daily-advice .cond-info { flex: 0 0 auto; color: #888; font-size: 0.78rem;
    cursor: help; border-bottom: 1px dotted #aaa; position: relative; }
  #daily-advice .cond-info:hover::after { content: attr(data-tip);
    position: absolute; left: 0; top: calc(100% + 4px); z-index: 20;
    width: max-content; max-width: min(360px, 92vw);
    white-space: normal; word-break: normal; overflow-wrap: break-word;
    background: #333; color: #fff; padding: 4px 8px; border-radius: 4px;
    font-size: 0.75rem; box-shadow: 0 2px 6px rgba(0,0,0,.2); }
  #daily-advice .advice-empty { color: #666; font-size: 0.875rem; }
  #daily-advice .advice-live { font-size: 0.8rem; color: #666; padding: 0 12px 8px; }
  #daily-advice .advice-day-badge { margin: 0; padding: 6px 12px 0; font-size: 0.75rem; color: #6b7280; }
  #daily-advice .advice-sell-title { margin: 0; padding: 6px 12px 0; font-size: 0.78rem; font-weight: 600; color: #dc2626; }
  #daily-advice .advice-sell-conditions { list-style: none; margin: 0; padding: 2px 12px 8px; border-top: 1px dashed #fecaca; }
  #daily-advice .advice-sell-metrics { list-style: none; margin: 0; padding: 2px 12px 8px; }
  .stats-text .cond-info, .stats-sample .cond-info { color: #888; font-size: 0.78rem;
    cursor: help; border-bottom: 1px dotted #aaa; position: relative; margin: 0 1px; }
  .stats-text .cond-info:hover::after, .stats-sample .cond-info:hover::after {
    content: attr(data-tip); position: absolute; left: 50%; transform: translateX(-50%);
    top: calc(100% + 4px); z-index: 20; width: max-content; max-width: min(360px, 92vw);
    white-space: normal; word-break: normal; overflow-wrap: break-word;
    background: #333; color: #fff; padding: 4px 8px; border-radius: 4px;
    font-size: 0.75rem; box-shadow: 0 2px 6px rgba(0,0,0,.2); }
"""


def _advice_signal_class(signal_short):
    from signal_format import SIGNAL_BUY, SIGNAL_SELL

    if signal_short == SIGNAL_BUY:
        return "sig-buy"
    if signal_short in (SIGNAL_SELL, "卖出"):
        return "sig-sell"
    return "sig-hold"


_REALTIME_CHANGE_RE = re.compile(r"实时[^\n]*?([+-]?\d+(?:\.\d+)?)%")
_REASON_SIGNALS = {
    "强买入": "多项条件强达标，可考虑分批买入",
    "买入": "条件达标，可考虑分批买入",
    "可买": "条件达标，可考虑分批买入",
    "观望": "条件未完全达标，暂观望",
    "暂不买": "条件未达标，暂不买入",
}
_REALTIME_PRICE_RE = re.compile(r"实时\s+([\d,]+\.?\d*)")
_CONDITION_LINE_RE = re.compile(r"^\s*([✓✗])\s+(.+)$")
def _condition_tips_lookup(name: str) -> str | None:
    from indicator_registry import match_dynamic_display_name, resolve_indicator_id, tip_for

    tip = tip_for(name)
    if tip:
        return tip
    iid = match_dynamic_display_name(name) or resolve_indicator_id(name)
    if iid:
        return tip_for(iid)
    return None


def _parse_conditions(text):
    """从 section 文本解析逐条判定：'✓/✗ 名称: 当前读数（含阈值）'。"""
    conditions = []
    for line in str(text or "").splitlines():
        m = _CONDITION_LINE_RE.match(line)
        if not m:
            continue
        mark, rest = m.group(1), m.group(2).strip()
        name, sep, detail = rest.partition(":")
        if not sep:
            name, sep, detail = rest.partition("：")
        if not sep:
            name, detail = rest, ""
        cond = {
            "name": name.strip(),
            "passed": mark == "✓",
            "detail": detail.strip(),
        }
        tip = _condition_tips_lookup(cond["name"])
        if tip:
            cond["tip"] = tip
        conditions.append(cond)
    return conditions


def _conditions_from_criteria(section, *, include_buy_only=False):
    """优先用结构化 criteria 生成条件，避免文本行被 strip 后丢项。

    语义与 signal_format.append_signal_block 生成 ✓/✗ 文本行时逐字对齐：
    过滤 applicable=false、展平 display_rows、尊重 mark_passed/show_if_buy、
    缺 detail 回退占位符。criteria 缺失/为空时回退文本解析。

    include_buy_only=True 时保留收盘未买入而被隐藏的 show_if_buy 条件，并打上
    show_if_buy 标记，供前端按实时信号决定是否展示。
    """
    criteria = section.get("criteria")
    if not isinstance(criteria, list) or not criteria:
        return _parse_conditions(section.get("text"))
    is_buy = bool(section.get("is_buy", False))
    conditions = []
    for c in criteria:
        if not isinstance(c, dict) or not c.get("applicable", True):
            continue
        show_if_buy = bool(c.get("show_if_buy"))
        if show_if_buy and not is_buy and not include_buy_only:
            continue
        is_aux = bool(show_if_buy or c.get("display_only"))
        rows = c.get("display_rows")
        if rows:
            for name, detail, passed in rows:
                name = " ".join(str(name).split())
                detail = " ".join(str(detail).split())
                if not name:
                    continue
                cond = {"name": name, "passed": bool(passed), "detail": detail}
                if is_aux or name == "买入上限":
                    cond["aux"] = True
                if show_if_buy:
                    cond["show_if_buy"] = True
                tip = _condition_tips_lookup(name)
                if tip:
                    cond["tip"] = tip
                conditions.append(cond)
        else:
            name = str(c.get("name") or "").strip()
            if not name:
                continue
            cond = {
                "name": name,
                "passed": bool(c.get("mark_passed", c.get("passed", False))),
                "detail": str(c.get("detail") or ""),
            }
            if is_aux:
                cond["aux"] = True
            if c.get("display_only"):
                cond["hard_gate"] = True
            if show_if_buy:
                cond["show_if_buy"] = True
            tip = _condition_tips_lookup(name) or c.get("tip")
            if tip:
                cond["tip"] = tip
            conditions.append(cond)
    return conditions


def _advice_intraday(intraday_warning):
    """盘中预警只保留结论与提示；无结论则返回 None，前端不渲染该行。"""
    if not intraday_warning:
        return None
    conclusion = str(intraday_warning.get("conclusion") or "").strip()
    if not conclusion:
        return None
    note = str(intraday_warning.get("note") or "").strip()
    return {"conclusion": conclusion, "note": note or None}


def advice_sidecar_path(html_path) -> Path:
    p = Path(html_path)
    return p.parent / f"{p.stem}_advice.json"


def build_advice_by_code(sections) -> dict:
    from realtime_quote import tencent_symbol_for_index

    by_code = {}
    for s in sections or []:
        code = str(s.get("code") or "").strip()
        if not code:
            continue
        text = str(s.get("text") or "")
        signal = str(s.get("signal_short") or "")
        change_pct, mult, amount = _advice_change_and_amount(s)
        reason = _REASON_SIGNALS.get(signal, "按信号与仓位自行决策")
        pm = _REALTIME_PRICE_RE.search(text)
        price_display = pm.group(1) if pm else "—"
        name = str(s.get("name") or "")
        all_conditions = _conditions_from_criteria(s, include_buy_only=True)
        conditions = [
            c for c in all_conditions
            if not c.get("show_if_buy") or bool(s.get("is_buy", False))
        ]
        buy_conditions = [
            c for c in all_conditions
            if c.get("show_if_buy") and not bool(s.get("is_buy", False))
        ]
        by_code[code] = {
            "code": code,
            "name": name,
            "title": " ".join(x for x in (code, name) if x),
            "signal": signal,
            "signalClass": _advice_signal_class(signal),
            "changePct": change_pct,
            "mult": mult,
            "amount": amount,
            "reason": reason,
            "priceDisplay": price_display,
            "conditions": conditions,
            "buyConditions": buy_conditions,
            "intraday": _advice_intraday(s.get("intraday_warning")),
            "tencentSymbol": tencent_symbol_for_index(code),
        }
    return by_code


def write_advice_sidecar(html_path, by_code, generated_at=None) -> Path:
    generated_at = generated_at or datetime.now()
    sidecar = advice_sidecar_path(html_path)
    payload = {
        "generatedAt": generated_at.strftime("%Y-%m-%d %H:%M:%S"),
        "byCode": by_code,
    }
    sidecar.parent.mkdir(parents=True, exist_ok=True)
    sidecar.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return sidecar


def _advice_change_and_amount(section):
    """从报告文本解析实时涨跌幅，按基准50元×越跌越买倍率算本次买入金额。"""
    from buy_amount_change import change_multiplier
    from config import BUY_AMOUNT_DEFAULT

    text = str(section.get("text") or "")
    match = _REALTIME_CHANGE_RE.search(text)
    change_pct = float(match.group(1)) / 100 if match else None
    mult = change_multiplier(change_pct)
    amount = round(BUY_AMOUNT_DEFAULT * mult)
    return change_pct, mult, amount


def render_daily_advice_block(sections=None, generated_at=None, error=None) -> str:
    """渲染可嵌入回测 HTML 的当日建议区块（卡片：名称/信号/逐条买卖条件与读数）。"""
    script = ""
    if error is not None:
        inner = f'<p class="advice-empty">生成失败：{escape(str(error))}</p>'
    elif sections:
        from export_advice_sqlite import build_inline_payload

        inner = (
            '<div id="advice-card-host"></div>'
            '<p id="advice-live-line" class="advice-live">盘中价格加载中…</p>'
        )
        inline = build_inline_payload(sections=sections)
        data_json = json.dumps(inline, ensure_ascii=False).replace("</", "<\\/")
        script = f"<script>window.__ADVICE_INLINE__={data_json};</script>"
    else:
        script = ""
        inner = '<p class="advice-empty">当日建议待刷新（回测成功后自动更新本区块）。</p>'
    return (
        f"{DAILY_ADVICE_START}\n"
        f"{script}"
        f'<section id="daily-advice">{inner}</section>'
        + f"\n{DAILY_ADVICE_END}"
    )


_DAILY_ADVICE_RE = re.compile(
    re.escape(DAILY_ADVICE_START) + r".*?" + re.escape(DAILY_ADVICE_END),
    re.DOTALL,
)


def _advice_basis_codes(block: str) -> set[str]:
    """提取旧建议区块中 __ADVICE_INLINE__.basis 的代码集合。"""
    match = re.search(r"window\.__ADVICE_INLINE__=(\{.*?\});</script>", block, re.DOTALL)
    if not match:
        return set()
    try:
        return set(json.loads(match.group(1)).get("basis", {}))
    except (ValueError, AttributeError):
        return set()


def _advice_block_is_fresh(block: str, needed_codes: set[str]) -> bool:
    """旧建议区块是否仍与当前配置、源码和判据一致，可安全复用。"""
    if _advice_basis_codes(block) != needed_codes:
        return False
    match = re.search(r"window\.__ADVICE_INLINE__=(\{.*?\});</script>", block, re.DOTALL)
    if not match:
        return False
    try:
        payload = json.loads(match.group(1))
    except (ValueError, AttributeError):
        return False
    config = payload.get("config")
    if not isinstance(config, dict) or not config:
        return False
    from export_advice_sqlite import _config_payload

    if config != _config_payload():
        return False
    basis = payload.get("basis") or {}
    if not isinstance(basis, dict):
        return False
    # 周频闸门启用时，对应代码的内联 basis 必须含已启用的周频判据（允许单闸生效）
    cyb_cfg = config.get("cyb") or {}
    cn_broad_cfg = config.get("cn_broad") or {}
    required_weekly = {}
    if "399006" in basis:
        names = set()
        if (cyb_cfg.get("CYB_BUY_WEEKLY_PE_PCT_MAX") or 0) > 0:
            names.add("PE分位(周频)")
        if (cyb_cfg.get("CYB_BUY_WEEKLY_PB_PCT_MAX") or 0) > 0:
            names.add("PB分位(周频)")
        if names:
            required_weekly["399006"] = names
    for code in ("000688", "399330"):
        if code not in basis:
            continue
        gate = cn_broad_cfg.get(code) or {}
        names = set()
        if (gate.get("buy_weekly_pe_pct_max") or 0) > 0:
            names.add("PE分位(周频)")
        if (gate.get("buy_weekly_pb_pct_max") or 0) > 0:
            names.add("PB分位(周频)")
        if names:
            required_weekly[code] = names
    for code, expected in required_weekly.items():
        card = basis.get(code) or {}
        names = {
            c.get("name")
            for key in ("conditions", "buyConditions")
            for c in (card.get(key) or [])
            if isinstance(c, dict)
        }
        if not expected.issubset(names):
            return False
    return True


def refresh_daily_advice(path, modules=None, *, generate=None):
    """只刷新回测 HTML 中的当日建议区块，图表数据原样保留；原子写。"""
    if generate is None:
        from report import generate_reports

        def generate(mods):
            return generate_reports(modules=mods or ["all"])

    target = Path(path)
    try:
        _, sections = generate(modules)
        block = render_daily_advice_block(sections)
        write_advice_sidecar(
            target,
            build_advice_by_code(sections),
        )
    except Exception as exc:  # noqa: BLE001 - 定时任务需可观测失败
        block = render_daily_advice_block([], error=exc)
        _write_block(target, block, strict=False)
        raise

    before = target.read_text(encoding="utf-8") if target.exists() else ""
    _write_block(target, block, strict=False, original=before)
    return target


def refresh_panel(modules=None):
    """刷新买卖面板的当日建议卡片并断言有效；供回测入口共用。"""
    from config import BACKTEST_OUTPUT_DIR, BACKTEST_TRADE_PRESENT_LABEL

    path = refresh_daily_advice(
        BACKTEST_OUTPUT_DIR / f"{BACKTEST_TRADE_PRESENT_LABEL}.html",
        modules=modules,
    )
    content = path.read_text(encoding="utf-8")
    if (
        DAILY_ADVICE_START not in content
        or DAILY_ADVICE_END not in content
        or (
            "advice-card" not in content
            and "advice-card-host" not in content
            and "DAILY_ADVICE_BY_CODE" not in content
        )
        or "生成失败" in content
    ):
        raise RuntimeError(
            f"面板 {path} 未包含有效的当日建议卡片（缺标记/空卡片/生成失败）"
        )
    return path


def _write_block(target: Path, block: str, *, strict: bool, original: str | None = None):
    """将 block 写入 target：命中标记则替换，0 标记走锚点插入，多标记 abort。"""
    src = original if original is not None else (target.read_text(encoding="utf-8") if target.exists() else "")
    matches = _DAILY_ADVICE_RE.findall(src)
    if len(matches) > 1:
        raise RuntimeError("HTML 中存在多个 DAILY_ADVICE 标记块，拒绝写入")

    if len(matches) == 1:
        out = _DAILY_ADVICE_RE.sub(lambda _m: block, src, count=1)
    else:
        out = _insert_block(src, block)

    _atomic_write(target, _sync_advice_engine(out))


def _insert_block(src: str, block: str) -> str:
    """锚点回退：#chart 前 → </body> 前 → 整页重生成。"""
    anchor = '<div id="chart"></div>'
    if anchor in src:
        return src.replace(anchor, f"{block}\n  {anchor}", 1)
    if "</body>" in src:
        return src.replace("</body>", f"  {block}\n</body>", 1)
    return (
        "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='UTF-8'><title>当日买卖建议</title>"
        f"<style>{_DAILY_ADVICE_CSS}</style></head><body>{block}</body></html>"
    )


def _atomic_write(target: Path, content: str):
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp_name, target)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def append_sell_dates_column(table: pd.DataFrame, sell_dates: list) -> pd.DataFrame:
    """在逐日表上标注实际卖出日期（与波段回测一致）。"""
    if table is None or table.empty or not sell_dates:
        return table
    sell_set = set(sell_dates)
    out = table.copy()
    out["sell"] = out["date"].map(lambda d: "卖出" if d in sell_set else "")
    return out


_NUM = r"([0-9][0-9,]*(?:\.[0-9]+)?)"
_NUM_NC = r"(?:[0-9][0-9,]*(?:\.[0-9]+)?)"


def _to_float(text):
    if text is None:
        return None
    try:
        return float(str(text).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _parse_reading_prefix(prefix: str):
    """仅解析「需≤/≥」之前单一、无关系表达的读数，返回 (数值, 单位)。

    标签中的窗口数（如「近60日MA斜率」）先剥离；含多个数值或关系符号时拒绝猜测，
    返回 (None, "")，避免把「连续 3 个交易日≥90%（需≥3 日）」误读为读数。
    """
    import re

    p = str(prefix or "").strip().rstrip("（([；;，, ").strip()
    if re.search(r"[≤≥<>=需]", p):
        return None, ""
    p = re.sub(
        r"(?:近|过去)?\s*" + _NUM_NC + r"\s*(?:个?交易日|日|周|月|年|根|期)",
        "",
        p,
    )
    if len(re.findall(r"[+-]?" + _NUM_NC, p)) != 1:
        return None, ""
    m = re.search(r"([+-]?" + _NUM_NC + r")\s*(%|倍)?\s*$", p)
    if not m:
        return None, ""
    return _to_float(m.group(1)), (m.group(2) or "")


def _parse_indicator_metric(name: str, detail: str) -> dict | None:
    """把逐日 cond_json 的 detail 解析为前端可调阈值结构（紧凑键名以控制 HTML 体积）。

    返回 None 表示该行不是可调买门（信息行、卖出判据行或无法解析）。
    """
    import re

    name = str(name or "")
    detail = str(detail or "")
    if name == "MA200点位":
        m_ma = re.search(
            r"收盘\s*" + _NUM + r"\s*（MA200\s*" + _NUM + r"，需≤",
            detail,
        )
        if m_ma:
            close = _to_float(m_ma.group(1))
            ma_th = _to_float(m_ma.group(2))
            if close is not None and ma_th is not None:
                return {
                    "k": "compare", "v": close, "t": ma_th, "o": "≤", "u": "点",
                    "l": None, "h": None, "c": close,
                }
        m_slope = re.search(
            r"近\d+日MA斜率\s*([-+]?[0-9.]+)%（需≤\s*([-+]?[0-9.]+)%）",
            detail,
        )
        if m_slope:
            value = _to_float(m_slope.group(1))
            th = _to_float(m_slope.group(2))
            if value is not None and th is not None:
                return {
                    "k": "compare", "v": value, "t": th, "o": "≤", "u": "%",
                    "l": None, "h": None, "c": value,
                }
    if name == "买入上限":
        return None  # 由「趋势熔断」联动的派生价格别名
    if "触发：" in detail or "本卖点走" in detail or "已满足路径" in detail:
        return None
    if not re.search(r"需≤|需≥|买入需≤|收盘≤此价|需<|需>", detail):
        return None

    close = None
    mc = re.search(r"收盘\s*" + _NUM, detail)
    if mc:
        close = _to_float(mc.group(1))

    # 价格型派生门：低点涨幅 / 区间位置 / 高点回撤
    m_low = re.search(r"较该低点涨幅≤\s*([0-9.]+)\s*%", detail)
    if m_low and "买入需≤" in detail:
        low_m = re.search(r"低\s*" + _NUM, detail)
        low = _to_float(low_m.group(1)) if low_m else None
        th = _to_float(m_low.group(1))
        if low is not None and th is not None:
            return {"k": "low_pct", "v": None, "t": th, "o": "≤", "u": "%", "l": low, "h": None, "c": close}

    m_range = re.search(r"=区间低\+([0-9.]+)%×区间跨度", detail)
    if m_range and "买入需≤" in detail:
        mr = re.search(r"区间\s*" + _NUM + r"\s*[–-]\s*" + _NUM, detail)
        low = _to_float(mr.group(1)) if mr else None
        high = _to_float(mr.group(2)) if mr else None
        th = _to_float(m_range.group(1))
        if low is not None and high is not None and th is not None:
            return {"k": "range_pct", "v": None, "t": th, "o": "≤", "u": "%", "l": low, "h": high, "c": close}

    m_dd = re.search(r"距该高点回撤≥\s*([0-9.]+)\s*%", detail)
    if m_dd and "买入需≤" in detail:
        mh = re.search(r"高\s*" + _NUM, detail)
        high = _to_float(mh.group(1)) if mh else None
        th = _to_float(m_dd.group(1))
        if high is not None and th is not None:
            return {"k": "high_dd", "v": None, "t": th, "o": "≥", "u": "%", "l": None, "h": high, "c": close}

    m_buy_ceil = re.search(r"买入需≤\s*" + _NUM, detail)
    if m_buy_ceil:
        th = _to_float(m_buy_ceil.group(1))
        if th is not None:
            return {"k": "compare", "v": close, "t": th, "o": "≤", "u": "点", "l": None, "h": None, "c": close}

    # 读数（需≤/≥阈值），如 17.3%（需≥30%）、90.7倍（需≤44倍）、3.78（需≤1.7，增速 16.6%）
    m_gate = re.search(r"需\s*(≤|≥|<|>)\s*" + _NUM + r"\s*(%|倍)?", detail)
    if not m_gate:
        return None
    value, value_unit = _parse_reading_prefix(detail[:m_gate.start()])
    unit = m_gate.group(3) or value_unit or ""
    th = _to_float(m_gate.group(2))
    if th is None:
        return None
    op = "≥" if m_gate.group(1) in ("≥", ">") else "≤"
    return {"k": "compare", "v": value, "t": th, "o": op, "u": unit, "l": None, "h": None, "c": close}


def _panel_indicators_from_basis(basis: dict | None) -> list[dict]:
    """把当日建议 basis.conditions 转成面板唯一的只读指标清单。

    顺序与卡片 conditions 完全一致；core 才可调门槛，meta/未知/降级项只展示。
    前端卡片与买入门槛面板共用这份清单，不再扫描历史条件并集。
    """
    if not isinstance(basis, dict):
        return []
    conditions = basis.get("conditions")
    buy_conditions = basis.get("buyConditions")
    raw = (
        (conditions if isinstance(conditions, list) else [])
        + (buy_conditions if isinstance(buy_conditions, list) else [])
    )
    if not raw:
        return []
    from indicator_registry import (
        get_spec,
        display_name as registry_display_name,
        match_dynamic_display_name,
        resolve_indicator_id,
        lookback_days_from_dynamic_display_name,
    )

    out: list[dict] = []
    seen: set[str] = set()
    for cond in raw:
        if not isinstance(cond, dict):
            continue
        name = str(cond.get("name") or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        detail = str(cond.get("detail") or "")
        tip = cond.get("tip") or ""
        iid = resolve_indicator_id(name) or match_dynamic_display_name(name)
        if iid:
            lb = lookback_days_from_dynamic_display_name(name)
            show_name = registry_display_name(iid, lookback_days=lb)
        else:
            show_name = name
        spec = None
        if iid:
            try:
                spec = get_spec(iid)
            except Exception:  # noqa: BLE001 - 口径表异常不得中断 HTML 生成
                spec = None
        if spec is None:
            out.append({"id": iid, "name": show_name, "role": "info", "detail": detail, "tip": tip})
            continue
        if spec.tier == "sell_only":
            continue
        if spec.tier != "core":
            out.append({
                "id": iid, "name": show_name, "role": "info", "detail": detail,
                "tip": tip or spec.tip or "",
            })
            continue
        if iid == "chain_high_exempt":
            out.append({
                "id": iid,
                "name": show_name,
                "role": "toggle",
                "kind": "chain_high",
                "op": "<",
                "threshold": None,
                "unit": "点",
                "hint": "低于上次连续买入最高点",
                "detail": detail,
                "tip": tip or spec.tip or "",
            })
            continue
        if iid == "ma200_point":
            out.append({
                "id": iid,
                "name": show_name,
                "role": "toggle",
                "kind": "ma200_point",
                "op": "≤",
                "threshold": None,
                "unit": "点",
                "hint": "收盘≤当日MA200（逐日动态，非固定阈值）",
                "detail": detail,
                "tip": tip or spec.tip or "",
            })
            continue
        try:
            metric = _parse_indicator_metric(name, detail)
            th = float(metric["t"]) if metric and metric.get("t") is not None else None
        except Exception:  # noqa: BLE001 - 单条口径解析失败只降级该项
            metric, th = None, None
        if metric is None or th is None:
            print(f"[warn] 指标清单降级为只读：{name}")
            out.append({
                "id": iid, "name": show_name, "role": "info", "detail": detail,
                "tip": tip or spec.tip or "", "degraded": True,
            })
            continue
        op = metric.get("o") or "≤"
        unit = metric.get("u") or ""
        out.append({
            "id": iid,
            "name": show_name,
            "role": "gate",
            "kind": metric.get("k") or "compare",
            "op": op,
            "threshold": th,
            "unit": unit,
            "hint": f"需{op}{th:g}{unit}",
            "detail": detail,
            "tip": tip or spec.tip or "",
        })
    return out


_SELL_PANEL_SPECS = (
    ("sell_trailing_drawdown_pct", "自买入峰值回撤", "drawdown_pct", "≥", "%"),
    ("sell_min_unrealized_gain_pct", "浮盈", "gain_pct", "≥", "%"),
    ("sell_trailing_min_hold_days", "持有天数", "hold_days", "≥", "日"),
    ("sell_momentum_trim_pe_pct", "自身PE分位(日频)", "pe_pct", "≥", "%"),
    ("sell_momentum_clear_pe_pct", "自身PE分位(日频)", "pe_pct", "≥", "%"),
    ("sell_momentum_confirm_days", "PE高位连续确认", "days", "≥", "日"),
    ("sell_momentum_trail_drawdown_pct", "自买入峰值回撤", "drawdown_pct", "≥", "%"),
    ("sell_momentum_weak_ret20_pct", "路径A·20日收益", "ret20_pct", "<", "%"),
    ("sell_momentum_weak_dd60_pct", "路径B·60日回撤", "dd60_pct", "≤", "%"),
    ("DUAL_PE_CLEAR_SELL_PCT", "双PE清仓线", "pe_pct", "≥", "%"),
)


def _resolve_cn_broad_sell_mode(code: str, cfg: dict) -> str:
    try:
        from config import (
            cn_broad_trailing_sell_enabled,
            cn_broad_sell_enabled,
            DUAL_PE_CLEAR_SELL_ENABLED,
        )
    except ImportError:
        return "trailing"
    if cn_broad_trailing_sell_enabled(code):
        return "trailing"
    if cn_broad_sell_enabled(code):
        if cfg.get("sell_momentum_confirm_enabled"):
            return "momentum"
        if DUAL_PE_CLEAR_SELL_ENABLED:
            return "pe_clear"
        if cfg.get("sell_extreme_enabled"):
            return "extreme"
        if cfg.get("sell_trailing_drawdown_pct") not in (None, 0):
            return "trailing"
    return "trailing"


def _sell_panel_cfg_keys_for_mode(sell_mode: str) -> frozenset[str]:
    """卖门可调项仅暴露当前止盈模式实际使用的配置键。"""
    if sell_mode == "trailing":
        return frozenset(
            {
                "sell_trailing_drawdown_pct",
                "sell_min_unrealized_gain_pct",
                "sell_trailing_min_hold_days",
            }
        )
    if sell_mode == "pe_clear":
        return frozenset({"DUAL_PE_CLEAR_SELL_PCT"})
    if sell_mode == "momentum":
        return frozenset(
            {
                "sell_momentum_trim_pe_pct",
                "sell_momentum_clear_pe_pct",
                "sell_momentum_confirm_days",
                "sell_momentum_trail_drawdown_pct",
                "sell_momentum_weak_ret20_pct",
                "sell_momentum_weak_dd60_pct",
            }
        )
    if sell_mode == "extreme":
        return frozenset()
    return frozenset()


def _resolve_sell_signal_cfg(code: str, inline_cfg: dict | None) -> dict | None:
    if not code:
        return None
    try:
        from config import cn_broad_any_sell_enabled, get_cn_broad_signal_config
        from config import DUAL_PE_CLEAR_SELL_PCT
        from config import us_index_sell_enabled, get_us_index_sell_config
    except ImportError:
        return None
    if cn_broad_any_sell_enabled(code):
        cfg = dict(get_cn_broad_signal_config(code))
        cfg["DUAL_PE_CLEAR_SELL_PCT"] = DUAL_PE_CLEAR_SELL_PCT
        return cfg
    if code == "NDX" and us_index_sell_enabled("ndx"):
        return dict(get_us_index_sell_config("ndx"))
    if code == "SPX" and us_index_sell_enabled("spx"):
        return dict(get_us_index_sell_config("spx"))
    if code == "399006":
        from config import CYB_SELL_ENABLED, get_cyb_sell_config

        if CYB_SELL_ENABLED:
            return dict(get_cyb_sell_config())
    return None


def _panel_sell_indicators_from_cfg(code: str, cfg: dict | None) -> list[dict]:
    if not cfg:
        return []
    from indicator_registry import tip_for

    out: list[dict] = []
    if code == "399006" or code in ("NDX", "SPX"):
        sell_mode = "trailing"
    else:
        sell_mode = _resolve_cn_broad_sell_mode(code, cfg)
    allowed_keys = _sell_panel_cfg_keys_for_mode(sell_mode)
    for cfg_key, label, kind, op, unit in _SELL_PANEL_SPECS:
        if cfg_key not in allowed_keys:
            continue
        raw = cfg.get(cfg_key)
        if raw is None:
            continue
        try:
            val = float(raw)
        except (TypeError, ValueError):
            continue
        if cfg_key == "sell_trailing_min_hold_days" and int(round(val)) == 0:
            continue
        if cfg_key in (
            "sell_trailing_drawdown_pct",
            "sell_min_unrealized_gain_pct",
            "sell_momentum_trail_drawdown_pct",
        ):
            th = val * 100.0
        elif cfg_key in (
            "sell_momentum_trim_pe_pct",
            "sell_momentum_clear_pe_pct",
            "DUAL_PE_CLEAR_SELL_PCT",
        ):
            th = val
        elif cfg_key == "sell_trailing_min_hold_days":
            th = int(round(val))
        elif cfg_key == "sell_momentum_confirm_days":
            th = int(round(val))
        elif cfg_key == "sell_momentum_weak_ret20_pct":
            th = val * 100.0
        elif cfg_key == "sell_momentum_weak_dd60_pct":
            th = val * 100.0
        else:
            th = val
        iid = {
            "sell_trailing_drawdown_pct": "sell_trailing_dd",
            "sell_min_unrealized_gain_pct": "sell_trailing_gain",
            "sell_trailing_min_hold_days": "sell_trailing_hold",
            "sell_momentum_trim_pe_pct": "sell_momentum_trim",
            "sell_momentum_clear_pe_pct": "sell_momentum_clear",
            "sell_momentum_confirm_days": "sell_momentum_confirm",
            "sell_momentum_trail_drawdown_pct": "sell_momentum_trail_dd",
            "sell_momentum_weak_ret20_pct": "sell_momentum_weak_ret20",
            "sell_momentum_weak_dd60_pct": "sell_momentum_weak_dd60",
            "DUAL_PE_CLEAR_SELL_PCT": "sell_pe_clear_line",
        }.get(cfg_key, cfg_key)
        out.append({
            "id": iid,
            "name": label,
            "cfgKey": cfg_key,
            "role": "gate",
            "kind": kind,
            "op": op,
            "threshold": th,
            "unit": unit,
            "sellMode": sell_mode,
            "hint": f"需{op}{th:g}{unit}",
            "tip": tip_for(iid if iid.startswith("sell_") else "sell_trailing") or "",
        })
    if sell_mode == "momentum" and len(out) >= 2:
        pe_rows = [i for i, row in enumerate(out) if row.get("cfgKey") in (
            "sell_momentum_trim_pe_pct", "sell_momentum_clear_pe_pct",
        )]
        if len(pe_rows) == 2:
            out[pe_rows[0]]["name"] = "自身PE分位(日频)·估值高位线"
            out[pe_rows[1]]["name"] = "自身PE分位(日频)·高档清仓线"
    # 动量/分档族：单指标消融判冗余的项可从面板隐藏；纯移动止盈须完整展示三门槛（AND 共同生效）。
    if sell_mode != "trailing":
        try:
            from config.sell_panel_ablation import sell_panel_redundant_ids

            drop = sell_panel_redundant_ids(code)
            if drop:
                out = [row for row in out if row.get("id") not in drop]
        except ImportError:
            pass
    return out


def _sell_cond_matches_panel_gate(
    cond: dict, gate_name: str, panel_row: dict | None = None
) -> bool:
    """卖出条件行名与 panel gate 名对齐（含动量 PE 双行别名）。"""
    cname = str(cond.get("name") or "").strip()
    if not cname or not gate_name:
        return False
    if cname == gate_name:
        return True
    detail = str(cond.get("detail") or "")
    if gate_name == "自身PE分位(日频)·估值高位线":
        return cname in ("自身PE分位(日频)", "PE分位(日频)") and (
            "估值高位线" in detail or "估值高位" in detail
        )
    if gate_name == "自身PE分位(日频)·高档清仓线":
        return cname in ("自身PE分位(日频)", "PE分位(日频)") and (
            "高档线" in detail or "高档清仓" in detail
        )
    if panel_row and panel_row.get("cfgKey"):
        # 路径 A/B 等 cfg 键与展示名一一对应
        key = str(panel_row.get("cfgKey") or "")
        _label_by_key = dict((k, lbl) for k, lbl, *_ in _SELL_PANEL_SPECS)
        if _label_by_key.get(key) == cname:
            return True
    return False


def project_sell_display_rows(
    sell_rows: list[dict] | None, panel_sell: list[dict] | None
) -> list[dict]:
    """卡片/悬停：仅展示与 panelSellIndicators 同名的 gate 行，顺序与 panel 一致。"""
    if not sell_rows:
        return []
    gates = [
        g for g in (panel_sell or []) if isinstance(g, dict) and g.get("role") == "gate"
    ]
    if not gates:
        return [dict(r) for r in sell_rows if isinstance(r, dict)]
    out: list[dict] = []
    used: set[int] = set()
    rows = [dict(r) for r in sell_rows if isinstance(r, dict)]
    for gate in gates:
        gname = str(gate.get("name") or "").strip()
        if not gname:
            continue
        for i, row in enumerate(rows):
            if i in used:
                continue
            if _sell_cond_matches_panel_gate(row, gname, gate):
                projected = dict(row)
                projected["name"] = gname
                out.append(projected)
                used.add(i)
                break
    return out


def panel_sell_indicators_merged(
    code: str, cfg: dict | None, sell_conditions: list[dict] | None
) -> list[dict]:
    """卖出门槛控制：cfg 阈值 + sellConditions 顺序，不含只读 info 行。"""
    cfg_rows = _panel_sell_indicators_from_cfg(code, cfg)
    if not sell_conditions or not cfg_rows:
        return cfg_rows
    gate_by_name = {str(r.get("name") or ""): r for r in cfg_rows}
    ordered: list[dict] = []
    seen_ids: set[str] = set()
    for cond in sell_conditions:
        if not isinstance(cond, dict):
            continue
        for gname, row in gate_by_name.items():
            rid = str(row.get("id") or gname)
            if rid in seen_ids:
                continue
            if _sell_cond_matches_panel_gate(cond, gname, row):
                ordered.append(row)
                seen_ids.add(rid)
                break
    for row in cfg_rows:
        rid = str(row.get("id") or row.get("name") or "")
        if rid not in seen_ids:
            ordered.append(row)
            seen_ids.add(rid)
    return ordered


def _template_sell_conditions_for_section(section: dict) -> list[dict]:
    code = str(section.get("code") or "").strip()
    snapshot = section.get("snapshot")
    if not code or not isinstance(snapshot, dict):
        return []
    try:
        from cn_broad_signal import evaluate_cn_broad_sell
        from config import cn_broad_any_sell_enabled, us_index_sell_enabled, get_us_index_sell_config
    except ImportError:
        return []
    if not cn_broad_any_sell_enabled(code):
        if code == "399006":
            from config import CYB_SELL_ENABLED, get_cyb_sell_config

            if CYB_SELL_ENABLED:
                from sell_criteria_display import trailing_sell_template_rows

                criteria = trailing_sell_template_rows(get_cyb_sell_config())
                out_cyb = []
                for c in criteria:
                    if not isinstance(c, dict):
                        continue
                    name = str(c.get("name") or "").strip()
                    if not name:
                        continue
                    row = {
                        "name": name,
                        "passed": bool(c.get("passed")),
                        "detail": str(c.get("detail") or ""),
                        "tip": c.get("tip"),
                    }
                    if c.get("indicator_id"):
                        row["indicator_id"] = c.get("indicator_id")
                    out_cyb.append(row)
                return out_cyb
            return []
        if code in ("NDX", "SPX") and us_index_sell_enabled("ndx" if code == "NDX" else "spx"):
            ucfg = get_us_index_sell_config("ndx" if code == "NDX" else "spx")
            from sell_criteria_display import trailing_sell_template_rows

            criteria = trailing_sell_template_rows(ucfg)
            return [
                {
                    "name": str(c.get("name") or ""),
                    "passed": bool(c.get("passed")),
                    "detail": str(c.get("detail") or ""),
                    "tip": c.get("tip") or "",
                }
                for c in criteria
                if str(c.get("name") or "").strip()
            ]
        return []
    snap = {**snapshot, "code": code}
    sell_eval = evaluate_cn_broad_sell(snap)
    criteria = sell_eval.get("sell_criteria") or []
    from config import cn_broad_trailing_sell_enabled, get_cn_broad_signal_config
    if not criteria and cn_broad_trailing_sell_enabled(code):
        from sell_criteria_display import trailing_sell_template_rows

        criteria = trailing_sell_template_rows(get_cn_broad_signal_config(code))
    out = []
    for c in criteria:
        if not isinstance(c, dict):
            continue
        name = str(c.get("name") or "").strip()
        if not name:
            continue
        row = {"name": name, "passed": bool(c.get("passed")), "detail": str(c.get("detail") or ""), "tip": c.get("tip")}
        if c.get("indicator_id"):
            row["indicator_id"] = c.get("indicator_id")
        out.append(row)
    return out


def _table_to_series(table: pd.DataFrame) -> dict:
    """将逐日表转为图表序列。"""
    if table is None or table.empty:
        return {
            "dates": [],
            "closes": [],
            "buys": [],
            "sells": [],
            "buy_amounts": [],
            "valuation_closes": [],
            "ma200": [],
            "cond_by_date": {},
            "buy_meta_by_date": {},
            "chain_high_by_date": {},
        }

    import json

    has_amount = "buy_amount" in table.columns
    has_cond = "cond_json" in table.columns
    has_valuation = "valuation_close" in table.columns
    has_chain_high = "last_buy_chain_high" in table.columns
    dates = []
    closes = []
    buys = []
    sells = []
    buy_amounts = []
    valuation_closes = []
    cond_by_date = {}
    buy_meta_by_date = {}
    chain_high_by_date = {}
    for _, row in table.iterrows():
        d = str(row["date"])
        dates.append(d)
        if has_cond:
            raw = row.get("cond_json")
            if raw:
                try:
                    from backtest_buy_signals import _unpack_cond_by_date_entry

                    parsed = json.loads(raw)
                    rows_part, buy_meta = _unpack_cond_by_date_entry(parsed)
                    if isinstance(rows_part, list):
                        enriched = []
                        for cr in rows_part:
                            if isinstance(cr, dict):
                                cr = dict(cr)
                                metric = _parse_indicator_metric(cr.get("name"), cr.get("detail"))
                                if metric:
                                    cr["metric"] = metric
                            enriched.append(cr)
                        cond_by_date[d] = enriched
                        if buy_meta is not None:
                            buy_meta_by_date[d] = buy_meta
                except (TypeError, ValueError):
                    pass
        close_val = row.get("close")
        closes.append(float(close_val) if pd.notna(close_val) else None)
        if has_chain_high:
            ch = row.get("last_buy_chain_high")
            if ch is not None and pd.notna(ch):
                chain_high_by_date[d] = float(ch)
        if has_valuation:
            val = row.get("valuation_close")
            valuation_closes.append(float(val) if pd.notna(val) else None)
        is_buy = row.get("buy") == "买入"
        buys.append(is_buy)
        sell_flag = row.get("sell")
        sells.append(sell_flag in ("卖出", True))
        if has_amount and is_buy:
            amt = row.get("buy_amount")
            buy_amounts.append(float(amt) if pd.notna(amt) else 0.0)
        else:
            buy_amounts.append(0.0)
    # 200 交易日简单均线：沿用 price_position.attach_ma_trend 的口径；前 199 日为 None
    close_series = pd.Series(closes, dtype="float64")
    ma_series = close_series.rolling(200, min_periods=200).mean()
    ma200 = [float(v) if pd.notna(v) else None for v in ma_series]

    return {
        "dates": dates,
        "closes": closes,
        "buys": buys,
        "sells": sells,
        "buy_amounts": buy_amounts,
        "valuation_closes": valuation_closes,
        "ma200": ma200,
        "cond_by_date": cond_by_date,
        "buy_meta_by_date": buy_meta_by_date,
        "chain_high_by_date": chain_high_by_date,
    }


def _momentum_features_for_panel(panel, code: str, dates: list[str], date_col="date") -> dict | None:
    """导出动量卖点逐日读数（PE分位/ret20/ma20/dd60），供前端阈值实时重放。"""
    from config.cn_broad import get_cn_broad_signal_config

    cfg = get_cn_broad_signal_config(code)
    if _resolve_cn_broad_sell_mode(code, cfg) != "momentum":
        return None
    cols = ("pe_percentile", "ret20", "ma20", "dd60")
    if panel is None or panel.empty or not set(cols).issubset(panel.columns):
        return None
    date_vals = panel["date_only"] if date_col == "date_only" else panel[date_col]
    day_keys = pd.to_datetime(date_vals).dt.strftime("%Y-%m-%d").astype(str)
    values_by_day = {}
    for key, row in zip(day_keys, panel[list(cols)].itertuples(index=False, name=None)):
        values_by_day[key] = [
            float(v) if v is not None and pd.notna(v) else None for v in row
        ]
    return {
        d: dict(zip(cols, values_by_day[d]))
        for d in dates
        if d in values_by_day
    }


def build_chart_payload(
    daily_tables: list[dict],
    *,
    inline_by_code: dict | None = None,
) -> dict:
    """汇总各指数图表数据。"""
    inline_by_code = inline_by_code or {}
    payload = {}
    for item in daily_tables:
        code = item["code"]
        card = inline_by_code.get(code) if isinstance(inline_by_code, dict) else None
        row = {
            "name": item["name"],
            "code": code,
            **_table_to_series(item.get("table")),
        }
        if isinstance(card, dict) and card.get("panelSellIndicators"):
            row["sell_indicators"] = card["panelSellIndicators"]
        if item.get("momentum_features"):
            row["momentum_features"] = item["momentum_features"]
        if item.get("sell_replay_state"):
            row["sell_replay_state"] = item["sell_replay_state"]
        payload[code] = row
    return payload


_ADVICE_CEIL_RE = re.compile(r"买入需≤\s*([\d,\.]+)")


def _advice_extract_ceil(detail):
    if not detail:
        return None
    m = _ADVICE_CEIL_RE.search(str(detail))
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


def _advice_extract_derivation(detail):
    if not detail:
        return ""
    s = str(detail)
    p = s.find("买入需≤")
    if p < 0:
        return ""
    tail = s[p + len("买入需≤"):]
    i = 0
    while i < len(tail) and (tail[i].isdigit() or tail[i] in ",."):
        i += 1
    end = tail.find("）")
    if end < i:
        end = len(tail)
    return tail[i:end]


def _advice_fmt_price(value) -> str:
    if value is None or not pd.notna(value):
        return "—"
    v = float(value)
    if v >= 1000:
        return f"{v:,.2f}"
    if v >= 100:
        return f"{v:.2f}"
    return f"{v:.4f}"


def _advice_recompute_condition(cond: dict, closes: list, live) -> dict:
    """按截至 D 的收盘序列滚动重算单条条件（对齐 JS recomputeCondition 口径）。"""
    out = {
        "name": cond.get("name"),
        "passed": bool(cond.get("passed")),
        "detail": cond.get("detail"),
    }
    rc = cond.get("recompute")
    if not rc or rc.get("kind") == "trend_aux":
        return out
    if live is None or not pd.notna(live) or float(live) <= 0:
        return out
    live = float(live)
    kind = rc.get("kind")
    lookback = int(rc.get("lookback") or 252)
    window = [c for c in closes[-lookback:] if c is not None and pd.notna(c)]
    if not window:
        return out
    low = min(window)
    high = max(window)
    ceil = _advice_extract_ceil(cond.get("detail"))
    deriv = _advice_extract_derivation(cond.get("detail"))
    if kind == "low":
        out["passed"] = live <= ceil if ceil is not None else (live / low - 1) <= 0.07
        out["detail"] = (
            f"近{lookback}日低 {_advice_fmt_price(low)}"
            f"（买入需≤{_advice_fmt_price(ceil)}{deriv}）"
        )
    elif kind == "high":
        out["passed"] = live <= ceil if ceil is not None else (1 - live / high) >= 0.1
        out["detail"] = (
            f"近{lookback}日高 {_advice_fmt_price(high)}"
            f"（买入需≤{_advice_fmt_price(ceil)}{deriv}）"
        )
    elif kind == "range":
        out["passed"] = live <= ceil if ceil is not None else out["passed"]
        out["detail"] = (
            f"区间 {_advice_fmt_price(low)}–{_advice_fmt_price(high)}"
            f"（买入需≤{_advice_fmt_price(ceil)}{deriv}）"
        )
    elif kind == "trend":
        threshold = rc.get("threshold")
        if threshold is None or threshold == "":
            threshold = 0.05
        try:
            threshold = float(threshold)
        except (TypeError, ValueError):
            threshold = 0.05
        if threshold <= 0:
            threshold = 0.05
        below = 1 - live / high
        out["passed"] = below >= threshold
        out["detail"] = f"{below * 100:.1f}%（需≥{threshold * 100:.0f}%）"
    elif kind == "drawdown":
        threshold = rc.get("threshold")
        if threshold is None or threshold == "":
            threshold = 0.10
        try:
            threshold = float(threshold)
        except (TypeError, ValueError):
            threshold = 0.10
        below = 1 - live / high
        out["passed"] = below >= threshold
        from config import format_dividend_gate_pct

        out["detail"] = (
            f"{below * 100:.1f}%（需≥{format_dividend_gate_pct(threshold)}）"
        )
    elif kind == "trend_ceil":
        threshold = rc.get("threshold")
        if threshold is None or threshold == "":
            threshold = 0.05
        try:
            threshold = float(threshold)
        except (TypeError, ValueError):
            threshold = 0.05
        ceil = high * (1 - threshold)
        out["passed"] = live <= ceil
        out["detail"] = f"{_advice_fmt_price(ceil)}（收盘≤此价方可定投）"
    elif kind == "addon":
        below = 1 - live / high
        mult = 1.0
        for step in rc.get("ladder") or []:
            if len(step) < 2:
                continue
            try:
                t, m = float(step[0]), float(step[1])
            except (TypeError, ValueError):
                continue
            # 配置阶梯按阈值降序（如 [[0.3,3],[0.2,2]]），取命中阶梯的最大倍数
            if below > t and m > mult:
                mult = m
        out["passed"] = True
        out["detail"] = (
            f"当前回撤 {below * 100:.1f}%；{ADDON_RULE_TEXT}；"
            f"当前 {mult:g}倍"
        )
    return out


_SELL_METRIC_NAME_RE = re.compile(r"卖出|止盈|清仓")


def _daily_rows_are_sell_criteria(rows: list) -> bool:
    sell_markers = {
        "浮盈",
        "自买入峰值回撤",
        "持有天数",
        "PE高位连续确认",
        "转弱判定规则",
        "趋势转弱",
        "路径A·20日收益",
        "路径B·60日回撤",
        "路径B·收盘vs MA20",
        "卖出触发",
    }
    names = {str(c.get("name") or "").strip() for c in rows if isinstance(c, dict)}
    if not (names & sell_markers):
        return False
    # 仅「卖出触发」占位时仍用回放/回落逻辑补全三项读数
    substantive = names - {"卖出触发"}
    return bool(substantive)


def _day_signal_short(is_buy: bool, is_sell: bool) -> str:
    if is_sell:
        return "卖出"
    if is_buy:
        return "买入"
    return "观望"


def _day_signal_class(is_buy: bool, is_sell: bool) -> str:
    if is_sell:
        return "sig-sell"
    if is_buy:
        return "sig-buy"
    return "sig-hold"


def _sell_metrics_from_conditions(conditions, *, is_sell: bool) -> list[dict]:
    """卖出日：cond_json 已为 sell_criteria，整表投影为 sellMetrics。"""
    if not is_sell:
        return []
    rows: list[dict] = []
    for c in conditions or []:
        name = str(c.get("name") or "").strip()
        if not name:
            continue
        rows.append(
            {
                "name": name,
                "passed": bool(c.get("passed")),
                "detail": c.get("detail"),
            }
        )
    if not rows:
        for c in conditions or []:
            name = str(c.get("name") or "")
            if _SELL_METRIC_NAME_RE.search(name):
                rows.append(
                    {
                        "name": name,
                        "passed": bool(c.get("passed")),
                        "detail": c.get("detail"),
                    }
                )
    if not rows:
        rows.append(
            {"name": "卖出触发", "passed": True, "detail": "图表当日标记为卖出信号"}
        )
    return rows


def _trailing_sell_fallback_rows_by_date(
    series: dict, basis: dict | None
) -> dict[str, list[dict]]:
    """按图表买入链与静态卖点回放，为缺失读数的卖出日补出三项指标值。"""
    inds = (basis or {}).get("panelSellIndicators") or []
    by_key = {str(x.get("cfgKey") or ""): x.get("threshold") for x in inds}
    min_gain = by_key.get("sell_min_unrealized_gain_pct")
    dd_pct = by_key.get("sell_trailing_drawdown_pct")
    min_hold = by_key.get("sell_trailing_min_hold_days")
    if min_gain is None or dd_pct is None:
        return {}
    gain_th = float(min_gain)
    dd_th = float(dd_pct)
    hold_th = float(min_hold) if min_hold is not None else 0.0
    dates = series.get("dates") or []
    closes = series.get("closes") or []
    buys = series.get("buys") or []
    sells = series.get("sells") or []
    cost = 0.0
    peak = 0.0
    buy_day = None
    sold_since = True
    out: dict[str, list[dict]] = {}
    for i, d in enumerate(dates):
        close = closes[i] if i < len(closes) else None
        if close is None or (isinstance(close, float) and pd.isna(close)):
            continue
        close = float(close)
        is_buy = i < len(buys) and bool(buys[i])
        if is_buy:
            if cost <= 0 or sold_since:
                cost = close
                peak = close
                buy_day = i
                sold_since = False
            else:
                cost = (cost + close) / 2
                peak = max(peak, close)
        elif cost > 0:
            peak = max(peak, close)
        if (i < len(sells) and bool(sells[i])) and cost > 0 and not sold_since:
            gain_pct = (close - cost) / cost * 100
            dd = (peak - close) / peak * 100 if peak > 0 else 0.0
            held = i - buy_day if buy_day is not None else 0
            out[str(d)] = [
                {
                    "name": "浮盈",
                    "passed": gain_pct >= gain_th - 1e-7,
                    "detail": f"{gain_pct:.2f}%（触发：≥{gain_th:g}%）",
                },
                {
                    "name": "自买入峰值回撤",
                    "passed": dd >= dd_th - 1e-7,
                    "detail": f"-{dd:.2f}%（触发：≤-{dd_th:g}%）",
                },
                {
                    "name": "持有天数",
                    "passed": held >= hold_th,
                    "detail": f"{held}日（触发：≥{hold_th:g}日）",
                },
            ]
            cost = 0.0
            peak = 0.0
            buy_day = None
            sold_since = True
    return out


def _sell_metrics_have_readings(rows: list[dict]) -> bool:
    return bool(rows) and any(
        re.search(r"[0-9]+(?:\.[0-9]+)?%|[0-9]+日", str(r.get("detail") or ""))
        for r in rows
    )


def build_advice_by_date(chart_payload: dict, inline_by_code: dict) -> dict:
    """逐交易日预生成建议快照（含买卖点、卖出指标投影）。"""
    result: dict = {}
    for code, series in chart_payload.items():
        dates = series.get("dates") or []
        closes = series.get("closes") or []
        buys = series.get("buys") or []
        sells = series.get("sells") or []
        conds = (inline_by_code.get(code) or {}).get("conditions") or []
        cond_by_date = series.get("cond_by_date") or {}
        fb_sell_rows = (
            _trailing_sell_fallback_rows_by_date(series, inline_by_code.get(code))
            if any(sells) else {}
        )
        basis_card = inline_by_code.get(code) or {}
        panel_sell = basis_card.get("panelSellIndicators") or []
        sell_template = basis_card.get("sellConditions") or []
        per_date = {}
        for i, d in enumerate(dates):
            if not d:
                continue
            live = closes[i] if i < len(closes) else None
            valid_live = live is not None and pd.notna(live)
            prev = closes[i - 1] if i > 0 and i - 1 < len(closes) else None
            valid_prev = prev is not None and pd.notna(prev) and float(prev) != 0
            change_pct = (
                float(live) / float(prev) - 1.0
                if valid_live and valid_prev else None
            )
            # 优先用 D 日真实 criteria；缺失/空则回退现有 recompute 口径。
            daily_conditions = cond_by_date.get(str(d))
            if daily_conditions:
                day_conds = [
                    {
                        "name": c.get("name"),
                        "passed": bool(c.get("passed")),
                        "detail": c.get("detail"),
                    }
                    for c in daily_conditions
                ]
            else:
                day_conds = [
                    _advice_recompute_condition(
                        c, closes[: i + 1], float(live) if valid_live else None
                    )
                    for c in conds
                ]
            is_buy = i < len(buys) and bool(buys[i])
            is_sell = i < len(sells) and bool(sells[i])
            if is_sell:
                daily = cond_by_date.get(str(d))
                if daily and _daily_rows_are_sell_criteria(daily):
                    sell_raw = [
                        {
                            "name": c.get("name"),
                            "passed": bool(c.get("passed")),
                            "detail": c.get("detail"),
                            **({"tip": c["tip"]} if c.get("tip") else {}),
                        }
                        for c in daily
                        if isinstance(c, dict) and c.get("name")
                    ]
                else:
                    sell_raw = _sell_metrics_from_conditions(day_conds, is_sell=True)
                    if not _sell_metrics_have_readings(sell_raw):
                        sell_raw = fb_sell_rows.get(str(d)) or sell_raw
                if not sell_raw and sell_template:
                    sell_raw = [
                        {
                            "name": c.get("name"),
                            "passed": bool(c.get("passed")),
                            "detail": c.get("detail"),
                            **({"tip": c["tip"]} if c.get("tip") else {}),
                        }
                        for c in sell_template
                        if isinstance(c, dict) and c.get("name")
                    ]
                sell_metrics = project_sell_display_rows(sell_raw, panel_sell)
            else:
                sell_metrics = []
            day_card = {
                "date": str(d),
                "close": float(live) if valid_live else None,
                "changePct": change_pct,
                "conditions": day_conds,
                "isBuy": is_buy,
                "isSell": is_sell,
                "sellMetrics": sell_metrics,
                "signal": _day_signal_short(is_buy, is_sell),
                "signalClass": _day_signal_class(is_buy, is_sell),
            }
            # 回撤加码：从 D 日真实「回撤加码」condition detail 取真实倍数（>20% 起每多跌 10% 加 1 倍），
            # 仅 >1 时落 addonMult；小数建议倍数逻辑已整体移除。红利/美股无该行，不写字段。
            if get_addon_ladder(code) is not None:
                for c in day_conds:
                    if c.get("name") != "回撤加码":
                        continue
                    m = re.search(
                        r"当前\s*([0-9]+(?:\.[0-9]+)?)\s*倍",
                        str(c.get("detail") or ""),
                    )
                    if m:
                        try:
                            addon = float(m.group(1))
                            if addon > 1:
                                day_card["addonMult"] = addon
                        except (TypeError, ValueError):
                            pass
                    break
            per_date[str(d)] = day_card
        result[code] = per_date
    return result


def resolve_return_pct_by_code(amounts=None, rows=None) -> dict[str, float | None]:
    """解析各指数策略收益率，用于 HTML 下拉排序。"""
    if amounts and amounts.get("ranking_rows"):
        return {
            r["code"]: r.get("return_pct") for r in amounts["ranking_rows"]
        }
    if not rows:
        return {}
    out: dict[str, float | None] = {}
    for row in rows:
        if isinstance(row, dict):
            out[row["code"]] = row.get("return_pct")
        else:
            out[row.code] = row.return_pct
    return out


def sort_codes_by_return(
    codes: list[str], return_pct_by_code: dict[str, float | None] | None
) -> list[str]:
    """按策略收益率从高到低排序；无收益率的排在末尾。"""
    if not return_pct_by_code:
        return codes

    def sort_key(code: str):
        ret = return_pct_by_code.get(code)
        if ret is None:
            return (1, 0.0, code)
        return (0, -float(ret), code)

    return sorted(codes, key=sort_key)


def render_backtest_html(
    title: str,
    daily_tables: list[dict],
    *,
    start_date: str | None = None,
    end_date: str | None = None,
    subtitle: str = "",
    return_pct_by_code: dict[str, float | None] | None = None,
    daily_sections: list[dict] | None = None,
    inline_by_code: dict | None = None,
) -> str:
    """生成含交互折线图的自包含 HTML。"""
    if inline_by_code is None:
        if daily_sections:
            from export_advice_sqlite import build_inline_payload

            inline_by_code = build_inline_payload(sections=daily_sections).get(
                "basis", {}
            )
        else:
            inline_by_code = {}
    payload = build_chart_payload(daily_tables, inline_by_code=inline_by_code)
    if not payload:
        return (
            "<!DOCTYPE html><html lang='zh-CN'><head>"
            "<meta charset='UTF-8'><title>无数据</title>"
            f"<style>{_DAILY_ADVICE_CSS}</style></head>"
            "<body>"
            f"{render_daily_advice_block(daily_sections)}"
            "<p>无可用图表数据</p></body></html>"
        )

    codes = sort_codes_by_return(list(payload.keys()), return_pct_by_code)
    default_code = codes[0]
    all_dates = sorted(
        {d for s in payload.values() for d in s["dates"] if d}
    )
    today = date.today()
    default_filter_end = all_dates[-1] if all_dates else today.isoformat()
    default_filter_start = (
        default_filter_end[:4] + '-01-01'
        if all_dates else today.replace(month=1, day=1).isoformat()
    )

    data_json = json.dumps(payload, ensure_ascii=False)
    advice_by_date = build_advice_by_date(payload, inline_by_code)
    advice_by_date_json = json.dumps(advice_by_date, ensure_ascii=False).replace(
        "</", "<\\/"
    )
    from indicator_registry import STATS_TIPS

    stats_tips_json = json.dumps(STATS_TIPS, ensure_ascii=False).replace("</", "<\\/")
    advice_block = render_daily_advice_block(daily_sections)
    advice_engine_block = _render_advice_engine_block()
    indicator_engine_block = _render_indicator_engine_block()
    chart_canvas_js = (Path(__file__).parent / "web" / "chart_canvas.js").read_text(encoding="utf-8")
    page_title = title
    page_subtitle = subtitle or "买入标准：当前 config 阈值"
    options_html = "\n".join(
        f'<option value="{escape(c)}">{escape(payload[c]["name"])} ({escape(c)})</option>'
        for c in codes
    )
    cards_html = "\n".join(
        f'<div class="index-card" data-code="{escape(c)}" title="点击设为当前指数；勾选加入多指数对比">'
        f'<div class="idx-top"><input type="checkbox" class="idx-compare" data-code="{escape(c)}">'
        f'<span class="idx-name">{escape(payload[c]["name"])}</span></div>'
        f'<div class="idx-meta">{escape(c)} · 买点 0</div></div>'
        for c in codes
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{escape(page_title)}</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "PingFang SC",
        "Microsoft YaHei", sans-serif;
      margin: 0; padding: 16px 20px 32px; background: #f5f6f8; color: #1a1a1a;
    }}
    h1 {{ font-size: 1.35rem; margin: 0 0 4px; }}
    .meta {{ color: #666; font-size: 0.875rem; margin-bottom: 16px; }}
    .toolbar {{
      display: flex; flex-wrap: wrap; gap: 12px; align-items: center;
      background: #fff; padding: 12px 16px; border-radius: 8px;
      box-shadow: 0 1px 3px rgba(0,0,0,.08); margin-bottom: 16px;
    }}
    .toolbar label {{ font-size: 0.875rem; display: flex; align-items: center; gap: 6px; }}
    .toolbar input, .toolbar select {{
      padding: 6px 8px; border: 1px solid #ccc; border-radius: 4px; font-size: 0.875rem;
    }}
    .toolbar button {{
      padding: 6px 14px; border: none; border-radius: 4px; cursor: pointer; font-size: 0.875rem;
    }}
    #applyBtn {{ background: #1677ff; color: #fff; }}
    #resetBtn {{ background: #e8e8e8; color: #333; }}
    #chart {{ width: 100%; height: 520px; background: #fff; border-radius: 8px;
      box-shadow: 0 1px 3px rgba(0,0,0,.08); }}
    .stats-text {{ text-align: center; font-size: 0.8rem; color: #888; margin: 4px 0 0; }}
    .stats-sample {{ text-align: center; font-size: 0.72rem; color: #aaa; margin: 0 0 8px; }}
    .legend-hint {{ font-size: 0.8rem; color: #888; margin-top: 8px; }}
    .index-cards {{ display: flex; flex-wrap: nowrap; overflow: visible; gap: 8px; margin-bottom: 12px; }}
    .index-card {{ flex: 1 1 0; min-width: 0; background: #fff; border: 1px solid #e6e8eb;
      border-radius: 8px; padding: 8px 10px; box-shadow: 0 1px 3px rgba(0,0,0,.06);
      font-size: 0.82rem; cursor: pointer; }}
    .index-card.active {{ border-color: #1677ff; box-shadow: 0 0 0 1px #1677ff inset; }}
    .index-card .idx-top {{ display: flex; align-items: center; gap: 6px; }}
    .index-card .idx-compare {{ width: 15px; height: 15px; margin: 0; cursor: pointer;
      accent-color: #1677ff; flex: 0 0 auto; }}
    .index-card .idx-name {{ font-weight: 600; white-space: nowrap; overflow: hidden;
      text-overflow: ellipsis; }}
    .index-card .idx-meta {{ color: #888; font-size: 0.74rem; margin-top: 2px;
      white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
    .cards-hint {{ font-size: 0.78rem; color: #888; margin: 0 0 6px; }}
    .indicator-panel {{ display: flex; flex-wrap: wrap; align-items: center; gap: 8px;
      background: #fff; padding: 10px 14px; border-radius: 8px;
      box-shadow: 0 1px 3px rgba(0,0,0,.08); margin-bottom: 8px; }}
    .indicator-panel .ind-head {{ font-size: 0.85rem; font-weight: 600; color: #333;
      margin-right: 4px; }}
    .ind-item {{ display: inline-flex; align-items: center; gap: 5px; font-size: 0.8rem;
      color: #444; border: 1px solid #e6e8eb; border-radius: 6px; padding: 4px 8px;
      background: #fafbfc; white-space: nowrap; }}
    .ind-item.is-off {{ opacity: 0.55; }}
    .ind-item.is-info {{ border-style: dashed; background: #fff; color: #777; cursor: default; }}
    .ind-item .ind-info-tag {{ font-size: 0.7rem; color: #999; }}
    .ind-item .ind-name {{ max-width: 180px; overflow: hidden; text-overflow: ellipsis; }}
    .ind-item input[type=number] {{ width: 68px; padding: 3px 5px; border: 1px solid #ccc;
      border-radius: 4px; font-size: 0.8rem; }}
    .ind-item input[type=number]:invalid {{ border-color: #ff4d4f; }}
    #indicatorNotice {{ font-size: 0.78rem; color: #d46b08; margin: 0 0 8px; }}
    {_DAILY_ADVICE_CSS}
  </style>
</head>
<body>
  {advice_block}
  {advice_engine_block}
  {indicator_engine_block}
  <script>{chart_canvas_js}</script>
  <p class="cards-hint">勾选卡片复选框可同时对比多个指数（≥2 个自动合并归一化曲线）；点击卡片切换当前指数。</p>
  <div id="indexCards" class="index-cards">{cards_html}</div>
  <div id="indicatorPanel" class="indicator-panel"><span class="ind-head">买入门槛控制</span></div>
  <div id="indicatorSellPanel" class="indicator-panel sell-panel"><span class="ind-head">卖出门槛控制</span></div>
  <p id="indicatorNotice"></p>
  <div class="toolbar">
    <label>指数
      <select id="indexSelect">{options_html}</select>
    </label>
    <label>区间
      <select id="periodSelect">
        <option value="all">全量</option>
        <option value="ytd" selected>当年</option>
        <option value="1y">近一年</option>
        <option value="3y">近三年</option>
        <option value="5y">近五年</option>
        <option value="10y">近十年</option>
        <option value="custom">自定义</option>
      </select>
    </label>
    <label>起始 <input type="date" id="startDate" value="{escape(default_filter_start)}"></label>
    <label>结束 <input type="date" id="endDate" value="{escape(default_filter_end)}"></label>
    <button type="button" id="applyBtn">筛选</button>
    <button type="button" id="resetBtn">重置</button>
  </div>
  <div id="statsText" class="stats-text"></div>
  <div id="statsSample" class="stats-sample"></div>
  <div id="chart"></div>
  <p class="legend-hint">蓝线：收盘价；绿点：买入信号；空心绿圈：相对默认减少的买点；蓝点：新增的买点；红点：卖出信号（如有）。勾选多个指数卡片可合并归一化对比（含各指数买卖点，随指标调整实时更新）。横轴为日；滚轮缩放、按住拖拽平移，或使用日期筛选。</p>
  <script>
    const ALL_DATA = {data_json};
    const ADVICE_BY_DATE = {advice_by_date_json};
    const DEFAULT_CODE = {json.dumps(default_code)};
    const DEFAULT_START = {json.dumps(default_filter_start)};
    const DEFAULT_END = {json.dumps(default_filter_end)};
    const DEFAULT_GRANULARITY = 'day';
    const DEFAULT_PERIOD = 'ytd';
    const STATS_TIPS = {stats_tips_json};

    const chartEl = document.getElementById('chart');
    const chart = SelfChart.init(chartEl);
    const statsEl = document.getElementById('statsText');
    const statsSampleEl = document.getElementById('statsSample');
    const indexSelect = document.getElementById('indexSelect');
    const periodSelect = document.getElementById('periodSelect');
    const startInput = document.getElementById('startDate');
    const endInput = document.getElementById('endDate');
    const indicatorPanel = document.getElementById('indicatorPanel');
    const indicatorSellPanel = document.getElementById('indicatorSellPanel');
    const indicatorNotice = document.getElementById('indicatorNotice');
    const indexCardsEl = document.getElementById('indexCards');
    const INDICATOR_STATE = {{}};
    const SELL_INDICATOR_STATE = {{}};
    const COMPARE_SELECTED = new Set([DEFAULT_CODE]);
    const COMPARE_COLORS = ['#1677ff', '#fa8c16', '#52c41a', '#9254de', '#eb2f96', '#13c2c2', '#fadb14'];
    let LAST_DIFF = {{ removed: [], added: [], mismatch: false }};
    let LAST_SELL_CRITERIA = {{}};

    indexSelect.value = DEFAULT_CODE;
    periodSelect.value = DEFAULT_PERIOD;

    function getOverrideMap(code) {{
      if (!INDICATOR_STATE[code]) INDICATOR_STATE[code] = {{}};
      return INDICATOR_STATE[code];
    }}
    window.getIndicatorOverrides = getOverrideMap;
    function getSellOverrideMap(code) {{
      if (!SELL_INDICATOR_STATE[code]) SELL_INDICATOR_STATE[code] = {{}};
      return SELL_INDICATOR_STATE[code];
    }}
    window.getSellIndicatorOverrides = getSellOverrideMap;

    function baseBuyAmount(series) {{
      if (!series || !Array.isArray(series.buy_amounts)) return 0;
      for (let i = 0; i < series.buy_amounts.length; i++) {{
        if (series.buy_amounts[i] > 0) return series.buy_amounts[i];
      }}
      return 0;
    }}

    function buildIndicatorControls() {{
      const code = indexSelect.value;
      const series = ALL_DATA[code];
      if (!series || !indicatorPanel) return;
      const inlineBasis = (window.__ADVICE_INLINE__ && window.__ADVICE_INLINE__.basis) || {{}};
      const basisCard = inlineBasis[code];
      let defs = {{}};
      if (window.IndicatorEngine) {{
        defs = basisCard && Array.isArray(basisCard.panelIndicators)
          ? IndicatorEngine.collectIndicatorDefs(
              Object.assign({{}}, series, {{ indicators: basisCard.panelIndicators }}))
          : IndicatorEngine.collectIndicatorDefs(series);
      }}
      // 买入门槛控制面板不展示「回撤加码」；建议条件卡与倍投逻辑不受影响。
      delete defs['回撤加码'];
      // 两个美股的只读「买入上限」不进入本面板；趋势熔断联动、建议卡片与原始数据不受影响。
      if ((code === 'NDX' || code === 'SPX')
          && defs['买入上限'] && defs['买入上限'].role === 'info') {{
        delete defs['买入上限'];
      }}
      const ov = getOverrideMap(code);
      indicatorPanel.innerHTML = '<span class="ind-head">买入门槛控制 · '
        + escapeHtml(series.name || code) + '</span>';
      const names = Object.keys(defs);
      if (!names.length) {{
        indicatorPanel.innerHTML += '<span class="ind-item">该指数暂无可调买门</span>';
        return;
      }}
      for (const name of names) {{
        const d = defs[name];
        if (d.role === 'info') {{
          const info = document.createElement('span');
          info.className = 'ind-item is-info';
          // 只读项不重复展示会随盘中价重算的 detail，避免悬浮文案与卡片实时读数不一致。
          let title = d.tip ? d.tip.replace(/[。；; ]+$/, '') + '；' : '';
          title += '仅展示，不参与买入判定';
          if (d.degraded) title += '；指标口径未识别，已降级为只读';
          info.title = title;
          info.innerHTML = '<span class="ind-name">' + escapeHtml(name) + '</span>'
            + '<span class="ind-info-tag">仅展示</span>';
          indicatorPanel.appendChild(info);
          continue;
        }}
        const cur = ov[name] || {{}};
        const enabled = cur.enabled !== false;
        if (d.role === 'toggle') {{
          const tLabel = document.createElement('label');
          tLabel.className = 'ind-item' + (enabled ? '' : ' is-off');
          tLabel.title = name + '（默认 ' + (d.hint || '开启') + '）';
          tLabel.innerHTML = '<input type="checkbox" class="ind-toggle">'
            + '<span class="ind-name">' + escapeHtml(name) + '</span>'
            + '<span class="ind-op">' + escapeHtml(d.op || '') + '</span>'
            + '<span class="ind-info-tag">' + escapeHtml(d.hint || '开关') + '</span>';
          const tToggle = tLabel.querySelector('.ind-toggle');
          tToggle.checked = enabled;
          tToggle.addEventListener('change', () => {{
            if (!ov[name]) ov[name] = {{}};
            ov[name].enabled = tToggle.checked;
            tLabel.classList.toggle('is-off', !tToggle.checked);
            render();
            if (window.AdviceEngine && typeof AdviceEngine.refreshCard === 'function') AdviceEngine.refreshCard();
          }});
          indicatorPanel.appendChild(tLabel);
          continue;
        }}
        const th = cur.threshold != null ? cur.threshold : d.threshold;
        const label = document.createElement('label');
        label.className = 'ind-item' + (enabled ? '' : ' is-off');
        label.title = name + '（默认 ' + (d.hint
          || ((d.op === '≥' ? '需≥' : '需≤') + d.threshold + (d.unit || ''))) + '）';
        label.innerHTML = '<input type="checkbox" class="ind-toggle">'
          + '<span class="ind-name">' + escapeHtml(name) + '</span>'
          + '<span class="ind-op">' + escapeHtml(d.op || '≤') + '</span>'
          + '<input type="number" class="ind-th" step="any" required>'
          + '<span class="ind-unit">' + escapeHtml(d.unit || '') + '</span>';
        const toggle = label.querySelector('.ind-toggle');
        const input = label.querySelector('.ind-th');
        toggle.checked = enabled;
        input.value = th;
        toggle.addEventListener('change', () => {{
          if (!ov[name]) ov[name] = {{}};
          ov[name].enabled = toggle.checked;
          label.classList.toggle('is-off', !toggle.checked);
          render();
          if (window.AdviceEngine && typeof AdviceEngine.refreshCard === 'function') AdviceEngine.refreshCard();
        }});
        input.addEventListener('input', () => {{
          if (input.value === '' || !input.checkValidity()) return; // 非法阈值不触发重算
          const v = Number(input.value);
          if (!isFinite(v)) return;
          if (!ov[name]) ov[name] = {{}};
          ov[name].threshold = Math.abs(v - d.threshold) < 1e-9 ? null : v;
          render();
          if (window.AdviceEngine && typeof AdviceEngine.refreshCard === 'function') AdviceEngine.refreshCard();
        }});
        indicatorPanel.appendChild(label);
      }}
    }}

    function buildSellIndicatorControls() {{
      const code = indexSelect.value;
      const series = ALL_DATA[code];
      if (!series || !indicatorSellPanel) return;
      const inlineBasis = (window.__ADVICE_INLINE__ && window.__ADVICE_INLINE__.basis) || {{}};
      const basisCard = inlineBasis[code];
      if (basisCard && Array.isArray(basisCard.panelSellIndicators)) {{
        series.sell_indicators = basisCard.panelSellIndicators;
      }}
      let defs = {{}};
      if (window.IndicatorEngine) {{
        defs = basisCard && Array.isArray(basisCard.panelSellIndicators)
          ? IndicatorEngine.collectSellIndicatorDefs(
              Object.assign({{}}, series, {{ sell_indicators: basisCard.panelSellIndicators }}))
          : IndicatorEngine.collectSellIndicatorDefs(series);
      }}
      const ov = getSellOverrideMap(code);
      indicatorSellPanel.innerHTML = '<span class="ind-head">卖出门槛控制 · '
        + escapeHtml(series.name || code) + '</span>';
      const names = Object.keys(defs);
      if (!names.length) {{
        indicatorSellPanel.style.display = 'none';
        return;
      }}
      indicatorSellPanel.style.display = '';
      for (const name of names) {{
        const d = defs[name];
        const cur = ov[name] || ov[d.cfgKey] || {{}};
        const enabled = cur.enabled !== false;
        if (d.role === 'info' || d.role === 'toggle') {{
          continue;
        }}
        const th = cur.threshold != null ? cur.threshold : d.threshold;
        const label = document.createElement('label');
        label.className = 'ind-item' + (enabled ? '' : ' is-off');
        label.title = name + '（默认 ' + (d.hint
          || ((d.op || '≥') + d.threshold + (d.unit || ''))) + '）';
        label.innerHTML = '<input type="checkbox" class="ind-toggle">'
          + '<span class="ind-name">' + escapeHtml(name) + '</span>'
          + '<span class="ind-op">' + escapeHtml(d.op || '≥') + '</span>'
          + '<input type="number" class="ind-th" step="any" required>'
          + '<span class="ind-unit">' + escapeHtml(d.unit || '') + '</span>';
        const toggle = label.querySelector('.ind-toggle');
        const input = label.querySelector('.ind-th');
        toggle.checked = enabled;
        input.value = th;
        toggle.addEventListener('change', () => {{
          if (!ov[name]) ov[name] = {{}};
          ov[name].enabled = toggle.checked;
          label.classList.toggle('is-off', !toggle.checked);
          render();
          if (window.AdviceEngine && typeof AdviceEngine.refreshCard === 'function') AdviceEngine.refreshCard();
        }});
        input.addEventListener('input', () => {{
          if (input.value === '' || !input.checkValidity()) return;
          const v = Number(input.value);
          if (!isFinite(v)) return;
          if (!ov[name]) ov[name] = {{}};
          ov[name].threshold = Math.abs(v - d.threshold) < 1e-9 ? null : v;
          render();
          if (window.AdviceEngine && typeof AdviceEngine.refreshCard === 'function') AdviceEngine.refreshCard();
        }});
        indicatorSellPanel.appendChild(label);
      }}
    }}

    function collectBuyBrief(conditions) {{
      const gates = (conditions || []).filter((c) => !c.aux);
      if (!gates.length) return '';
      return gates.map((c) => (c.passed ? '✓' : '✗') + ' ' + (c.name || '')).join(' · ');
    }}

    function collectSellBrief(items) {{
      const rows = items || [];
      if (!rows.length) return '';
      return rows.map((c) => (c.passed ? '✓' : '✗') + ' ' + (c.name || '')).join(' · ');
    }}

    function mapSellConditions(base, series, sellOv) {{
      const list = (base && base.sellConditions) || [];
      if (!list.length) return [];
      const engine = window.IndicatorEngine;
      const mapped = list.map((c) => {{
        const row = Object.assign({{}}, c);
        if (engine && series && typeof engine.formatSellConditionDetail === 'function') {{
          row.detail = engine.formatSellConditionDetail(c.detail, series, sellOv);
        }}
        return row;
      }});
      if (typeof AdviceEngine !== 'undefined' && AdviceEngine.projectSellDisplayRows) {{
        return AdviceEngine.projectSellDisplayRows(mapped, base.panelSellIndicators);
      }}
      return mapped;
    }}

    function syncIndexCards() {{
      if (!indexCardsEl) return;
      const main = indexSelect.value;
      indexCardsEl.querySelectorAll('.index-card').forEach((card) => {{
        const c = card.dataset.code;
        card.classList.toggle('active', c === main);
        const cb = card.querySelector('.idx-compare');
        if (cb) cb.checked = COMPARE_SELECTED.has(c);
        const s = ALL_DATA[c];
        const buys = s && Array.isArray(s.buys) ? s.buys.filter(Boolean).length : 0;
        const meta = card.querySelector('.idx-meta');
        if (meta) meta.textContent = c + ' · 买点 ' + buys;
      }});
    }}

    function buildCompareChart(start, end) {{
      const codes = Array.from(COMPARE_SELECTED).filter((c) => ALL_DATA[c]);
      if (codes.length < 2) return null;
      const entries = codes.map((c, ci) => {{
        const s = ALL_DATA[c];
        const rec = window.IndicatorEngine
          ? IndicatorEngine.recomputeBuys(s, getOverrideMap(c))
          : {{ buys: s.buys, sells: s.sells }};
        const buys = rec.buys || [];
        const sells = window.IndicatorEngine
          ? IndicatorEngine.recomputeSells(s, buys, getSellOverrideMap(c))
          : (s.sells || []);
        return {{
          code: c,
          name: ALL_DATA[c].name || c,
          color: COMPARE_COLORS[ci % COMPARE_COLORS.length],
          dates: s.dates,
          closes: s.closes,
          buys: buys,
          sells: sells,
          removed: s.dates.map((d, i) => !!(s.buys && s.buys[i] && !buys[i])),
          added: s.dates.map((d, i) => !!(!(s.buys && s.buys[i]) && buys[i])),
        }};
      }});
      const aligned = window.IndicatorEngine && IndicatorEngine.normalizeCompareSeries
        ? IndicatorEngine.normalizeCompareSeries(entries, start, end) : null;
      if (!aligned || aligned.series.length < 2 || aligned.labels.length < 2) return null;
      const labels = aligned.labels;
      const series = aligned.series;
      return {{
        title: '多指数归一化对比（各指数起点=100）· 最长历史 ' + labels.length + ' 天',
        labels: labels,
        closes: series[0].values,
        ma200: labels.map(() => null),
        buys: [], sells: [],
        buyPoints: [], sellPoints: [], removedPoints: [], addedPoints: [],
        compareSeries: series,
        tipLines: function (date) {{
          const lines = ['日期  ' + date];
          const idx = labels.indexOf(date);
          for (const s of series) {{
            const v = s.values[idx], r = s.raw[idx];
            const mark = [];
            if (s.buys[idx]) mark.push('买入');
            if (s.sells[idx]) mark.push('卖出');
            if (s.removed[idx]) mark.push('减少的买点');
            if (s.added[idx]) mark.push('新增买点');
            lines.push(s.name + ' (' + s.code + ')  归一化 '
              + (v != null ? v.toFixed(1) : '—')
              + ' · 收盘 ' + (r != null ? Number(r).toLocaleString('zh-CN') : '—')
              + (mark.length ? ' · ' + mark.join('/') : ''));
          }}
          return lines;
        }},
      }};
    }}

    const GRANULARITY_LABELS = {{ year: '年', month: '月', day: '日' }};
    const PERIOD_LABELS = {{
      all: '全量',
      ytd: '当年',
      '1y': '近一年',
      '3y': '近三年',
      '5y': '近五年',
      '10y': '近十年',
      custom: '自定义',
    }};

    function getSeriesStartDate(series) {{
      const dates = series.dates;
      return dates.length ? dates[0] : DEFAULT_START;
    }}

    function getSeriesEndDate(series) {{
      const dates = series.dates;
      return dates.length ? dates[dates.length - 1] : DEFAULT_END;
    }}

    function shiftYears(dateStr, years) {{
      const parts = dateStr.split('-').map(Number);
      const d = new Date(parts[0], parts[1] - 1, parts[2]);
      d.setFullYear(d.getFullYear() - years);
      const y = d.getFullYear();
      const m = String(d.getMonth() + 1).padStart(2, '0');
      const day = String(d.getDate()).padStart(2, '0');
      return y + '-' + m + '-' + day;
    }}

    function applyPeriod(period, series) {{
      const end = getSeriesEndDate(series);
      let start = end;
      if (period === 'ytd') {{
        start = end.slice(0, 4) + '-01-01';
      }} else if (period === '1y') {{
        start = shiftYears(end, 1);
      }} else if (period === '3y') {{
        start = shiftYears(end, 3);
      }} else if (period === '5y') {{
        start = shiftYears(end, 5);
      }} else if (period === '10y') {{
        start = shiftYears(end, 10);
      }} else if (period === 'all') {{
        start = getSeriesStartDate(series);
      }} else {{
        return;
      }}
      startInput.value = start;
      endInput.value = end;
    }}

    function expectedRange(period, series) {{
      const end = getSeriesEndDate(series);
      let start = end;
      if (period === 'ytd') start = end.slice(0, 4) + '-01-01';
      else if (period === '1y') start = shiftYears(end, 1);
      else if (period === '3y') start = shiftYears(end, 3);
      else if (period === '5y') start = shiftYears(end, 5);
      else if (period === '10y') start = shiftYears(end, 10);
      else if (period === 'all') start = getSeriesStartDate(series);
      return {{ start, end }};
    }}

    function detectPeriod(start, end, series) {{
      for (const key of ['all', 'ytd', '1y', '3y', '5y', '10y']) {{
        const exp = expectedRange(key, series);
        if (start === exp.start && end === exp.end) return key;
      }}
      return 'custom';
    }}

    function periodLabel(period) {{
      return PERIOD_LABELS[period] || '自定义';
    }}

    function describeRange(start, end, period) {{
      if (period && period !== 'custom') {{
        return periodLabel(period) + '（' + start + ' 至 ' + end + '）';
      }}
      return start + ' 至 ' + end;
    }}

    function filterSeries(series, start, end) {{
      const out = {{ dates: [], closes: [], buys: [], sells: [], buy_amounts: [], valuation_closes: [], ma200: [] }};
      const hasVal = Array.isArray(series.valuation_closes) && series.valuation_closes.length === series.dates.length;
      for (let i = 0; i < series.dates.length; i++) {{
        const d = series.dates[i];
        if (start && d < start) continue;
        if (end && d > end) continue;
        const c = series.closes[i];
        out.dates.push(d);
        out.closes.push(c);
        out.buys.push(!!series.buys[i]);
        out.sells.push(!!series.sells[i]);
        out.buy_amounts.push(series.buy_amounts ? (series.buy_amounts[i] || 0) : 0);
        out.valuation_closes.push(hasVal ? series.valuation_closes[i] : null);
        const m = series.ma200 ? series.ma200[i] : null;
        out.ma200.push(m == null ? null : m);
      }}
      return out;
    }}

    function formatSignedMoney(value) {{
      if (value == null || Number.isNaN(value)) return '—';
      const sign = value >= 0 ? '+' : '';
      return sign + Math.round(value).toLocaleString('zh-CN') + ' 元';
    }}

    function formatPct(value) {{
      if (value == null || Number.isNaN(value)) return '—';
      const sign = value >= 0 ? '+' : '';
      return sign + value.toFixed(1) + '%';
    }}

    const RISK_FREE_RATE = 0.024;
    const TRADING_DAYS = 252;

    function simulateTradeStats(filtered) {{
      // 仅保留收盘价有效的交易日，建立平行数组；后续收益按交易日推进
      // 实际交易估值用 valuation_closes（红利指数为 total_return_close）；缺失时回退 closes
      const hasValuation = Array.isArray(filtered.valuation_closes)
        && filtered.valuation_closes.length === filtered.closes.length;
      const vIdx = [], vClose = [], vBuy = [], vAmt = [], vSell = [];
      for (let i = 0; i < filtered.dates.length; i++) {{
        const c = filtered.closes[i];
        if (c == null || !(c > 0)) continue;
        const valRaw = hasValuation ? filtered.valuation_closes[i] : null;
        const val = (valRaw != null && valRaw > 0) ? valRaw : c;
        vIdx.push(i);
        vClose.push(val);
        vBuy.push(!!filtered.buys[i]);
        vAmt.push(filtered.buys[i] ? (filtered.buy_amounts[i] || 0) : 0);
        vSell.push(!!filtered.sells[i]);
      }}
      const sampleDays = vClose.length;
      const buyCount = vBuy.filter(Boolean).length;

      let units = 0, cash = 0, totalBought = 0, totalUnitsBought = 0;
      let costBasis = 0, maxFloatLoss = 0;
      const navs = [], flows = [], flowDates = [], holdings = [];
      let lastClose = null, lastDate = null;
      for (let k = 0; k < vClose.length; k++) {{
        const c = vClose[k];
        lastClose = c;
        lastDate = filtered.dates[vIdx[k]];
        let cf = 0;
        if (vBuy[k]) {{
          const amt = vAmt[k];
          if (amt > 0) {{
            units += amt / c;
            totalUnitsBought += amt / c;
            totalBought += amt;
            costBasis += amt;
            cf = amt;
          }}
        }}
        if (vSell[k] && units > 0) {{ cash += units * c; units = 0; costBasis = 0; }}
        navs.push(cash + units * c);
        holdings.push(units * c);
        const floatLoss = costBasis - units * c;
        if (floatLoss > maxFloatLoss) maxFloatLoss = floatLoss;
        flows.push(cf);
        flowDates.push(lastDate);
      }}

      const result = {{
        sampleDays, buyCount,
        returnPct: null, annualizedPct: null, xirrPct: null, sharpe: null,
        maxDrawdownPct: null, calmar: null, ulcerIndex: null,
        avgCost: null, avgCostDiscountPct: null,
        navMultiple: null, capitalUtilPct: null, maxFloatLoss: null,
        buyAmountTotal: null, totalProfit: null,
        marginalReturn6m: null, marginalReturn12m: null, marginalValidCount: 0,
        drawdownDays: null, drawdownUnrecovered: false, drawdownDaysToEnd: 0,
      }};

      // 绝对收益净值 = 期末市值 ÷ 累计投入（基金式净值倍数）
      if (totalBought > 0) result.navMultiple = (cash + units * lastClose) / totalBought;
      // 资金使用率 = 平均持仓市值 ÷ 累计投入；持仓市值排除已兑现的现金，仅 units*close
      if (totalBought > 0 && holdings.length) {{
        let holdSum = 0;
        for (const h of holdings) holdSum += h;
        result.capitalUtilPct = holdSum / holdings.length / totalBought * 100;
      }}
      // 最大浮亏金额 = 持仓期最大(成本 − 市值)，正值幅度，按真实买入金额（含双创倍投）
      result.maxFloatLoss = maxFloatLoss;

      const tradingDays = navs.length;
      if (totalBought > 0) result.buyAmountTotal = totalBought;
      if (lastClose != null && totalBought > 0) {{
        const terminal = cash + units * lastClose;
        result.totalProfit = terminal - totalBought;
        result.returnPct = (terminal - totalBought) / totalBought * 100;
        if (tradingDays > 0) {{
          const mult = 1 + result.returnPct / 100;
          if (mult > 0) result.annualizedPct = (Math.pow(mult, TRADING_DAYS / tradingDays) - 1) * 100;
        }}
        const amounts = [];
        const dates = [];
        for (let i = 0; i < flowDates.length; i++) {{
          if (flows[i] > 0) {{ amounts.push(-flows[i]); dates.push(flowDates[i]); }}
        }}
        if (terminal > 0) {{ amounts.push(terminal); dates.push(lastDate); }}
        result.xirrPct = computeXirrPct(amounts, dates);
        const returns = [];
        // 单位化净值：逐日剔除注资/提现，避免注资被当成收益抬高峰值。
        const unitNavs = [1];
        for (let i = 1; i < navs.length; i++) {{
          const prev = navs[i - 1];
          const r = prev > 0 ? (navs[i] - flows[i] - prev) / prev : 0;
          unitNavs.push(unitNavs[i - 1] * (1 + r));
          if (prev > 0) returns.push(r);
        }}
        result.sharpe = computeSharpe(returns);
        let peak = -Infinity, peakIdx = -1;
        let mdd = 0, mddPeakIdx = -1, mddTroughIdx = -1;
        for (let k = 0; k < unitNavs.length; k++) {{
          const nav = unitNavs[k];
          if (nav > peak) {{ peak = nav; peakIdx = k; }}
          if (peak > 0) {{
            const dd = (nav - peak) / peak;
            if (dd < mdd) {{ mdd = dd; mddPeakIdx = peakIdx; mddTroughIdx = k; }}
          }}
        }}
        result.maxDrawdownPct = mdd * 100;
        // Ulcer 指数：单位化净值逐点回撤的均方根（与 Python compute_trade_path_risk_metrics 同口径）
        let ddSqSum = 0, uPeak = -Infinity, ddCount = 0;
        for (let k = 0; k < unitNavs.length; k++) {{
          const nav = unitNavs[k];
          if (nav > uPeak) uPeak = nav;
          if (uPeak > 0) {{
            const dd = (nav - uPeak) / uPeak;
            ddSqSum += dd * dd;
            ddCount++;
          }}
        }}
        result.ulcerIndex = ddCount ? Math.sqrt(ddSqSum / ddCount) * 100 : null;
        if (result.annualizedPct != null && Math.abs(result.maxDrawdownPct) > 0) {{
          result.calmar = result.annualizedPct / Math.abs(result.maxDrawdownPct);
        }}
        if (mddPeakIdx >= 0 && mddTroughIdx >= 0) {{
          const peakVal = unitNavs[mddPeakIdx];
          let recoverIdx = -1;
          for (let k = mddTroughIdx + 1; k < unitNavs.length; k++) {{
            if (unitNavs[k] >= peakVal) {{ recoverIdx = k; break; }}
          }}
          if (recoverIdx >= 0) result.drawdownDays = recoverIdx - mddPeakIdx;
          else {{ result.drawdownUnrecovered = true; result.drawdownDaysToEnd = unitNavs.length - 1 - mddPeakIdx; }}
        }}
      }}

      // 平均持仓成本折价率 =(区间均价 - 平均持仓成本)/区间均价
      if (vClose.length && totalUnitsBought > 0) {{
        let sum = 0;
        for (const c of vClose) sum += c;
        const marketAvg = sum / vClose.length;
        const avgCost = totalBought / totalUnitsBought;
        result.avgCost = avgCost;
        if (marketAvg > 0) result.avgCostDiscountPct = (marketAvg - avgCost) / marketAvg * 100;
      }}

      const H6 = Math.round(TRADING_DAYS / 2);
      const H12 = TRADING_DAYS;
      function fwdReturn(j, h) {{
        if (j + h >= vClose.length) return null;
        const base = vClose[j];
        if (!(base > 0)) return null;
        return (vClose[j + h] - base) / base * 100;
      }}

      // 加码资金边际收益率：金额 > 正买入中位数视为加码，forward 收益均值之差
      const posAmts = vAmt.filter(a => a > 0).slice().sort((a, b) => a - b);
      let baseline = null;
      if (posAmts.length) {{
        const mid = Math.floor(posAmts.length / 2);
        baseline = posAmts.length % 2 ? posAmts[mid] : (posAmts[mid - 1] + posAmts[mid]) / 2;
      }}
      const addSums = {{ h6: 0, h12: 0 }}, addCnt = {{ h6: 0, h12: 0 }};
      const normSums = {{ h6: 0, h12: 0 }}, normCnt = {{ h6: 0, h12: 0 }};
      if (baseline != null) {{
        for (let k = 0; k < vClose.length; k++) {{
          if (!vBuy[k] || !(vAmt[k] > 0)) continue;
          const isAdd = vAmt[k] > baseline;
          const sums = isAdd ? addSums : normSums;
          const cnts = isAdd ? addCnt : normCnt;
          const r6 = fwdReturn(k, H6);
          const r12 = fwdReturn(k, H12);
          if (r6 != null) {{ sums.h6 += r6; cnts.h6++; }}
          if (r12 != null) {{ sums.h12 += r12; cnts.h12++; }}
        }}
      }}
      if (addCnt.h6 && normCnt.h6) result.marginalReturn6m = addSums.h6 / addCnt.h6 - normSums.h6 / normCnt.h6;
      if (addCnt.h12 && normCnt.h12) result.marginalReturn12m = addSums.h12 / addCnt.h12 - normSums.h12 / normCnt.h12;
      result.marginalValidCount = addCnt.h6 + normCnt.h6;

      return result;
    }}

    function computeXirrPct(amounts, dates) {{
      if (amounts.length < 2 || amounts.length !== dates.length) return null;
      let hasPos = false;
      let hasNeg = false;
      for (const a of amounts) {{ if (a > 0) hasPos = true; if (a < 0) hasNeg = true; }}
      if (!hasPos || !hasNeg) return null;
      const t0 = new Date(dates[0]).getTime();
      const years = dates.map(d => (new Date(d).getTime() - t0) / (365.25 * 24 * 3600 * 1000));
      function npv(rate) {{
        if (rate <= -1) return Infinity;
        let s = 0;
        for (let i = 0; i < amounts.length; i++) s += amounts[i] / Math.pow(1 + rate, years[i]);
        return s;
      }}
      let lo = -0.999;
      let hi = 10.0;
      let fLo = npv(lo);
      let fHi = npv(hi);
      if (!isFinite(fLo) || !isFinite(fHi) || fLo * fHi > 0) return null;
      for (let k = 0; k < 80; k++) {{
        const mid = (lo + hi) / 2;
        const fMid = npv(mid);
        if (Math.abs(fMid) < 1e-8) return mid * 100;
        if (fLo * fMid < 0) {{ hi = mid; fHi = fMid; }}
        else {{ lo = mid; fLo = fMid; }}
      }}
      return ((lo + hi) / 2) * 100;
    }}

    function computeSharpe(returns) {{
      if (returns.length < 20) return null;
      const rfDaily = Math.pow(1 + RISK_FREE_RATE, 1 / TRADING_DAYS) - 1;
      let sum = 0;
      for (const r of returns) sum += r - rfDaily;
      const mean = sum / returns.length;
      let varSum = 0;
      for (const r of returns) {{ const d = r - rfDaily - mean; varSum += d * d; }}
      const std = Math.sqrt(varSum / (returns.length - 1));
      if (!(std > 0) || !isFinite(std)) return null;
      return mean / std * Math.sqrt(TRADING_DAYS);
    }}

    function formatRatio(value) {{
      if (value == null || Number.isNaN(value) || !isFinite(value)) return '—';
      return value.toFixed(2);
    }}

    function statMetricHtml(label, valueText) {{
      const tip = STATS_TIPS[label];
      const tipHtml = tip
        ? `<span class="cond-info" data-tip="${{escapeHtml(tip)}}">ⓘ</span> `
        : '';
      return `${{escapeHtml(label)}} ${{tipHtml}}${{escapeHtml(valueText)}}`;
    }}

    function buildStatsHtml(stats) {{
      const avgCostVal = stats.avgCost != null && Number.isFinite(stats.avgCost)
        ? Math.round(stats.avgCost).toLocaleString('zh-CN') + ' 点' : '—';
      const ddDurVal = stats.drawdownUnrecovered
        ? '未收复（至样本末' + stats.drawdownDaysToEnd + '交易日）'
        : (stats.drawdownDays != null ? stats.drawdownDays + '交易日' : '—');
      const maxLossVal = stats.maxFloatLoss != null && Number.isFinite(stats.maxFloatLoss)
        ? '-' + Math.round(stats.maxFloatLoss).toLocaleString('zh-CN') + ' 元' : '—';
      const buyAmtVal = stats.buyAmountTotal != null && Number.isFinite(stats.buyAmountTotal)
        ? Math.round(stats.buyAmountTotal).toLocaleString('zh-CN') + ' 元' : '—';
      const profitVal = stats.totalProfit != null && Number.isFinite(stats.totalProfit)
        ? formatSignedMoney(stats.totalProfit) : '—';
      const segs = [
        statMetricHtml('XIRR', formatPct(stats.xirrPct)),
        statMetricHtml('买入金额', buyAmtVal),
        statMetricHtml('总收益', profitVal),
        statMetricHtml('持仓成本均价', avgCostVal),
        statMetricHtml('持仓成本折价率', formatPct(stats.avgCostDiscountPct)),
        statMetricHtml('最大回撤', formatPct(stats.maxDrawdownPct)),
        statMetricHtml('回撤持续', ddDurVal),
        statMetricHtml('最大浮亏', maxLossVal),
      ];
      return segs.join('<span class="stat-sep"> · </span>');
    }}

    function buildSampleHtml(stats) {{
      return statMetricHtml('样本', stats.sampleDays + '日')
        + '<span class="stat-sep"> · </span>'
        + statMetricHtml('买入', stats.buyCount + '次');
    }}

    function periodKey(dateStr, granularity) {{
      const parts = dateStr.split('-');
      if (granularity === 'year') return parts[0];
      if (granularity === 'month') return parts[0] + '-' + parts[1];
      return dateStr;
    }}

    function formatPeriodLabel(key, granularity) {{
      if (granularity === 'year') return key + '年';
      if (granularity === 'month') {{
        const [y, m] = key.split('-');
        return y + '年' + parseInt(m, 10) + '月';
      }}
      return key;
    }}

    function aggregateSeries(filtered, granularity) {{
      if (granularity === 'day') {{
        const labels = [];
        const closes = [];
        const ma200 = [];
        const buyPoints = [];
        const sellPoints = [];
        let buyCount = 0;
        let sellCount = 0;
        let buyAmountTotal = 0;
        for (let i = 0; i < filtered.dates.length; i++) {{
          const d = filtered.dates[i];
          const c = filtered.closes[i];
          labels.push(d);
          closes.push(c);
          const m = filtered.ma200 ? filtered.ma200[i] : null;
          ma200.push(m == null ? null : m);
          if (filtered.buys[i] && c != null) {{
            buyPoints.push([d, c]);
            buyCount += 1;
            buyAmountTotal += filtered.buy_amounts[i] || 0;
          }}
          if (filtered.sells[i] && c != null) {{
            sellPoints.push([d, c]);
            sellCount += 1;
          }}
        }}
        return {{
          labels,
          closes,
          ma200,
          buyPoints,
          sellPoints,
          buyCount,
          sellCount,
          buyAmountTotal,
          unit: '日',
        }};
      }}

      const order = [];
      const bucketMap = {{}};
      for (let i = 0; i < filtered.dates.length; i++) {{
        const c = filtered.closes[i];
        if (c == null) continue;
        const key = periodKey(filtered.dates[i], granularity);
        if (!bucketMap[key]) {{
          bucketMap[key] = {{
            close: c,
            ma200: filtered.ma200 ? filtered.ma200[i] : null,
            hasBuy: false,
            hasSell: false,
            buyDays: 0,
            sellDays: 0,
            buyAmount: 0,
          }};
          order.push(key);
        }} else {{
          bucketMap[key].close = c;
          bucketMap[key].ma200 = filtered.ma200 ? filtered.ma200[i] : null;
        }}
        if (filtered.buys[i]) {{
          bucketMap[key].hasBuy = true;
          bucketMap[key].buyDays += 1;
          bucketMap[key].buyAmount += filtered.buy_amounts[i] || 0;
        }}
        if (filtered.sells[i]) {{
          bucketMap[key].hasSell = true;
          bucketMap[key].sellDays += 1;
        }}
      }}

      const labels = order.map(k => formatPeriodLabel(k, granularity));
      const closes = order.map(k => bucketMap[k].close);
      const ma200 = order.map(k => {{
        const m = bucketMap[k].ma200;
        return m == null ? null : m;
      }});
      const buyPoints = [];
      const sellPoints = [];
      let buyCount = 0;
      let sellCount = 0;
      let buyAmountTotal = 0;
      order.forEach((key, idx) => {{
        const b = bucketMap[key];
        const label = labels[idx];
        const close = b.close;
        buyCount += b.buyDays;
        sellCount += b.sellDays;
        buyAmountTotal += b.buyAmount;
        if (b.hasBuy) buyPoints.push([label, close]);
        if (b.hasSell) sellPoints.push([label, close]);
      }});

      return {{
        labels,
        closes,
        ma200,
        buyPoints,
        sellPoints,
        buyCount,
        sellCount,
        buyAmountTotal,
        unit: GRANULARITY_LABELS[granularity],
      }};
    }}

    var chartDaySelection = null;

    function clearChartDaySelection() {{
      chartDaySelection = null;
    }}

    function isChartDaySelected() {{
      return !!(chartDaySelection
        && chartDaySelection.code === indexSelect.value
        && chartDaySelection.date);
    }}

    function sellRowsForDay(code, date, card) {{
      var live = LAST_SELL_CRITERIA && date ? LAST_SELL_CRITERIA[date] : null;
      if (live && live.length) return live;
      return card.sellMetrics || [];
    }}

    function buildHistoricalAdviceCard(code, date) {{
      var byCode = ADVICE_BY_DATE[code];
      var card = byCode && date ? byCode[date] : null;
      var series = ALL_DATA[code];
      if (!card || !series) return null;
      var liveSellRows = LAST_SELL_CRITERIA && date ? LAST_SELL_CRITERIA[date] : null;
      var isSellCard = card.isSell || !!(liveSellRows && liveSellRows.length);
      var conds = isSellCard
        ? sellRowsForDay(code, date, card).slice()
        : (card.conditions || []).slice();
      var closeVal = card.close;
      if (closeVal == null && typeof date === 'string') {{
        var idx = series.dates.indexOf(date);
        if (idx >= 0 && series.closes[idx] != null) closeVal = series.closes[idx];
      }}
      return {{
        code: code,
        title: (series.name || code) + ' · ' + date,
        signal: card.isSell
          ? (card.signal || '卖出')
          : (isSellCard ? '卖出' : (card.signal || (card.isBuy ? '买入' : '观望'))),
        signalClass: card.isSell
          ? (card.signalClass || 'sig-sell')
          : (isSellCard ? 'sig-sell' : (card.signalClass || 'sig-hold')),
        conditions: conds,
        sellMetrics: isSellCard ? conds : [],
        historical: true,
        selectedDate: date,
        changePct: card.changePct,
        close: closeVal,
        priceDisplay: (typeof closeVal === 'number' && isFinite(closeVal))
          ? closeVal.toLocaleString('zh-CN') : '—',
        intraday: null,
      }};
    }}

    function buildAdviceTipLines(code, date, close, isBuy, isSell) {{
      var byCode = ADVICE_BY_DATE[code];
      var card = byCode && date ? byCode[date] : null;
      if (!card) return [];
      var lines = [];
      lines.push('日期  ' + date);
      lines.push('点位  ' + (typeof close === 'number' && isFinite(close)
        ? close.toLocaleString('zh-CN') : '—'));
      var cp = card.changePct;
      lines.push('涨跌幅  ' + (typeof cp === 'number' && isFinite(cp)
        ? (cp >= 0 ? '+' : '') + (cp * 100).toFixed(2) + '%' : '—'));
      if (isSell) {{
        var sellRows = sellRowsForDay(code, date, card);
        for (var s = 0; s < sellRows.length; s++) {{
          var sm = sellRows[s];
          lines.push((sm.passed ? '✓' : '✗') + ' ' + (sm.name || '卖出')
            + (sm.detail ? '  ' + sm.detail : ''));
        }}
        if (!sellRows.length) {{
          lines.push('✓ 卖出  图表当日标记为卖出信号');
        }}
        return lines;
      }}
      var conds = card.conditions || [];
      for (var i = 0; i < conds.length; i++) {{
        var c = conds[i];
        lines.push((c.passed ? '✓' : '✗') + ' ' + c.name + (c.detail ? '  ' + c.detail : ''));
      }}
      return lines;
    }}

    function render() {{
      const code = indexSelect.value;
      const series = ALL_DATA[code];
      if (!series) return;
      const start = startInput.value || null;
      const end = endInput.value || null;
      const period = periodSelect.value || DEFAULT_PERIOD;
      const granularity = DEFAULT_GRANULARITY;
      const compOpt = buildCompareChart(start, end);
      if (compOpt) {{
        if (statsEl) statsEl.innerHTML = '多指数归一化对比模式（各指数起点=100，按最长历史对齐）；仅勾选单个指数时恢复买点统计';
        if (statsSampleEl) statsSampleEl.innerHTML = '';
        if (indicatorNotice) indicatorNotice.textContent = '';
        chart.setOption(compOpt);
        return;
      }}
      const filtered = filterSeries(series, start, end);
      if (window.IndicatorEngine) {{
        const rec = IndicatorEngine.recomputeBuys(series, getOverrideMap(code), start, end);
        const idxByDate = {{}};
        for (let k = 0; k < series.dates.length; k++) idxByDate[String(series.dates[k])] = k;
        const fullBuys = (series.buys || []).slice();
        for (let k = 0; k < rec.dates.length; k++) {{
          const idx = idxByDate[String(rec.dates[k])];
          if (idx != null) fullBuys[idx] = !!rec.buys[k];
        }}
        const sellOv = getSellOverrideMap(code);
        const sellRec = IndicatorEngine.recomputeSells(series, fullBuys, sellOv, start, end);
        const defaultAmt = baseBuyAmount(series);
        const removedSet = new Set(rec.removed.map((p) => p[0]));
        const addedSet = new Set(rec.added.map((p) => p[0]));
        for (let i = 0; i < filtered.dates.length; i++) {{
          const d = String(filtered.dates[i]);
          if (addedSet.has(d) && !(filtered.buy_amounts[i] > 0)) filtered.buy_amounts[i] = defaultAmt;
          if (removedSet.has(d)) filtered.buy_amounts[i] = 0;
          const fi = idxByDate[d];
          if (fi != null) filtered.sells[i] = !!sellRec[fi];
        }}
        filtered.buys = rec.buys;
        LAST_SELL_CRITERIA = (window.IndicatorEngine
          && typeof IndicatorEngine.sellOverridesActive === 'function'
          && IndicatorEngine.sellOverridesActive(sellOv)
          && typeof IndicatorEngine.recomputeSellCriteria === 'function')
          ? IndicatorEngine.recomputeSellCriteria(series, fullBuys, sellOv)
          : {{}};
        LAST_DIFF = rec;
        if (indicatorNotice) {{
          const msg = [];
          if (rec.mismatch) msg.push('默认参数与基线存在偏差，已回退基线买点');
          if (rec.removed.length) msg.push('相对默认减少 ' + rec.removed.length + ' 个买点（空心绿圈）');
          if (rec.added.length) msg.push('新增 ' + rec.added.length + ' 个买点（蓝点）');
          indicatorNotice.textContent = msg.join('；');
        }}
      }}
      const stats = simulateTradeStats(filtered);
      const chartData = aggregateSeries(filtered, granularity);
      const unit = chartData.unit;
      const statsHtml = buildStatsHtml(stats);
      if (statsEl) statsEl.innerHTML = statsHtml;
      const sampleHtml = buildSampleHtml(stats);
      if (statsSampleEl) statsSampleEl.innerHTML = sampleHtml;
      const removedSet = new Set(LAST_DIFF.removed.map((p) => p[0]));
      const addedSet = new Set(LAST_DIFF.added.map((p) => p[0]));
      chartData.buyPoints = chartData.buyPoints.filter((p) => !addedSet.has(p[0]));
      const removedPoints = LAST_DIFF.removed.map((p) => [p[0], p[1]]);
      const addedPoints = LAST_DIFF.added.map((p) => [p[0], p[1]]);

      chart.setOption({{
        title: series.name + ' (' + code + ')',
        labels: chartData.labels,
        closes: chartData.closes,
        ma200: chartData.ma200,
        buyPoints: chartData.buyPoints,
        sellPoints: chartData.sellPoints,
        removedPoints: removedPoints,
        addedPoints: addedPoints,
        buys: filtered.buys,
        sells: filtered.sells,
        dates: filtered.dates,
        tipLines: function (date, close, isBuy, isSell) {{
          const lines = ['指数  ' + series.name + ' (' + code + ')'];
          const baseLines = buildAdviceTipLines(code, date, close, isBuy, isSell);
          for (const l of baseLines) lines.push(l);
          if (removedSet.has(date)) lines.push('买点变化：相对默认减少（空心绿圈）');
          if (addedSet.has(date)) lines.push('买点变化：新增买点（蓝点）');
          return lines;
        }},
        onSelectDay: function (date) {{
          if (!date) return;
          chartDaySelection = {{ code: code, date: date }};
          var hist = buildHistoricalAdviceCard(code, date);
          renderAdviceCard(hist);
          if (adviceLive) {{
            adviceLive.textContent = '图表选日 · ' + date + '（历史快照，不刷新盘中价）';
          }}
        }},
      }});
      if (isChartDaySelected()) {{
        var selHist = buildHistoricalAdviceCard(code, chartDaySelection.date);
        renderAdviceCard(selHist);
        if (adviceLive) {{
          adviceLive.textContent = '图表选日 · ' + chartDaySelection.date + '（历史快照，不刷新盘中价）';
        }}
      }}

    }}

    const BUY_AMOUNT_BASE = {BUY_AMOUNT_DEFAULT:g};
    const CHANGE_SENSITIVITY = {BUY_AMOUNT_CHANGE_SENSITIVITY:g};
    const CHANGE_MIN_MULT = {BUY_AMOUNT_CHANGE_MIN_MULT:g};
    const CHANGE_MAX_MULT = {BUY_AMOUNT_CHANGE_MAX_MULT:g};
    function changeMultiplierFromPct(pct) {{
      if (pct == null || Number.isNaN(pct)) return 1;
      const raw = 1 - CHANGE_SENSITIVITY * pct;
      return Math.max(CHANGE_MIN_MULT, Math.min(CHANGE_MAX_MULT, raw));
    }}
    const adviceHost = document.getElementById('advice-card-host');
    const adviceLive = document.getElementById('advice-live-line');

    function renderAdviceCard(data) {{
      if (!adviceHost) return;
      if (!data) {{
        adviceHost.innerHTML = '<p class="advice-empty">当前指数暂无建议数据</p>';
        if (adviceLive) adviceLive.textContent = '';
        return;
      }}
      const title = escapeHtml(data.title || data.code || '指数');
      const signal = escapeHtml(data.signal || '—');
      const sigClass = data.signalClass || 'sig-hold';
      const isSellCard = data.signal === '卖出' || data.signalClass === 'sig-sell';
      const conds = isSellCard
        ? (Array.isArray(data.sellMetrics) && data.sellMetrics.length
          ? data.sellMetrics
          : (Array.isArray(data.conditions) ? data.conditions : []))
        : (Array.isArray(data.conditions) ? data.conditions : []);
      const renderCondRows = (list) => list.map((c) => {{
            const ok = !!c.passed;
            const mark = ok ? '✓' : '✗';
            const name = escapeHtml(c.name || '');
            const detail = escapeHtml(c.detail || '');
            const tip = c.tip ? escapeHtml(c.tip) : '';
            return `<li class="cond-row ${{ok ? 'cond-ok' : 'cond-fail'}}">`
              + `<span class="cond-mark">${{mark}}</span>`
              + `<span class="cond-name">${{name}}</span>`
              + (tip ? `<span class="cond-info" data-tip="${{tip}}">ⓘ</span>` : '')
              + (detail ? `<span class="cond-detail">${{detail}}</span>` : '')
              + `</li>`;
          }}).join('');
      const sellMetrics = Array.isArray(data.sellMetrics) ? data.sellMetrics : [];
      const condHtml = renderCondRows(conds);
      const condList = (rows) => rows
        ? `<ul class="advice-conditions">${{rows}}</ul>`
        : '<p class="advice-empty">暂无条件明细</p>';
      function adviceArticle(sigCls, sigLabel, rowsHtml) {{
        return `<article class="advice-card ${{sigCls}}">`
          + `<div class="advice-head"><span class="advice-title">${{title}}</span>`
          + `<span class="advice-signal">${{escapeHtml(sigLabel)}}</span></div>`
          + condList(rowsHtml) + `</article>`;
      }}
      let cardsHtml = '';
      if (isSellCard) {{
        cardsHtml = adviceArticle(sigClass, data.signal || '卖出', condHtml);
      }} else if (sellMetrics.length) {{
        const sellHtml = renderCondRows(sellMetrics);
        const sellTriggered = sellMetrics.some((c) => c.passed);
        const sellSig = sellTriggered ? '卖出' : '持有';
        const sellCls = sellTriggered ? 'sig-sell' : 'sig-hold';
        cardsHtml = `<div class="advice-card-row">`
          + adviceArticle(sigClass, data.signal || '观望', condHtml)
          + adviceArticle(sellCls, sellSig, sellHtml)
          + `</div>`;
      }} else {{
        cardsHtml = adviceArticle(sigClass, data.signal || '观望', condHtml);
      }}
      const dayBadge = data.historical && data.selectedDate
        ? `<p class="advice-day-badge">图表选日 · ${{escapeHtml(data.selectedDate)}}</p>`
        : '';
      const intraday = data.intraday;
      const intradayBlock = (intraday && intraday.conclusion)
        ? `<p class="advice-intraday"><span class="intraday-label">盘中预警（仅供参考）</span>`
          + `<span class="intraday-text">${{escapeHtml(intraday.conclusion)}}</span></p>`
        : '';
      adviceHost.innerHTML =
        dayBadge + cardsHtml + intradayBlock;
    }}

    function escapeHtml(s) {{
      return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    }}

    function syncAdviceCard() {{
      const code = indexSelect.value;
      if (isChartDaySelected()) {{
        const hist = buildHistoricalAdviceCard(code, chartDaySelection.date);
        renderAdviceCard(hist);
        if (adviceLive) {{
          adviceLive.textContent = '图表选日 · ' + chartDaySelection.date + '（历史快照，不刷新盘中价）';
        }}
        return;
      }}
      if (window.AdviceEngine && window.__ADVICE_INLINE__ && typeof AdviceEngine.refresh === 'function') {{
        AdviceEngine.refresh();
        return;
      }}
      if (typeof DAILY_ADVICE_BY_CODE === 'undefined') return;
      renderAdviceCard(DAILY_ADVICE_BY_CODE[code]);
      liveRefresh();
    }}

    function parseTencentLine(text) {{
      const m = String(text).match(/v_[^=]+="([^"]*)"/);
      if (!m) return null;
      const fields = m[1].split('~');
      if (fields.length < 5) return null;
      const price = parseFloat(fields[3]);
      const prev = parseFloat(fields[4]);
      if (!price || price <= 0) return null;
      let pct = null;
      if (prev && prev > 0) pct = (price - prev) / prev;
      const rawTime = fields[30] || '';
      const mt = /^(\\d{{4}})(\\d{{2}})(\\d{{2}})(\\d{{2}})(\\d{{2}})(\\d{{2}})$/.exec(rawTime);
      const fmtTime = mt ? mt[1] + '-' + mt[2] + '-' + mt[3] + ' ' + mt[4] + ':' + mt[5] + ':' + mt[6] : rawTime;
      return {{ price, pct, time: fmtTime }};
    }}

    function isTradingTime(now) {{
      const d = now || new Date();
      // 北京时间(UTC+8)：用偏移换算，避免依赖查看者所在时区
      const bj = new Date(d.getTime() + (d.getTimezoneOffset() + 480) * 60000);
      const day = bj.getDay();
      if (day === 0 || day === 6) return false;
      const mins = bj.getHours() * 60 + bj.getMinutes();
      return (mins >= 570 && mins <= 690) || (mins >= 780 && mins <= 900);
    }}

    let isRefreshing = false;

    function liveRefresh() {{
      if (isChartDaySelected()) return;
      if (typeof DAILY_ADVICE_BY_CODE === 'undefined' || !adviceLive) return;
      const code = indexSelect.value;
      const data = DAILY_ADVICE_BY_CODE[code];
      if (!isTradingTime()) {{
        // 非交易时段：回退展示上一交易日收盘价（sidecar 的 priceDisplay），不再显示空白
        const lastClose = data && data.priceDisplay && data.priceDisplay !== '—'
          ? data.priceDisplay : null;
        adviceLive.textContent = lastClose
          ? `上一交易日收盘 ${{lastClose}}（非交易时段，不刷新）`
          : '非交易时段，暂无上一交易日收盘价';
        return;
      }}
      if (isRefreshing) return;
      if (!data || !data.tencentSymbol) {{
        adviceLive.textContent = '该指数暂无盘中行情源';
        return;
      }}
      isRefreshing = true;
      const sym = data.tencentSymbol;
      const prev = document.getElementById('tencent-quote-loader');
      if (prev) prev.remove();
      const s = document.createElement('script');
      s.id = 'tencent-quote-loader';
      s.src = 'https://qt.gtimg.cn/q=' + sym + '&_=' + Date.now();
      let timer = null;
      const finish = () => {{
        if (timer !== null) {{ clearTimeout(timer); timer = null; }}
        isRefreshing = false;
        s.remove();
      }};
      // 超时兜底：既不 onload 也不 onerror 时复位，避免 5s 轮询长期被跳过
      timer = setTimeout(() => {{ adviceLive.textContent = '行情请求超时'; finish(); }}, 4500);
      s.onload = () => {{
        try {{
          const key = 'v_' + sym;
          const raw = typeof window[key] !== 'undefined' ? window[key] : null;
          let parsed = null;
          if (typeof raw === 'string') parsed = parseTencentLine('v_' + sym + '="' + raw + '"');
          if (!parsed) {{
            adviceLive.textContent = '行情暂不可用';
            return;
          }}
          data.changePct = parsed.pct;
          if (parsed.pct != null) {{
            const mult = changeMultiplierFromPct(parsed.pct);
            data.mult = Math.round(mult * 100) / 100;
            data.amount = Math.round(BUY_AMOUNT_BASE * data.mult);
          }}
          const pctStr = parsed.pct != null ? (parsed.pct * 100).toFixed(2) + '%' : '—';
          adviceLive.textContent = `盘中 ${{parsed.price.toLocaleString('zh-CN', {{maximumFractionDigits: 2}})}}（${{pctStr}}）` + (parsed.time ? ` · ${{parsed.time}}` : '');
          renderAdviceCard(data);
        }} finally {{ finish(); }}
      }};
      s.onerror = () => {{ adviceLive.textContent = '行情请求失败'; finish(); }};
      document.body.appendChild(s);
    }}

    function refreshAdviceSidecar() {{
      if (typeof ADVICE_SIDECAR_SUFFIX === 'undefined' || typeof DAILY_ADVICE_BY_CODE === 'undefined') return;
      const stem = (location.pathname.split('/').pop() || 'trade_inception_present.html').replace(/\.html?$/i, '');
      const url = stem + ADVICE_SIDECAR_SUFFIX;
      fetch(url + '?_=' + Date.now())
        .then((r) => (r.ok ? r.json() : null))
        .then((body) => {{
          if (!body || !body.byCode) return;
          if (isChartDaySelected()) return;
          Object.assign(DAILY_ADVICE_BY_CODE, body.byCode);
          syncAdviceCard();
        }})
        .catch(() => {{}});
    }}

    window.syncAdviceCard = syncAdviceCard;
    if (
      typeof DAILY_ADVICE_BY_CODE !== 'undefined'
      && !(window.__ADVICE_INLINE__ && window.__ADVICE_INLINE__.basis)
    ) {{
      syncAdviceCard();
      setInterval(liveRefresh, 5000);
      setInterval(refreshAdviceSidecar, 120000);
    }}

    indexSelect.addEventListener('change', () => {{
      clearChartDaySelection();
      const series = ALL_DATA[indexSelect.value];
      if (COMPARE_SELECTED.size === 1) {{
        COMPARE_SELECTED.clear();
        COMPARE_SELECTED.add(indexSelect.value);
      }}
      if (periodSelect.value !== 'custom') {{
        applyPeriod(periodSelect.value, series);
      }}
      buildIndicatorControls();
      buildSellIndicatorControls();
      syncIndexCards();
      render();
      syncAdviceCard();
    }});
    periodSelect.addEventListener('change', () => {{
      if (periodSelect.value === 'custom') return;
      clearChartDaySelection();
      applyPeriod(periodSelect.value, ALL_DATA[indexSelect.value]);
      render();
      syncAdviceCard();
    }});
    document.getElementById('applyBtn').addEventListener('click', () => {{
      clearChartDaySelection();
      const series = ALL_DATA[indexSelect.value];
      periodSelect.value = detectPeriod(startInput.value, endInput.value, series);
      render();
      syncAdviceCard();
    }});
    document.getElementById('resetBtn').addEventListener('click', () => {{
      clearChartDaySelection();
      INDICATOR_STATE[indexSelect.value] = {{}};
      SELL_INDICATOR_STATE[indexSelect.value] = {{}};
      periodSelect.value = DEFAULT_PERIOD;
      applyPeriod(DEFAULT_PERIOD, ALL_DATA[indexSelect.value]);
      buildIndicatorControls();
      buildSellIndicatorControls();
      render();
      syncAdviceCard();
    }});
    if (indexCardsEl) {{
      indexCardsEl.addEventListener('change', (ev) => {{
        const cb = ev.target.closest('.idx-compare');
        if (!cb) return;
        const c = cb.dataset.code;
        if (cb.checked) COMPARE_SELECTED.add(c);
        else COMPARE_SELECTED.delete(c);
        syncIndexCards();
        render();
      }});
      indexCardsEl.addEventListener('click', (ev) => {{
        if (ev.target.closest('.idx-compare')) return;
        const card = ev.target.closest('.index-card');
        if (!card) return;
        const c = card.dataset.code;
        if (c === indexSelect.value) return;
        indexSelect.value = c;
        indexSelect.dispatchEvent(new Event('change'));
      }});
    }}
    window.addEventListener('resize', () => {{ chart.resize(); }});
    applyPeriod(DEFAULT_PERIOD, ALL_DATA[DEFAULT_CODE]);
    buildIndicatorControls();
    buildSellIndicatorControls();
    syncIndexCards();
    render();
  </script>
</body>
</html>
"""


def save_backtest_html(
    path,
    title: str,
    daily_tables: list[dict],
    *,
    start_date: str | None = None,
    end_date: str | None = None,
    subtitle: str = "",
    return_pct_by_code: dict[str, float | None] | None = None,
    daily_sections: list[dict] | None = None,
) -> str:
    """写入 HTML 并返回路径；目标已存在且建议区块覆盖全部图表代码且未过期时保留其当日建议卡片。"""
    needed_codes = set(build_chart_payload(daily_tables))
    rebuild_error = None
    if daily_sections is None and Path(path).exists():
        old = Path(path).read_text(encoding="utf-8")
        match = _DAILY_ADVICE_RE.search(old)
        if match and _advice_block_is_fresh(match.group(0), needed_codes):
            # 配置、源码指纹与判据均未变，复用旧区块（含卡片与生成时间），保持回测重写幂等
            daily_block = match.group(0)
        else:
            # 旧区块缺代码、配置/源码已变化或判据不齐：重建建议区，避免卡片与悬停弹窗不一致
            from report import generate_reports  # 局部导入避免与 report 循环依赖

            try:
                _, sections = generate_reports(modules=["all"])
                daily_block = render_daily_advice_block(sections)
            except Exception as exc:  # noqa: BLE001 - 不静默保留过期卡片
                rebuild_error = exc
                print(f"[warn] 当日建议区块重建失败，移除旧卡片：{exc}")
                daily_block = render_daily_advice_block([], error=exc)
    else:
        daily_block = render_daily_advice_block(daily_sections)

    html = render_backtest_html(
        title,
        daily_tables,
        start_date=start_date,
        end_date=end_date,
        subtitle=subtitle,
        return_pct_by_code=return_pct_by_code,
    )
    # render 内已插入占位/传入区块；此处把保留的旧区块替换回去
    html = _DAILY_ADVICE_RE.sub(lambda _m: daily_block, html, count=1)
    # 从最终区块提取 __ADVICE_INLINE__.basis，回填逐日建议快照（render 阶段区块可能尚未确定）
    inline_match = re.search(
        r"window\.__ADVICE_INLINE__=(\{.*?\});</script>", html, re.DOTALL
    )
    if inline_match:
        try:
            inline_by_code = json.loads(inline_match.group(1)).get("basis", {})
            advice_by_date = build_advice_by_date(
                build_chart_payload(daily_tables, inline_by_code=inline_by_code),
                inline_by_code,
            )
            advice_by_date_json = json.dumps(
                advice_by_date, ensure_ascii=False
            ).replace("</", "<\\/")
            html = re.sub(
                r"const ADVICE_BY_DATE = \{.*?\};\n",
                lambda _m: f"const ADVICE_BY_DATE = {advice_by_date_json};\n",
                html,
                count=1,
                flags=re.DOTALL,
            )
        except (ValueError, KeyError):
            pass
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(path, _sync_advice_engine(html))
    if rebuild_error is not None:
        raise rebuild_error
    return str(path)
