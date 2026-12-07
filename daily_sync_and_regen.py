# -*- coding: utf-8 -*-
"""每日交易数据同步 + 条件重生成回测 HTML。

判定口径：仅当同步后 max(ts_point.trade_date) 严格大于同步前，才判定为
「拉到新数据」并重跑回测生成 HTML；否则跳过。不硬编码具体日期，
天然满足「拉刚结束的这一天」。

用法::

    python daily_sync_and_regen.py              # 正式：同步 → 判定 → 条件重生成
    python daily_sync_and_regen.py --dry-run    # 只判定并打印，不实际同步/回测

日志：output/daily_sync_and_regen.log（追加，位于 .gitignore 的 output/ 下）。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOG_PATH = ROOT / "output" / "daily_sync_and_regen.log"


def _configure_stdout() -> None:
    try:
        from market_data import configure_stdout_utf8

        configure_stdout_utf8()
    except Exception:  # noqa: BLE001 - 编码配置失败不影响主流程
        pass


def _max_trade_date() -> str | None:
    """只读连接取 ts_point 最大交易日；返回 ISO 字符串或 None。"""
    from duckdb_store import get_connection

    conn = get_connection(read_only=True)
    try:
        row = conn.execute("SELECT max(trade_date) FROM ts_point").fetchone()
    finally:
        conn.close()
    if not row or row[0] is None:
        return None
    return str(row[0])


def _log(msg: str) -> None:
    line = f"[{datetime.now().isoformat(timespec='seconds')}] {msg}"
    print(line, flush=True)
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception as exc:  # noqa: BLE001 - 日志失败不应使任务失败
        print(f"警告：写日志失败（结果不受影响）：{exc}", flush=True)


def should_regenerate(before: str | None, after: str | None) -> bool:
    """仅当同步后出现严格更新的交易日才需要重生成（纯函数，便于测试）。"""
    return after is not None and (before is None or after > before)


def _run(script: str, *extra_args: str) -> int:
    """以同一 Python 解释器、固定 cwd=仓库根运行子脚本，返回 rc。"""
    cmd = [sys.executable, str(ROOT / script), *extra_args]
    print(f"\n>>> 运行：{' '.join(cmd)}", flush=True)
    return subprocess.run(cmd, cwd=str(ROOT), check=False).returncode


def main(argv: list[str] | None = None) -> int:
    _configure_stdout()
    parser = argparse.ArgumentParser(description="每日交易数据同步 + 条件重生成回测HTML")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只判定是否拉到新数据，不实际同步/回测",
    )
    args = parser.parse_args(argv)

    _log("=" * 50)
    _log(f"开始每日任务（dry_run={args.dry_run}）")
    from config import CN_BROAD_INDICES, US_INDEX_KEYS
    _log(f"跟踪美股指数：{','.join(k.upper() for k in US_INDEX_KEYS)}")
    _log(f"跟踪A股宽基指数：{','.join(i['code'] for i in CN_BROAD_INDICES)}")

    try:
        before = _max_trade_date()
    except Exception as exc:  # noqa: BLE001
        _log(f"失败：读取同步前 max(trade_date) 异常：{exc}")
        return 2
    _log(f"同步前 max(trade_date)={before!r}")

    if not args.dry_run:
        # 阶段2 StockDB 依赖 stock_sdk（本机未装），跳过以让阶段1公网+阶段3入库完整执行
        rc = _run("sync_market_duckdb.py", "--skip-stockdb")
        if rc != 0:
            _log(f"失败：数据同步返回非零 rc={rc}，中止（不重生成）")
            return rc
        _log("数据同步完成（rc=0）")

    try:
        after = _max_trade_date()
    except Exception as exc:  # noqa: BLE001
        _log(f"失败：读取同步后 max(trade_date) 异常：{exc}")
        return 2
    _log(f"同步后 max(trade_date)={after!r}")

    if should_regenerate(before, after):
        _log("判定：拉到新数据 → 重生成回测 HTML")
        if not args.dry_run:
            rc = _run("backtest.py", "--mode", "trade")
            if rc != 0:
                _log(f"失败：回测返回非零 rc={rc}")
                return rc
            # 基准数据已随回测 HTML 内联生成，无需再单独导出 SQLite。
        else:
            _log("[dry-run] 跳过实际回测")
    else:
        _log("判定：无新数据 → 跳过重生成")

    _log("任务完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
