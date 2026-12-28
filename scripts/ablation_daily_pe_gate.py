"""科创50（000688）日频 PE 分位闸门阈值消融。

- 基准：现行蛋卷周频 PE≤60 + 蛋卷周频 PB≤15（config/cn_broad.py）。
- 候选：关周频 PE 闸，改用中证 perf 真实日频 rolling_pe 派生的 pe_percentile
  （buy_pe_percentile_max 网格 0/10/…/100，0 表示关闸），PB 维持周频≤15。
- 口径：2015-01-01 起（面板实际起点 2020-07-23）、官方买卖回测与涨跌缩放金额，
  与 `python backtest.py -m trade --start 2015-01-01` 一致。
- 产物：output/ablation/daily_pe_gate.md（实算生成，不预填阈值）。

用法：
    python scripts/ablation_daily_pe_gate.py
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import backtest_trade_signals as bts  # noqa: E402
import config.cn_broad as cn_broad_cfg  # noqa: E402
from backtest_buy_signals import (  # noqa: E402
    get_backtest_buy_amount,
    get_panels,
    resolve_backtest_amounts,
)

CODE = "000688"
DEFAULT_START = "20150101"
GRID = [0, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100]
PB_WEEKLY_LIMIT = 15.0
BASE_WEEKLY_PE_LIMIT = 60.0
MIN_BUY_RATIO = 0.30
MAX_MDD_WORSEN_PP = 2.0


def _set_thresholds(*, weekly_pe: float, daily_pe: float, weekly_pb: float) -> None:
    cfg = cn_broad_cfg._CN_BROAD_PER_INDEX_DEFAULTS[CODE]
    cfg["buy_weekly_pe_pct_max"] = float(weekly_pe)
    cfg["buy_pe_percentile_max"] = float(daily_pe)
    cfg["buy_weekly_pb_pct_max"] = float(weekly_pb)
    cn_broad_cfg.get_cn_broad_signal_config.cache_clear()


def _run_case(panel, amounts, start: str, end: str | None, val_col: str) -> dict:
    # 每次阈值变更后重新生成信号函数，避免 _cached_signal_pair 复用旧阈值结果
    buy_fn, sell_fn = bts._cn_broad_signal_fns(CODE)
    sell_on = bts.cn_broad_any_sell_enabled(CODE)
    trailing_cfg = bts._cn_broad_trailing_cfg(CODE) if sell_on else None
    amt = get_backtest_buy_amount(CODE, amounts)
    sim_amt = bts._resolve_trade_amount(CODE, amt, amounts, panel, start, end, buy_fn)
    stats = bts._run_index_trades(
        panel,
        CODE,
        start,
        end,
        sim_amt,
        buy_fn,
        sell_fn,
        sell_on,
        trailing_cfg=trailing_cfg,
        valuation_price_col=val_col,
    )
    if not stats:
        return {}
    metrics = bts._attach_risk_metrics(
        panel,
        start,
        end,
        amt,
        buy_fn,
        sell_fn,
        sell_on,
        stats.get("return_pct"),
        valuation_price_col=val_col,
        stats=stats,
    )
    metrics.pop("trading_days", None)
    stats.update(metrics)
    return {
        "buy_count": stats.get("buy_count"),
        "sell_count": stats.get("sell_count"),
        "return_pct": stats.get("return_pct"),
        "xirr_pct": stats.get("xirr_pct"),
        "sharpe_ratio": stats.get("sharpe_ratio"),
        "max_drawdown_pct": stats.get("max_drawdown_pct"),
    }


def _fmt(value, suffix: str = "", digits: int = 2) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):.{digits}f}{suffix}"
    except (TypeError, ValueError):
        return str(value)


def _pick_best(rows: list[dict], base: dict) -> dict | None:
    """护栏：买次≥基线30%、MDD 恶化≤2pp；XIRR/夏普等权最优，优先 |ΔXIRR|≤1pp。"""
    base_buys = base.get("buy_count") or 0
    base_mdd = base.get("max_drawdown_pct")
    base_xirr = base.get("xirr_pct")
    eligible = []
    for r in rows:
        if r["daily_pe"] <= 0:
            continue
        m = r["metrics"]
        buys = m.get("buy_count") or 0
        mdd = m.get("max_drawdown_pct")
        xirr = m.get("xirr_pct")
        sharpe = m.get("sharpe_ratio")
        if xirr is None or sharpe is None:
            continue
        if buys < max(1, base_buys * MIN_BUY_RATIO):
            continue
        if base_mdd is not None and mdd is not None and mdd < base_mdd - MAX_MDD_WORSEN_PP:
            continue
        within_1pp = base_xirr is None or abs(xirr - base_xirr) <= 1.0
        score = (1 if within_1pp else 0) * 100 + xirr / 10.0 + sharpe
        eligible.append((score, r))
    if not eligible:
        return None
    return max(eligible, key=lambda p: p[0])[1]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default=DEFAULT_START)
    parser.add_argument("--end", default=None)
    parser.add_argument("--out", default="output/ablation/daily_pe_gate.md")
    args = parser.parse_args()

    panels = get_panels()
    amounts = resolve_backtest_amounts(panels=panels)
    panel = panels.cn_broad_panel(CODE)
    val_col = "total_return_close" if "total_return_close" in panel.columns else "close"

    _set_thresholds(weekly_pe=BASE_WEEKLY_PE_LIMIT, daily_pe=0.0, weekly_pb=PB_WEEKLY_LIMIT)
    base = _run_case(panel, amounts, args.start, args.end, val_col)

    rows = []
    for pe in GRID:
        _set_thresholds(weekly_pe=0.0, daily_pe=pe, weekly_pb=PB_WEEKLY_LIMIT)
        metrics = _run_case(panel, amounts, args.start, args.end, val_col)
        rows.append({"daily_pe": pe, "metrics": metrics})

    best = _pick_best(rows, base)
    lines = [
        "# 科创50 日频 PE 分位闸门消融",
        "",
        f"- 口径：2015-01-01 起（面板实际起点 {panel['date'].min()}）、官方买卖回测与涨跌缩放金额，估值列 `{val_col}`。",
        f"- 固定：周频 PB≤{PB_WEEKLY_LIMIT:g}；周频 PE 关闭，改用日频 `pe_percentile`（中证 perf `rolling_pe` 派生）。",
        f"- 护栏：买次≥基线 30%、最大回撤恶化≤{MAX_MDD_WORSEN_PP:g}pp；优先 |ΔXIRR|≤1pp，再按 XIRR/夏普综合最优。",
        "",
        "## 基线（现行周频 PE≤60 + 周频 PB≤15）",
        "",
        f"- 买 {base.get('buy_count')} / 卖 {base.get('sell_count')} / 收益 {_fmt(base.get('return_pct'), '%')} / "
        f"XIRR {_fmt(base.get('xirr_pct'), '%')} / 夏普 {_fmt(base.get('sharpe_ratio'))} / "
        f"MDD {_fmt(base.get('max_drawdown_pct'), '%')}",
        "",
        "## 日频 PE 分位网格",
        "",
        "| 日频PE分位上限 | 买次 | 卖次 | 收益 | XIRR | 夏普 | 最大回撤 | ΔXIRR(pp) |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    base_xirr = base.get("xirr_pct")
    for r in rows:
        m = r["metrics"]
        delta = (
            f"{m['xirr_pct'] - base_xirr:+.2f}"
            if m.get("xirr_pct") is not None and base_xirr is not None
            else "—"
        )
        lines.append(
            f"| {r['daily_pe']:g} | {m.get('buy_count', '—')} | {m.get('sell_count', '—')} | "
            f"{_fmt(m.get('return_pct'), '%')} | {_fmt(m.get('xirr_pct'), '%')} | "
            f"{_fmt(m.get('sharpe_ratio'))} | {_fmt(m.get('max_drawdown_pct'), '%')} | {delta} |"
        )
    lines.extend(["", "## 选定档", ""])
    if best:
        m = best["metrics"]
        lines.append(
            f"- `buy_pe_percentile_max = {best['daily_pe']:g}`：买 {m.get('buy_count')} / 卖 {m.get('sell_count')} / "
            f"收益 {_fmt(m.get('return_pct'), '%')} / XIRR {_fmt(m.get('xirr_pct'), '%')} / "
            f"夏普 {_fmt(m.get('sharpe_ratio'))} / MDD {_fmt(m.get('max_drawdown_pct'), '%')}"
        )
    else:
        lines.append("- 无满足护栏的候选档，需人工复核。")
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
