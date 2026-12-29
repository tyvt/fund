"""红利指数数据拉取与信号历史构建。"""

from datetime import date

import pandas as pd

from danjuan_data import align_dividend_pb
from config import (
    BUY_RANGE_LOOKBACK_DAYS,
    DIVIDEND_SPREAD_10Y_MIN_DAYS,
    DIVIDEND_SPREAD_10Y_WINDOW,
    DIVIDEND_SPREAD_HIGH_PERCENTILE_MIN,
    DIVIDEND_SPREAD_PERCENTILE_MIN_DAYS,
    DIVIDEND_SPREAD_PERCENTILE_WINDOW,
    DIVIDEND_SIGNAL_HISTORY_START,
    describe_dividend_b_gate,
    get_dividend_signal_config,
)
from market_data import (
    asof_datetime,
    attach_bond_yield,
    compute_percentile,
    get_gov_bond_yield_history,
    get_index_perf_history,
    read_indicator_history,
    rolling_percentile_series,
    rolling_window_stats,
)
from price_position import (
    attach_pct_above_low,
    attach_pct_below_high,
    attach_year_range_position,
    chain_high_exempt_active,
    drawdown_from_high_ok,
    effective_drawdown_threshold,
    effective_max_above_low_pct,
    is_near_year_low,
    price_position_ok,
    row_price_position_fields,
)
from signal_format import panel_history_meta


def assess_spread_10y_level(spread_10y_pct, high_pct_min=None):
    """判断近10年利差分位是否偏高。"""
    if spread_10y_pct is None or pd.isna(spread_10y_pct):
        return None, "样本不足"
    threshold = high_pct_min if high_pct_min is not None else DIVIDEND_SPREAD_HIGH_PERCENTILE_MIN
    if spread_10y_pct >= threshold:
        return False, "利差偏高"
    return True, "未过高"


def get_index_data(index_code):
    """获取最新 PE、股息率与数据日期。"""
    indicator = read_indicator_history(index_code)
    if indicator is None or indicator.empty:
        return None, None, None
    latest = indicator.iloc[-1]
    return float(latest["pe"]), float(latest["dividend_yield"]), latest["date"]


def calibrate_dividend_ratio(indicator):
    """用官方股息率与 PE 校准估算系数。"""
    if indicator is None or indicator.empty:
        return None
    return float((indicator["dividend_yield"] * indicator["pe"]).mean())


def build_signal_history(
    index_code, start_date=None, end_date=None, bond_history=None
):
    """构建含 PE、股息率、利差及滚动分位的历史序列。

    PE 优先用官方指标（merge_asof 对齐），缺失时用行情 API 的滚动 PE；
    股息率优先用官方值，缺失时用官方校准系数 / PE 估算。
    """
    if start_date is None:
        from index_meta import get_index_base_date

        start_date = get_index_base_date(index_code) or DIVIDEND_SIGNAL_HISTORY_START
    if end_date is None:
        end_date = date.today().strftime("%Y%m%d")
    if bond_history is None:
        bond_history = get_gov_bond_yield_history()

    indicator = read_indicator_history(index_code)
    div_pe_ratio = calibrate_dividend_ratio(indicator)

    perf = get_index_perf_history(index_code, start_date, end_date)
    if perf is None or perf.empty:
        return None

    panel = perf.sort_values("date").reset_index(drop=True)
    panel = attach_bond_yield(panel, bond_history)
    panel["pb"] = align_dividend_pb(index_code, panel["date"]).to_numpy(dtype=float)

    panel["date_dt"] = asof_datetime(panel["date"])
    if indicator is not None and not indicator.empty:
        official = indicator.copy()
        official["date_dt"] = asof_datetime(official["date"])
        official = official.sort_values("date_dt")
        panel = panel.sort_values("date_dt")
        panel = pd.merge_asof(
            panel,
            official[["date_dt", "pe", "dividend_yield"]].rename(
                columns={
                    "pe": "official_pe",
                    "dividend_yield": "official_div",
                }
            ),
            on="date_dt",
            direction="backward",
        )
        panel["official_pe"] = pd.to_numeric(panel["official_pe"], errors="coerce")
        panel["rolling_pe"] = pd.to_numeric(panel["rolling_pe"], errors="coerce")
        panel["official_div"] = pd.to_numeric(panel["official_div"], errors="coerce")
        # PE 派生链统一走 perf(peg) 单源，避免与官方 P/E1 口径混用产生假极值；
        # 股息率仍以官方短序列为主、div_pe_ratio/pe 仅补历史（perf 无股息率字段）。
        panel["pe"] = panel["rolling_pe"]
        if div_pe_ratio is not None:
            panel["dividend_yield"] = panel["official_div"].combine_first(
                div_pe_ratio / panel["pe"]
            )
        else:
            panel["dividend_yield"] = panel["official_div"]
    else:
        panel["pe"] = panel["rolling_pe"]
        if div_pe_ratio is not None:
            panel["dividend_yield"] = div_pe_ratio / panel["pe"]
        else:
            panel["dividend_yield"] = None

    panel = panel.dropna(subset=["pe", "dividend_yield", "bond_yield"])
    panel["spread"] = panel["dividend_yield"] - panel["bond_yield"]

    panel["pe_percentile"] = rolling_percentile_series(
        panel["pe"],
        DIVIDEND_SPREAD_PERCENTILE_WINDOW,
        DIVIDEND_SPREAD_PERCENTILE_MIN_DAYS,
    )
    panel["pb_percentile"] = rolling_percentile_series(
        panel["pb"],
        DIVIDEND_SPREAD_PERCENTILE_WINDOW,
        DIVIDEND_SPREAD_PERCENTILE_MIN_DAYS,
    )
    panel["spread_percentile"] = rolling_percentile_series(
        panel["spread"],
        DIVIDEND_SPREAD_PERCENTILE_WINDOW,
        DIVIDEND_SPREAD_PERCENTILE_MIN_DAYS,
    )
    spread_10y_mins, spread_10y_maxs, spread_10y_pcts, spread_10y_samples = (
        rolling_window_stats(
            panel["spread"],
            DIVIDEND_SPREAD_10Y_WINDOW,
            DIVIDEND_SPREAD_10Y_MIN_DAYS,
        )
    )
    panel["spread_10y_min"] = spread_10y_mins
    panel["spread_10y_max"] = spread_10y_maxs
    panel["spread_10y_percentile"] = spread_10y_pcts
    panel["spread_10y_sample_days"] = spread_10y_samples
    drop_cols = [c for c in ("date_dt", "official_pe", "official_div") if c in panel.columns]
    if drop_cols:
        panel = panel.drop(columns=drop_cols)

    cfg = get_dividend_signal_config(index_code)
    panel = attach_pct_above_low(
        panel,
        lookback_days=cfg.get("buy_low_lookback_days", 60),
    )
    panel = attach_pct_below_high(
        panel,
        lookback_days=cfg.get("buy_high_lookback_days", 252),
    )
    panel = attach_year_range_position(panel, lookback_days=BUY_RANGE_LOOKBACK_DAYS)
    panel = attach_dividend_sustainability(panel)
    panel = attach_total_return_close(panel, index_code)
    return panel


def attach_dividend_sustainability(panel):
    """附加股息率同比飙升倍数，用于过滤暴跌推高股息的陷阱。"""
    import numpy as np

    from config import DIVIDEND_YIELD_SPIKE_LOOKBACK_DAYS

    if panel is None or panel.empty or "dividend_yield" not in panel.columns:
        return panel
    out = panel.copy()
    lookback = DIVIDEND_YIELD_SPIKE_LOOKBACK_DAYS
    past = out["dividend_yield"].shift(lookback)
    spike = out["dividend_yield"] / past
    out["div_yield_spike"] = spike.where(np.isfinite(spike.to_numpy(dtype=float)))
    return out


def attach_total_return_close(panel, index_code):
    """合并全收益指数收盘价，用于回测收益率（分红再投资）。"""
    from config import get_dividend_total_return_code

    if panel is None or panel.empty:
        return panel
    tr_code = get_dividend_total_return_code(index_code)
    if not tr_code:
        panel = panel.copy()
        panel["total_return_close"] = panel["close"]
        return panel

    start = panel["date"].min()
    end = panel["date"].max()
    if hasattr(start, "strftime"):
        start_s = start.strftime("%Y%m%d")
        end_s = end.strftime("%Y%m%d")
    else:
        start_s = str(start).replace("-", "")
        end_s = str(end).replace("-", "")

    tr_hist = get_index_perf_history(tr_code, start_s, end_s)
    if tr_hist is None or tr_hist.empty:
        panel = panel.copy()
        panel["total_return_close"] = panel["close"]
        return panel

    tr = tr_hist[["date", "close"]].rename(columns={"close": "total_return_close"})
    out = panel.copy()
    out["date"] = pd.to_datetime(out["date"]).dt.date
    tr["date"] = pd.to_datetime(tr["date"]).dt.date
    out = out.merge(tr, on="date", how="left")
    out["total_return_close"] = out["total_return_close"].fillna(out["close"])
    return out


def is_buy_signal(
    spread,
    spread_percentile,
    pe_percentile,
    index_code,
    pct_above_low=None,
    pct_below_high=None,
    year_range_position=None,
    pe=None,
    div_yield_spike=None,
    pb_percentile=None,
    pct_above_low_since_buy=None,
    chain_high_exempt=False,
):
    """买入条件须全部满足（阈值按指数读取）。

    B 闸门仅对 H30269 生效：spread_percentile<30 或 pe_percentile>上限（默认 60）
    或 pb_percentile>上限（默认 60）停投，
    pct_below_high<回撤下限（B 闸默认 10%；可用 env 覆盖）停投；分位 NaN 不触发，价格 NaN 停投（与消融回测口径一致）。
    其余指数/模式走 veto 旧逻辑。
    """
    if chain_high_exempt:
        return True
    gate = describe_dividend_b_gate(index_code)
    if gate["mode"] == "B":
        sp_stop = (
            spread_percentile is not None
            and not pd.isna(spread_percentile)
            and spread_percentile < gate["spread_floor"]
        )
        pe_stop = (
            pe_percentile is not None
            and not pd.isna(pe_percentile)
            and pe_percentile > gate["pe_ceil"]
        )
        pb_stop = (
            pb_percentile is not None
            and not pd.isna(pb_percentile)
            and pb_percentile > gate["pb_ceil"]
        )
        price_stop = (
            pct_below_high is None
            or pd.isna(pct_below_high)
            or float(pct_below_high) < gate["pct_below_high_floor"]
        )
        return not (sp_stop or pe_stop or pb_stop or price_stop)

    if spread is None:
        return False
    cfg = get_dividend_signal_config(index_code)
    near_low = is_near_year_low(
        year_range_position, cfg.get("buy_near_year_low_range_pct")
    )
    extreme_low = (
        year_range_position is not None
        and not pd.isna(year_range_position)
        and year_range_position <= cfg.get("buy_extreme_year_low_range_pct", 0.05)
    )
    spread_pct_min = cfg["buy_spread_percentile_min"]
    pe_pct_max = cfg["buy_pe_percentile_max"]
    if near_low:
        spread_pct_min = max(
            0.0, spread_pct_min - cfg.get("buy_near_year_low_spread_relax", 0)
        )
        pe_pct_max = min(100.0, pe_pct_max + cfg.get("buy_near_year_low_pe_relax", 0))
    spread_min = cfg["buy_spread_min"]
    if near_low:
        spread_min = max(
            0.0,
            spread_min - cfg.get("buy_near_year_low_spread_min_relax", 0),
        )
    spread_abs_ok = spread > spread_min
    if extreme_low and not spread_abs_ok:
        spread_abs_ok = True

    if pd.isna(spread_percentile) or pd.isna(pe_percentile):
        if not (near_low and extreme_low):
            return False
        spread_pct_ok = (
            pd.isna(spread_percentile) or spread_percentile >= spread_pct_min
        )
        pe_ok = pd.isna(pe_percentile) or pe_percentile <= pe_pct_max
    else:
        spread_pct_ok = spread_percentile >= spread_pct_min
        pe_ok = pe_percentile <= pe_pct_max
    min_drawdown = effective_drawdown_threshold(
        cfg.get("buy_min_drawdown_from_high_pct"),
        year_range_position,
        cfg.get("buy_near_year_low_range_pct"),
    )
    max_above_low = effective_max_above_low_pct(
        cfg.get("buy_max_above_low_pct"),
        year_range_position,
        cfg.get("buy_near_year_low_range_pct"),
        cfg.get("buy_near_year_low_above_low_relax", 0),
        cfg.get("buy_mid_range_position_pct"),
        cfg.get("buy_mid_range_max_above_low_pct"),
    )
    base = spread_abs_ok and spread_pct_ok and pe_ok
    if not price_position_ok(pct_above_low, max_above_low):
        return False
    if not drawdown_from_high_ok(pct_below_high, min_drawdown):
        return False
    if not dividend_sustainability_ok(
        pe, div_yield_spike, year_range_position=year_range_position
    ):
        return False
    return base


def dividend_sustainability_ok(
    pe=None, div_yield_spike=None, year_range_position=None
):
    """过滤股息率暴涨与极端低 PE；近1年极低位可豁免股息率飙升检查。"""
    from config import (
        DIVIDEND_BUY_MAX_YIELD_SPIKE,
        DIVIDEND_BUY_MIN_PE,
        DIVIDEND_SUSTAINABILITY_ENABLED,
        DIVIDEND_YIELD_SPIKE_WAIVE_RANGE_PCT,
    )

    if not DIVIDEND_SUSTAINABILITY_ENABLED:
        return True
    if pe is not None and not pd.isna(pe) and pe < DIVIDEND_BUY_MIN_PE:
        return False
    waive_spike = (
        year_range_position is not None
        and not pd.isna(year_range_position)
        and year_range_position <= DIVIDEND_YIELD_SPIKE_WAIVE_RANGE_PCT
    )
    if (
        not waive_spike
        and div_yield_spike is not None
        and not pd.isna(div_yield_spike)
        and div_yield_spike > DIVIDEND_BUY_MAX_YIELD_SPIKE
    ):
        return False
    return True


def is_buy_signal_row(row, index_code):
    """基于估值面板行判断是否买入（与回测/报告共用）。"""
    from sell_trailing import row_field

    return is_buy_signal(
        row_field(row, "spread"),
        row_field(row, "spread_percentile"),
        row_field(row, "pe_percentile"),
        index_code,
        pct_above_low=row_field(row, "pct_above_low"),
        pct_below_high=row_field(row, "pct_below_high"),
        year_range_position=row_field(row, "year_range_position"),
        pe=row_field(row, "pe"),
        div_yield_spike=row_field(row, "div_yield_spike"),
        pb_percentile=row_field(row, "pb_percentile"),
        pct_above_low_since_buy=row_field(row, "pct_above_low_since_buy"),
        chain_high_exempt=chain_high_exempt_active(
            {
                "close": row_field(row, "close"),
                "last_buy_chain_high": row_field(row, "last_buy_chain_high"),
            }
        ),
    )


def build_dividend_b_criteria(
    index_code, spread_pct, pe_pct, pb_pct, pct_below_high, *, include_fail_reason=True
):
    """红利 B 闸四条条件的唯一构造源：当日面板与逐日回测快照必须共用。"""
    from config import format_dividend_gate_pct
    from signal_format import make_criterion, pct_text

    gate = describe_dividend_b_gate(index_code)

    def _valid(v):
        return v is not None and not pd.isna(v)

    reasons = (
        ("股债利差分位低于闸门下限", "PE分位高于闸门上限",
         "PB分位高于闸门上限", "距252日高点回撤不足")
        if include_fail_reason else (None, None, None, None)
    )
    return [
        make_criterion(
            None,
            _valid(spread_pct) and float(spread_pct) >= gate["spread_floor"],
            (
                f"{pct_text(spread_pct)}（需≥{gate['spread_floor']:.0f}%）"
                if _valid(spread_pct) else "—（NaN 不触发）"
            ),
            reasons[0],
            applicable=_valid(spread_pct),
            indicator_id="spread_pct",
        ),
        make_criterion(
            None,
            _valid(pe_pct) and float(pe_pct) <= gate["pe_ceil"],
            (
                f"{pct_text(pe_pct)}（需≤{gate['pe_ceil']:.0f}%）"
                if _valid(pe_pct) else "—（NaN 不触发）"
            ),
            reasons[1],
            applicable=_valid(pe_pct),
            indicator_id="pe_pct",
        ),
        make_criterion(
            None,
            _valid(pb_pct) and float(pb_pct) <= gate["pb_ceil"],
            (
                f"{pct_text(pb_pct)}（需≤{gate['pb_ceil']:.0f}%）"
                if _valid(pb_pct) else "—（NaN 不触发）"
            ),
            reasons[2],
            applicable=_valid(pb_pct),
            indicator_id="pb_pct",
        ),
        make_criterion(
            None,
            _valid(pct_below_high) and float(pct_below_high) >= gate["pct_below_high_floor"],
            (
                f"{float(pct_below_high):.1%}（需≥{format_dividend_gate_pct(gate['pct_below_high_floor'])}）"
                if _valid(pct_below_high) else "—（NaN 停投）"
            ),
            reasons[3],
            applicable=_valid(pct_below_high),
            indicator_id="dd_intraday_252",
        ),
    ]


def evaluate_buy_signal(index_code, pe, dividend_yield, bond_yield, bond_history=None):
    """评估当前是否满足买入条件（与回测共用滚动分位及历史面板末行）。"""
    from data_cache import run_memo

    # pe/股息入参仅作兼容；实际指标来自历史面板末行，按指数代码记忆即可
    return run_memo(
        f"dividend_eval:{index_code}",
        lambda: _evaluate_buy_signal_uncached(
            index_code, pe, dividend_yield, bond_yield, bond_history
        ),
    )


def _evaluate_buy_signal_uncached(
    index_code, pe, dividend_yield, bond_yield, bond_history=None
):
    """评估买入条件（无进程内记忆）。"""
    if bond_history is None:
        bond_history = get_gov_bond_yield_history()

    panel = build_signal_history(index_code, bond_history=bond_history)
    if panel is None or panel.empty:
        return {
            "pe": None,
            "dividend_yield": None,
            "index_date": None,
            "spread": None,
            "spread_percentile": None,
            "pe_percentile": None,
            "pb": None,
            "pb_percentile": None,
            "is_buy": False,
            "panel": None,
        }

    from price_position import attach_since_buy_low_column

    panel = attach_since_buy_low_column(
        panel,
        lambda r: is_buy_signal_row(r, index_code),
        index_code=index_code,
    )
    latest = panel.iloc[-1]
    history_meta = panel_history_meta(panel)
    spread = latest["spread"]
    spread_percentile = latest["spread_percentile"]
    pe_percentile = latest["pe_percentile"]
    pb = latest.get("pb")
    pb_percentile = latest.get("pb_percentile")
    pct_above_low = latest.get("pct_above_low")

    spread_10y_pct = latest.get("spread_10y_percentile")
    spread_10y_min = latest.get("spread_10y_min")
    spread_10y_max = latest.get("spread_10y_max")
    spread_10y_sample = latest.get("spread_10y_sample_days")

    return {
        "pe": float(latest["pe"]),
        "dividend_yield": float(latest["dividend_yield"]),
        "index_date": latest["date"],
        "spread": spread,
        "spread_percentile": spread_percentile,
        "pe_percentile": pe_percentile,
        "pb": (
            float(pb) if pb is not None and not pd.isna(pb) else None
        ),
        "pb_percentile": (
            float(pb_percentile)
            if pb_percentile is not None and not pd.isna(pb_percentile)
            else None
        ),
        "spread_10y_percentile": (
            float(spread_10y_pct)
            if spread_10y_pct is not None and not pd.isna(spread_10y_pct)
            else None
        ),
        "spread_10y_min": (
            float(spread_10y_min)
            if spread_10y_min is not None and not pd.isna(spread_10y_min)
            else None
        ),
        "spread_10y_max": (
            float(spread_10y_max)
            if spread_10y_max is not None and not pd.isna(spread_10y_max)
            else None
        ),
        "spread_10y_sample_days": (
            int(spread_10y_sample)
            if spread_10y_sample is not None and not pd.isna(spread_10y_sample)
            else None
        ),
        "pct_above_low": (
            float(pct_above_low) if pct_above_low is not None and not pd.isna(pct_above_low) else None
        ),
        "pct_above_low_since_buy": (
            float(latest["pct_above_low_since_buy"])
            if pd.notna(latest.get("pct_above_low_since_buy"))
            else None
        ),
        "pct_below_high": (
            float(latest["pct_below_high"])
            if pd.notna(latest.get("pct_below_high"))
            else None
        ),
        "year_range_position": (
            float(latest["year_range_position"])
            if pd.notna(latest.get("year_range_position"))
            else None
        ),
        "div_yield_spike": (
            float(latest["div_yield_spike"])
            if pd.notna(latest.get("div_yield_spike"))
            else None
        ),
        "is_buy": is_buy_signal_row(latest, index_code),
        "panel": panel,
        **history_meta,
        **row_price_position_fields(latest),
    }


def collect_index_results(indices, bond_history, bond_yield):
    """拉取指定指数列表的行情。"""
    from signal_format import log_fetch_start

    index_results = []
    for index in indices:
        log_fetch_start(index["name"], index["code"])
        pe, dividend_yield, index_date = get_index_data(index["code"])
        index_results.append(
            {
                "code": index["code"],
                "name": index["name"],
                "pe": pe,
                "dividend_yield": dividend_yield,
                "index_date": index_date,
            }
        )
    return index_results
