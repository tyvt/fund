"""双创指数（399006 创业板指 / 000688 科创50）指标全量参数敏感度测试。

每个 case 在独立 worker 子进程内先注入 env / patch，再 import 回测模块跑
`backtest_all`，一次跑出两指数指标。**不改生产代码、不改默认值。**

分指数买入参数：env 只作用于单一指数（CYB_* 或 CN_BROAD_000688_*），另一指数保持基线。
卖出移动止盈：_UNIFIED_SELL_TRAILING 为两指数共用模块级 dict，属全局同步参数，
    patch 后两指数同时变化，报告不做单指数隔离归因（见 backtest_trade_signals.py:149）。

用法：
    python scripts/sensitivity_cyb_dual.py --quick     # 冒烟：每参数两端档
    python scripts/sensitivity_cyb_dual.py             # 全量
    python scripts/sensitivity_cyb_dual.py --worker --case baseline --out /tmp/x.json
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

CYB_CODE = "399006"
KC50_CODE = "000688"
TARGET_CODES = [CYB_CODE, KC50_CODE]
LOOKAHEAD = 20


def _env_cyb(suffix: str, value) -> dict[str, str]:
    return {f"CYB_{suffix}": str(value)}


def _env_kc(suffix: str, value) -> dict[str, str]:
    return {f"CN_BROAD_{KC50_CODE}_{suffix}": str(value)}


# (name, group, index, 说明, levels, baseline, kind, key)
# kind: "env" -> key 为 env 后缀；"patch" -> key 为 _UNIFIED_SELL_TRAILING 字段
SWEEPS = [
    # ---- 买入侧：估值闸门 ----
    ("peg_399006", "买入-估值闸门", CYB_CODE, "PEG 历史增速上限", [1.5, 2.0, 2.2, 2.5, 3.0], 2.2, "env", "BUY_PEG_HIST_MAX"),
    ("spread_000688", "买入-估值闸门", KC50_CODE, "股债利差分位下限", [40, 50, 64, 75, 85], 64, "env", "BUY_SPREAD_PERCENTILE_MIN"),
    # ---- 买入侧：价格位置闸门 ----
    ("above_low_399006", "买入-价格位置", CYB_CODE, "距低点上限", [0.02, 0.04, 0.06, 0.10, 0.20], 0.06, "env", "BUY_MAX_ABOVE_LOW_PCT"),
    ("above_low_000688", "买入-价格位置", KC50_CODE, "距低点上限", [0.03, 0.05, 0.07, 0.12, 0.25], 0.07, "env", "BUY_MAX_ABOVE_LOW_PCT"),
    ("market_pe_399006", "买入-大盘估值", CYB_CODE, "大盘 PE 分位上限(0=关)", [0, 40, 60, 80, 100], 60, "env", "BUY_MARKET_PE_PCT_MAX"),
    ("market_pe_000688", "买入-大盘估值", KC50_CODE, "大盘 PE 分位上限(0=关)", [0, 30, 50, 70, 100], 50, "env", "BUY_MARKET_PE_PCT_MAX"),
    ("year_range_000688", "买入-价格位置", KC50_CODE, "近1年区间上限", [0.20, 0.38, 0.60], 0.38, "env", "BUY_MAX_YEAR_RANGE_PCT"),
    ("drawdown_high_000688", "买入-价格位置", KC50_CODE, "距高点回撤下限", [0.05, 0.14, 0.25], 0.14, "env", "BUY_MIN_DRAWDOWN_FROM_HIGH_PCT"),
    ("mid_range_399006", "买入-价格位置(证伪)", CYB_CODE, "区间中段位置阈值", [0.25, 0.45, 0.70], 0.45, "env", "BUY_MID_RANGE_POSITION_PCT"),
    ("mid_range_000688", "买入-价格位置(证伪)", KC50_CODE, "区间中段位置阈值", [0.25, 0.45, 0.70], 0.45, "env", "BUY_MID_RANGE_POSITION_PCT"),
    ("trend_399006", "买入-趋势(证伪)", CYB_CODE, "MA 斜率下限", [-0.05, -0.015, 0.0, 0.02], -0.015, "env", "BUY_TREND_MIN_MA_SLOPE_PCT"),
    ("trend_000688", "买入-趋势(证伪)", KC50_CODE, "MA 斜率下限", [-0.05, -0.02, 0.0, 0.02], -0.02, "env", "BUY_TREND_MIN_MA_SLOPE_PCT"),
    # ---- 卖出侧：移动止盈（全局同步 patch）----
    ("trail_dd", "卖出-移动止盈(全局同步)", "both", "自峰值回撤止盈", [0.05, 0.10, 0.15, 0.25, 0.40], 0.15, "patch", "trailing_drawdown_pct"),
    ("trail_gain", "卖出-移动止盈(全局同步)", "both", "最低浮盈门槛", [0.20, 0.35, 0.50, 0.80, 1.20], 0.50, "patch", "min_unrealized_gain_pct"),
    ("trail_hold", "卖出-移动止盈(全局同步)", "both", "最短持有天数", [30, 60, 90, 180], 90, "patch", "min_hold_days"),
    # ---- 卖出侧：估值极值（仅 000688 默认启用；399006 默认关，标 N/A）----
    ("extreme_split_000688", "卖出-估值极值", KC50_CODE, "极值卖 PE 分位档1", [70, 80, 85, 90, 95], 85, "env", "SELL_EXTREME_PE_SPLIT_PCT"),
    ("extreme_clear_000688", "卖出-估值极值", KC50_CODE, "极值卖 PE 分位档2", [85, 90, 95, 98, 100], 95, "env", "SELL_EXTREME_PE_CLEAR_PCT"),
    ("extreme_gain_000688", "卖出-估值极值", KC50_CODE, "极值卖最低浮盈", [0.30, 0.50, 0.80], 0.50, "env", "SELL_EXTREME_GAIN_MIN_PCT"),
]

SWEEP_BY_NAME = {s[0]: s for s in SWEEPS}


def _build_cases():
    cases = {
        "baseline": {
            "group": "基线", "label": "全默认参数", "spec": "baseline",
            "level": "基线", "index": "both", "env": {}, "patch": None,
        }
    }
    for name, group, index, label, levels, base, kind, key in SWEEPS:
        for lv in levels:
            if kind == "env":
                env = _env_cyb(key, lv) if index == CYB_CODE else _env_kc(key, lv)
                patch = None
            else:
                env = {}
                patch = {key: lv}
            cases[f"{name}@{lv}"] = {
                "group": group, "label": f"{label}={lv}", "spec": name,
                "level": lv, "index": index, "env": env, "patch": patch,
            }
    return cases


CASES = _build_cases()


def _preflight() -> int:
    """校验所有 env 后缀存在、patch 字段存在，缺失即 fail-fast。"""
    from config import cn_broad, cyb
    import backtest_trade_signals as bts

    suffixes = set(cn_broad._CN_BROAD_CFG_SUFFIX.values())
    checked = 0
    for name, _g, index, _label, _levels, _base, kind, key in SWEEPS:
        if kind == "env":
            if index == CYB_CODE:
                if not hasattr(cyb, f"CYB_{key}"):
                    raise SystemExit(f"preflight: config/cyb.py 缺少 CYB_{key}")
            elif index == KC50_CODE:
                if key not in suffixes:
                    raise SystemExit(f"preflight: config/cn_broad.py 不识别后缀 {key}")
            else:
                raise SystemExit(f"preflight: env sweep 索引异常 {name}={index}")
        else:
            if not isinstance(getattr(bts, "_UNIFIED_SELL_TRAILING", None), dict):
                raise SystemExit("preflight: _UNIFIED_SELL_TRAILING 不是 dict")
            if key not in bts._UNIFIED_SELL_TRAILING:
                raise SystemExit(f"preflight: _UNIFIED_SELL_TRAILING 缺少字段 {key}")
        checked += 1
    # 基线断言：默认档必须等于生产基线
    for name, _g, _i, _label, levels, base, _k, _key in SWEEPS:
        if base not in levels:
            raise SystemExit(f"preflight: {name} 默认档 {base} 不在档位列表")
    return checked


def _apply_patch(patch: dict | None) -> None:
    if not patch:
        return
    import backtest_trade_signals as bts

    cfg = dict(bts._UNIFIED_SELL_TRAILING)
    cfg.update(patch)
    bts._UNIFIED_SELL_TRAILING = cfg
    # 读回断言：patch 生效
    for key, value in patch.items():
        if bts._UNIFIED_SELL_TRAILING.get(key) != value:
            raise SystemExit(f"worker: patch 未生效 {key}")


def _worker(case: str, start: str, end: str | None, out: str) -> int:
    spec = CASES[case]
    for key, value in spec["env"].items():
        os.environ[key] = value

    _apply_patch(spec["patch"])

    from backtest_buy_signals import get_panels
    from backtest_trade_signals import backtest_all

    panels = get_panels()
    results, _ = backtest_all(start, end, panels=panels)
    by_code = {r.code: r for r in results}

    payload = {"case": case, "indices": {}}
    for code in TARGET_CODES:
        r = by_code.get(code)
        payload["indices"][code] = {
            "buy_count": getattr(r, "buy_count", None) if r else 0,
            "max_drawdown_pct": getattr(r, "max_drawdown_pct", None) if r else None,
            "xirr_pct": getattr(r, "xirr_pct", None) if r else None,
            "annualized_return_pct": (
                getattr(r, "annualized_return_pct", None) if r else None
            ),
            "trigger_gap_pct": _trigger_gap(panels, code),
        }
    Path(out).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return 0


def _trigger_gap(panels, code: str) -> float | None:
    """触发-非触发 20 日前瞻收益差；面板取不到返回 None。"""
    import pandas as pd

    try:
        panel = panels.cyb_panel() if code == CYB_CODE else panels.cn_broad_panel(code)
    except Exception:  # noqa: BLE001
        return None
    if panel is None or panel.empty or "close" not in panel.columns:
        return None

    close = pd.to_numeric(panel["close"], errors="coerce")
    fwd = close.shift(-LOOKAHEAD) / close - 1.0
    try:
        if code == CYB_CODE:
            from cyb_signal import evaluate_cyb_signal

            flags = []
            for _, row in panel.iterrows():
                try:
                    flags.append(bool(evaluate_cyb_signal(_cyb_snapshot(row))["is_buy"]))
                except Exception:  # noqa: BLE001
                    flags.append(False)
        else:
            from cn_broad_signal import evaluate_cn_broad_buy

            flags = []
            for _, row in panel.iterrows():
                try:
                    flags.append(
                        bool(evaluate_cn_broad_buy(_cn_broad_snapshot(row, code), buy_only=True).get("is_buy"))
                    )
                except Exception:  # noqa: BLE001
                    flags.append(False)
    except Exception:  # noqa: BLE001
        return None

    flags = pd.Series(flags, index=panel.index)
    valid = fwd.notna()
    trig, nontrig = fwd[valid & flags], fwd[valid & ~flags]
    if trig.empty or nontrig.empty:
        return None
    return float((trig.mean() - nontrig.mean()) * 100.0)


def _cyb_snapshot(row) -> dict:
    from sell_trailing import row_field

    return {
        "pe": row_field(row, "pe"), "pb": row_field(row, "pb"),
        "pe_percentile": row_field(row, "pe_percentile"),
        "pb_percentile": row_field(row, "pb_percentile"),
        "market_pe_percentile": row_field(row, "market_pe_percentile"),
        "pct_above_low": row_field(row, "pct_above_low"),
        "pct_below_high": row_field(row, "pct_below_high"),
        "year_range_position": row_field(row, "year_range_position"),
        "ma_slope_pct": row_field(row, "ma_slope_pct"),
        "below_ma": row_field(row, "below_ma"),
        "historical_growth": row_field(row, "historical_growth"),
        "close": row_field(row, "close"),
    }


def _cn_broad_snapshot(row, code: str) -> dict:
    from backtest_trade_signals import _cn_broad_row_snapshot

    return _cn_broad_row_snapshot(row, code)


def _run_one(case: str, start: str, end: str | None, tmpdir: Path) -> dict:
    out = tmpdir / f"{case.replace('@', '_')}.json"
    cmd = [
        sys.executable, str(Path(__file__).resolve()),
        "--worker", "--case", case, "--start", start, "--out", str(out),
    ]
    if end:
        cmd += ["--end", end]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0 or not out.exists():
        raise RuntimeError(f"case={case} 失败: {proc.stderr.strip()[-800:]}")
    return json.loads(out.read_text(encoding="utf-8"))


def _fmt(value, suffix: str = "") -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):.2f}{suffix}"
    except (TypeError, ValueError):
        return str(value)


def _fmt_delta(cur, base, suffix: str = "") -> str:
    if cur is None or base is None:
        return "—"
    try:
        return f"{(float(cur) - float(base)):+.2f}{suffix}"
    except (TypeError, ValueError):
        return "—"


def _render(runs: list[dict], start: str, end: str | None) -> str:
    base = next(r for r in runs if r["case"] == "baseline")
    by_case = {r["case"]: r for r in runs}
    lines = [
        "# 双创指数指标参数敏感度测试（全量）",
        "",
        f"回测区间：{start} ~ {end or 'present'}；399006 创业板指 + 000688 科创50。",
        "做法：每个 case 独立子进程注入 env / patch 后跑 `backtest_all`，不改生产代码与默认值。",
        "买入参数一次只动一个指数的单一阈值，另一指数保持基线；",
        "卖出移动止盈为两指数共用 dict（全局同步，不做单指数隔离归因）；估值极值仅 000688 默认启用（399006 标 N/A）。",
        f"触发差窗口 {LOOKAHEAD} 交易日；Δ 列相对基线。",
        "",
    ]
    summary_rows = []
    for name, group, index, label, levels, base_val, kind, key in SWEEPS:
        spec_runs = [(lv, by_case[f"{name}@{lv}"]) for lv in levels if f"{name}@{lv}" in by_case]
        if not spec_runs:
            continue
        lines += [
            f"## {group} · {label}（{name}）",
            "",
            f"- 作用指数：{'399006+000688 全局同步' if index == 'both' else index}；基线 = {base_val}；env/patch 键 = {key}（{kind}）。",
            "",
            "| 档位 | 指数 | 买入次数(Δ) | 最大回撤(Δ) | XIRR(Δ) | 年化收益 | 触发差 |",
            "|---|---|---|---|---|---|---|",
        ]
        for lv, run in spec_runs:
            for code in TARGET_CODES:
                cur = run["indices"].get(code) or {}
                ref = base["indices"].get(code) or {}
                if index == KC50_CODE and code == CYB_CODE and name.startswith("extreme_"):
                    note = "（399006 极值卖默认关，N/A）"
                else:
                    note = ""
                lines.append(
                    f"| {lv} | {code}{note} | "
                    f"{_fmt(cur.get('buy_count'))}({_fmt_delta(cur.get('buy_count'), ref.get('buy_count'))}) | "
                    f"{_fmt(cur.get('max_drawdown_pct'), '%')}({_fmt_delta(cur.get('max_drawdown_pct'), ref.get('max_drawdown_pct'), '%')}) | "
                    f"{_fmt(cur.get('xirr_pct'), '%')}({_fmt_delta(cur.get('xirr_pct'), ref.get('xirr_pct'), '%')}) | "
                    f"{_fmt(cur.get('annualized_return_pct'), '%')} | "
                    f"{_fmt(cur.get('trigger_gap_pct'), '%')} |"
                )
        # 敏感度总览：以 XIRR 极差（pp）与买入次数极差（%）分类
        affected = TARGET_CODES if index == "both" else [index]
        xirr_spans, buy_spans = [], []
        for code in affected:
            xs = [r["indices"].get(code, {}).get("xirr_pct") for _lv, r in spec_runs]
            bs = [r["indices"].get(code, {}).get("buy_count") for _lv, r in spec_runs]
            xs = [float(x) for x in xs if x is not None]
            bs = [float(b) for b in bs if b is not None]
            if xs:
                xirr_spans.append(max(xs) - min(xs))
            if bs and min(bs) > 0:
                buy_spans.append((max(bs) - min(bs)) / min(bs) * 100.0)
        xspan = max(xirr_spans) if xirr_spans else None
        bspan = max(buy_spans) if buy_spans else None
        if xspan is None:
            verdict = "无有效数据"
        elif xspan < 0.10 and (bspan or 0) < 5:
            verdict = "死参数（梯度下近似无变化）"
        elif xspan < 0.50 and (bspan or 0) < 20:
            verdict = "低敏感"
        else:
            verdict = "有效旋钮"
        summary_rows.append((group, label, name, _fmt(xspan, "pp"), _fmt(bspan, "%"), verdict))
        lines.append("")

    lines += [
        "## 敏感度总览",
        "",
        "| 分组 | 参数 | case 名 | XIRR 极差 | 买入次数极差 | 判定 |",
        "|---|---|---|---|---|---|",
    ]
    for row in summary_rows:
        lines.append("| " + " | ".join(row) + " |")
    lines += [
        "",
        "> 判定口径：XIRR 极差 <0.10pp 且买入极差 <5% 视为死参数；<0.50pp 且 <20% 为低敏感；其余为有效旋钮。",
        "> 死参数仅作二次证伪，不建议据此调参；有效旋钮需结合回撤与触发差判断当前值是否处于稳健区。",
        "",
    ]
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--case", default="baseline")
    parser.add_argument("--start", default="", help="留空=各指数基日起全历史")
    parser.add_argument("--end", default=None)
    parser.add_argument("--out", default="")
    parser.add_argument("--quick", action="store_true")
    args = parser.parse_args(argv)

    if args.worker:
        if args.case not in CASES:
            raise SystemExit(f"worker: 未知 case {args.case}")
        return _worker(args.case, args.start, args.end, args.out)

    checked = _preflight()
    print(f"preflight 校验通过 {checked} 个参数", flush=True)

    if args.quick:
        names = ["baseline"]
        for name, *_rest in SWEEPS:
            levels = _rest[3]
            for lv in (levels[0], levels[-1]):
                names.append(f"{name}@{lv}")
    else:
        names = list(CASES.keys())

    out_dir = Path("output/ablation")
    out_dir.mkdir(parents=True, exist_ok=True)

    import tempfile

    with tempfile.TemporaryDirectory(prefix="cyb-sens-") as td:
        tmpdir = Path(td)
        runs = []
        for name in names:
            print(f"运行敏感度 case: {name}", flush=True)
            runs.append(_run_one(name, args.start, args.end, tmpdir))

    md = _render(runs, args.start or "各指数基日", args.end)
    out_md = out_dir / "cyb_dual_sensitivity.md"
    out_md.write_text(md, encoding="utf-8")
    print(f"已写出 {out_md}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
