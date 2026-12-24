"""红利 B 闸门双指标消融实验（H30269）。

一次只动一个指标：固定另一指标为基线，对本指标做梯度，跑回测并对比
买入次数 / 最大回撤 / XIRR / 年化收益 / 触发-非触发后续收益差。

env 覆盖在独立子进程 worker 中注入并在 import 配置前生效，避免模块级
常量缓存导致消融失效。仅进程内生效，不写生产配置。

用法：
    python scripts/ablation_b_gate.py --quick          # 冒烟（缩短档位）
    python scripts/ablation_b_gate.py                  # 全量
    python scripts/ablation_b_gate.py --worker --spread 20 --pe 90 --out /tmp/x.json
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

# 允许以绝对路径直接运行 worker 子进程时导入仓库根模块
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

DIVIDEND_CODES = ["H30269"]
BASE_SPREAD = 20.0
BASE_PE = 90.0
SPREAD_LEVELS = [0, 20, 30, 40, 50]
PE_LEVELS = [100, 90, 80, 70]
LOOKAHEAD = 20  # 触发-非触发后续收益差：未来 20 交易日收益


def _worker(spread: float, pe: float, start: str, end: str | None, out: str) -> int:
    """单个组合：先注入 env，再 import 回测模块，输出 JSON。"""
    os.environ["DIVIDEND_B_STOP_SPREAD_PCT_FLOOR"] = str(spread)
    os.environ["DIVIDEND_B_STOP_PE_PCT_CEIL"] = str(pe)

    from backtest_buy_signals import get_panels
    from backtest_trade_signals import backtest_all
    from dividend_data import is_buy_signal_row

    panels = get_panels()
    results, _ = backtest_all(start, end, panels=panels)
    by_code = {r.code: r for r in results}

    payload = {"spread": spread, "pe": pe, "indices": {}}
    for code in DIVIDEND_CODES:
        r = by_code.get(code)
        row = {
            "buy_count": getattr(r, "buy_count", None) if r else 0,
            "max_drawdown_pct": getattr(r, "max_drawdown_pct", None) if r else None,
            "xirr_pct": getattr(r, "xirr_pct", None) if r else None,
            "annualized_return_pct": (
                getattr(r, "annualized_return_pct", None) if r else None
            ),
            "return_pct": getattr(r, "return_pct", None) if r else None,
        }
        panel = panels.dividend_panel(code)
        row["trigger_gap_pct"] = _trigger_gap(panel, code, is_buy_signal_row)
        payload["indices"][code] = row

    Path(out).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return 0


def _trigger_gap(panel, code, is_buy_fn) -> float | None:
    """买入信号日 vs 非信号日的未来 LOOKAHEAD 日收益差（百分点）。"""
    import pandas as pd

    if panel is None or panel.empty or "close" not in panel.columns:
        return None
    close = pd.to_numeric(panel["close"], errors="coerce")
    fwd = close.shift(-LOOKAHEAD) / close - 1.0
    flags = []
    for _, row in panel.iterrows():
        try:
            flags.append(bool(is_buy_fn(row, code)))
        except Exception:  # noqa: BLE001 - 单行信号异常按非触发处理
            flags.append(False)
    flags = pd.Series(flags, index=panel.index)
    valid = fwd.notna()
    trig = fwd[valid & flags]
    nontrig = fwd[valid & ~flags]
    if trig.empty or nontrig.empty:
        return None
    return (trig.mean() - nontrig.mean()) * 100.0


def _run_one(spread: float, pe: float, start: str, end: str | None, tmpdir: Path) -> dict:
    out = tmpdir / f"s{spread:g}_p{pe:g}.json"
    cmd = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--worker",
        "--spread", str(spread),
        "--pe", str(pe),
        "--start", start,
        "--out", str(out),
    ]
    if end:
        cmd += ["--end", end]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0 or not out.exists():
        raise RuntimeError(
            f"消融组合 spread={spread} pe={pe} 失败: {proc.stderr.strip()[-500:]}"
        )
    data = json.loads(out.read_text(encoding="utf-8"))
    if not data.get("indices") or all(
        v.get("buy_count") in (None, 0) for v in data["indices"].values()
    ):
        raise RuntimeError(f"消融组合 spread={spread} pe={pe} 无有效买入结果")
    return data


def _fmt(value, pct=False) -> str:
    if value is None:
        return "—"
    return f"{value:.2f}{'%' if pct else ''}"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--spread", type=float, default=BASE_SPREAD)
    parser.add_argument("--pe", type=float, default=BASE_PE)
    parser.add_argument("--start", default="2015-01-01")
    parser.add_argument("--end", default=None)
    parser.add_argument("--out", default="")
    parser.add_argument("--quick", action="store_true", help="冒烟：仅基线+各指标两端档")
    args = parser.parse_args(argv)

    if args.worker:
        return _worker(args.spread, args.pe, args.start, args.end, args.out)

    import tempfile

    spreads = [0, 50] if args.quick else SPREAD_LEVELS
    pes = [100, 70] if args.quick else PE_LEVELS
    combos = [(s, BASE_PE) for s in spreads] + [(BASE_SPREAD, p) for p in pes]
    combos = list(dict.fromkeys(combos))

    out_dir = Path("output/ablation")
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ablation-b-") as td:
        tmpdir = Path(td)
        runs = []
        for s, p in combos:
            print(f"运行消融: spread_floor={s:g}, pe_ceil={p:g}", flush=True)
            runs.append(_run_one(s, p, args.start, args.end, tmpdir))

    lines = [
        "# 红利 B 闸门双指标消融结果",
        "",
        f"回测区间：{args.start} ~ {args.end or 'present'}；后续收益差窗口 {LOOKAHEAD} 交易日。",
        "",
        "折价率：现有回测不产出该字段，本次不臆造口径，列为后续项。",
        "",
        "| 指标 | 档位 | 指数 | 买入次数 | 最大回撤 | XIRR | 年化收益 | 触发-非触发20日收益差 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for run in runs:
        tag = (
            "基线" if run["spread"] == BASE_SPREAD and run["pe"] == BASE_PE
            else (f"spread={run['spread']:g}" if run["pe"] == BASE_PE else f"pe={run['pe']:g}")
        )
        for code in DIVIDEND_CODES:
            row = run["indices"][code]
            lines.append(
                f"| {tag} | spread={run['spread']:g}/pe={run['pe']:g} | {code} | "
                f"{row['buy_count']} | {_fmt(row['max_drawdown_pct'], True)} | "
                f"{_fmt(row['xirr_pct'], True)} | {_fmt(row['annualized_return_pct'], True)} | "
                f"{_fmt(row['trigger_gap_pct'], True)} |"
            )
    md = "\n".join(lines) + "\n"
    path = out_dir / "b_gate_ablation.md"
    path.write_text(md, encoding="utf-8")
    print(f"\n消融对比表已保存: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
