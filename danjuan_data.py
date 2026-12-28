"""蛋卷周频估值与非中证指数日频价格数据。

数据源（公开、无需 Key）：
- 蛋卷指数估值历史：``GET https://danjuanfunds.com/djapi/index_eva/{pe|pb}_history/{code}?day=all``
  返回 ``data.index_eva_{kind}_growths``（周频 ``[{kind, ts}]``，ts 为毫秒时间戳）。
- 蛋卷估值详情：``GET https://danjuanfunds.com/djapi/index_eva/detail/{code}``
  提供当日 ``pe/pb/yeild/roe/pe_percentile/pb_percentile``；``yeild`` 为小数（0.013 = 1.3%）。
- 价格：深证100 取国证指数（akshare ``index_hist_cni``）；东方财富 push2his 作为可选备源。

口径说明：
- 现有宽基 ``dividend_yield`` / ``bond_yield`` / ``spread`` 单位为百分数（2.5 = 2.5%）。
  蛋卷未提供股息率历史，用当日 ``yeild * 100 * pe`` 作为派息率（百分数）代理，
  再除以历史 PE 还原股息率历史；此为近似，且假设派息率在样本期相对稳定。
- 无风险利率沿用中国 10 年期国债（与现有宽基同源）。
- 周频估值按交易日前向对齐（backward merge_asof，容忍上限 14 天），不使用未来数据。
"""

from __future__ import annotations

import time
from datetime import date

import numpy as np
import pandas as pd
import requests

from config import HEADERS
from data_cache import (
    cache_path,
    is_fresh_today,
    load_dataframe,
    offline_mode_enabled,
    save_dataframe,
)
from market_data import asof_datetime, attach_bond_yield, get_gov_bond_yield_history

DANJUAN_BASE_URL = "https://danjuanfunds.com/djapi/index_eva"
DANJUAN_HEADERS = {**HEADERS, "Referer": "https://danjuanfunds.com/"}

# code -> (蛋卷代码, 显示名, 价格源标识)
DANJUAN_INDEX_SPECS = {
    "399330": ("SZ399330", "深证100", "cni"),
}
DANJUAN_CODES = frozenset(DANJUAN_INDEX_SPECS)

# 红利指数真实 PB 历史（蛋卷公开接口，周频）
DIVIDEND_PB_CODES = {
    "H30269": "CSIH30269",
}

# 宽基指数 PB 历史（蛋卷公开接口，周频；仅 000852 由此替代乐咕月频 PB）
CN_BROAD_WEEKLY_PB_CODES = {
    "000852": "SH000852",
}

MAX_VALUATION_STALE_DAYS = 14
_REQUEST_TIMEOUT = 20


DANJUAN_CODE_ALIASES = {"SZ399330": "399330"}


def is_danjuan_index(index_code) -> bool:
    code = str(index_code).strip().upper()
    return code in DANJUAN_CODES or code in DANJUAN_CODE_ALIASES


def _danjuan_code(index_code) -> str:
    code = str(index_code).strip().upper()
    code = DANJUAN_CODE_ALIASES.get(code, code)
    if code not in DANJUAN_INDEX_SPECS:
        raise ValueError(f"未知蛋卷估值指数代码: {index_code}")
    return DANJUAN_INDEX_SPECS[code][0]


def _fetch_json(url, *, params=None, retries=2):
    last_exc = None
    for attempt in range(retries + 1):
        try:
            resp = requests.get(
                url, params=params, headers=DANJUAN_HEADERS, timeout=_REQUEST_TIMEOUT
            )
            resp.raise_for_status()
            payload = resp.json()
            if isinstance(payload, dict) and payload.get("result_code") not in (None, 0, 200):
                raise RuntimeError(
                    f"蛋卷接口返回错误 {payload.get('result_code')}: {payload.get('message')}"
                )
            return payload
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if attempt < retries:
                time.sleep(0.5 * (attempt + 1))
    raise RuntimeError(f"蛋卷请求失败 {url}: {last_exc}")


def _load_cached(path, parse_dates=None):
    frame = load_dataframe(path, parse_dates=parse_dates or ["date"])
    if frame is not None and not frame.empty:
        return frame
    if offline_mode_enabled():
        from data_cache import _raise_missing_offline_cache

        _raise_missing_offline_cache("danjuan", path.stem, path)
    return None


def _fetch_eva_history(dj_code, kind, path, *, force=False) -> pd.DataFrame:
    """拉取并缓存蛋卷周频估值历史；返回 ``[date, kind]``。"""
    if kind not in ("pe", "pb"):
        raise ValueError(f"不支持的估值类型: {kind}")
    cached = None if force else _load_cached(path)
    if cached is not None and not cached.empty:
        return cached.sort_values("date").reset_index(drop=True)
    if offline_mode_enabled():
        from data_cache import _raise_missing_offline_cache

        _raise_missing_offline_cache("danjuan", path.stem, path)

    payload = _fetch_json(f"{DANJUAN_BASE_URL}/{kind}_history/{dj_code}", params={"day": "all"})
    rows = ((payload.get("data") or {}).get(f"index_eva_{kind}_growths")) or []
    frame = pd.DataFrame(rows)
    if frame.empty or kind not in frame.columns or "ts" not in frame.columns:
        raise RuntimeError(f"蛋卷 {dj_code} {kind} 历史为空")
    frame["date"] = (
        pd.to_datetime(frame["ts"], unit="ms", utc=True)
        .dt.tz_localize(None)
        .dt.normalize()
    )
    frame[kind] = pd.to_numeric(frame[kind], errors="coerce")
    frame = frame[["date", kind]].dropna().drop_duplicates("date").sort_values("date")

    if cached is not None and not cached.empty:
        frame = (
            pd.concat([cached[["date", kind]], frame], ignore_index=True)
            .dropna()
            .drop_duplicates("date", keep="last")
            .sort_values("date")
            .reset_index(drop=True)
        )
    save_dataframe(path, frame)
    return frame


def fetch_danjuan_history(index_code, kind, *, force=False) -> pd.DataFrame:
    """拉取并缓存周频 PE/PB 历史；返回 ``[date, kind]``。"""
    dj_code = _danjuan_code(index_code)
    return _fetch_eva_history(dj_code, kind, cache_path(f"danjuan_{dj_code}_{kind}.csv"), force=force)


# 双创指数周频 PE/PB 估值代码；刻意不放进 DANJUAN_INDEX_SPECS，
# 以免 is_danjuan_index() 改变 399006/000688 既有日频估值与价格路由。
DANJUAN_WEEKLY_VALUATION_CODES = {
    "399006": "SZ399006",
    "000688": "SH000688",
}
WEEKLY_PERCENTILE_WINDOW = 252  # 约 5 年周点
WEEKLY_PERCENTILE_MIN_PERIODS = 52  # 至少 1 年周点后才出分位


def fetch_danjuan_weekly_valuation(index_code, kind, *, force=False) -> pd.DataFrame:
    """拉取并缓存双创指数的蛋卷周频 PE/PB 历史；返回 ``[date, kind]``。"""
    code = str(index_code).strip().upper()
    dj_code = DANJUAN_WEEKLY_VALUATION_CODES.get(code)
    if dj_code is None:
        raise ValueError(f"未知双创周频估值指数代码: {index_code}")
    return _fetch_eva_history(
        dj_code, kind, cache_path(f"danjuan_{dj_code}_{kind}.csv"), force=force
    )


def attach_weekly_valuation_percentiles(
    panel,
    index_code,
    *,
    window=WEEKLY_PERCENTILE_WINDOW,
    min_periods=WEEKLY_PERCENTILE_MIN_PERIODS,
    max_stale_days=MAX_VALUATION_STALE_DAYS,
):
    """把蛋卷周频 PE/PB 历史分位按 asof 前向对齐到日频面板。

    新增列 ``weekly_pe_pct`` / ``weekly_pb_pct``（0-100）；仅用估值发布日及之前数据，
    容忍上限 ``max_stale_days`` 天，覆盖期之前留 NaN。接口失败直接抛出，不静默跳过。
    """
    if panel is None or panel.empty:
        return panel
    from market_data import rolling_percentile_series

    out = panel.copy()
    date_col = out["date_dt"] if "date_dt" in out.columns else out["date"]
    base = pd.to_datetime(date_col)
    weekly_cols = {}
    for kind, col in (("pe", "weekly_pe_pct"), ("pb", "weekly_pb_pct")):
        hist = fetch_danjuan_weekly_valuation(index_code, kind)
        hist = hist.sort_values("date").drop_duplicates("date", keep="last")
        pct = rolling_percentile_series(hist[kind], window, min_periods=min_periods)
        weekly_cols[col] = pd.Series(
            pct, index=pd.to_datetime(hist["date"])
        ).dropna().sort_index()
    weekly = pd.DataFrame(weekly_cols)
    if weekly.empty:
        out["weekly_pe_pct"] = np.nan
        out["weekly_pb_pct"] = np.nan
        return out
    base_pos = pd.DataFrame(
        {"_pos": np.arange(len(out)), "_date_dt": base.to_numpy()}
    ).sort_values("_date_dt")
    right = weekly.copy()
    right["_date_dt"] = right.index
    merged = pd.merge_asof(
        base_pos,
        right.sort_values("_date_dt"),
        on="_date_dt",
        direction="backward",
        tolerance=pd.Timedelta(days=max_stale_days),
    ).sort_values("_pos")
    for col in ("weekly_pe_pct", "weekly_pb_pct"):
        out[col] = merged[col].to_numpy(dtype=float)
    return out


def _dividend_pb_code(index_code) -> str:
    code = str(index_code).strip().upper()
    if code not in DIVIDEND_PB_CODES:
        raise ValueError(f"未知红利 PB 指数代码: {index_code}")
    return DIVIDEND_PB_CODES[code]


def _cn_broad_pb_code(index_code) -> str:
    code = str(index_code).strip().upper()
    if code not in CN_BROAD_WEEKLY_PB_CODES:
        raise ValueError(f"未知宽基周频 PB 指数代码: {index_code}")
    return CN_BROAD_WEEKLY_PB_CODES[code]


def fetch_dividend_pb_history(index_code, *, force=False) -> pd.DataFrame:
    """拉取并缓存红利指数周频 PB 历史（蛋卷）；返回 ``[date, pb]``。"""
    dj_code = _dividend_pb_code(index_code)
    return _fetch_eva_history(dj_code, "pb", cache_path(f"danjuan_{dj_code}_pb.csv"), force=force)


def fetch_cn_broad_pb_history(index_code, *, force=False) -> pd.DataFrame:
    """拉取并缓存宽基指数周频 PB 历史（蛋卷）；返回 ``[date, pb]``。"""
    dj_code = _cn_broad_pb_code(index_code)
    return _fetch_eva_history(dj_code, "pb", cache_path(f"danjuan_{dj_code}_pb.csv"), force=force)


def _fetch_eva_detail(dj_code, path, *, force=False) -> dict:
    """拉取并缓存蛋卷当日估值详情。"""
    cached = None if force else _load_cached(path)
    if cached is not None and not cached.empty and is_fresh_today(path):
        return cached.iloc[-1].to_dict()
    if offline_mode_enabled():
        if cached is not None and not cached.empty:
            return cached.iloc[-1].to_dict()
        from data_cache import _raise_missing_offline_cache

        _raise_missing_offline_cache("danjuan", path.stem, path)

    payload = _fetch_json(f"{DANJUAN_BASE_URL}/detail/{dj_code}")
    data = payload.get("data") or {}
    if not data.get("pe"):
        raise RuntimeError(f"蛋卷 {dj_code} 估值详情为空")
    ts = pd.to_numeric(data.get("ts"), errors="coerce")
    if pd.notna(ts) and ts > 1e11:
        detail_date = pd.to_datetime(ts, unit="ms", utc=True).date()
    else:
        detail_date = date.today()
    fields = {
        "date": pd.Timestamp(detail_date),
        "pe": pd.to_numeric(data.get("pe"), errors="coerce"),
        "pb": pd.to_numeric(data.get("pb"), errors="coerce"),
        "roe": pd.to_numeric(data.get("roe"), errors="coerce"),
        "yeild": pd.to_numeric(data.get("yeild"), errors="coerce"),
        "pe_percentile": pd.to_numeric(data.get("pe_percentile"), errors="coerce"),
        "pb_percentile": pd.to_numeric(data.get("pb_percentile"), errors="coerce"),
    }
    frame = pd.DataFrame([fields])
    save_dataframe(path, frame)
    return frame.iloc[0].to_dict()


def fetch_danjuan_detail(index_code, *, force=False) -> dict:
    """拉取并缓存蛋卷当日估值详情（399330）。"""
    dj_code = _danjuan_code(index_code)
    return _fetch_eva_detail(dj_code, cache_path(f"danjuan_{dj_code}_detail.csv"), force=force)


def fetch_dividend_pb_detail(index_code, *, force=False) -> dict:
    """拉取并缓存红利指数当日估值详情（蛋卷）。"""
    dj_code = _dividend_pb_code(index_code)
    return _fetch_eva_detail(dj_code, cache_path(f"danjuan_{dj_code}_detail.csv"), force=force)


def fetch_cn_broad_pb_detail(index_code, *, force=False) -> dict:
    """拉取并缓存宽基指数当日估值详情（蛋卷）。"""
    dj_code = _cn_broad_pb_code(index_code)
    return _fetch_eva_detail(dj_code, cache_path(f"danjuan_{dj_code}_detail.csv"), force=force)


def _align_weekly_pb(history, dates) -> pd.Series:
    """按交易日前向对齐周频 PB（14 天容忍，不使用未来数据）。"""
    result = pd.Series(float("nan"), index=range(len(dates)), name="pb", dtype="float64")
    if history is None or history.empty or len(dates) == 0:
        return result
    target = pd.DataFrame(
        {
            "date_dt": asof_datetime(pd.Series(dates).reset_index(drop=True)),
            "_pos": np.arange(len(dates)),
        }
    )
    val = history[["date", "pb"]].copy()
    val["date_dt"] = asof_datetime(val["date"])
    val["_asof_dt"] = val["date_dt"]
    val = val.sort_values("date_dt")
    merged = pd.merge_asof(
        target.sort_values("date_dt"),
        val[["date_dt", "_asof_dt", "pb"]],
        on="date_dt",
        direction="backward",
        tolerance=pd.Timedelta(days=MAX_VALUATION_STALE_DAYS),
    )
    stale_days = (merged["date_dt"] - merged["_asof_dt"]).dt.days
    pb = pd.to_numeric(merged["pb"], errors="coerce").where(
        stale_days <= MAX_VALUATION_STALE_DAYS
    )
    ordered = pd.Series(
        pb.to_numpy(dtype=float), index=merged["_pos"].to_numpy()
    ).sort_index()
    result.iloc[:] = ordered.to_numpy(dtype=float)
    return result


def align_dividend_pb(index_code, dates, *, force=False) -> pd.Series:
    """按交易日前向对齐蛋卷周频 PB（14 天容忍，不使用未来数据）。

    返回与 ``dates`` 等长的 ``pb`` Series；非红利两指数直接返回全 NaN，
    不触发网络请求。
    """
    result = pd.Series(float("nan"), index=range(len(dates)), name="pb", dtype="float64")
    if index_code not in DIVIDEND_PB_CODES or len(dates) == 0:
        return result
    return _align_weekly_pb(fetch_dividend_pb_history(index_code, force=force), dates)


def align_cn_broad_pb(index_code, dates, *, force=False) -> pd.Series:
    """按交易日前向对齐宽基周频 PB（14 天容忍，不使用未来数据）。

    仅 ``CN_BROAD_WEEKLY_PB_CODES`` 中的指数取数；其余返回全 NaN，不触发网络请求。
    """
    result = pd.Series(float("nan"), index=range(len(dates)), name="pb", dtype="float64")
    if index_code not in CN_BROAD_WEEKLY_PB_CODES or len(dates) == 0:
        return result
    return _align_weekly_pb(fetch_cn_broad_pb_history(index_code, force=force), dates)


def _fetch_price_online(index_code) -> pd.DataFrame:
    dj_code = _danjuan_code(index_code)
    source = DANJUAN_INDEX_SPECS[DANJUAN_CODE_ALIASES.get(dj_code, dj_code)][2]
    import akshare as ak

    if source == "cni":
        raw = ak.index_hist_cni(
            symbol="399330",
            start_date="20150101",
            end_date=date.today().strftime("%Y%m%d"),
        )
        raw = raw.rename(columns={"日期": "date", "收盘价": "close"})
    else:
        raise ValueError(f"未知价格源: {source}")
    if raw is None or raw.empty:
        raise RuntimeError(f"{dj_code} 价格数据为空")
    out = pd.DataFrame(
        {
            "date": pd.to_datetime(raw["date"], errors="coerce").dt.normalize(),
            "close": pd.to_numeric(raw["close"], errors="coerce"),
        }
    )
    return out.dropna().drop_duplicates("date").sort_values("date").reset_index(drop=True)


def fetch_danjuan_price_history(index_code, *, force=False) -> pd.DataFrame:
    """拉取并缓存日频价格（深证100 国证）。"""
    dj_code = _danjuan_code(index_code)
    internal = DANJUAN_CODE_ALIASES.get(dj_code, dj_code)
    path = cache_path(f"danjuan_{dj_code}_price.csv")
    cached = None if force else _load_cached(path)
    if cached is not None and not cached.empty and is_fresh_today(path):
        return cached[["date", "close"]].sort_values("date").reset_index(drop=True)
    if offline_mode_enabled():
        if cached is not None and not cached.empty:
            return cached[["date", "close"]].sort_values("date").reset_index(drop=True)
        from data_cache import _raise_missing_offline_cache

        _raise_missing_offline_cache("danjuan", path.stem, path)

    fresh = _fetch_price_online(internal)
    if cached is not None and not cached.empty:
        fresh = (
            pd.concat([cached[["date", "close"]], fresh], ignore_index=True)
            .dropna()
            .drop_duplicates("date", keep="last")
            .sort_values("date")
            .reset_index(drop=True)
        )
    save_dataframe(path, fresh)
    return fresh


def build_danjuan_valuation_history(
    index_code, start_date=None, end_date=None, bond_history=None
):
    """构建与 ``build_cn_broad_valuation_history`` 同 schema 的日频估值面板。

    返回列含 ``date / close / pe / pb / dividend_yield / bond_yield / spread``。
    周频估值向后对齐最近交易日，超过 ``MAX_VALUATION_STALE_DAYS`` 的交易日丢弃。
    """
    dj_code = _danjuan_code(index_code)
    if start_date is None:
        from index_meta import get_index_base_date

        start_date = get_index_base_date(index_code) or "20150101"
    if end_date is None:
        end_date = date.today().strftime("%Y%m%d")
    if bond_history is None:
        bond_history = get_gov_bond_yield_history()

    prices = fetch_danjuan_price_history(dj_code)
    if prices is None or prices.empty:
        return None
    panel = prices[
        (pd.to_datetime(prices["date"]) >= pd.Timestamp(start_date))
        & (pd.to_datetime(prices["date"]) <= pd.Timestamp(end_date))
    ].sort_values("date").reset_index(drop=True)
    if panel.empty:
        return None
    panel = attach_bond_yield(panel, bond_history)

    valuation = None
    for kind in ("pe", "pb"):
        try:
            series = fetch_danjuan_history(dj_code, kind)
        except Exception:  # noqa: BLE001
            series = None
        if series is None or series.empty:
            continue
        series = series.rename(columns={kind: f"val_{kind}", "date": "val_date"})
        valuation = (
            series if valuation is None else valuation.merge(series, on="val_date", how="outer")
        )
    if valuation is None or valuation.empty:
        return None
    valuation = valuation.sort_values("val_date").reset_index(drop=True)

    panel["_date_dt"] = asof_datetime(panel["date"])
    valuation["_date_dt"] = asof_datetime(valuation["val_date"])
    valuation["_val_asof_dt"] = asof_datetime(valuation["val_date"])
    panel = pd.merge_asof(
        panel.sort_values("_date_dt"),
        valuation[["_date_dt", "_val_asof_dt", "val_pe", "val_pb"]].sort_values("_date_dt"),
        on="_date_dt",
        direction="backward",
        tolerance=pd.Timedelta(days=MAX_VALUATION_STALE_DAYS),
    )
    stale_days = (panel["_date_dt"] - panel["_val_asof_dt"]).dt.days
    # merge_asof(tolerance) 保证只用发布日之后的估值；再次显式剔除超出容忍窗口的行（无前视偏差）。
    panel = panel[panel["val_pe"].notna() & (stale_days <= MAX_VALUATION_STALE_DAYS)]

    panel["pe"] = pd.to_numeric(panel["val_pe"], errors="coerce")
    panel["pb"] = pd.to_numeric(panel.get("val_pb"), errors="coerce")
    panel.loc[panel["pe"] <= 0, "pe"] = float("nan")
    panel.loc[panel["pb"] <= 0, "pb"] = float("nan")

    detail = fetch_danjuan_detail(dj_code)
    yeild = pd.to_numeric(detail.get("yeild"), errors="coerce")
    detail_pe = pd.to_numeric(detail.get("pe"), errors="coerce")
    if pd.isna(yeild) or pd.isna(detail_pe) or detail_pe <= 0:
        raise RuntimeError(f"蛋卷 {dj_code} 详情缺少有效 yeild/pe，无法估算股息率")
    # yeild 为小数，pe 为倍数；派息率（百分数） = yeild * 100 * pe，
    # 与 dividend_data.calibrate_dividend_ratio 的单位口径一致。
    payout_pct = float(yeild) * 100.0 * float(detail_pe)
    panel["dividend_yield"] = payout_pct / panel["pe"]
    panel["spread"] = panel["dividend_yield"] - panel["bond_yield"]
    panel = panel.dropna(subset=["pe", "dividend_yield", "bond_yield", "spread"])

    drop_cols = [c for c in (
        "_date_dt", "_val_asof_dt", "val_date", "val_pe", "val_pb"
    ) if c in panel.columns]
    if drop_cols:
        panel = panel.drop(columns=drop_cols)
    panel = panel.sort_values("date").reset_index(drop=True)

    # 估值起点仍按 start_date 截断；MA200 斜率仅用更早的真实收盘价预热，避免早期误禁买。
    from config.cn_broad import get_cn_broad_signal_config
    from price_position import attach_ma_trend_with_warmup

    cfg = get_cn_broad_signal_config(index_code)
    return attach_ma_trend_with_warmup(
        panel,
        prices,
        ma_days=cfg["buy_trend_ma_days"],
        slope_lookback=cfg["buy_trend_slope_lookback_days"],
    )


def sync_danjuan(force: bool = False, failures: list[str] | None = None) -> list[str]:
    """同步蛋卷估值/详情/价格缓存，供 sync_data_cache 调用。"""
    from sync_data_cache import _FAILED, _record_empty, _sync_step

    failures = failures if failures is not None else []
    lines = []
    for code, (dj_code, name, _source) in DANJUAN_INDEX_SPECS.items():
        for kind in ("pe", "pb"):
            label = f"{name} {kind.upper()}历史"
            value = _sync_step(
                label, lambda code=code, kind=kind: fetch_danjuan_history(code, kind, force=force), failures
            )
            _record_empty(label, value, failures)
        label = f"{name} 估值详情"
        value = _sync_step(label, lambda code=code: fetch_danjuan_detail(code, force=force), failures)
        _record_empty(label, value, failures)
        label = f"{name} 价格"
        value = _sync_step(
            label, lambda code=code: fetch_danjuan_price_history(code, force=force), failures
        )
        _record_empty(label, value, failures)
        panel = _sync_step(
            f"{name} 估值面板",
            lambda code=code: build_danjuan_valuation_history(code),
            failures,
        )
        n = len(panel) if panel is not _FAILED and panel is not None and hasattr(panel, "__len__") else 0
        lines.append(f"  {name} ({dj_code}): 面板 {n} 行")
    return lines


def sync_dividend_pb(force: bool = False, failures: list[str] | None = None) -> list[str]:
    """同步红利指数蛋卷 PB 历史与详情缓存，供 sync_data_cache 调用。"""
    from sync_data_cache import _FAILED, _record_empty, _sync_step

    failures = failures if failures is not None else []
    lines = []
    for code, dj_code in DIVIDEND_PB_CODES.items():
        label = f"{code} PB历史"
        value = _sync_step(
            label, lambda code=code: fetch_dividend_pb_history(code, force=force), failures
        )
        _record_empty(label, value, failures)
        label = f"{code} 估值详情"
        value = _sync_step(
            label, lambda code=code: fetch_dividend_pb_detail(code, force=force), failures
        )
        _record_empty(label, value, failures)
        n = len(value) if value is not _FAILED and hasattr(value, "__len__") else 0
        lines.append(f"  {code} ({dj_code}): PB {n} 行")
    return lines


def sync_cn_broad_pb(force: bool = False, failures: list[str] | None = None) -> list[str]:
    """同步宽基蛋卷周频 PB 历史与详情缓存，供 sync_data_cache 调用。"""
    from sync_data_cache import _FAILED, _record_empty, _sync_step

    failures = failures if failures is not None else []
    lines = []
    for code, dj_code in CN_BROAD_WEEKLY_PB_CODES.items():
        label = f"{code} PB历史"
        value = _sync_step(
            label, lambda code=code: fetch_cn_broad_pb_history(code, force=force), failures
        )
        _record_empty(label, value, failures)
        label = f"{code} 估值详情"
        value = _sync_step(
            label, lambda code=code: fetch_cn_broad_pb_detail(code, force=force), failures
        )
        _record_empty(label, value, failures)
        n = len(value) if value is not _FAILED and hasattr(value, "__len__") else 0
        lines.append(f"  {code} ({dj_code}): PB {n} 行")
    return lines
