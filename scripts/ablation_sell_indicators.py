"""面板卖出指标单闸消融：关掉某一门槛后 sell_dates 不变则视为冗余。

用法:
  python scripts/ablation_sell_indicators.py
  python scripts/ablation_sell_indicators.py --quick   # 仅 000852 trailing 三指标冒烟

输出: output/ablation/sell_indicator_ablation.json / .md
"""

from __future__ import annotations

import argparse
import json
import sys
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cn_broad_signal  # noqa: E402
from backtest_html import (  # noqa: E402
    _panel_sell_indicators_from_cfg,
    _resolve_cn_broad_sell_mode,
    _resolve_sell_signal_cfg,
)
from backtest_trade_signals import (  # noqa: E402
    DEFAULT_START,
    _cn_broad_signal_fns,
    _cn_broad_trailing_cfg,
    _cyb_trailing_cfg,
    _resolve_trade_amount,
    _run_index_trades,
)
from config import (  # noqa: E402
    CYB_SELL_ENABLED,
    cn_broad_any_sell_enabled,
    get_cn_broad_signal_config,
    get_cyb_sell_config,
    us_index_sell_enabled,
    get_us_index_sell_config,
)
from backtest_buy_signals import CN_BROAD_BACKTEST_INDICES  # noqa: E402
from config import CYB_INDEX  # noqa: E402
from market_data import configure_stdout_utf8  # noqa: E402

AMOUNT = 100.0

# cfgKey -> 关闸覆盖（与 indicator_engine：enabled=false 视为「不要求」一致，放宽该门槛）
_DISABLE_CFG: dict[str, object] = {
    "sell_trailing_drawdown_pct": 0.0,
    "sell_min_unrealized_gain_pct": -1.0,
    "sell_trailing_min_hold_days": 0,
    "sell_momentum_trim_pe_pct": 0.0,
    "sell_momentum_clear_pe_pct": 0.0,
    "sell_momentum_confirm_days": 1,
    "sell_momentum_trail_drawdown_pct": 0.0,
    "sell_momentum_weak_ret20_pct": 9.0,
    "sell_momentum_weak_dd60_pct": 9.0,
    "DUAL_PE_CLEAR_SELL_PCT": 0.0,
}


def _reset_trackers():
    cn_broad_signal._CN_BROAD_EXTREME_TRACKERS.clear()
    cn_broad_signal._CN_BROAD_MOMENTUM_TRACKERS.clear()


def _sell_dates(stats) -> list[str]:
    if not stats:
        return []
    return list(stats.get("sell_dates") or [])


def _run_cn_broad(code: str, panel, start: str, end, baseline_cfg: dict) -> list[str]:
    original = cn_broad_signal.get_cn_broad_signal_config
    cfg = dict(baseline_cfg)
    cn_broad_signal.get_cn_broad_signal_config = lambda c, _cfg=cfg: _cfg  # noqa: E731
    try:
        _reset_trackers()
        buy_fn, sell_fn = _cn_broad_signal_fns(code)
        sim_amt = _resolve_trade_amount(
            code, AMOUNT, None, panel, start, end, buy_fn
        )
        trail = _cn_broad_trailing_cfg(code)
        stats = _run_index_trades(
            panel,
            code,
            start,
            end,
            sim_amt,
            buy_fn,
            sell_fn,
            cn_broad_any_sell_enabled(code),
            trailing_cfg=trail,
        )
        return _sell_dates(stats)
    finally:
        cn_broad_signal.get_cn_broad_signal_config = original
        _reset_trackers()


def _run_cyb(panel, start, end) -> list[str]:
    from backtest_trade_signals import _cyb_signal_fns  # noqa: WPS433

    buy_fn, sell_fn = _cyb_signal_fns()
    sim_amt = _resolve_trade_amount(
        CYB_INDEX["code"], AMOUNT, None, panel, start, end, buy_fn
    )
    stats = _run_index_trades(
        panel,
        CYB_INDEX["code"],
        start,
        end,
        sim_amt,
        buy_fn,
        sell_fn,
        CYB_SELL_ENABLED,
        trailing_cfg=_cyb_trailing_cfg(),
    )
    return _sell_dates(stats)


def _run_us(key: str, code: str, panel, start, end) -> list[str]:
    from backtest_trade_signals import _us_trailing_cfg, is_buy_signal_row  # noqa: WPS433

    if not us_index_sell_enabled(key):
        return []
    buy_fn = lambda r, c=code: is_buy_signal_row(r, c)  # noqa: E731
    sim_amt = _resolve_trade_amount(code, AMOUNT, None, panel, start, end, buy_fn)
    stats = _run_index_trades(
        panel,
        code,
        start,
        end,
        sim_amt,
        buy_fn,
        None,
        True,
        trailing_cfg=_us_trailing_cfg(key),
    )
    return _sell_dates(stats)


def _indices_to_run(quick: bool):
    if quick:
        return [("000852", "中证1000", "cn_broad")]
    out = []
    for item in CN_BROAD_BACKTEST_INDICES:
        code = item["code"]
        if cn_broad_any_sell_enabled(code):
            out.append((code, item["name"], "cn_broad"))
    if CYB_SELL_ENABLED:
        out.append((CYB_INDEX["code"], CYB_INDEX["name"], "cyb"))
    for key, code, name in (("ndx", "NDX", "纳指100"), ("spx", "SPX", "标普500")):
        if us_index_sell_enabled(key):
            out.append((code, name, f"us_{key}"))
    return out


def _baseline_cfg(code: str) -> dict | None:
    cfg = _resolve_sell_signal_cfg(code, None)
    if cfg is None and code == CYB_INDEX["code"] and CYB_SELL_ENABLED:
        cfg = dict(get_cyb_sell_config())
    if cfg is None and code in ("NDX", "SPX"):
        k = "ndx" if code == "NDX" else "spx"
        if us_index_sell_enabled(k):
            cfg = dict(get_us_index_sell_config(k))
    return cfg


def run_ablation(*, quick: bool, start: str, end):
    from backtest_buy_signals import get_panels

    panels = get_panels()
    rows = []
    redundant_by_code: dict[str, list[str]] = {}

    for code, name, kind in _indices_to_run(quick):
        cfg = _baseline_cfg(code)
        if not cfg:
            continue
        panel = (
            panels.cn_broad_panel(code)
            if kind == "cn_broad"
            else panels.cyb_panel()
            if kind == "cyb"
            else panels.us_index_panel("ndx" if code == "NDX" else "spx")
        )
        indicators = _panel_sell_indicators_from_cfg(code, cfg)
        if not indicators:
            continue
        sell_mode = _resolve_cn_broad_sell_mode(code, cfg) if kind == "cn_broad" else "trailing"

        if kind == "cn_broad":
            base_dates = _run_cn_broad(code, panel, start, end, cfg)
        elif kind == "cyb":
            base_dates = _run_cyb(panel, start, end)
        else:
            ukey = "ndx" if code == "NDX" else "spx"
            base_dates = _run_us(ukey, code, panel, start, end)

        redundant_ids = []
        for ind in indicators:
            cfg_key = ind.get("cfgKey") or ""
            iid = ind.get("id") or cfg_key
            if cfg_key not in _DISABLE_CFG:
                rows.append(
                    {
                        "code": code,
                        "name": name,
                        "sell_mode": sell_mode,
                        "indicator_id": iid,
                        "cfg_key": cfg_key,
                        "indicator_name": ind.get("name"),
                        "redundant": None,
                        "note": "无关闸映射，跳过",
                        "baseline_sells": len(base_dates),
                    }
                )
                continue

            if kind == "cn_broad":
                patched = deepcopy(cfg)
                patched[cfg_key] = _DISABLE_CFG[cfg_key]
                ab_dates = _run_cn_broad(code, panel, start, end, patched)
            elif kind == "cyb":
                # 创业板面板与 trailing 同源 env；仅 trailing 三键可消融
                ab_dates = base_dates
                if cfg_key in (
                    "sell_trailing_drawdown_pct",
                    "sell_min_unrealized_gain_pct",
                    "sell_trailing_min_hold_days",
                ):
                    import os

                    env_map = {
                        "sell_trailing_drawdown_pct": "CYB_SELL_TRAILING_DRAWDOWN_PCT",
                        "sell_min_unrealized_gain_pct": "CYB_SELL_MIN_UNREALIZED_GAIN_PCT",
                        "sell_trailing_min_hold_days": "CYB_SELL_TRAILING_MIN_HOLD_DAYS",
                    }
                    old = os.environ.get(env_map[cfg_key])
                    os.environ[env_map[cfg_key]] = str(_DISABLE_CFG[cfg_key])
                    try:
                        ab_dates = _run_cyb(panel, start, end)
                    finally:
                        if old is None:
                            os.environ.pop(env_map[cfg_key], None)
                        else:
                            os.environ[env_map[cfg_key]] = old
            else:
                ab_dates = base_dates

            redundant = ab_dates == base_dates
            if redundant:
                redundant_ids.append(iid)
            rows.append(
                {
                    "code": code,
                    "name": name,
                    "sell_mode": sell_mode,
                    "indicator_id": iid,
                    "cfg_key": cfg_key,
                    "indicator_name": ind.get("name"),
                    "redundant": redundant,
                    "baseline_sells": len(base_dates),
                    "ablated_sells": len(ab_dates),
                }
            )
        redundant_by_code[code] = redundant_ids

    return rows, redundant_by_code


def _write_outputs(rows, redundant_by_code, out_dir: Path):
    out_dir.mkdir(parents=True, exist_ok=True)
    jpath = out_dir / "sell_indicator_ablation.json"
    jpath.write_text(
        json.dumps({"rows": rows, "redundant_by_code": redundant_by_code}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    lines = [
        "# 卖出面板指标消融",
        "",
        "冗余判定：`关闸后 sell_dates` 与基线完全相同。",
        "",
        "| 指数 | 指标 | cfgKey | 基线卖次 | 关闸卖次 | 冗余 |",
        "|------|------|--------|----------|----------|------|",
    ]
    for r in rows:
        if r.get("note"):
            lines.append(
                f"| {r['code']} | {r.get('indicator_name')} | {r['cfg_key']} | — | — | 跳过 |"
            )
            continue
        red = "是" if r["redundant"] else "否"
        lines.append(
            f"| {r['code']} | {r.get('indicator_name')} | {r['cfg_key']} | "
            f"{r['baseline_sells']} | {r.get('ablated_sells')} | {red} |"
        )
    lines.extend(["", "## 建议从面板移除（按指数）", ""])
    for code, ids in redundant_by_code.items():
        lines.append(f"- **{code}**: {', '.join(ids) if ids else '（无）'}")
    (out_dir / "sell_indicator_ablation.md").write_text("\n".join(lines), encoding="utf-8")
    return jpath


def main() -> int:
    configure_stdout_utf8()
    parser = argparse.ArgumentParser()
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--start", default=DEFAULT_START)
    parser.add_argument("--end", default=None)
    args = parser.parse_args()
    rows, redundant = run_ablation(quick=args.quick, start=args.start, end=args.end)
    path = _write_outputs(rows, redundant, ROOT / "output" / "ablation")
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
