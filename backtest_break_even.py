"""回本时间极端测试（仅定投口径，不含卖出）。

逐日追踪「累计投入本金 vs 账户市值」时间序列，计算：
- 回本所需交易日（先经历浮亏后首次回升至累计本金以上，距首笔买入；全程未水下记 0 日）
- 最长水下持续时间（连续浮亏天数）
- 最深浮亏比例与浮亏最深点日期
- 最低点时持仓成本、资金使用率与是否在底部前耗尽

三策略对比：系统低位定投 / 无脑普通日定投 / 首日一次性买入（同总本金）。
仅输出 output/backtest/break_even.md，不写入回测面板 HTML。
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pandas as pd

from config import BACKTEST_OUTPUT_DIR

# 统一区间总投入本金（元）
BUDGET = 100_000.0
# 系统低位定投：相对滚动高点的回撤达到该比例开始加码
LOW_BUY_TRIGGER = 0.05
# 加码敏感度：权重 = 1 + SENS * 回撤深度
LOW_BUY_SENSITIVITY = 6.0
TRAILING_HIGH_DAYS = 252

DIVIDEND_CODES = ("H30269", "000922", "930955")
US_KEYS = ("ndx", "spx")
ALL_CODES = ("NDX", "SPX", *DIVIDEND_CODES)

INDEX_NAMES = {
    "NDX": "纳斯达克100",
    "SPX": "标普500",
    "H30269": "中证红利低波动",
    "000922": "中证红利",
    "930955": "红利低波100",
}

# (起始, 结束, 说明)
SCENARIOS = {
    "peak": {
        "NDX": ("2000-03-24", "2009-12-31", "科网泡沫顶（FRED 全历史）"),
        "SPX": ("2007-10-09", "2013-12-31", "金融危机前顶（SPX 公开数据自 2004 起，无法覆盖 2000 顶）"),
        "H30269": ("2015-06-12", "2020-12-31", "2015 股灾顶"),
        "000922": ("2015-06-12", "2020-12-31", "2015 股灾顶"),
        "930955": ("2015-06-12", "2020-12-31", "2015 股灾顶"),
    },
    "bottom": {
        "NDX": ("2000-03-24", "2003-12-31", "科网泡沫破灭磨底（FRED 全历史）"),
        "SPX": ("2008-01-01", "2012-12-31", "金融危机后磨底（SPX 公开数据自 2004 起）"),
        "H30269": ("2011-01-01", "2014-12-31", "A 股长期磨底"),
        "000922": ("2011-01-01", "2014-12-31", "A 股长期磨底"),
        "930955": ("2011-01-01", "2014-12-31", "A 股长期磨底"),
    },
}
SCENARIO_LABELS = {"peak": "场景A｜买在珠峰", "bottom": "场景B｜长期磨底"}

STRATEGIES = ("system", "daily", "lump")
STRATEGY_LABELS = {
    "system": "系统低位定投",
    "daily": "无脑普通日定投",
    "lump": "首日一次性买入",
}


@dataclass
class Point:
    dt: str
    invested: float
    market_value: float
    avg_cost: float

    @property
    def profit(self) -> float:
        return self.market_value - self.invested


def _fred_long_series(series_id: str) -> pd.DataFrame:
    """直接拉 FRED 全历史（放宽超时，覆盖 2000 顶）；失败回退本地缓存。"""
    from io import StringIO

    import requests

    import config
    from data_cache import load_text, save_text, us_cache_path

    cache = us_cache_path(f"fred_{series_id}.csv")
    cached_text = load_text(cache)
    text = cached_text
    if not text:
        try:
            resp = requests.get(config.fred_csv_url(series_id), timeout=25)
            resp.raise_for_status()
            text = resp.text
            save_text(cache, text)
        except Exception:
            text = ""
    if not text:
        return pd.DataFrame(columns=["date", "close"])

    frame = pd.read_csv(StringIO(text))
    value_col = next((c for c in frame.columns if c != "observation_date"), None)
    if value_col is None:
        return pd.DataFrame(columns=["date", "close"])
    frame = frame.rename(columns={"observation_date": "date", value_col: "close"})
    frame["date"] = pd.to_datetime(frame["date"], errors="coerce")
    frame["close"] = pd.to_numeric(frame["close"], errors="coerce")
    frame = frame.dropna(subset=["date", "close"]).sort_values("date")
    return frame[["date", "close"]].reset_index(drop=True)


def _us_price_series(code: str) -> pd.DataFrame:
    """美股价格序列：NDX 优先 FRED NASDAQ100（1986+），SPX 用 akshare（2004+）。"""
    from us_index_data import _fetch_price_from_akshare

    key = code.lower()
    frames: list[pd.DataFrame] = []
    try:
        series_id = "NASDAQ100" if code == "NDX" else "SP500"
        fred = _fred_long_series(series_id)
        if not fred.empty:
            frames.append(fred)
    except Exception:
        pass
    try:
        ak = _fetch_price_from_akshare(key)
        if not ak.empty:
            frames.append(ak[["date", "close"]].copy())
    except Exception:
        pass
    if not frames:
        raise RuntimeError(f"{code} 无可用价格历史")
    out = pd.concat(frames, ignore_index=True)
    out["date"] = pd.to_datetime(out["date"], errors="coerce")
    out["close"] = pd.to_numeric(out["close"], errors="coerce")
    out = out.dropna(subset=["date", "close"])
    # 同一天去重：保留最后一条（akshare 更新更及时）
    out = out.sort_values("date").drop_duplicates("date", keep="last").reset_index(drop=True)
    return out


def _dividend_price_series(code: str) -> pd.DataFrame:
    from backtest_buy_signals import get_panels

    panel = get_panels().dividend_panel(code)
    price_col = "total_return_close" if "total_return_close" in panel.columns else "close"
    out = pd.DataFrame(
        {
            "date": pd.to_datetime(panel["date"], errors="coerce"),
            "close": pd.to_numeric(panel[price_col], errors="coerce"),
        }
    )
    out = out.dropna(subset=["date", "close"])
    return out.sort_values("date").reset_index(drop=True)


def load_price_series(code: str) -> pd.DataFrame:
    if code in US_KEYS + ("NDX", "SPX"):
        return _us_price_series(code)
    return _dividend_price_series(code)


def slice_series(prices: pd.DataFrame, start: str, end: str) -> pd.DataFrame:
    mask = (prices["date"] >= pd.Timestamp(start)) & (prices["date"] <= pd.Timestamp(end))
    return prices.loc[mask].reset_index(drop=True)


def _daily_amounts(closes: pd.Series, strategy: str, budget: float) -> list[float]:
    n = len(closes)
    if n == 0:
        return []
    if strategy == "lump":
        amounts = [0.0] * n
        amounts[0] = budget
        return amounts
    if strategy == "daily":
        return [budget / n] * n
    # system：回撤越深，单次投入越大（越跌越买），总额归一到 budget
    trailing_high = closes.rolling(TRAILING_HIGH_DAYS, min_periods=1).max()
    drawdown = ((trailing_high - closes) / trailing_high).clip(lower=0.0)
    boost = drawdown.where(drawdown >= LOW_BUY_TRIGGER, 0.0)
    weights = 1.0 + LOW_BUY_SENSITIVITY * boost
    total = float(weights.sum())
    return [budget * w / total for w in weights]


def simulate(series: pd.DataFrame, strategy: str, budget: float = BUDGET) -> list[Point]:
    closes = series["close"].astype(float).reset_index(drop=True)
    amounts = _daily_amounts(closes, strategy, budget)
    points: list[Point] = []
    shares = 0.0
    invested = 0.0
    for dt, price, amount in zip(series["date"], closes, amounts):
        if price <= 0:
            continue
        # 一次性买入仅首日投入，但后续每日仍须记录持仓市值（否则水下/浮亏全为 0）
        if amount > 0:
            invested += amount
            shares += amount / price
        if shares <= 0:
            continue
        market_value = shares * price
        points.append(
            Point(
                dt=pd.Timestamp(dt).strftime("%Y-%m-%d"),
                invested=invested,
                market_value=market_value,
                avg_cost=invested / shares,
            )
        )
    return points


def compute_metrics(points: list[Point], budget: float = BUDGET) -> dict:
    """按用户口径计算回本/水下/最深浮亏指标；未回本记 NA。"""
    if not points:
        return {
            "be_days": "NA", "underwater": 0, "worst_pct": None,
            "worst_date": "NA", "worst_cost": None, "used_at_bottom": None,
            "exhausted_before_bottom": False, "first_date": "NA", "last_date": "NA",
        }

    first_date = points[0].dt
    last_date = points[-1].dt

    # 回本：须先经历浮亏（水下），之后首次回升至累计本金以上（浮动盈利≥0）
    # 全程未水下视为买入即回本（0 日）；水下后始终未回升记 NA。
    be_days = "NA"
    seen_underwater = False
    for i in range(1, len(points)):
        p = points[i]
        if p.profit < -1e-9:
            seen_underwater = True
        elif seen_underwater and p.profit >= -1e-9:
            be_days = i
            break
    if not seen_underwater:
        be_days = 0

    # 最长水下：连续 profit < 0 的最大天数
    longest = 0
    run = 0
    for p in points:
        if p.profit < 0:
            run += 1
            longest = max(longest, run)
        else:
            run = 0

    # 最深浮亏（相对累计本金的浮亏比例）
    worst_idx = min(
        range(len(points)),
        key=lambda i: (points[i].market_value - points[i].invested) / points[i].invested,
    )
    worst = points[worst_idx]
    worst_pct = (worst.market_value - worst.invested) / worst.invested * 100
    used_at_bottom = worst.invested / budget * 100
    exhausted = worst.invested >= budget * 0.999

    return {
        "be_days": be_days,
        "underwater": longest,
        "worst_pct": worst_pct,
        "worst_date": worst.dt,
        "worst_cost": worst.avg_cost,
        "used_at_bottom": used_at_bottom,
        "exhausted_before_bottom": exhausted,
        "first_date": first_date,
        "last_date": last_date,
    }


def run_all(codes: list[str] | None = None) -> dict:
    codes = list(codes or ALL_CODES)
    result: dict = {}
    for code in codes:
        prices = load_price_series(code)
        result[code] = {}
        for scene, windows in SCENARIOS.items():
            if code not in windows:
                continue
            start, end, note = windows[code]
            sample = slice_series(prices, start, end)
            if sample.empty:
                result[code][scene] = {"error": f"区间 {start}~{end} 无数据", "note": note}
                continue
            rows = {}
            for strategy in STRATEGIES:
                points = simulate(sample, strategy)
                rows[strategy] = compute_metrics(points)
            result[code][scene] = {
                "start": start, "end": end, "note": note,
                "trading_days": len(sample), "rows": rows,
            }
    return result


def _fmt_pct(value) -> str:
    return "NA" if value is None else f"{value:.1f}%"


def _fmt_cost(value) -> str:
    return "NA" if value is None else f"{value:,.2f}"


def _fmt_be(value) -> str:
    return "未回本(>区间)" if value == "NA" else f"{value} 日"


def build_markdown(result: dict) -> str:
    lines = [
        "# 回本时间极端测试",
        "",
        f"- 生成时间：{datetime.now():%Y-%m-%d %H:%M:%S}",
        f"- 统一区间总投入本金：{BUDGET:,.0f} 元",
        "- 口径：仅定投（不含卖出）；红利指数用全收益价，美股用价格指数（无分红再投数据）。",
        "- 系统低位定投规则：相对 252 日高点回撤 ≥ 5% 时按回撤深度加码，总额归一到统一本金。",
        "- 回本：先经历浮亏（水下）后首次回升至累计本金以上（浮盈≥0）所需交易日；全程未水下记 0 日；水下后未回升记「未回本(>区间)」。",
        "- 资金使用率：浮亏最深点已投入本金 / 总本金；≥99.9% 视为「底部前资金耗尽」。",
        "",
    ]
    for scene, scene_label in SCENARIO_LABELS.items():
        lines.append(f"## {scene_label}")
        lines.append("")
        for code in ALL_CODES:
            data = result.get(code, {}).get(scene)
            if not data:
                continue
            lines.append(f"### {code} {INDEX_NAMES.get(code, code)}")
            if "error" in data:
                lines.append(f"- {data['error']}（{data.get('note', '')}）")
                lines.append("")
                continue
            lines.append(
                f"- 区间 {data['start']} ~ {data['end']}｜交易日 {data['trading_days']}｜{data['note']}"
            )
            lines.append("")
            lines.append(
                "| 对比项 | 系统低位定投 | 无脑普通日定投 | 首日一次性买入 |"
            )
            lines.append("| :--- | :--- | :--- | :--- |")
            fields = [
                ("区间总投入本金", lambda m: f"{BUDGET:,.0f}"),
                ("回本所需交易日", lambda m: _fmt_be(m["be_days"])),
                ("最长水下持续时间", lambda m: f"{m['underwater']} 日"),
                ("最深浮亏比例", lambda m: _fmt_pct(m["worst_pct"])),
                ("浮亏最深点日期", lambda m: m["worst_date"]),
                ("最低点时持仓成本", lambda m: _fmt_cost(m["worst_cost"])),
                ("浮亏最深点资金使用率", lambda m: _fmt_pct(m["used_at_bottom"])),
            ]
            for label, fn in fields:
                cells = [fn(data["rows"][s]) for s in STRATEGIES]
                lines.append(f"| {label} | " + " | ".join(cells) + " |")
            exhausted = [
                STRATEGY_LABELS[s] for s in STRATEGIES
                if data["rows"][s]["exhausted_before_bottom"]
            ]
            if exhausted:
                lines.append(f"- ⚠️ 底部前资金耗尽：{'、'.join(exhausted)}")
            lines.append("")
    return "\n".join(lines)


def main(argv=None) -> int:
    import sys

    from backtest_buy_signals import configure_stdout_utf8

    configure_stdout_utf8()
    parser = argparse.ArgumentParser(description="回本时间极端测试（仅定投口径）")
    parser.add_argument("--index", action="append", help="只测指定指数，可重复")
    args = parser.parse_args(argv)

    codes = args.index or None
    if codes:
        unknown = [c for c in codes if c.upper() not in ALL_CODES]
        if unknown:
            print(f"未知指数：{unknown}，可选：{list(ALL_CODES)}")
            return 2
        codes = [c.upper() for c in codes]

    print("开始回本时间极端测试（仅定投，不含卖出）…")
    result = run_all(codes)
    markdown = build_markdown(result)

    out_dir = Path(BACKTEST_OUTPUT_DIR)
    out_dir.mkdir(parents=True, exist_ok=True)
    md_path = out_dir / "break_even.md"
    md_path.write_text(markdown, encoding="utf-8")
    print(f"已写入 {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
