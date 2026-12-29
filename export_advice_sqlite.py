# -*- coding: utf-8 -*-
"""导出当日建议重算所需的基准数据到 SQLite，供前端只读、纯前端重算。

设计：
- 静态条件（利差分位/PE分位/大盘PE分位/PEG/回撤加码）由 Python 同步脚本在
  最近收盘价下算好，作为 base 条件入 SQLite；
- 随实时价变动的条件（近N日低点/高点/区间/美股趋势熔断）额外存好「买入上限」
  等重算参数，前端用腾讯实时价替换收盘价后重算 pass/detail；
- 金额、信号在前端用 config 阈值重算，口径与 change_multiplier / 各 evaluator 一致。

只读现有 Python 管线（report.generate_reports + build_advice_by_code），不引入新数据源。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "output" / "backtest" / "advice_history.sqlite"
SCHEMA_VERSION = 1

# 导出基准数据时强制离线：snapshot 取最近收盘价，实时价由前端叠加。
os.environ["FUND_OFFLINE"] = "1"


def _num(v):
    if v is None:
        return None
    try:
        import math

        f = float(v)
        return None if not math.isfinite(f) else f
    except (TypeError, ValueError):
        return None


def _source_fingerprint() -> str:
    """建议卡片依赖的配置与信号源码内容指纹；用于拒绝复用过期 __ADVICE_INLINE__。"""
    sources = sorted(
        (ROOT / "config").glob("*.py")
    ) + [
        ROOT / name
        for name in (
            "cyb_signal.py",
            "cyb_data.py",
            "cn_broad_signal.py",
            "cn_broad_data.py",
            "dividend_signal.py",
            "dividend_data.py",
            "indicator_registry.py",
            "signal_format.py",
            "backtest_html.py",
            "export_advice_sqlite.py",
            "report.py",
        )
    ]
    h = hashlib.sha256()
    for path in sorted(sources, key=lambda p: str(p.relative_to(ROOT))):
        if path.is_file():
            h.update(str(path.relative_to(ROOT)).encode("utf-8"))
            h.update(b"\0")
            h.update(path.read_bytes())
            h.update(b"\0")
    return h.hexdigest()[:16]


def _config_payload() -> dict:
    from config import (
        BUY_AMOUNT_CHANGE_MAX_MULT,
        BUY_AMOUNT_CHANGE_MIN_MULT,
        BUY_AMOUNT_CHANGE_SENSITIVITY,
        BUY_AMOUNT_DEFAULT,
        BUY_LOW_DROP_EXEMPT_MAX_PCT,
        US_TREND_STOP_NEAR_HIGH_PCT,
        get_addon_ladder,
        get_cn_broad_signal_config,
        get_dividend_signal_config,
    )
    from config import describe_dividend_b_gate
    from config.indices import CN_BROAD_INDICES
    from price_position import chain_exempt_index_codes

    cfg = {
        "BUY_AMOUNT_DEFAULT": BUY_AMOUNT_DEFAULT,
        "BUY_LOW_DROP_EXEMPT_MAX_PCT": _num(BUY_LOW_DROP_EXEMPT_MAX_PCT),
        "BUY_AMOUNT_CHANGE_SENSITIVITY": BUY_AMOUNT_CHANGE_SENSITIVITY,
        "BUY_AMOUNT_CHANGE_MIN_MULT": BUY_AMOUNT_CHANGE_MIN_MULT,
        "BUY_AMOUNT_CHANGE_MAX_MULT": BUY_AMOUNT_CHANGE_MAX_MULT,
        "US_TREND_STOP_NEAR_HIGH_PCT": US_TREND_STOP_NEAR_HIGH_PCT,
        "chain_exempt_codes": sorted(chain_exempt_index_codes()),
        "dividend": {},
        "cn_broad": {},
    }
    for code in ("H30269",):
        gate = describe_dividend_b_gate(code)
        cfg["dividend"][code] = {
            "gate": gate.get("mode"),
            "spread_floor": _num(gate.get("spread_floor")),
            "pe_ceil": _num(gate.get("pe_ceil")),
            "pb_ceil": _num(gate.get("pb_ceil")),
            "pct_below_high_floor": _num(gate.get("pct_below_high_floor")),
            "buy_max_above_low_pct": _num(
                get_dividend_signal_config(code).get("buy_max_above_low_pct")
            ),
        }
    for item in CN_BROAD_INDICES:
        code = item["code"]
        kc = get_cn_broad_signal_config(code)
        cfg["cn_broad"][code] = {
            k: _num(v)
            for k, v in kc.items()
            if isinstance(v, (int, float)) and not isinstance(v, bool)
        }
        # 回撤加码阶梯下发前端，供实时金额重算按同一口径乘倍数
        cfg["cn_broad"][code]["addon_ladder"] = [
            [_num(t), _num(m)] for t, m in (get_addon_ladder(code) or [])
        ]
    try:
        from config import (
            CYB_BUY_MAX_ABOVE_LOW_PCT,
            CYB_BUY_MARKET_PE_PCT_MAX,
            CYB_BUY_WEEKLY_PE_PCT_MAX,
            CYB_BUY_WEEKLY_PB_PCT_MAX,
        )

        cfg["cyb"] = {
            "CYB_BUY_MAX_ABOVE_LOW_PCT": _num(CYB_BUY_MAX_ABOVE_LOW_PCT),
            "CYB_BUY_MARKET_PE_PCT_MAX": _num(CYB_BUY_MARKET_PE_PCT_MAX),
            "CYB_BUY_WEEKLY_PE_PCT_MAX": _num(CYB_BUY_WEEKLY_PE_PCT_MAX),
            "CYB_BUY_WEEKLY_PB_PCT_MAX": _num(CYB_BUY_WEEKLY_PB_PCT_MAX),
            "addon_ladder": [
                [_num(t), _num(m)] for t, m in (get_addon_ladder("399006") or [])
            ],
        }
    except Exception:  # noqa: BLE001 - 配置项缺失时前端按静态条件展示
        cfg["cyb"] = {}
    cfg["source_hash"] = _source_fingerprint()
    return cfg


def _recompute_meta(section: dict, condition: dict) -> dict | None:
    """为随实时价变动的条件生成前端重算参数。"""
    from config import describe_dividend_b_gate

    name = condition.get("name") or ""
    sn = section.get("snapshot") or {}
    cfg_meta = None
    # 「买入链内低点涨幅」与「近N日低点涨幅」口径不同（链内新低涨幅 vs 滚动低点），
    # 必须在 name.endswith("低点涨幅") 之前分流，否则前端会把滚动低点误当链内低点。
    try:
        from indicator_registry import display_name as _display_name
        from price_position import (
            SINCE_BUY_LOW_PCT_FIELD,
            near_low_ma200_waive_limit,
        )
    except ImportError:
        _display_name = lambda key: ""  # noqa: E731 - 依赖缺失时仅按 indicator_id 匹配
        SINCE_BUY_LOW_PCT_FIELD = "pct_above_low_since_buy"
        near_low_ma200_waive_limit = None
    if condition.get("indicator_id") == "chain_high_exempt" or (
        name and name == _display_name("chain_high_exempt")
    ):
        cfg_meta = {
            "kind": "chain_high",
            "threshold": None,
            "high": _num(sn.get("last_buy_chain_high")),
        }
    elif (
        condition.get("indicator_id") == "chain_low_exempt"
        or (name and name == _display_name("chain_low_exempt"))
    ):
        limit_pct = _num(near_low_ma200_waive_limit() * 100) if near_low_ma200_waive_limit else None
        pct = _num(sn.get(SINCE_BUY_LOW_PCT_FIELD))
        base_close = _num(sn.get("close"))
        chain_low = (
            _num(base_close / (1 + pct))
            if pct is not None and base_close is not None and base_close > 0 and 1 + pct > 0
            else None
        )
        cfg_meta = {
            "kind": "chain_exempt",
            "threshold": limit_pct,
            "on_chain": pct is not None,
            "low": chain_low,
        }
    if cfg_meta is None and (name.endswith("低点涨幅") or name.endswith("日低点")):
        # 条件名「近N日低点涨幅」/ 旧「近N日低点」；快照字段可能缺失不得乱兜底。
        m = re.match(r"近(\d+)日低点(?:涨幅)?$", name)
        name_lb = int(m.group(1)) if m else None
        cfg_meta = {
            "kind": "low",
            "lookback": name_lb or int(sn.get("low_lookback_days") or 90),
            "low": _num(sn.get("lookback_low_price")),
        }
    elif cfg_meta is None and name.endswith("日高点"):
        cfg_meta = {
            "kind": "high",
            "lookback": int(sn.get("high_lookback_days") or 252),
            "high": _num(sn.get("lookback_high_price")),
        }
    elif cfg_meta is None and "价格区间" in name:
        cfg_meta = {
            "kind": "range",
            "lookback": int(sn.get("range_lookback_days") or 252),
            "low": _num(sn.get("range_low_price")),
            "high": _num(sn.get("range_high_price")),
        }
    elif cfg_meta is None and name == "趋势熔断":
        cfg_meta = {
            "kind": "trend",
            "lookback": int(sn.get("high_lookback_days") or 252),
            "high": _num(sn.get("lookback_high_price")),
            "threshold": _num(sn.get("trend_fuse_threshold")),
        }
    elif cfg_meta is None and name == "买入上限":
        cfg_meta = {
            "kind": "trend_ceil",
            "lookback": int(sn.get("high_lookback_days") or 252),
            "high": _num(sn.get("lookback_high_price")),
            "threshold": _num(sn.get("trend_fuse_threshold")),
        }
    elif cfg_meta is None and name in ("价格回撤", "近252日回撤"):  # 兼容旧缓存条目名
        # 红利 B 闸阈值以 describe_dividend_b_gate 为准，避免详情文案与配置漂移
        threshold = None
        code = section.get("code")
        if code:
            g = describe_dividend_b_gate(code)
            if g.get("mode") == "B":
                threshold = _num(g.get("pct_below_high_floor"))
        if threshold is None:
            pct = re.search(r"需≥\s*([\d.]+)\s*%", condition.get("detail") or "")
            threshold = (_num(pct.group(1)) / 100.0) if pct else None
        cfg_meta = {
            "kind": "drawdown",
            "lookback": int(sn.get("high_lookback_days") or 252),
            "high": _num(sn.get("lookback_high_price")),
            "threshold": threshold,
        }
    elif cfg_meta is None and name == "回撤加码":
        # 双创仅展示的条件：按实时价回撤重算加码倍数，不参与门槛判定
        try:
            from config import get_addon_ladder

            ladder = [
                [_num(t), _num(m)]
                for t, m in (get_addon_ladder(section.get("code")) or [])
            ]
        except Exception:  # noqa: BLE001 - 配置缺失时前端沿用静态展示
            ladder = []
        from valuation_trend_sell import ADDON_RULE_TEXT

        cfg_meta = {
            "kind": "addon",
            "lookback": int(sn.get("high_lookback_days") or 252),
            "high": _num(sn.get("lookback_high_price")),
            "ladder": ladder,
            "ruleText": ADDON_RULE_TEXT,
        }
    elif cfg_meta is None and (name.endswith("高点回撤") or name in ("近252日高点", "近1年高点回撤")):
        cfg_meta = {"kind": "trend_aux"}
    return cfg_meta


def _ensure_chain_low_exempt_on_card(card: dict) -> None:
    """eligible 指数在 panelIndicators 中保证有「买入链内低点涨幅」可调门（含未在链上时的占位）。"""
    if not isinstance(card, dict):
        return
    from price_position import valuation_post_buy_low_exempt_eligible
    from config import BUY_LOW_DROP_EXEMPT_MAX_PCT
    from indicator_registry import display_name, tip_for

    code = str(card.get("code") or "")
    if not valuation_post_buy_low_exempt_eligible(code):
        return
    name = display_name("chain_low_exempt")
    panel = card.get("panelIndicators")
    if not isinstance(panel, list):
        panel = []
        card["panelIndicators"] = panel
    if any(
        isinstance(p, dict)
        and (p.get("id") == "chain_low_exempt" or p.get("name") == name)
        for p in panel
    ):
        return
    th = float(BUY_LOW_DROP_EXEMPT_MAX_PCT) * 100.0
    detail = f"—（需≤{th:g}%；未在买入链）"
    for cond in (card.get("conditions") or []) + (card.get("buyConditions") or []):
        if not isinstance(cond, dict):
            continue
        if cond.get("name") == name or cond.get("indicator_id") == "chain_low_exempt":
            detail = str(cond.get("detail") or detail)
            break
    panel.append({
        "id": "chain_low_exempt",
        "name": name,
        "role": "gate",
        "kind": "chain_exempt",
        "op": "≤",
        "threshold": th,
        "unit": "%",
        "hint": f"需≤{th:g}%",
        "detail": detail,
        "tip": tip_for("chain_low_exempt") or "",
    })


def _ensure_chain_high_on_card(card: dict) -> None:
    """所有指数在 panelIndicators 中保证有「上次连续买入最高点」开关（含未持仓占位）。"""
    if not isinstance(card, dict):
        return
    from indicator_registry import display_name, tip_for

    name = display_name("chain_high_exempt")
    panel = card.get("panelIndicators")
    if not isinstance(panel, list):
        panel = []
        card["panelIndicators"] = panel
    if any(
        isinstance(p, dict)
        and (p.get("id") == "chain_high_exempt" or p.get("name") == name)
        for p in panel
    ):
        return
    detail = "—（需<上次连续买入最高点；未在买入链）"
    for cond in (card.get("conditions") or []) + (card.get("buyConditions") or []):
        if not isinstance(cond, dict):
            continue
        if cond.get("name") == name or cond.get("indicator_id") == "chain_high_exempt":
            detail = str(cond.get("detail") or detail)
            break
    panel.append({
        "id": "chain_high_exempt",
        "name": name,
        "role": "toggle",
        "kind": "chain_high",
        "op": "<",
        "threshold": None,
        "unit": "点",
        "hint": "低于上次连续买入最高点",
        "detail": detail,
        "tip": tip_for("chain_high_exempt") or "",
    })


def _decision_payload(section: dict) -> dict | None:
    """导出 Python 决策参数，供前端按盘中实时价复现同一决策树。"""
    dec = section.get("live_decision")
    if not isinstance(dec, dict) or not dec:
        return None
    snap = dec.get("snapshot") or {}
    return {
        "mode": dec.get("mode"),
        "is_sell": bool(dec.get("is_sell", False)),
        "cooldown_ok": dec.get("cooldown_ok"),
        "strength": dec.get("strength"),
        "score": _num(dec.get("score")),
        "total": _num(dec.get("total")),
        "strong_min": _num(dec.get("strong_min")),
        "eligible_min": _num(dec.get("eligible_min")),
        "near_buy_margin": _num(dec.get("near_buy_margin")),
        "snapshot": {k: _num(v) for k, v in snap.items()},
    }


def _condition_payload(section: dict, cond: dict) -> dict:
    entry = {
        "name": cond.get("name"),
        "passed": bool(cond.get("passed")),
        "detail": cond.get("detail"),
        "tip": cond.get("tip"),
    }
    if cond.get("indicator_id"):
        entry["indicator_id"] = cond.get("indicator_id")
    if cond.get("aux"):
        entry["aux"] = True
    if cond.get("hard_gate"):
        entry["hardGate"] = True
    if cond.get("show_if_buy"):
        entry["showIfBuy"] = True
    rm = _recompute_meta(section, cond)
    if rm:
        entry["recompute"] = rm
    return entry


def _build_payload(sections=None) -> tuple[dict, dict]:
    """复用加工循环产出 by_code+cfg；sections 传入时跳过二次全量回测。"""
    from backtest_html import build_advice_by_code
    from report import generate_reports

    if sections is None:
        _, sections = generate_reports(modules=["all"])
    advice = build_advice_by_code(sections)
    by_code = {}
    for section in sections:
        code = section.get("code")
        card = advice.get(code)
        if not code or not card:
            continue
        conditions = [
            _condition_payload(section, cond)
            for cond in card.get("conditions") or []
        ]
        # 收盘未买入时 Python 不展示的仅买入条件（如双创回撤加码）仍下发模板，
        # 前端仅在实时判定为「买入」时并入展示，避免漏行或降格后残留。
        buy_conditions = [
            _condition_payload(section, cond)
            for cond in card.get("buyConditions") or []
        ]
        by_code[code] = {
            "code": code,
            "name": card.get("name"),
            "title": card.get("title"),
            "tencentSymbol": card.get("tencentSymbol"),
            "signal": card.get("signal"),
            "signalClass": card.get("signalClass"),
            "reason": card.get("reason"),
            "priceDisplay": card.get("priceDisplay"),
            "baseClose": _num((section.get("snapshot") or {}).get("close")),
            "conditions": conditions,
            "buyConditions": buy_conditions,
            "intraday": card.get("intraday"),
            "decision": _decision_payload(section),
        }
    return by_code, _config_payload()


def build_inline_payload(sections=None) -> dict:
    """产出内联进 HTML 的基准数据对象；数据源为内存 sections，不读 SQLite。

    sections 由回测内存传入时跳过 generate_reports，避免二次全量回测。
    """
    basis, cfg = _build_payload(sections=sections)
    from backtest_html import _panel_indicators_from_basis

    for card in basis.values():
        if isinstance(card, dict):
            card["panelIndicators"] = _panel_indicators_from_basis(card)
            _ensure_chain_low_exempt_on_card(card)
            _ensure_chain_high_on_card(card)
    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "schema_version": SCHEMA_VERSION,
        "basis": basis,
        "config": cfg,
    }


def main() -> int:
    """兼容入口：内联数据已随回测 HTML 生成，此处仅产出并校验内联数据。"""
    from market_data import configure_stdout_utf8

    configure_stdout_utf8()
    payload = build_inline_payload()
    n = len(payload["basis"])
    print(f"已生成内联建议基准数据：{n} 个指数（随回测 HTML 内联，无需 SQLite）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
