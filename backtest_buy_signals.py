"""按当前买入标准回测指定年份各指数/模块的买入天数与定投收益。"""

import argparse
import logging
import sys
from dataclasses import dataclass

import numpy as np
import pandas as pd

from cn_broad_data import (
    attach_cn_broad_percentiles,
    build_cn_broad_valuation_history,
)
from cn_broad_signal import (
    evaluate_cn_broad_buy,
    evaluate_cn_broad_sell,
    vectorized_cn_broad_buy_mask,
)
from config import (
    BUY_RANGE_LOOKBACK_DAYS,
    BUY_TREND_MA_DAYS,
    BUY_TREND_SLOPE_LOOKBACK_DAYS,
    CN_BROAD_INDICES,
    CYB_BUY_HIGH_LOOKBACK_DAYS,
    CYB_BUY_LOW_LOOKBACK_DAYS,
    CYB_INDEX,
    DATA_START_DATE,
    NDX_INDEX,
    BACKTEST_OUTPUT_DIR,
    BACKTEST_PRESENT_LABEL,
    SPX_INDEX,
    US_DAILY_DCA_AMOUNT,
    US_INDEX_KEYS,
    format_backtest_amount_note,
    get_backtest_buy_amount,
    get_chart_buy_amount,
    resolve_backtest_amounts,
)
from index_meta import get_index_base_date
from buy_amount_config import resolve_simulate_amount
from cyb_data import attach_percentiles as attach_cyb_percentiles
from cyb_data import build_cyb_valuation_panel, fetch_cyb_price_history
from cyb_signal import cyb_valuation_sell_decision, evaluate_cyb_signal
from signal_format import make_criterion
from market_data import configure_stdout_utf8, get_gov_bond_yield_history
from us_index_data import build_daily_valuation_panel
from us_index_signal import is_buy as is_us_index_buy
from us_index_signal import resolve_expected_growth
from price_position import attach_ma_trend_with_warmup, attach_pct_above_low, attach_pct_below_high, attach_year_range_position

CN_BROAD_BACKTEST_INDICES = CN_BROAD_INDICES

EXCLUDED_RANKING_NOTE = "收益率排名靠后，暂不推荐买卖"


def is_ranking_excluded(code, amounts):
    """收益率排名末位、不参与额度分配的指数。"""
    if not amounts:
        return False
    excluded = amounts.get("excluded_codes")
    return bool(excluded and code in excluded)


def _zero_allocation_metrics():
    return {
        "invested": 0.0,
        "market_value": 0.0,
        "profit": 0.0,
        "return_pct": None,
        "latest_date": None,
        "latest_price": None,
    }


def _finalize_backtest_row(row, code, amounts, default_note=None):
    if default_note and not row.get("note"):
        row = {**row, "note": default_note}
    if is_ranking_excluded(code, amounts):
        row = {**row, **_zero_allocation_metrics(), "note": EXCLUDED_RANKING_NOTE}
    return row


def _excluded_signal_row(
    panel,
    date_range,
    buy_fn,
    code,
    name,
    amounts,
    date_col="date",
    price_col="close",
    default_note=None,
):
    """未参与额度分配时，仍输出信号统计行（投入/收益为 —）。"""
    result = _count_buy_days(
        panel,
        date_range,
        buy_fn,
        date_col=date_col,
        price_col=price_col,
        index_code=code,
    )
    if not result:
        return []
    row = {"code": code, "name": name, **result, **_zero_allocation_metrics()}
    return [_finalize_backtest_row(row, code, amounts, default_note)]


def _skip_or_excluded(sim_amt, amounts, code, panel, date_range, buy_fn, code2, name, **kwargs):
    """sim_amt==0 时：非末位指数跳过，末位指数仍输出统计行。"""
    if not amounts or sim_amt != 0:
        return None
    if not is_ranking_excluded(code, amounts):
        return []
    return _excluded_signal_row(
        panel, date_range, buy_fn, code2, name, amounts, **kwargs
    )

BACKTEST_RETURN_FOOTNOTE = (
    "各指数收益率按价格指数估算、未含分红。未计手续费；"
    "美股指数按美元点位估算收益（未计入汇率变动）。"
)

BACKTEST_BUY_ONLY_NOTE = (
    "本回测仅验证买入择时：信号触发日累加买入并持有，**不包含止盈/估值卖出**；"
    "完整策略（分批止盈 + 估值卖点）见 `backtest_trade_signals.py` 输出的 "
    "`trade_inception_present.md`。"
)
BACKTEST_AMOUNT_NOTE = (
    "下列金额为**回测固定基准**（×当日涨跌缩放），与信号次数无关；"
    "金额大小不改变买入次数。"
)


class BacktestPanels:
    """一次拉取全部估值面板，供多年份回测/列日期复用。"""

    @staticmethod
    def _from_data_start(panel):
        """按统一起点截断面板；滚动指标不得跨起点回看。"""
        if panel is None or getattr(panel, "empty", True) or "date" not in panel:
            return panel
        cutoff = pd.Timestamp(DATA_START_DATE)
        dates = pd.to_datetime(panel["date"], errors="coerce")
        return panel.loc[dates >= cutoff].reset_index(drop=True)

    def __init__(self):
        self.bond_history = get_gov_bond_yield_history()
        self._dividend = {}
        self._cn_broad = {}
        self._cyb = None
        self._us = {}

    def dividend_panel(self, index_code):
        if index_code not in self._dividend:
            from config.dividend import DIVIDEND_SIGNAL_HISTORY_START
            from dividend_data import build_signal_history
            from price_position import attach_since_buy_low_column

            start = max(
                pd.Timestamp(get_index_base_date(index_code) or DIVIDEND_SIGNAL_HISTORY_START),
                pd.Timestamp(DATA_START_DATE),
            )
            panel = build_signal_history(
                index_code,
                start_date=start,
                bond_history=self.bond_history,
            )
            if panel is not None and not panel.empty:
                panel = attach_since_buy_low_column(
                    panel,
                    index_code=index_code,
                )
            self._dividend[index_code] = panel
        return self._dividend[index_code]

    def cn_broad_panel(self, index_code):
        if index_code not in self._cn_broad:
            start = max(
                pd.Timestamp(get_index_base_date(index_code) or "20150101"),
                pd.Timestamp(DATA_START_DATE),
            )
            panel = build_cn_broad_valuation_history(
                index_code,
                start_date=start,
                bond_history=self.bond_history,
            )
            panel = self._from_data_start(panel)
            panel = attach_cn_broad_percentiles(panel, index_code)
            from cn_broad_data import _apply_pe_jump_freeze
            from config import get_cn_broad_signal_config

            _apply_pe_jump_freeze(
                panel, get_cn_broad_signal_config(index_code), last_only=False
            )
            from cn_broad_data import attach_cn_broad_total_return_close

            panel = attach_cn_broad_total_return_close(panel, index_code)
            from price_position import attach_since_buy_low_column

            panel = attach_since_buy_low_column(
                panel,
                lambda r, c=index_code: _cn_broad_buy_snapshot(r, c),
                index_code=index_code,
                sell_fn=lambda r, c=index_code: _cn_broad_chain_sell_row(r, c),
            )
            self._cn_broad[index_code] = panel
        return self._cn_broad[index_code]

    def us_index_panel(self, key):
        if key not in self._us:
            from us_index_data import _load_us_valuation_sources
            from price_position import attach_since_buy_low_column

            prices, us10y = _load_us_valuation_sources(key)
            cutoff = pd.Timestamp(DATA_START_DATE)
            prices = prices.loc[pd.to_datetime(prices["date"]) >= cutoff].copy()
            us10y = us10y.loc[pd.to_datetime(us10y["date"]) >= cutoff].copy()
            panel = self._from_data_start(
                build_daily_valuation_panel(key, sources=(prices, us10y))
            )
            self._us[key] = panel
        return self._us[key]

    def cyb_panel(self):
        if self._cyb is None:
            panel = build_cyb_valuation_panel()
            full_prices = fetch_cyb_price_history()
            prices = full_prices.copy()
            cutoff = pd.Timestamp(DATA_START_DATE)
            prices = prices.loc[pd.to_datetime(prices["date"]) >= cutoff].copy()
            panel = self._from_data_start(panel)
            prices["date_only"] = pd.to_datetime(prices["date"]).dt.date
            panel = panel.merge(
                prices[["date_only", "close"]],
                on="date_only",
                how="left",
            )
            self._cyb = attach_cyb_percentiles(panel)
            self._cyb = attach_pct_above_low(
                self._cyb, lookback_days=CYB_BUY_LOW_LOOKBACK_DAYS
            )
            self._cyb = attach_pct_below_high(
                self._cyb, lookback_days=CYB_BUY_HIGH_LOOKBACK_DAYS
            )
            self._cyb = attach_year_range_position(
                self._cyb, lookback_days=BUY_RANGE_LOOKBACK_DAYS, date_col="date"
            )
            # 估值/分位起点不变；MA200 斜率用更早的真实创业板收盘价预热。
            self._cyb = attach_ma_trend_with_warmup(
                self._cyb,
                full_prices,
                ma_days=BUY_TREND_MA_DAYS,
                slope_lookback=BUY_TREND_SLOPE_LOOKBACK_DAYS,
            )
            from price_position import attach_since_buy_low_column

            self._cyb = attach_since_buy_low_column(
                self._cyb,
                lambda r: evaluate_cyb_signal(_cyb_row_snapshot(r))["is_buy"],
                index_code=CYB_INDEX["code"],
                sell_fn=_cyb_chain_sell_row,
            )
        return self._cyb


_PANELS = None
BACKTEST_DIR = BACKTEST_OUTPUT_DIR


@dataclass(frozen=True)
class BacktestRange:
    """回测时间区间。"""

    start: str | None
    end: str | None
    label: str

    @property
    def start_ts(self):
        return pd.Timestamp(self.start) if self.start else None

    @property
    def end_ts(self):
        return pd.Timestamp(self.end) if self.end else None


def format_backtest_range_label(date_range: BacktestRange) -> str:
    """对外展示的区间文案。"""
    end_label = date_range.end or "最新"
    if not date_range.start:
        return f"自基日至 {end_label}"
    return f"{date_range.start} 至 {end_label}"


def default_backtest_range():
    """全量回测区间：自各指数基日起至最新数据。"""
    return BacktestRange(
        start=None,
        end=None,
        label=BACKTEST_PRESENT_LABEL,
    )


def get_panels():
    global _PANELS
    if _PANELS is None:
        _PANELS = BacktestPanels()
    return _PANELS


def _attach_dt(work, date_col="date"):
    work = work.copy()
    if date_col == "date_only":
        work["_dt"] = pd.to_datetime(work["date_only"])
    else:
        work["_dt"] = pd.to_datetime(work[date_col])
    return work


def _filter_by_range(work, date_range: BacktestRange, date_col="date"):
    work = _attach_dt(work, date_col)
    mask = pd.Series(True, index=work.index)
    if date_range.start_ts is not None:
        mask &= work["_dt"] >= date_range.start_ts
    if date_range.end_ts is not None:
        mask &= work["_dt"] <= date_range.end_ts
    return work.loc[mask]


def _resolve_raw_buy_mask(panel, sample, buy_fn=None, buy_mask_fn=None):
    """原始买入掩码（不应用冷却期）。"""
    if buy_mask_fn is not None:
        mask = buy_mask_fn(panel)
        if mask is not None and not mask.empty:
            return mask.reindex(sample.index, fill_value=False).astype(bool)
    if buy_fn is None:
        return pd.Series(False, index=sample.index)
    return sample.apply(lambda row: bool(buy_fn(row)), axis=1)


def _resolve_buy_mask(panel, sample, buy_fn=None, buy_mask_fn=None, index_code=None):
    """优先使用向量化买入掩码，否则逐行调用 buy_fn；应用冷却期过滤。"""
    from buy_cooldown import apply_cooldown_to_mask

    raw = _resolve_raw_buy_mask(panel, sample, buy_fn, buy_mask_fn)
    prices = sample["close"] if "close" in sample.columns else None
    return apply_cooldown_to_mask(raw, prices=prices, index_code=index_code)


def _cooldown_amount_scale(
    panel, sample, buy_fn=None, buy_mask_fn=None, index_code=None
) -> float:
    from config import (
        BUY_COOLDOWN_AMOUNT_MAX_MULTIPLIER,
        BUY_COOLDOWN_AMOUNT_SCALE_ENABLED,
        buy_cooldown_enabled,
    )

    if not buy_cooldown_enabled(index_code) or not BUY_COOLDOWN_AMOUNT_SCALE_ENABLED:
        return 1.0
    raw = _resolve_raw_buy_mask(panel, sample, buy_fn, buy_mask_fn)
    cooled = _resolve_buy_mask(
        panel, sample, buy_fn, buy_mask_fn, index_code=index_code
    )
    raw_n = max(int(raw.sum()), 1)
    cooled_n = max(int(cooled.sum()), 1)
    return min(BUY_COOLDOWN_AMOUNT_MAX_MULTIPLIER, max(1.0, raw_n / cooled_n))


def _range_price_stats(
    panel,
    date_range,
    buy_fn,
    date_col="date",
    price_col="close",
    buy_mask_fn=None,
    index_code=None,
):
    """统计区间内指数收盘价最高/最低，及买入信号日的均价。"""
    if panel is None or panel.empty or price_col not in panel.columns:
        return None

    sample = _filter_by_range(panel, date_range, date_col).dropna(subset=[price_col])
    if sample.empty:
        return None

    prices = sample[price_col].astype(float)
    buy_mask = _resolve_buy_mask(
        panel, sample, buy_fn, buy_mask_fn, index_code=index_code
    )
    buy_prices = prices[buy_mask]
    avg_buy_price = float(buy_prices.mean()) if not buy_prices.empty else None

    return {
        "year_high": float(prices.max()),
        "year_low": float(prices.min()),
        "avg_buy_price": avg_buy_price,
    }


def _simulate_dca_returns(
    panel,
    date_range,
    buy_fn,
    amount=300.0,
    date_col="date",
    price_col="close",
    valuation_price_col=None,
    buy_mask_fn=None,
    index_code=None,
):
    """每个买入日投入固定金额，按最新收盘价估算持仓市值与收益率。"""
    val_col = valuation_price_col or price_col
    price_stats = _range_price_stats(
        panel,
        date_range,
        buy_fn,
        date_col,
        price_col,
        buy_mask_fn=buy_mask_fn,
        index_code=index_code,
    )
    if price_stats is None:
        return None

    if panel is None or panel.empty or price_col not in panel.columns:
        return None

    priced = _attach_dt(panel, date_col).dropna(subset=[price_col, val_col])
    if priced.empty:
        return None

    latest = priced.iloc[-1]
    latest_price = float(latest[val_col])
    latest_date = latest["_dt"]

    sample = _filter_by_range(priced, date_range, date_col)
    if sample.empty:
        return None

    buy_mask = _resolve_buy_mask(
        panel, sample, buy_fn, buy_mask_fn, index_code=index_code
    )
    buy_sample = sample.loc[buy_mask]
    buy_prices = buy_sample[val_col].astype(float).tolist()
    scale = _cooldown_amount_scale(
        panel, sample, buy_fn=buy_fn, buy_mask_fn=buy_mask_fn, index_code=index_code
    )
    if callable(amount):
        buy_amounts = [float(amount(row)) * scale for _, row in buy_sample.iterrows()]
    else:
        buy_amounts = [float(amount) * scale] * len(buy_prices)

    buy_days = len(buy_prices)
    total_days = len(sample)
    base_stats = {
        "year_high": price_stats["year_high"],
        "year_low": price_stats["year_low"],
        "avg_buy_price": price_stats["avg_buy_price"],
    }
    if buy_days == 0:
        return {
            "buy_days": 0,
            "total_days": total_days,
            "buy_pct": 0.0,
            "invested": 0.0,
            "market_value": 0.0,
            "profit": 0.0,
            "return_pct": None,
            "latest_date": latest_date,
            "latest_price": latest_price,
            **base_stats,
        }

    total_units = sum(
        amt / price for amt, price in zip(buy_amounts, buy_prices)
    )
    invested = sum(buy_amounts)
    market_value = total_units * latest_price
    profit = market_value - invested
    return {
        "buy_days": buy_days,
        "total_days": total_days,
        "buy_pct": buy_days / total_days * 100 if total_days else 0.0,
        "invested": invested,
        "market_value": market_value,
        "profit": profit,
        "return_pct": profit / invested * 100 if invested else None,
        "latest_date": latest_date,
        "latest_price": latest_price,
        **base_stats,
    }


def _count_buy_days(
    panel,
    date_range,
    buy_fn,
    date_col="date",
    price_col="close",
    buy_mask_fn=None,
    index_code=None,
):
    """统计区间内买入信号天数及有效样本天数。"""
    price_stats = _range_price_stats(
        panel,
        date_range,
        buy_fn,
        date_col,
        price_col,
        buy_mask_fn=buy_mask_fn,
        index_code=index_code,
    )
    if price_stats is None:
        return None

    sample = _filter_by_range(panel, date_range, date_col)
    if sample.empty:
        return None

    buy_mask = _resolve_buy_mask(
        panel, sample, buy_fn, buy_mask_fn, index_code=index_code
    )
    total = len(sample)
    buy_days = int(buy_mask.sum())
    return {
        "buy_days": buy_days,
        "total_days": total,
        "buy_pct": buy_days / total * 100 if total else 0,
        "year_high": price_stats["year_high"],
        "year_low": price_stats["year_low"],
        "avg_buy_price": price_stats["avg_buy_price"],
    }


def cn_broad_row_snapshot(row, index_code):
    """宽基 panel 行 → evaluate_cn_broad_buy snapshot（图表/回测共用）。"""
    from price_position import LAST_BUY_CHAIN_HIGH_FIELD
    from sell_trailing import row_field

    return {
        "code": index_code,
        "pe": row_field(row, "pe"),
        "pb": row_field(row, "pb"),
        "volume_ratio": row_field(row, "volume_ratio"),
        "pe_percentile": row_field(row, "pe_percentile"),
        "pb_percentile": row_field(row, "pb_percentile"),
        "dividend_percentile": row_field(row, "dividend_percentile"),
        "spread_percentile": row_field(row, "spread_percentile"),
        "market_pe_percentile": row_field(row, "market_pe_percentile"),
        "weekly_pe_pct": row_field(row, "weekly_pe_pct"),
        "weekly_pb_pct": row_field(row, "weekly_pb_pct"),
        "dividend_yield": row_field(row, "dividend_yield"),
        "pct_above_low": row_field(row, "pct_above_low"),
        "pct_above_low_since_buy": row_field(row, "pct_above_low_since_buy"),
        "pct_below_high": row_field(row, "pct_below_high"),
        "year_range_position": row_field(row, "year_range_position"),
        "ma_slope_pct": row_field(row, "ma_slope_pct"),
        "ma_trend": row_field(row, "ma_trend"),
        "close": row_field(row, "close"),
        LAST_BUY_CHAIN_HIGH_FIELD: row_field(row, LAST_BUY_CHAIN_HIGH_FIELD),
    }


def _cn_broad_buy_snapshot(row, index_code):
    return evaluate_cn_broad_buy(cn_broad_row_snapshot(row, index_code), buy_only=True)[
        "is_buy"
    ]


def _cn_broad_chain_sell_row(row, index_code):
    from cn_broad_signal import evaluate_cn_broad_sell

    snap = _daily_criteria_snapshot(row, index_code, "cn_broad")
    return bool(evaluate_cn_broad_sell(snap).get("is_sell"))


def _cyb_chain_sell_row(row):
    from cyb_signal import cyb_valuation_sell_decision

    return cyb_valuation_sell_decision(_cyb_row_snapshot(row))[0]


def _us_buy_snapshot(key, row):
    from sell_trailing import row_field

    snapshot = {
        "us10y_percentile": row_field(row, "us10y_percentile"),
        "us10y_slope": row_field(row, "us10y_slope"),
        "pct_above_low": row_field(row, "pct_above_low"),
        "pct_above_low_since_buy": row_field(row, "pct_above_low_since_buy"),
        "pct_below_high": row_field(row, "pct_below_high"),
        "year_range_position": row_field(row, "year_range_position"),
        "ma_slope_pct": row_field(row, "ma_slope_pct"),
    }
    snapshot["expected_growth"] = resolve_expected_growth(key, snapshot)
    return is_us_index_buy(key, snapshot)


def _daily_criteria_snapshot(row, code, kind):
    """从 panel 行组装 evaluator 的 snapshot（逐日真实读数，缺失交 row_field 处理）。"""
    from sell_trailing import row_field

    def _f(name):
        return row_field(row, name)

    snap = {
        "code": code,
        "pe": _f("pe"),
        "pb": _f("pb"),
        "volume_ratio": _f("volume_ratio"),
        "pe_percentile": _f("pe_percentile"),
        "pb_percentile": _f("pb_percentile"),
        "dividend_percentile": _f("dividend_percentile"),
        "spread": _f("spread"),
        "spread_percentile": _f("spread_percentile"),
        "market_pe_percentile": _f("market_pe_percentile"),
        "weekly_pe_pct": _f("weekly_pe_pct"),
        "weekly_pb_pct": _f("weekly_pb_pct"),
        "pct_above_low": _f("pct_above_low"),
        "pct_above_low_since_buy": _f("pct_above_low_since_buy"),
        "last_buy_chain_high": _f("last_buy_chain_high"),
        "pct_below_high": _f("pct_below_high"),
        "year_range_position": _f("year_range_position"),
        "ma_slope_pct": _f("ma_slope_pct"),
        "ma_trend": _f("ma_trend") if "ma_trend" in row else None,
        "close": _f("close"),
        "lookback_low_price": _f("lookback_low_price"),
        "lookback_high_price": _f("lookback_high_price"),
        "range_low_price": _f("range_low_price"),
        "range_high_price": _f("range_high_price"),
        "recent_signal_buy_avg": _f("recent_signal_buy_avg"),
        "peak_since_last_buy": _f("peak_since_last_buy"),
        "ret20": _f("ret20"),
        "ma20": _f("ma20"),
        "dd60": _f("dd60"),
        "us10y_percentile": _f("us10y_percentile"),
        "us10y_slope": _f("us10y_slope"),
        "div_yield_spike": _f("div_yield_spike"),
    }
    if kind == "us":
        snap["expected_growth"] = resolve_expected_growth(code, snap)
    return snap


def _criteria_to_rows(criteria):
    """evaluator criteria → 前端逐行条件（过滤 applicable、展平 display_rows）。"""
    rows = []
    for c in criteria or []:
        if not c.get("applicable", True):
            continue
        display_rows = c.get("display_rows")
        if display_rows:
            for name, detail, passed in display_rows:
                row = {"name": name, "passed": bool(passed), "detail": detail or "—"}
                if c.get("display_only"):
                    row["hard_gate"] = True
                rows.append(row)
        else:
            detail = c.get("detail")
            row = {
                "name": c.get("name"),
                "passed": bool(c.get("passed")),
                "detail": detail if detail not in (None, "") else "—",
            }
            if c.get("indicator_id"):
                row["indicator_id"] = c.get("indicator_id")
            if c.get("display_only"):
                row["hard_gate"] = True
            if c.get("show_if_buy"):
                row["aux"] = True
            rows.append(row)
    return rows


def _dividend_daily_criteria(row, code, snap):
    """红利 evaluator 仅 bool：逐条件 passed/detail 与面板共用 B 闸构造源。"""
    from dividend_data import build_dividend_b_criteria, describe_dividend_b_gate

    if describe_dividend_b_gate(code)["mode"] != "B":
        return []
    return build_dividend_b_criteria(
        code,
        snap.get("pb_percentile"),
        snap.get("pct_below_high"),
        include_fail_reason=False,
    )


def _daily_eval_result(kind, code, row, snap):
    """单日 evaluator 完整结果（含 is_buy/score/total），供 cond_json 与 buy_meta。"""
    from us_index_signal import evaluate_signal

    if kind == "cn_broad":
        return evaluate_cn_broad_buy(snap, buy_only=False)
    if kind == "cyb":
        return evaluate_cyb_signal(snap)
    if kind == "us":
        return evaluate_signal(code, snap)
    if kind == "dividend":
        from dividend_data import is_buy_signal_row

        is_buy = bool(is_buy_signal_row(row, code))
        criteria = _dividend_daily_criteria(row, code, snap)
        passed = sum(1 for c in criteria if c and c.get("passed"))
        total = len(criteria)
        return {
            "criteria": criteria,
            "is_buy": is_buy,
            "score": passed if is_buy else 0,
            "total": total,
        }
    return None


def _cond_json_blob(rows, buy_meta=None):
    """cond_json 序列化形态：{rows, buy_meta}；buy_meta 为 None 时省略键以省体积。"""
    payload = {"rows": rows or []}
    if buy_meta is not None:
        payload["buy_meta"] = buy_meta
    return payload


def _unpack_cond_by_date_entry(entry):
    """兼容旧版 list 与新版 {rows, buy_meta}。"""
    if isinstance(entry, dict) and "rows" in entry:
        return entry.get("rows") or [], entry.get("buy_meta")
    if isinstance(entry, list):
        return entry, None
    return [], None


_GATE_HINT_RE = None


def _gate_row_python(row):
    """与 web/indicator_engine.js isGateRow 同口径（用于无 buy_meta 时的买点重算）。"""
    import re

    global _GATE_HINT_RE
    if _GATE_HINT_RE is None:
        _GATE_HINT_RE = re.compile(r"需≤|需≥|买入需≤|收盘≤此价|需<|需>")
    skip = {
        "回撤加码", "转弱判定规则", "路径A·20日收益", "路径B·收盘vs MA20",
        "路径B·60日回撤", "趋势转弱", "PE高位连续确认", "买入上限",
        "上次连续买入最高点",
    }
    if not isinstance(row, dict) or row.get("aux"):
        return False
    if row.get("indicator_id") == "chain_high_exempt" or (
        isinstance(row.get("metric"), dict) and row["metric"].get("k") == "chain_high"
    ):
        return False
    name = str(row.get("name") or "")
    detail = str(row.get("detail") or "")
    if name in skip:
        return False
    if "触发：" in detail or "本卖点走" in detail or "已满足路径" in detail:
        return False
    if row.get("hard_gate") or row.get("hardGate"):
        return True
    return bool(_GATE_HINT_RE.search(detail) and "触发：" not in detail)


def _has_ma200_point_rows(rows):
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        if r.get("indicator_id") == "ma200_point" or r.get("name") == "MA200点位":
            return True
    return False


def _ma_trend_for_baseline(rows, ma_trend):
    """滚动 MA200 缺日时（短测试样本）回退 cond metric.t。"""
    if ma_trend is not None:
        try:
            f = float(ma_trend)
            if f == f:
                return f
        except (TypeError, ValueError):
            pass
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        if r.get("indicator_id") != "ma200_point" and r.get("name") != "MA200点位":
            continue
        metric = r.get("metric") if isinstance(r.get("metric"), dict) else {}
        t = metric.get("t")
        if t is not None:
            try:
                return float(t)
            except (TypeError, ValueError):
                pass
    return None


def _evaluate_day_buy_python(rows, buy_meta=None, *, close=None, ma_trend=None):
    """默认 overrides 下与 indicator_engine.evaluateDayBuy 一致。"""
    from price_position import ma200_point_ok

    ma_eff = _ma_trend_for_baseline(rows, ma_trend)
    if _has_ma200_point_rows(rows):
        if not ma200_point_ok(close, ma_eff):
            return False
    if buy_meta is not None and buy_meta.get("chain_high_exempt"):
        return True
    if buy_meta is not None and isinstance(buy_meta.get("is_buy"), bool):
        return bool(buy_meta["is_buy"])
    gates = [r for r in (rows or []) if _gate_row_python(r) and r.get("indicator_id") != "ma200_point" and r.get("name") != "MA200点位"]
    if not gates:
        return False
    return all(bool(r.get("passed")) for r in gates)


def chart_series_baseline_mismatch(series: dict) -> int:
    """嵌入 HTML 的 series 与 cond_json/buy_meta 在默认参数下买点失配天数。"""
    if not series or not isinstance(series.get("dates"), list):
        return 0
    cbd = series.get("cond_by_date") or {}
    meta_by = series.get("buy_meta_by_date") or {}
    dates = series["dates"]
    base_buys = series.get("buys") or []
    sells = series.get("sells") or []
    # ma200 与图表 rolling(200) 同口径，用于 baseline 与 JS 逐日点位门对齐
    closes = series.get("closes") or []
    ma200s = series.get("ma200") or []
    bad = 0
    for i, d in enumerate(dates):
        if sells and i < len(sells) and sells[i]:
            continue
        day = str(d)
        rows = cbd.get(day) or []
        close_i = closes[i] if i < len(closes) else None
        ma_i = ma200s[i] if i < len(ma200s) else None
        now = _evaluate_day_buy_python(
            rows, meta_by.get(day), close=close_i, ma_trend=ma_i
        )
        base = bool(base_buys[i]) if i < len(base_buys) else False
        if now != base:
            bad += 1
    return bad


def daily_conditions_by_code(
    code, panel, kind, *, date_col="date"
):
    """逐交易日重建 criteria 与买点元数据 {date_str: {rows, buy_meta}}。

    kind ∈ {"cn_broad","cyb","us","dividend"}；evaluator 异常/列缺失时该日 rows=[]
    （交由上层回退 recompute），不硬失败。
    """
    if panel is None or getattr(panel, "empty", True):
        return {}
    out = {}
    for _, row in panel.iterrows():
        snap = _daily_criteria_snapshot(row, code, kind)
        try:
            ev = _daily_eval_result(kind, code, row, snap)
            if ev is None:
                continue
            from price_position import make_chain_high_exempt_criterion

            criteria = list(ev.get("criteria") or [])
            high_row = make_chain_high_exempt_criterion(snap)
            if high_row is not None:
                criteria.append(high_row)
            high_exempt = bool(high_row and high_row.get("passed"))
            buy_meta = {
                "is_buy": bool(ev.get("is_buy")),
                "score": int(ev.get("score") or 0),
                "total": int(ev.get("total") or 0),
                "chain_high_exempt": high_exempt,
                "close": snap.get("close"),
            }
        except Exception:
            continue
        d = row.get(date_col)
        if d is None or (not isinstance(d, str) and pd.isna(d)):
            d = row.get("date_only")
        if d is None or (not isinstance(d, str) and pd.isna(d)):
            continue
        date_str = d[:10] if isinstance(d, str) else pd.to_datetime(d).strftime("%Y-%m-%d")
        out[date_str] = _cond_json_blob(_criteria_to_rows(criteria), buy_meta)
    return out


def _panel_through_date(panel, date_str, date_col="date"):
    if panel is None or panel.empty:
        return None
    work = panel.copy()
    if "_dt" not in work.columns:
        if date_col in work.columns:
            work["_dt"] = pd.to_datetime(work[date_col], errors="coerce")
        elif "date_only" in work.columns:
            work["_dt"] = pd.to_datetime(work["date_only"], errors="coerce")
        else:
            return None
    end = pd.Timestamp(date_str)
    sub = work.loc[work["_dt"] <= end].sort_values("_dt")
    return sub if not sub.empty else None


def _criterion_name_from_sell_reason(reason: str) -> str:
    if not reason:
        return "卖出触发"
    if "PE分位" in reason or "全指PE" in reason:
        return "PE分位卖出"
    if "极端估值" in reason:
        return "PE分位卖出"
    if "估值分层" in reason or "分层止盈" in reason:
        return "分层止盈卖出"
    if "回撤" in reason or "A后" in reason:
        return "移动止盈"
    if "转弱" in reason:
        return "估值转弱止盈"
    return "卖出触发"


def _replay_chart_sell_reason(
    code,
    panel,
    kind,
    date_str,
    *,
    start_date,
    end_date,
    amounts,
    buy_fn,
    date_col="date",
    price_col="close",
):
    """与 simulate_trades_trailing 同口径回放，取目标卖出日的 valuation reason。"""
    from config.buy_amount import get_chart_buy_amount
    from sell_trailing import _normalize_sell_result
    from backtest_trade_signals import _resolve_buy_amount

    target = str(date_str)[:10]
    amt = get_chart_buy_amount(code, amounts)
    if amt is None or amt <= 0:
        return None

    valuation_sell_fn = None
    if kind == "cn_broad":
        from config.backtest_risk import (
            cn_broad_any_sell_enabled,
            cn_broad_sell_enabled,
        )
        from backtest_trade_signals import _cn_broad_trailing_cfg

        if not cn_broad_any_sell_enabled(code) or not _cn_broad_trailing_cfg(code):
            return None
        if cn_broad_sell_enabled(code):
            from cn_broad_signal import cn_broad_valuation_sell_fn

            valuation_sell_fn = lambda r, c=code: cn_broad_valuation_sell_fn(c, r)
    elif kind == "cyb":
        from config.cyb import CYB_SELL_ENABLED
        from backtest_trade_signals import _cyb_trailing_cfg

        if not CYB_SELL_ENABLED or not _cyb_trailing_cfg():
            return None
        from cyb_signal import cyb_valuation_sell_fn

        valuation_sell_fn = cyb_valuation_sell_fn
    else:
        return None

    if valuation_sell_fn is None:
        return None

    from backtest_trade_signals import (
        _cooldown_buy_fn,
        _filter_panel,
        _resolve_trade_amount,
    )

    sim_amt = _resolve_trade_amount(
        code, amt, amounts, panel, start_date, end_date, buy_fn, date_col
    )
    if not sim_amt:
        return None
    sample = _filter_panel(panel, start_date, end_date, date_col=date_col)
    if sample.empty:
        return None
    val_col = price_col if price_col in sample.columns else "close"
    if val_col not in sample.columns:
        val_col = "close"
    buy_fn = _cooldown_buy_fn(
        panel,
        buy_fn,
        code,
        start_date,
        end_date,
        date_col=date_col,
        price_col=val_col,
    )
    cols = sample.columns.tolist()

    def _clear_tracker(row):
        valuation_sell_fn(
            {
                **row,
                "recent_signal_buy_avg": 0.0,
                "peak_since_last_buy": 0.0,
                "cost_basis": 0.0,
                "peak_price": 0.0,
            }
        )

    units = 0.0
    cost_basis = 0.0
    peak_since_buy = 0.0
    last_buy_dt = None
    sold_since_buy = False

    for tup in sample.itertuples(index=False, name=None):
        row = dict(zip(cols, tup))
        price = float(row[val_col])
        dt = row["_dt"]
        day = dt.strftime("%Y-%m-%d")
        is_buy = buy_fn(row) if buy_fn else False
        can_sell = units > 0 and not sold_since_buy
        if units > 0:
            peak_since_buy = max(peak_since_buy, price)
        avg_cost = cost_basis / units if units > 0 else None
        val_cost = avg_cost if can_sell and avg_cost is not None else 0.0
        val_peak = peak_since_buy if can_sell else 0.0
        val_row = {
            **row,
            "recent_signal_buy_avg": val_cost,
            "peak_since_last_buy": val_peak,
            "cost_basis": val_cost,
            "peak_price": val_peak,
        }
        sell_raw = valuation_sell_fn(val_row)
        val_is_sell, val_fraction = _normalize_sell_result(sell_raw)
        reason = sell_raw.get("reason") if isinstance(sell_raw, dict) else None

        is_sell = False
        if can_sell and valuation_sell_fn is not None and val_is_sell:
            is_sell = val_is_sell

        buy_amount = _resolve_buy_amount(sim_amt, row) if is_buy else 0.0
        if is_buy and buy_amount > 0:
            new_units = buy_amount / price
            units += new_units
            cost_basis += buy_amount
            last_buy_dt = dt
            peak_since_buy = price
            sold_since_buy = False
        elif is_sell and units > 0:
            if day[:10] == target:
                return reason or "回测在该日标记卖出"
            units = 0.0
            cost_basis = 0.0
            peak_since_buy = 0.0
            sold_since_buy = True
            _clear_tracker(row)
    return None


def _replay_chart_trailing_sell_detail(
    code,
    panel,
    kind,
    date_str,
    *,
    start_date,
    end_date,
    amounts,
    buy_fn,
    date_col="date",
    price_col="close",
    replay_cache=None,
):
    """纯移动止盈：复用回测引擎的 sell_details，同一区间只模拟一次。"""
    if kind != "cn_broad":
        return None
    from backtest_trade_signals import _cn_broad_trailing_cfg, _resolve_trade_amount
    from config.backtest_risk import (
        cn_broad_sell_enabled,
        cn_broad_trailing_sell_enabled,
    )
    from config.buy_amount import get_chart_buy_amount
    from sell_trailing import simulate_trades_trailing

    if not cn_broad_trailing_sell_enabled(code) or cn_broad_sell_enabled(code):
        return None
    trail_cfg = _cn_broad_trailing_cfg(code)
    if not trail_cfg:
        return None
    cache_key = (str(code), str(start_date), str(end_date), date_col, price_col)
    if replay_cache is not None and cache_key in replay_cache:
        details = replay_cache[cache_key]
    else:
        details = []
        amt = get_chart_buy_amount(code, amounts)
        if amt is not None and amt > 0:
            sim_amt = _resolve_trade_amount(
                code, amt, amounts, panel, start_date, end_date, buy_fn, date_col
            )
            if sim_amt:
                stats = simulate_trades_trailing(
                    panel,
                    start_date,
                    end_date,
                    amount=sim_amt,
                    date_col=date_col,
                    buy_fn=buy_fn,
                    valuation_sell_fn=None,
                    trailing_cfg=trail_cfg,
                    valuation_price_col=price_col,
                    index_code=code,
                )
                details = (stats or {}).get("sell_details") or []
        if replay_cache is not None:
            replay_cache[cache_key] = details
    target = str(date_str)[:10]
    for detail in details:
        if str(detail.get("date") or "")[:10] == target:
            return detail
    return None


def _sell_criteria_rows_for_chart_sell_day(
    code,
    panel,
    kind,
    date_str,
    *,
    date_col="date",
    start_date=None,
    end_date=None,
    amounts=None,
    buy_fn=None,
    replay_cache=None,
):
    """与图表 sell 列对齐：优先回放引擎，再回退静态评估。"""
    if start_date and amounts is not None and buy_fn is not None:
        if kind == "cn_broad":
            from config.backtest_risk import (
                cn_broad_sell_enabled,
                cn_broad_trailing_sell_enabled,
            )

            if cn_broad_trailing_sell_enabled(code) and not cn_broad_sell_enabled(code):
                detail = _replay_chart_trailing_sell_detail(
                    code,
                    panel,
                    kind,
                    date_str,
                    start_date=start_date,
                    end_date=end_date,
                    amounts=amounts,
                    buy_fn=buy_fn,
                    date_col=date_col,
                    replay_cache=replay_cache,
                )
                if detail:
                    from config.cn_broad import get_cn_broad_signal_config
                    from sell_criteria_display import trailing_sell_criteria_rows

                    rows = trailing_sell_criteria_rows(
                        detail, get_cn_broad_signal_config(code)
                    )
                    if rows:
                        return rows
                return [
                    make_criterion(
                        "卖出触发",
                        True,
                        "图表当日标记为卖出信号",
                        applicable=True,
                    )
                ]
        replay_reason = _replay_chart_sell_reason(
            code,
            panel,
            kind,
            date_str,
            start_date=start_date,
            end_date=end_date,
            amounts=amounts,
            buy_fn=buy_fn,
            date_col=date_col,
        )
        if replay_reason:
            hist = _panel_through_date(panel, date_str, date_col)
            last_row = hist.iloc[-1] if hist is not None and not hist.empty else None
            snap = _daily_criteria_snapshot(last_row, code, kind) if last_row is not None else {}
            if kind == "cn_broad":
                from config.cn_broad import get_cn_broad_signal_config
                from cn_broad_signal import _cn_broad_momentum_tracker
                from config import DUAL_PE_CLEAR_SELL_ENABLED, DUAL_PE_CLEAR_SELL_PCT
                from sell_criteria_display import (
                    momentum_sell_criteria_rows,
                    pe_clear_sell_criteria_rows,
                )

                cfg = get_cn_broad_signal_config(code)
                if cfg.get("sell_momentum_confirm_enabled") and "转弱" in replay_reason:
                    snap_streak = None
                    if hist is not None and "pe_percentile" in hist.columns:
                        from cn_broad_data import _recent_pe_confirm_streak

                        snap_streak = _recent_pe_confirm_streak(
                            hist,
                            cfg["sell_momentum_trim_pe_pct"],
                            cfg["sell_momentum_confirm_days"],
                        )
                    snap = {**snap, "pe_confirm_streak": snap_streak, "code": code}
                    fake_result = {"is_sell": True, "reason": replay_reason}
                    rows = momentum_sell_criteria_rows(snap, fake_result, cfg)
                    if rows:
                        return rows
            name = _criterion_name_from_sell_reason(replay_reason)
            return [make_criterion(name, True, replay_reason, applicable=True)]

    hist = _panel_through_date(panel, date_str, date_col)
    if hist is None or hist.empty:
        return [
            make_criterion(
                "卖出触发", True, "回测在该日标记卖出", applicable=True
            )
        ]
    last_row = hist.iloc[-1]
    snap = _daily_criteria_snapshot(last_row, code, kind)
    if kind == "cn_broad":
        from config.cn_broad import get_cn_broad_signal_config
        from cn_broad_signal import cn_broad_valuation_sell_fn

        cfg = get_cn_broad_signal_config(code)
        if cfg.get("sell_momentum_confirm_enabled"):
            buy_col = "_chart_buy_tmp"
            hist = hist.copy()
            hist[buy_col] = vectorized_cn_broad_buy_mask(hist, code)
            from cn_broad_signal import evaluate_cn_broad_sell_from_panel

            decision = evaluate_cn_broad_sell_from_panel(
                code, hist, buy_col, cfg=cfg
            )
            if decision.get("is_sell") and decision.get("reason"):
                from sell_criteria_display import momentum_sell_criteria_rows

                snap_row = {**snap, "code": code}
                if "pe_confirm_streak" not in snap_row and "pe_percentile" in hist.columns:
                    from cn_broad_data import _recent_pe_confirm_streak

                    snap_row["pe_confirm_streak"] = _recent_pe_confirm_streak(
                        hist,
                        cfg["sell_momentum_trim_pe_pct"],
                        cfg["sell_momentum_confirm_days"],
                    )
                rows = momentum_sell_criteria_rows(
                    snap_row,
                    {"is_sell": True, "reason": decision["reason"]},
                    cfg,
                )
                if rows:
                    return rows
                return [
                    make_criterion(
                        "估值转弱止盈",
                        True,
                        decision["reason"],
                        applicable=True,
                    )
                ]
        sell_raw = cn_broad_valuation_sell_fn(code, snap)
        if isinstance(sell_raw, dict) and sell_raw.get("is_sell") and sell_raw.get(
            "reason"
        ):
            from config import DUAL_PE_CLEAR_SELL_ENABLED, DUAL_PE_CLEAR_SELL_PCT
            from sell_criteria_display import (
                momentum_sell_criteria_rows,
                pe_clear_sell_criteria_rows,
            )

            reason = sell_raw["reason"]
            if cfg.get("sell_momentum_confirm_enabled"):
                snap_row = {**snap, "code": code}
                if "pe_confirm_streak" not in snap_row and "pe_percentile" in hist.columns:
                    from cn_broad_data import _recent_pe_confirm_streak

                    snap_row["pe_confirm_streak"] = _recent_pe_confirm_streak(
                        hist,
                        cfg["sell_momentum_trim_pe_pct"],
                        cfg["sell_momentum_confirm_days"],
                    )
                rows = momentum_sell_criteria_rows(
                    snap_row, sell_raw, cfg
                )
                if rows:
                    return rows
            if "PE分位" in reason or "全指PE" in reason:
                rows = pe_clear_sell_criteria_rows(
                    snap,
                    threshold_pct=DUAL_PE_CLEAR_SELL_PCT,
                    enabled=DUAL_PE_CLEAR_SELL_ENABLED,
                )
                if rows:
                    return rows
            name = _criterion_name_from_sell_reason(reason)
            return [make_criterion(name, True, reason, applicable=True)]
        sell_eval = evaluate_cn_broad_sell(snap)
        if sell_eval.get("is_sell") and sell_eval.get("sell_criteria"):
            return sell_eval["sell_criteria"]
        return [
            make_criterion(
                "卖出触发",
                True,
                sell_eval.get("sell_summary") or "回测在该日标记卖出",
                applicable=True,
            )
        ]
    if kind == "cyb":
        is_s, reasons = cyb_valuation_sell_decision(snap)
        if reasons:
            return [
                make_criterion(
                    "波段卖出触发",
                    True,
                    "；".join(reasons),
                    applicable=True,
                )
            ]
        ev = evaluate_cyb_signal(snap)
        if ev.get("is_sell"):
            return ev["criteria"]
    return [
        make_criterion(
            "卖出触发", True, "回测在该日标记卖出", applicable=True
        )
    ]


def patch_sell_day_cond_json_in_table(
    table,
    code,
    panel,
    kind,
    *,
    date_col="date",
    start_date=None,
    end_date=None,
    amounts=None,
    buy_fn=None,
):
    """卖出日行 cond_json 覆盖为卖出 criteria（与图表 sell 列一致）。"""
    import json

    if table is None or table.empty or "sell" not in table.columns:
        return table
    if "cond_json" not in table.columns:
        return table
    out = table.copy()
    replay_cache = {}
    for idx, row in out.iterrows():
        if row.get("sell") != "卖出":
            continue
        date_str = str(row["date"])
        try:
            criteria = _sell_criteria_rows_for_chart_sell_day(
                code,
                panel,
                kind,
                date_str,
                date_col=date_col,
                start_date=start_date,
                end_date=end_date,
                amounts=amounts,
                buy_fn=buy_fn,
                replay_cache=replay_cache,
            )
        except Exception as exc:
            logging.getLogger(__name__).warning(
                "卖出指标投影失败 %s %s: %s", code, date_str, exc
            )
            criteria = [
                make_criterion(
                    "卖出触发", True, "图表当日标记为卖出信号", applicable=True
                )
            ]
        if not criteria:
            criteria = [
                make_criterion(
                    "卖出触发", True, "图表当日标记为卖出信号", applicable=True
                )
            ]
        out.at[idx, "cond_json"] = json.dumps(
            _criteria_to_rows(criteria), ensure_ascii=False
        )
    return out


def _index_simulate_amount(
    code, amounts, panel, date_range, buy_fn, date_col="date"
):
    """解析单指数回测金额（固定或按涨跌缩放）。"""
    if amounts is None:
        return None
    if str(code).upper() in ("NDX", "SPX"):
        return US_DAILY_DCA_AMOUNT
    base = get_backtest_buy_amount(code, amounts)
    if base <= 0:
        return 0
    if amounts.get("change_scale") or amounts.get("tier_scheme") or amounts.get(
        "annual_budget"
    ):
        return resolve_simulate_amount(
            code,
            base,
            amounts,
            panel,
            date_range.start,
            date_range.end,
            buy_fn,
            date_col,
        )
    return base


def _chart_simulate_amount(
    code, amounts, panel, date_range, buy_fn, date_col="date"
):
    """HTML 图表用回测金额。"""
    if amounts is None:
        return None
    if str(code).upper() in ("NDX", "SPX"):
        return US_DAILY_DCA_AMOUNT
    base = get_chart_buy_amount(code, amounts)
    if base <= 0:
        return 0
    if amounts.get("change_scale") or amounts.get("tier_scheme") or amounts.get(
        "annual_budget"
    ):
        return resolve_simulate_amount(
            code,
            base,
            amounts,
            panel,
            date_range.start,
            date_range.end,
            buy_fn,
            date_col,
        )
    return base


def _cn_broad_no_data_row(index_meta, amount=None):
    """当年无行情样本时仍输出一行，避免报告中指数「消失」。"""
    note = "当年无指数行情数据"
    row = {
        "buy_days": 0,
        "total_days": 0,
        "buy_pct": 0.0,
        "year_high": None,
        "year_low": None,
        "avg_buy_price": None,
        "note": note,
    }
    if amount is not None:
        row.update(
            {
                "invested": 0.0,
                "market_value": 0.0,
                "profit": 0.0,
                "return_pct": None,
                "latest_date": None,
                "latest_price": None,
            }
        )
    return row


def backtest_cn_broad(
    date_range, index_meta, amount=None, amounts=None, panels=None
):
    panels = panels or get_panels()
    code = index_meta["code"]
    panel = panels.cn_broad_panel(code)
    buy_fn = lambda r, c=code: _cn_broad_buy_snapshot(r, c)  # noqa: E731
    sim_amt = (
        _index_simulate_amount(code, amounts, panel, date_range, buy_fn)
        if amounts
        else amount
    )
    excluded_rows = _skip_or_excluded(
        sim_amt, amounts, code, panel, date_range, buy_fn, code, index_meta["name"]
    )
    if excluded_rows is not None:
        return excluded_rows
    if sim_amt is not None:
        result = _simulate_dca_returns(
            panel, date_range, buy_fn, amount=sim_amt, index_code=code
        )
    else:
        result = _count_buy_days(panel, date_range, buy_fn, index_code=code)
    if not result:
        return [{"code": code, "name": index_meta["name"], **_cn_broad_no_data_row(index_meta, amount)}]
    return [
        _finalize_backtest_row(
            {"code": code, "name": index_meta["name"], **result}, code, amounts
        )
    ]


US_INDEX_META = {"ndx": NDX_INDEX, "spx": SPX_INDEX}
US_INDEX_NOTES = {
    "ndx": "日频（仅价格参与判定；10Y 利率仅作展示）；QDII 限购下建议小额跟投",
    "spx": "日频（仅价格参与判定；10Y 利率仅作展示）；QDII 限购下建议小额跟投",
}


def backtest_us_index(
    date_range, key, amount=None, amounts=None, panels=None
):
    panels = panels or get_panels()
    daily = panels.us_index_panel(key)
    meta = US_INDEX_META[key]
    code = meta["code"]
    buy_fn = lambda r, k=key: _us_buy_snapshot(k, r)  # noqa: E731
    sim_amt = (
        _index_simulate_amount(code, amounts, daily, date_range, buy_fn)
        if amounts
        else amount
    )
    excluded_rows = _skip_or_excluded(
        sim_amt,
        amounts,
        code,
        daily,
        date_range,
        buy_fn,
        code,
        meta["name"],
        date_col="date",
    )
    if excluded_rows is not None:
        return excluded_rows
    if sim_amt is not None:
        result = _simulate_dca_returns(
            daily,
            date_range,
            buy_fn,
            amount=sim_amt,
            date_col="date",
            index_code=code,
        )
    else:
        result = _count_buy_days(
            daily, date_range, buy_fn, date_col="date", index_code=code
        )
    if not result:
        return []
    result["note"] = US_INDEX_NOTES[key]
    return [
        _finalize_backtest_row(
            {"code": meta["code"], "name": meta["name"], **result},
            code,
            amounts,
            US_INDEX_NOTES[key],
        )
    ]


def _cyb_row_snapshot(row):
    """创业板逐日回测/展示共用的买入快照（仅豁免读上次买入后最低点）。"""
    return {
        "pe": row.get("pe"),
        "pb": row.get("pb"),
        "pe_percentile": row.get("pe_percentile"),
        "pb_percentile": row.get("pb_percentile"),
        "pct_above_low": row.get("pct_above_low"),
        "pct_above_low_since_buy": row.get("pct_above_low_since_buy"),
        "pct_below_high": row.get("pct_below_high"),
        "year_range_position": row.get("year_range_position"),
        "ma_slope_pct": row.get("ma_slope_pct"),
        "weekly_pe_pct": row.get("weekly_pe_pct"),
        "weekly_pb_pct": row.get("weekly_pb_pct"),
        "close": row.get("close"),
        "recent_signal_buy_avg": row.get("recent_signal_buy_avg"),
        "peak_since_last_buy": row.get("peak_since_last_buy"),
    }


def backtest_cyb(date_range, amount=None, amounts=None, panels=None):
    panels = panels or get_panels()
    panel = panels.cyb_panel()
    code = CYB_INDEX["code"]
    buy_fn = lambda r: evaluate_cyb_signal(_cyb_row_snapshot(r))["is_buy"]  # noqa: E731
    sim_amt = (
        _index_simulate_amount(code, amounts, panel, date_range, buy_fn)
        if amounts
        else amount
    )
    excluded_rows = _skip_or_excluded(
        sim_amt,
        amounts,
        code,
        panel,
        date_range,
        buy_fn,
        code,
        CYB_INDEX["name"],
        date_col="date",
    )
    if excluded_rows is not None:
        return excluded_rows
    if sim_amt is not None:
        result = _simulate_dca_returns(
            panel, date_range, buy_fn, amount=sim_amt, date_col="date", index_code=code
        )
    else:
        result = _count_buy_days(
            panel, date_range, buy_fn, date_col="date", index_code=code
        )
    if not result:
        return []
    return [
        _finalize_backtest_row(
            {"code": CYB_INDEX["code"], "name": CYB_INDEX["name"], **result},
            code,
            amounts,
        )
    ]


def _collect_buy_dates(panel, date_range, buy_fn, date_col="date"):
    if panel is None or panel.empty:
        return []
    days = []
    for _, row in _filter_by_range(panel, date_range, date_col).iterrows():
        if buy_fn(row):
            days.append(
                pd.Timestamp(
                    row[date_col]
                    if date_col != "date_only"
                    else row["date_only"]
                ).strftime("%Y-%m-%d")
            )
    return days


def _iter_backtest_configs(panels):
    """各指数回测配置：panel、buy_fn、日期/价格列（与 report 判定一致）。"""
    for item in CN_BROAD_BACKTEST_INDICES:
        code = item["code"]
        yield {
            "code": code,
            "name": item["name"],
            "panel": panels.cn_broad_panel(code),
            "buy_fn": lambda r, c=code: _cn_broad_buy_snapshot(r, c),
            "buy_mask_fn": lambda p, c=code: vectorized_cn_broad_buy_mask(p, c),
            "date_col": "date",
            "price_col": "close",
            "cond_kind": "cn_broad",
            "note": "日频，每交易日评估",
        }

    cyb = panels.cyb_panel()
    yield {
        "code": CYB_INDEX["code"],
        "name": CYB_INDEX["name"],
        "panel": cyb,
        "buy_fn": lambda r: evaluate_cyb_signal(_cyb_row_snapshot(r))["is_buy"],
        "date_col": "date",
        "price_col": "close",
        "cond_kind": "cyb",
        "note": "日频，每交易日评估",
    }

    for key in US_INDEX_KEYS:
        daily = panels.us_index_panel(key)
        meta = US_INDEX_META[key]
        yield {
            "code": meta["code"],
            "name": meta["name"],
            "panel": daily,
            "buy_fn": lambda r, k=key: _us_buy_snapshot(k, r),
            "date_col": "date",
            "price_col": "close",
            "cond_kind": "us",
            "note": US_INDEX_NOTES[key],
        }


def _resolve_date_value(row, date_col):
    if date_col == "date_only":
        return row["date_only"]
    return row[date_col]


def _resolve_row_buy_amount(amount, row, is_buy):
    if not is_buy or amount is None:
        return 0.0
    if callable(amount):
        return float(amount(row))
    return float(amount)


def build_daily_table_range(
    panel,
    start_date,
    end_date=None,
    buy_fn=None,
    date_col="date",
    price_col="close",
    amount=None,
    buy_mask_fn=None,
    index_code=None,
    cond_by_date=None,
    valuation_col=None,
):
    """构建区间内逐交易日表：日期、收盘价、是否买入（可选买入金额/逐日条件）。"""
    base_cols = ["date", "close", "buy"]
    if amount is not None:
        base_cols.append("buy_amount")
    if panel is None or panel.empty:
        return pd.DataFrame(columns=base_cols)

    date_range = BacktestRange(
        start=start_date,
        end=end_date,
        label=f"{start_date or 'inception'}_{end_date or 'present'}",
    )
    sample = _filter_by_range(panel, date_range, date_col).sort_values("_dt")
    if sample.empty:
        return pd.DataFrame(columns=base_cols)

    buy_mask = _resolve_buy_mask(
        panel, sample, buy_fn, buy_mask_fn, index_code=index_code
    )
    date_values = (
        sample["date_only"]
        if date_col == "date_only"
        else sample[date_col]
    )
    close_vals = pd.to_numeric(sample[price_col], errors="coerce")
    out = pd.DataFrame(
        {
            "date": pd.to_datetime(date_values).dt.strftime("%Y-%m-%d"),
            "close": close_vals.astype(float),
            "buy": np.where(buy_mask, "买入", ""),
        }
    )
    if amount is not None:
        if callable(amount):
            buy_amounts = [
                _resolve_row_buy_amount(amount, sample.iloc[i], bool(is_buy))
                for i, is_buy in enumerate(buy_mask.to_numpy())
            ]
        else:
            buy_amounts = np.where(buy_mask, float(amount), 0.0)
        out["buy_amount"] = buy_amounts
    val_col = valuation_col or (price_col if price_col != "close" else None)
    if val_col and val_col in sample.columns:
        # 实际交易估值口径（如红利指数的 total_return_close）；画价格线仍用 close
        out["valuation_close"] = pd.to_numeric(
            sample[val_col], errors="coerce"
        ).astype(float).to_numpy()
    if cond_by_date is not None:
        import json

        out["cond_json"] = [
            json.dumps(
                cond_by_date.get(str(d), _cond_json_blob([], None)),
                ensure_ascii=False,
            )
            for d in out["date"]
        ]
    if "pct_above_low_since_buy" in sample.columns:
        out["pct_above_low_since_buy"] = pd.to_numeric(
            sample["pct_above_low_since_buy"], errors="coerce"
        ).to_numpy()
    if "last_buy_chain_high" in sample.columns:
        out["last_buy_chain_high"] = pd.to_numeric(
            sample["last_buy_chain_high"], errors="coerce"
        ).to_numpy()
    return out


def collect_daily_tables(
    date_range, panels=None, index_codes=None, amounts=None
):
    """收集各指数区间内逐交易日表。"""
    panels = panels or get_panels()
    codes = {c.upper() for c in index_codes} if index_codes else None
    tables = []

    for cfg in _iter_backtest_configs(panels):
        if codes and cfg["code"].upper() not in codes:
            continue
        sim_amt = None
        if amounts is not None:
            sim_amt = _chart_simulate_amount(
                cfg["code"],
                amounts,
                cfg["panel"],
                date_range,
                cfg["buy_fn"],
                cfg["date_col"],
            )
            if sim_amt == 0:
                continue
        cond_by_date = None
        kind = cfg.get("cond_kind")
        if kind:
            cond_by_date = daily_conditions_by_code(
                cfg["code"],
                cfg["panel"],
                kind,
                date_col=cfg["date_col"],
            )
        table = build_daily_table_range(
            cfg["panel"],
            date_range.start,
            date_range.end,
            cfg["buy_fn"],
            date_col=cfg["date_col"],
            price_col=cfg["price_col"],
            amount=sim_amt,
            buy_mask_fn=cfg.get("buy_mask_fn"),
            index_code=cfg["code"],
            cond_by_date=cond_by_date,
        )
        if table.empty:
            continue
        if amounts is not None:
            from backtest_trade_signals import (
                append_sell_dates_to_chart_table,
            )

            table = append_sell_dates_to_chart_table(
                table,
                cfg["code"],
                cfg["panel"],
                date_range.start,
                date_range.end,
                amounts,
                cfg["buy_fn"],
                date_col=cfg["date_col"],
                price_col=cfg["price_col"],
            )
        tables.append(
            {
                "name": cfg["name"],
                "code": cfg["code"],
                "table": table,
            }
        )
    return tables


def _format_calendar_cell(close, is_buy):
    """日历格：收盘价；买入日加 ★ 并加粗。"""
    if close is None:
        return "—"
    text = _md_price(close)
    if is_buy:
        return f"**★{text}**"
    return text


def _format_index_calendar_markdown(table):
    """按月×日网格输出收盘价（纵轴月份，横轴日期）；跨年数据按年分表。"""
    if table is None or table.empty:
        return []

    work = table.copy()
    work["_dt"] = pd.to_datetime(work["date"])
    work["year"] = work["_dt"].dt.year
    work["month"] = work["_dt"].dt.month
    work["day"] = work["_dt"].dt.day
    work["is_buy"] = work["buy"] == "买入"

    days = list(range(1, 32))
    header = "| 月 | " + " | ".join(str(d) for d in days) + " |"
    sep = "| --- | " + " | ".join(["---:"] * len(days)) + " |"
    years = sorted(work["year"].unique())
    lines = []

    for year in years:
        year_data = work[work["year"] == year]
        if len(years) > 1:
            if lines:
                lines.append("")
            lines.append(f"#### {year} 年")
            lines.append("")
        lines.extend([header, sep])

        for month in range(1, 13):
            month_data = year_data[year_data["month"] == month]
            if month_data.empty:
                continue
            by_day = {
                int(row["day"]): row for _, row in month_data.iterrows()
            }
            cells = [f"{month}月"]
            for day in days:
                if day in by_day:
                    row = by_day[day]
                    cells.append(
                        _format_calendar_cell(row["close"], row["is_buy"])
                    )
                else:
                    cells.append("—")
            lines.append("| " + " | ".join(cells) + " |")

    lines.append("")
    lines.append("说明：格内为收盘价；**★** 表示买入信号日；非交易日显示 —。")
    return lines


def _format_daily_tables_markdown(daily_tables):
    """将逐交易日表格式化为 Markdown 章节（月×日日历网格）。"""
    if not daily_tables:
        return []

    lines = ["", "## 逐交易日明细", ""]
    for item in daily_tables:
        table = item["table"]
        buy_count = int((table["buy"] == "买入").sum())
        lines.extend([
            f"### {item['name']}（{item['code']}）",
            "",
            f"共 {len(table)} 个交易日，买入 {buy_count} 天。",
            "",
        ])
        lines.extend(_format_index_calendar_markdown(table))
        lines.append("")
    return lines


def print_daily_table(date_range, index_code, panels=None):
    """在控制台打印指定指数区间内逐交易日表。"""
    panels = panels or get_panels()
    code_key = index_code.upper()
    for cfg in _iter_backtest_configs(panels):
        if cfg["code"].upper() != code_key:
            continue
        table = build_daily_table_range(
            cfg["panel"],
            date_range.start,
            date_range.end,
            cfg["buy_fn"],
            date_col=cfg["date_col"],
            price_col=cfg["price_col"],
            buy_mask_fn=cfg.get("buy_mask_fn"),
            index_code=cfg["code"],
        )
        if table.empty:
            print(
                f"{cfg['name']} ({cfg['code']}) 在 "
                f"{format_backtest_range_label(date_range)} 无交易日数据"
            )
            return

        buy_count = int((table["buy"] == "买入").sum())
        print(
            f"\n=== {format_backtest_range_label(date_range)} "
            f"{cfg['name']} ({cfg['code']}) 逐交易日 ==="
            f"（共 {len(table)} 天，买入 {buy_count} 天；★=买入）"
        )
        for line in _format_index_calendar_markdown(table):
            print(line)
        return

    print(f"未找到指数代码: {index_code}")


def list_buy_dates(date_range, panels=None):
    """列出指定区间各指数买入日期（与 report 共用判定逻辑）。"""
    panels = panels or get_panels()
    out = {}
    for cfg in _iter_backtest_configs(panels):
        key = f"{cfg['name']} ({cfg['code']})"
        out[key] = _collect_buy_dates(
            cfg["panel"],
            date_range,
            cfg["buy_fn"],
            date_col=cfg["date_col"],
        )
    return out


def print_buy_dates(date_ranges):
    panels = get_panels()
    print("正在加载数据（仅首次较慢，后续年份复用缓存）...")
    for date_range in date_ranges:
        print(f"\n=== {format_backtest_range_label(date_range)} 买入日期 ===")
        dates_by_name = list_buy_dates(date_range, panels=panels)
        for name, days in dates_by_name.items():
            print(f"\n{name}: {len(days)}天")
            print("  " + (", ".join(days) if days else "—"))


def run_backtest(date_range, amounts=None, panels=None):
    print(
        f"正在回测 {format_backtest_range_label(date_range)} 买入信号（使用当前 config 阈值）..."
    )
    panels = panels or get_panels()
    if amounts and amounts.get("by_code"):
        use_amounts = amounts
        broad_amt = other_amt = None
    else:
        use_amounts = None
        broad_amt = amounts["cn_broad"] if amounts else None
        other_amt = amounts["other"] if amounts else None

    rows = []
    for item in CN_BROAD_BACKTEST_INDICES:
        rows.extend(
            backtest_cn_broad(
                date_range,
                item,
                panels=panels,
                amount=broad_amt,
                amounts=use_amounts,
            )
        )
    rows.extend(
        backtest_cyb(
            date_range, panels=panels, amount=other_amt, amounts=use_amounts
        )
    )
    for key in US_INDEX_KEYS:
        rows.extend(
            backtest_us_index(
                date_range,
                key,
                panels=panels,
                amount=other_amt,
                amounts=use_amounts,
            )
        )
    return rows


def _backtest_result_path(date_range, ext="md"):
    BACKTEST_DIR.mkdir(parents=True, exist_ok=True)
    return BACKTEST_DIR / f"{date_range.label}.{ext}"


def _md_price(value):
    if value is None:
        return "—"
    if value >= 1000:
        return f"{value:,.2f}"
    return f"{value:.2f}"


def _sum_int(rows, key):
    return sum(int(row.get(key, 0) or 0) for row in rows)


def _sum_float(rows, key):
    return sum(float(row.get(key, 0) or 0) for row in rows)


def _agg_return_pct(profit, invested):
    if invested > 0:
        return profit / invested * 100
    return None


def _buy_signal_totals(rows):
    invested = _sum_float(rows, "invested")
    profit = _sum_float(rows, "profit")
    market_value = _sum_float(rows, "market_value")
    return {
        "buy_days": _sum_int(rows, "buy_days"),
        "invested": invested,
        "market_value": market_value,
        "profit": profit,
        "return_pct": _agg_return_pct(profit, invested),
    }


def _format_backtest_summary_markdown(rows, date_range, amounts=None):
    """回测汇总表（合并信号统计、价格与收益）。"""
    val_text = "—"
    if amounts is not None:
        latest_dates = [row.get("latest_date") for row in rows if row.get("latest_date")]
        if latest_dates:
            val_text = pd.Timestamp(max(latest_dates)).strftime("%Y-%m-%d")

    lines = ["## 回测汇总", ""]
    if amounts is not None:
        lines.append(
            f"{format_backtest_amount_note(amounts)}；持仓市值估值截至 **{val_text}**。"
        )
        lines.append("")
        header = (
            "| 指数 | 代码 | 买入次 | 样本 | 占比 | 年内高 | 年内低 | 买入均价 | "
            "投入 | 市值 | 盈亏 | 收益率 | 备注 |"
        )
        sep = (
            "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | "
            "---: | ---: | ---: | ---: | --- |"
        )
    else:
        lines.append("仅统计买入信号次数与价格位置，未计算定投收益。")
        lines.append("")
        header = (
            "| 指数 | 代码 | 买入次 | 样本 | 占比 | 年内高 | 年内低 | 买入均价 | 备注 |"
        )
        sep = (
            "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |"
        )

    lines.extend([header, sep])

    for row in rows:
        note = row.get("note", "日频，每交易日评估")
        base = (
            f"| {row['name']} | {row['code']} | {row['buy_days']} | "
            f"{row['total_days']} | {row['buy_pct']:.1f}% | "
            f"{_md_price(row.get('year_high'))} | {_md_price(row.get('year_low'))} | "
            f"{_md_price(row.get('avg_buy_price'))}"
        )
        if amounts is not None:
            ret = row.get("return_pct")
            ret_text = f"{ret:.1f}%" if ret is not None else "—"
            invested = row.get("invested", 0)
            market_value = row.get("market_value", 0)
            profit = row.get("profit", 0)
            lines.append(
                f"{base} | {invested:.0f} | {market_value:.0f} | "
                f"{profit:+.0f} | {ret_text} | {note} |"
            )
        else:
            lines.append(f"{base} | {note} |")

    totals = _buy_signal_totals(rows)
    if amounts is not None:
        total_ret = totals["return_pct"]
        total_ret_text = f"{total_ret:.1f}%" if total_ret is not None else "—"
        lines.append(
            f"| **合计** | — | {totals['buy_days']} | — | — | — | — | — | "
            f"{totals['invested']:.0f} | {totals['market_value']:.0f} | "
            f"{totals['profit']:+.0f} | {total_ret_text} | — |"
        )
    else:
        lines.append(
            f"| **合计** | — | {totals['buy_days']} | — | — | — | — | — | 买入次数合计 |"
        )

    footnotes = [
        "",
        "买入次/样本/占比：按交易日计次；纳指/标普仅按日频价格判定，10Y 利率仅作展示。",
        "年内高/低为价格指数收盘极值；买入均价为信号日收盘价算术平均（无买入为 —）；纳指美元计价。",
    ]
    if amounts is not None:
        footnotes.append(
            f"投入/市值/盈亏/收益率：按指数类别使用固定单次买入金额，持仓按估值日收盘价估算；"
            f"{BACKTEST_RETURN_FOOTNOTE}"
        )
    lines.extend(footnotes)
    return lines


def _format_backtest_markdown(
    date_range, rows, amounts=None, daily_tables=None
):
    generated_at = pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")
    lines = [
        "# 自基日全量买入信号回测（仅买入，不含止盈卖出）",
        "",
        f"> 生成时间：{generated_at}  ",
        "> 区间：各指数自基日起至最新数据  ",
        "> 买入标准：当前 config 阈值  ",
        f"> {BACKTEST_BUY_ONLY_NOTE}  ",
    ]
    if amounts is not None:
        lines.append(f"> 每次买入金额：{format_backtest_amount_note(amounts)}")
        lines.append(f"> {BACKTEST_AMOUNT_NOTE}  ")
    else:
        lines.append("> 每次买入金额：仅统计次数")
    lines.append("")
    if amounts and amounts.get("ranking"):
        from buy_amount_ranking import format_ranking_markdown_table

        lines.extend(
            format_ranking_markdown_table(
                {
                    "rows": amounts.get("ranking_rows") or [],
                    "excluded_codes": amounts.get("excluded_codes") or frozenset(),
                    "exclude_bottom_n": len(amounts.get("excluded_codes") or ()),
                    "as_of": amounts.get("ranking_as_of"),
                }
            )
        )

    lines.extend(
        _format_backtest_summary_markdown(rows, date_range, amounts=amounts)
    )

    if daily_tables:
        lines.extend(_format_daily_tables_markdown(daily_tables))

    return "\n".join(lines).rstrip() + "\n"


def save_backtest_result(
    date_range,
    rows,
    amounts=None,
    panels=None,
    index_codes=None,
):
    """保存回测结果到本地 Markdown（及 HTML 折线图），重新运行会覆盖。"""
    daily_tables = collect_daily_tables(
        date_range, panels=panels, index_codes=index_codes
    )
    chart_tables = collect_daily_tables(
        date_range, panels=panels, amounts=amounts
    )
    path = _backtest_result_path(date_range, ext="md")
    path.write_text(
        _format_backtest_markdown(
            date_range,
            rows,
            amounts=amounts,
            daily_tables=daily_tables,
        ),
        encoding="utf-8",
    )
    html_path = None
    if chart_tables:
        from backtest_html import resolve_return_pct_by_code, save_backtest_html

        end_label = date_range.end or "最新"
        subtitle = (
            f"区间：{format_backtest_range_label(date_range)}；"
            f"买入标准：当前 config 阈值"
        )
        if amounts is not None:
            subtitle += f"；{format_backtest_amount_note(amounts)}"
        html_path = save_backtest_html(
            _backtest_result_path(date_range, ext="html"),
            "自基日全量买入信号回测",
            chart_tables,
            start_date=None,
            end_date=date_range.end,
            subtitle=subtitle,
            return_pct_by_code=resolve_return_pct_by_code(
                amounts=amounts, rows=rows
            ),
        )
    return path, html_path


def _format_price(value):
    if value is None:
        return "     —"
    if value >= 1000:
        return f"{value:>10,.2f}"
    return f"{value:>10.2f}"


def print_summary_table(rows, date_range, amounts=None):
    """控制台打印合并后的回测汇总表。"""
    if not rows:
        print("无有效回测结果")
        return

    range_label = format_backtest_range_label(date_range)
    val_text = "—"
    if amounts is not None:
        latest_dates = [row.get("latest_date") for row in rows if row.get("latest_date")]
        if latest_dates:
            val_text = pd.Timestamp(max(latest_dates)).strftime("%Y-%m-%d")
        print(
            f"\n=== {range_label} 买入信号回测（"
            f"{format_backtest_amount_note(amounts)}，估值截至 {val_text}） ==="
        )
        print(
            f"{'指数':<14} {'代码':<8} {'买入':>5} {'样本':>5} {'占比':>6} "
            f"{'年内高':>10} {'年内低':>10} {'均价':>10} "
            f"{'投入':>7} {'市值':>7} {'盈亏':>7} {'收益':>7}"
        )
        print("-" * 110)
        for row in rows:
            ret = row.get("return_pct")
            ret_text = f"{ret:>6.1f}%" if ret is not None else "    —"
            print(
                f"{row['name']:<14} {row['code']:<8} "
                f"{row['buy_days']:>5} {row['total_days']:>5} "
                f"{row['buy_pct']:>5.1f}% "
                f"{_format_price(row.get('year_high'))} "
                f"{_format_price(row.get('year_low'))} "
                f"{_format_price(row.get('avg_buy_price'))} "
                f"{row.get('invested', 0):>7.0f} "
                f"{row.get('market_value', 0):>7.0f} "
                f"{row.get('profit', 0):>+7.0f} {ret_text}"
            )
        totals = _buy_signal_totals(rows)
        total_ret = totals["return_pct"]
        total_ret_text = f"{total_ret:>6.1f}%" if total_ret is not None else "    —"
        print("-" * 110)
        print(
            f"{'合计':<14} {'—':<8} "
            f"{totals['buy_days']:>5} {'—':>5} {'—':>6} "
            f"{'—':>10} {'—':>10} {'—':>10} "
            f"{totals['invested']:>7.0f} "
            f"{totals['market_value']:>7.0f} "
            f"{totals['profit']:>+7.0f} {total_ret_text}"
        )
        print("-" * 110)
        print(BACKTEST_RETURN_FOOTNOTE)
    else:
        print(
            f"\n=== {range_label} 买入信号回测（当前买入标准） ==="
        )
        print(
            f"{'指数':<14} {'代码':<8} {'买入':>5} {'样本':>5} {'占比':>6} "
            f"{'年内高':>10} {'年内低':>10} {'均价':>10}"
        )
        print("-" * 80)
        for row in rows:
            print(
                f"{row['name']:<14} {row['code']:<8} "
                f"{row['buy_days']:>5} {row['total_days']:>5} "
                f"{row['buy_pct']:>5.1f}% "
                f"{_format_price(row.get('year_high'))} "
                f"{_format_price(row.get('year_low'))} "
                f"{_format_price(row.get('avg_buy_price'))}"
            )
        totals = _buy_signal_totals(rows)
        print("-" * 80)
        print(
            f"{'合计':<14} {'—':<8} "
            f"{totals['buy_days']:>5} {'—':>5} {'—':>6} "
            f"{'—':>10} {'—':>10} {'—':>10}"
        )
        print("-" * 80)


def print_table(rows, date_range, amounts=None):
    print_summary_table(rows, date_range, amounts=amounts)


def main(argv=None):
    """仅买入回测入口已下线：三指数统一走买卖回测口径。"""
    print("仅买入回测已移除，请改用: python backtest.py --mode trade")
    return 0


if __name__ == "__main__":
    sys.exit(main())
