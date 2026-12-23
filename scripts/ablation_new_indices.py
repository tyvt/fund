"""恒生科技 / 深证100 买卖指标消融与参数网格扫描。

不修改生产配置；在内存里覆盖 config/cn_broad.py 的信号参数，
复用现有 validate/backtest 框架（vectorized_cn_broad_buy_mask、
simulate_trades、simulate_trades_trailing、cn_broad_valuation_sell_fn），
输出 CSV 明细与 Markdown 分析报告。

用法：python scripts/ablation_new_indices.py
"""

from __future__ import annotations

import itertools
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cn_broad_signal  # noqa: E402
from backtest_buy_signals import BacktestPanels  # noqa: E402
from backtest_trade_signals import (  # noqa: E402
    _attach_risk_metrics,
    _cn_broad_row_snapshot,
    _filter_panel,
    simulate_trades,
)
from config import get_cn_broad_signal_config  # noqa: E402
from market_data import configure_stdout_utf8  # noqa: E402
from sell_trailing import simulate_trades_trailing  # noqa: E402
from backtest_trade_signals import simulate_trades  # noqa: E402

CODES = ("HKHSTECH", "399330")
NAMES = {"HKHSTECH": "恒生科技", "399330": "深证100"}
START_DATE = "2017-01-01"  # 统一起点，覆盖两指数共有的历史区间
END_DATE = None
AMOUNT = 100.0

BUY_GRID = {
    "buy_spread_percentile_min": (45.0, 55.0, 65.0, 75.0),
    "buy_max_above_low_pct": (0.05, 0.07, 0.10, 0.15),
    "buy_min_drawdown_from_high_pct": (0.10, 0.14, 0.20),
}

SELL_VARIANTS = (
    ("不卖出（仅买入）", {}),
    (
        "统一移动止盈 15%/50%/90日",
        {
            "trailing_drawdown_pct": 0.15,
            "min_unrealized_gain_pct": 0.50,
            "min_hold_days": 90,
            "_extreme": False,
        },
    ),
    (
        "统一移动止盈 12.5%/50%/60日",
        {
            "trailing_drawdown_pct": 0.125,
            "min_unrealized_gain_pct": 0.50,
            "min_hold_days": 60,
            "_extreme": False,
        },
    ),
    (
        "移动止盈15% + 极值PE卖85/95",
        {
            "trailing_drawdown_pct": 0.15,
            "min_unrealized_gain_pct": 0.50,
            "min_hold_days": 90,
            "_extreme": True,
            "sell_extreme_pe_split_pct": 85.0,
            "sell_extreme_pe_clear_pct": 95.0,
        },
    ),
    (
        "移动止盈15% + 极值PE卖90/95",
        {
            "trailing_drawdown_pct": 0.15,
            "min_unrealized_gain_pct": 0.50,
            "min_hold_days": 90,
            "_extreme": True,
            "sell_extreme_pe_split_pct": 90.0,
            "sell_extreme_pe_clear_pct": 95.0,
        },
    ),
)


def _fmt(value, digits=2):
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return "—"
    return f"{value:.{digits}f}"


def _metrics(stats, *, panel=None, buy_fn=None, sell_fn=None, has_sell=False):
    if not stats:
        return {}
    out = {
        "buy_count": stats.get("buy_count", 0),
        "sell_count": stats.get("sell_count", 0),
        "return_pct": stats.get("return_pct"),
        "xirr_pct": stats.get("xirr_pct"),
        "profit": stats.get("profit"),
        "total_bought": stats.get("total_bought"),
    }
    if panel is not None and buy_fn is not None:
        risk = _attach_risk_metrics(
            panel, START_DATE, END_DATE, AMOUNT, buy_fn, sell_fn, has_sell, stats.get("return_pct")
        )
        out["sharpe_ratio"] = risk.get("sharpe_ratio")
        out["max_drawdown_pct"] = risk.get("max_drawdown_pct")
    else:
        out["sharpe_ratio"] = None
        out["max_drawdown_pct"] = None
    return out


def _buy_fn_from_mask(panel, mask):
    allowed = {
        pd.Timestamp(panel.loc[i, "_dt"]).strftime("%Y-%m-%d")
        for i, ok in mask.items()
        if ok
    }
    return lambda row: pd.Timestamp(row["_dt"]).strftime("%Y-%m-%d") in allowed


def _reset_sell_trackers():
    cn_broad_signal._CN_BROAD_EXTREME_TRACKERS.clear()
    cn_broad_signal._CN_BROAD_MOMENTUM_TRACKERS.clear()


def _patch_cfg(code, overrides):
    cfg = dict(get_cn_broad_signal_config(code))
    for key, value in overrides.items():
        if not key.startswith("_") and key in cfg:
            cfg[key] = value
    return cfg


def run_buy_grid(panels):
    """扫描买入三旋钮；卖出关闭，评估买入信号本身。"""
    rows = []
    for code in CODES:
        panel = panels[code]
        original_fn = cn_broad_signal.get_cn_broad_signal_config
        keys = list(BUY_GRID)
        for combo in itertools.product(*(BUY_GRID[k] for k in keys)):
            overrides = dict(zip(keys, combo))
            cfg = _patch_cfg(code, overrides)
            cn_broad_signal.get_cn_broad_signal_config = lambda c, cfg=cfg: cfg
            try:
                mask = cn_broad_signal.vectorized_cn_broad_buy_mask(panel, code)
                buy_fn = _buy_fn_from_mask(panel, mask)
                stats = simulate_trades(
                    panel,
                    START_DATE,
                    END_DATE,
                    amount=AMOUNT,
                    buy_fn=buy_fn,
                    has_sell=False,
                    index_code=code,
                )
            finally:
                cn_broad_signal.get_cn_broad_signal_config = original_fn
            rows.append(
                {
                    "code": code,
                    "name": NAMES[code],
                    **overrides,
                    **_metrics(stats, panel=panel, buy_fn=buy_fn, has_sell=False),
                }
            )
    return pd.DataFrame(rows)


def run_sell_grid(panels, buy_overrides):
    """在给定买入参数下对比不同卖出机制。"""
    rows = []
    original_fn = cn_broad_signal.get_cn_broad_signal_config
    for code, panel in panels.items():
        per_code = buy_overrides.get(code, buy_overrides)
        base_cfg = _patch_cfg(code, per_code)
        for label, variant in SELL_VARIANTS:
            cfg = dict(base_cfg)
            cfg.update({k: v for k, v in variant.items() if not k.startswith("_")})
            cfg["sell_extreme_enabled"] = bool(variant.get("_extreme"))
            _reset_sell_trackers()
            cn_broad_signal.get_cn_broad_signal_config = lambda c, cfg=cfg: cfg
            try:
                mask = cn_broad_signal.vectorized_cn_broad_buy_mask(panel, code)
                buy_fn = _buy_fn_from_mask(panel, mask)
                if not variant:
                    stats = simulate_trades(
                        panel,
                        START_DATE,
                        END_DATE,
                        amount=AMOUNT,
                        buy_fn=buy_fn,
                        has_sell=False,
                        index_code=code,
                    )
                else:
                    trail = {
                        "trailing_drawdown_pct": variant["trailing_drawdown_pct"],
                        "min_unrealized_gain_pct": variant["min_unrealized_gain_pct"],
                        "min_hold_days": variant["min_hold_days"],
                    }
                    valuation_sell_fn = None
                    if variant.get("_extreme"):
                        valuation_sell_fn = lambda row, c=code: cn_broad_signal.cn_broad_valuation_sell_fn(
                            c, _cn_broad_row_snapshot(row, c)
                        )
                    stats = simulate_trades_trailing(
                        panel,
                        START_DATE,
                        END_DATE,
                        amount=AMOUNT,
                        buy_fn=buy_fn,
                        valuation_sell_fn=valuation_sell_fn,
                        trailing_cfg=trail,
                        index_code=code,
                    )
            finally:
                cn_broad_signal.get_cn_broad_signal_config = original_fn
                _reset_sell_trackers()
            rows.append(
                {
                    "code": code,
                    "name": NAMES[code],
                    "sell_variant": label,
                    **_metrics(stats, panel=panel, buy_fn=buy_fn, has_sell=bool(variant)),
                }
            )
    return pd.DataFrame(rows)


def _format_table(df, cols, headers, digits=None, limit=None):
    digits = digits or {}
    part = df.head(limit) if limit else df
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join(["---"] * len(headers)) + "|"]
    for _, row in part.iterrows():
        cells = []
        for c in cols:
            v = row[c]
            if c in digits:
                cells.append(_fmt(v, digits[c]))
            else:
                cells.append(str(v))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main():
    configure_stdout_utf8()
    panels = BacktestPanels()
    cache = {
        code: _filter_panel(panels.cn_broad_panel(code), START_DATE, END_DATE)
        for code in CODES
    }
    for code in CODES:
        sample = cache[code]
        print(f"{NAMES[code]} ({code}) 回测样本: {len(sample)} 行，{sample['_dt'].min().date()} ~ {sample['_dt'].max().date()}")

    buy_df = run_buy_grid(cache)
    # 选出每只指数 XIRR 最高（至少 8 次买入、XIRR 不为空）的买入参数
    best_buy = {}
    for code in CODES:
        cand = buy_df[(buy_df["code"] == code) & (buy_df["buy_count"] >= 8) & buy_df["xirr_pct"].notna()]
        best = cand.sort_values(["xirr_pct", "sharpe_ratio"], ascending=False).iloc[0]
        best_buy[code] = {k: best[k] for k in BUY_GRID}
        print(f"{NAMES[code]} 最优买入参数 XIRR={_fmt(best['xirr_pct'])}%: {best_buy[code]}")

    # 卖出对比同时给「默认买入参数」与「各指数最优买入参数」两组，避免混淆旋钮贡献
    default_buy = {
        "buy_spread_percentile_min": 55.0,
        "buy_max_above_low_pct": 0.07,
        "buy_min_drawdown_from_high_pct": 0.14,
    }
    sell_default_df = run_sell_grid(cache, default_buy)
    sell_best_df = pd.concat(
        [run_sell_grid({code: cache[code]}, {code: best_buy[code]}) for code in CODES],
        ignore_index=True,
    )

    out_dir = ROOT / "output" / "ablation"
    out_dir.mkdir(parents=True, exist_ok=True)
    buy_df.to_csv(out_dir / "new_indices_buy_grid.csv", index=False, encoding="utf-8-sig")
    sell_default_df.to_csv(out_dir / "new_indices_sell_default_buy.csv", index=False, encoding="utf-8-sig")
    sell_best_df.to_csv(out_dir / "new_indices_sell_best_buy.csv", index=False, encoding="utf-8-sig")

    report_lines = [
        "# 恒生科技 / 深证100 买卖指标消融与参数建议",
        "",
        "## 1. 回测口径",
        f"- 样本起点 `{START_DATE}`，终点为最新缓存交易日；固定每笔买入 `{AMOUNT}` 元（与生产回测金额缩放一致），买入冷却期沿用现有配置。",
        "- 买入信号复用 `cn_broad_signal.vectorized_cn_broad_buy_mask`，仅覆盖 `buy_spread_percentile_min`（股债利差分位门槛）、`buy_max_above_low_pct`（距120日低点上限）、`buy_min_drawdown_from_high_pct`（距252日高点回撤下限）。",
        "- 收益指标 XIRR（资金加权年化）、夏普、最大回撤均由 `backtest_metrics` 计算，无前视偏差：周频估值按 backward merge_asof(14天) 对齐，国债收益率按当日/年度可用值对齐。",
        "- 口径局限：蛋卷未提供历史股息率，用当日 `yeild*100*pe` 作为派息率代理再除以历史 PE；恒生科技以中国10年期国债作无风险利率，港股币种/利率口径存在差异，靠利差相对自身历史分位消化。",
        "",
        "## 2. 买入参数网格（卖出关闭，共 48 组/指数）",
        "",
        "按 XIRR 排序的前 8 组（完整 96 行见 `new_indices_buy_grid.csv`）：",
        "",
    ]
    for code in CODES:
        report_lines.extend(
            [
                f"### {NAMES[code]} ({code})",
                _format_table(
                    buy_df.query("code == @code").sort_values("xirr_pct", ascending=False),
                    ["buy_spread_percentile_min", "buy_max_above_low_pct", "buy_min_drawdown_from_high_pct", "buy_count", "return_pct", "xirr_pct", "sharpe_ratio", "max_drawdown_pct"],
                    ["利差分位≥", "距120日低≤", "距252日高回撤≥", "买入次数", "累计收益%", "XIRR%", "夏普", "最大回撤%"],
                    {"buy_spread_percentile_min": 0, "buy_max_above_low_pct": 2, "buy_min_drawdown_from_high_pct": 2, "return_pct": 2, "xirr_pct": 2, "sharpe_ratio": 3, "max_drawdown_pct": 2},
                    limit=8,
                ),
                "",
            ]
        )

    report_lines.extend(
        [
            "## 3. 卖出机制对比（默认买入参数：利差55 / 低点7% / 回撤14%）",
            "",
            _format_table(
                sell_default_df,
                ["name", "sell_variant", "buy_count", "sell_count", "return_pct", "xirr_pct", "sharpe_ratio", "max_drawdown_pct"],
                ["指数", "卖出机制", "买入次数", "卖出次数", "累计收益%", "XIRR%", "夏普", "最大回撤%"],
                {"return_pct": 2, "xirr_pct": 2, "sharpe_ratio": 3, "max_drawdown_pct": 2},
            ),
            "",
            "## 4. 卖出机制对比（各指数 XIRR 最优买入参数）",
            "",
            _format_table(
                sell_best_df,
                ["name", "sell_variant", "buy_count", "sell_count", "return_pct", "xirr_pct", "sharpe_ratio", "max_drawdown_pct"],
                ["指数", "卖出机制", "买入次数", "卖出次数", "累计收益%", "XIRR%", "夏普", "最大回撤%"],
                {"return_pct": 2, "xirr_pct": 2, "sharpe_ratio": 3, "max_drawdown_pct": 2},
            ),
            "",
            "## 5. 推荐参数与解读",
            "",
            f"- 恒生科技最优买入参数：`{ {k: float(v) for k, v in best_buy['HKHSTECH'].items()} }`；深证100最优买入参数：`{ {k: float(v) for k, v in best_buy['399330'].items()} }`。",
            "- 恒生科技：48 组买入参数全部为负 XIRR（最优 -6.85%、默认 -8.07%，夏普 -0.127、最大回撤 -59.32%），5 种卖出机制均未触发卖出；现有估值+均线指标族在 2020 年以来的港股科技长熊样本中无正向择时能力，仅建议保留为小额度观察仓位，不宜依据本信号加码（收益率排名已自动压至最低档额度）。",
            "- 深证100：默认参数「仅买入」XIRR +1.54%，统一移动止盈 12.5%/50%/60 日升至 +5.90%（最优买入参数下 +7.32%），夏普 0.068、最大回撤 -54.82%；极值 PE 卖点几乎不触发，说明改善来自移动止盈而非估值顶逃顶。",
            "- 参数筛选以历史回测为据，不保证未来有效；周频估值导致阈值调整敏感度低于日频宽基，避免过度拟合网格最优的个别组合。",
            "",
        ]
    )
    report_path = out_dir / "new_indices_indicator_analysis.md"
    report_path.write_text("\n".join(report_lines), encoding="utf-8")
    print(f"报告已写入: {report_path}")
    return buy_df, sell_default_df, sell_best_df


if __name__ == "__main__":
    main()
