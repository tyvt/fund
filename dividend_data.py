"""红利指数数据拉取与信号历史构建。"""

from datetime import date

import pandas as pd

from danjuan_data import align_dividend_pb
from config import (
    BUY_RANGE_LOOKBACK_DAYS,
    DIVIDEND_PB_PERCENTILE_MIN_DAYS,
    DIVIDEND_PB_PERCENTILE_WINDOW,
    DIVIDEND_SIGNAL_HISTORY_START,
    describe_dividend_b_gate,
    get_dividend_signal_config,
)
from market_data import (
    attach_bond_yield,
    get_gov_bond_yield_history,
    get_index_perf_history,
    read_indicator_history,
    rolling_percentile_series,
)
from price_position import (
    attach_pct_above_low,
    attach_pct_below_high,
    attach_year_range_position,
    chain_high_exempt_active,
    row_price_position_fields,
)
from signal_format import panel_history_meta


def get_index_data(index_code):
    """获取最新 PE 与数据日期。"""
    indicator = read_indicator_history(index_code)
    if indicator is None or indicator.empty:
        return None, None
    latest = indicator.iloc[-1]
    return float(latest["pe"]), latest["date"]


def build_signal_history(
    index_code, start_date=None, end_date=None, bond_history=None
):
    """构建含 PE、PB、国债收益率及滚动分位的历史序列。"""
    if start_date is None:
        from index_meta import get_index_base_date

        start_date = get_index_base_date(index_code) or DIVIDEND_SIGNAL_HISTORY_START
    if end_date is None:
        end_date = date.today().strftime("%Y%m%d")
    if bond_history is None:
        bond_history = get_gov_bond_yield_history()

    perf = get_index_perf_history(index_code, start_date, end_date)
    if perf is None or perf.empty:
        return None

    panel = perf.sort_values("date").reset_index(drop=True)
    panel = attach_bond_yield(panel, bond_history)
    panel["pb"] = align_dividend_pb(index_code, panel["date"]).to_numpy(dtype=float)

    # PE 派生链统一走 perf(peg) 单源，避免与官方 P/E1 口径混用产生假极值。
    panel["pe"] = pd.to_numeric(panel["rolling_pe"], errors="coerce")
    panel = panel.dropna(subset=["pe", "bond_yield"])

    panel["pb_percentile"] = rolling_percentile_series(
        panel["pb"],
        DIVIDEND_PB_PERCENTILE_WINDOW,
        DIVIDEND_PB_PERCENTILE_MIN_DAYS,
    )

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
    panel = attach_total_return_close(panel, index_code)
    return panel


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
    index_code,
    pct_below_high=None,
    pb_percentile=None,
    chain_high_exempt=False,
):
    """买入条件须全部满足：PB分位(日频) ≤ 上限，且近252日回撤 ≥ 下限。

    仅对 B 闸白名单（H30269）生效：pb_percentile>上限（默认 60）或
    pct_below_high<回撤下限（默认 10%；可用 env 覆盖）停投；
    PB 分位 NaN 不触发，价格回撤 NaN 停投（与消融回测口径一致）。
    """
    if chain_high_exempt:
        return True
    gate = describe_dividend_b_gate(index_code)
    if gate["mode"] != "B":
        return False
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
    return not (pb_stop or price_stop)


def is_buy_signal_row(row, index_code):
    """基于估值面板行判断是否买入（与回测/报告共用）。"""
    from sell_trailing import row_field

    return is_buy_signal(
        index_code,
        pct_below_high=row_field(row, "pct_below_high"),
        pb_percentile=row_field(row, "pb_percentile"),
        chain_high_exempt=chain_high_exempt_active(
            {
                "close": row_field(row, "close"),
                "last_buy_chain_high": row_field(row, "last_buy_chain_high"),
            }
        ),
    )


def build_dividend_b_criteria(
    index_code, pb_pct, pct_below_high, *, include_fail_reason=True
):
    """红利 B 闸两条条件的唯一构造源：当日面板与逐日回测快照必须共用。"""
    from config import format_dividend_gate_pct
    from signal_format import make_criterion, pct_text

    gate = describe_dividend_b_gate(index_code)
    if gate["mode"] != "B":
        return []

    def _valid(v):
        return v is not None and not pd.isna(v)

    reasons = (
        ("PB分位高于闸门上限", "距252日高点回撤不足")
        if include_fail_reason else (None, None)
    )
    return [
        make_criterion(
            None,
            _valid(pb_pct) and float(pb_pct) <= gate["pb_ceil"],
            (
                f"{pct_text(pb_pct)}（需≤{gate['pb_ceil']:.0f}%）"
                if _valid(pb_pct) else "—（NaN 不触发）"
            ),
            reasons[0],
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
            reasons[1],
            applicable=_valid(pct_below_high),
            indicator_id="dd_intraday_252",
        ),
    ]


def evaluate_buy_signal(index_code, pe, bond_yield, bond_history=None):
    """评估当前是否满足买入条件（与回测共用滚动分位及历史面板末行）。"""
    from data_cache import run_memo

    # pe/国债入参仅作兼容；实际指标来自历史面板末行，按指数代码记忆即可
    return run_memo(
        f"dividend_eval:{index_code}",
        lambda: _evaluate_buy_signal_uncached(
            index_code, pe, bond_yield, bond_history
        ),
    )


def _evaluate_buy_signal_uncached(
    index_code, pe, bond_yield, bond_history=None
):
    """评估买入条件（无进程内记忆）。"""
    if bond_history is None:
        bond_history = get_gov_bond_yield_history()

    panel = build_signal_history(index_code, bond_history=bond_history)
    if panel is None or panel.empty:
        return {
            "pe": None,
            "index_date": None,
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
    pb = latest.get("pb")
    pb_percentile = latest.get("pb_percentile")
    pct_above_low = latest.get("pct_above_low")

    return {
        "pe": float(latest["pe"]),
        "index_date": latest["date"],
        "pb": (
            float(pb) if pb is not None and not pd.isna(pb) else None
        ),
        "pb_percentile": (
            float(pb_percentile)
            if pb_percentile is not None and not pd.isna(pb_percentile)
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
        pe, index_date = get_index_data(index["code"])
        index_results.append(
            {
                "code": index["code"],
                "name": index["name"],
                "pe": pe,
                "index_date": index_date,
            }
        )
    return index_results
