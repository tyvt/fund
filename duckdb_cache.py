"""CSV 缓存键与 DuckDB 统一时序模型的映射；供 data_cache 双写/回读。"""

from __future__ import annotations

import re
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import pandas as pd

from config import MARKET_DUCKDB_PATH, US_DATA_CACHE_DIR
from duckdb_store import (
    ensure_schema,
    load_cn_index_indicator,
    load_kv_snapshot,
    load_wide_frame,
    upsert_cn_index_indicator,
    upsert_kv_snapshot,
    upsert_wide_frame,
    update_sync_meta,
)

_ENABLED = True
_DUCKDB_READY: bool | None = None


def ensure_duckdb_cache_ready(*, verbose: bool = False) -> bool:
    """检测 DuckDB 是否可用；不可用时禁用双写/回读，静默走 CSV。"""
    global _ENABLED, _DUCKDB_READY
    if _DUCKDB_READY is not None:
        return _DUCKDB_READY
    if not MARKET_DUCKDB_PATH.exists():
        _ENABLED = False
        _DUCKDB_READY = False
        return False
    try:
        from duckdb_store import get_connection

        conn = get_connection(read_only=True)
        conn.execute("SELECT 1")
        conn.close()
        _DUCKDB_READY = True
        return True
    except Exception as exc:
        _ENABLED = False
        _DUCKDB_READY = False
        if verbose:
            print(f"  DuckDB 不可用，回退 CSV 缓存: {exc}")
        return False


@contextmanager
def _read_connection():
    from duckdb_store import get_connection

    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def _write_connection():
    ensure_schema()
    from duckdb_store import get_connection

    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()


def _parse_index_perf_key(key: str) -> str | None:
    m = re.fullmatch(r"index_perf_(.+)", key)
    return m.group(1) if m else None


def _parse_indicator_key(key: str) -> str | None:
    m = re.fullmatch(r"indicator_(.+)", key)
    return m.group(1) if m else None


_DANJUAN_KEY_RE = re.compile(r"^danjuan_([A-Z0-9]+)_(pe|pb|price|detail)\.csv$")


def _parse_danjuan_key(key: str) -> tuple[str, str] | None:
    """解析根目录 danjuan_<代码>_<字段>.csv 缓存键。"""
    m = _DANJUAN_KEY_RE.fullmatch(key)
    return (m.group(1), m.group(2)) if m else None


def cache_dataset_key(key: str, *, subdir: str = "", us: bool = False) -> str:
    """sync_meta 中缓存新鲜度记录的 dataset 键。"""
    if us:
        return f"cache:us:{key}"
    return f"cache:{subdir}:{key}" if subdir else f"cache:{key}"


def cache_synced_today(key: str, *, subdir: str = "", us: bool = False) -> bool:
    """按 sync_meta.last_sync_at 判断该缓存是否今日同步。"""
    if not _ENABLED or not MARKET_DUCKDB_PATH.exists():
        return False
    try:
        with _read_connection() as conn:
            row = conn.execute(
                "SELECT last_sync_at FROM sync_meta WHERE dataset = ?",
                [cache_dataset_key(key, subdir=subdir, us=us)],
            ).fetchone()
        if not row or row[0] is None:
            return False
        synced = row[0]
        return (
            synced.date() if isinstance(synced, datetime) else pd.Timestamp(synced).date()
        ) == datetime.now().date()
    except Exception:
        return False


def _mark_cache_synced(
    conn,
    key: str,
    *,
    subdir: str = "",
    us: bool = False,
    source: str = "cache",
    row_count: int | None = None,
    last_sync_at: datetime | None = None,
) -> None:
    update_sync_meta(
        conn,
        cache_dataset_key(key, subdir=subdir, us=us),
        source=source,
        row_count=row_count,
        last_sync_at=last_sync_at,
    )


def _text_snapshot_key(key: str, *, subdir: str = "", us: bool = False) -> str:
    return f"text:{'us' if us else subdir or 'root'}:{key}"


def sync_text_to_duckdb(
    key: str,
    text: str,
    *,
    subdir: str = "",
    us: bool = False,
    last_sync_at: datetime | None = None,
) -> None:
    if not _ENABLED:
        return
    try:
        with _write_connection() as conn:
            upsert_kv_snapshot(conn, _text_snapshot_key(key, subdir=subdir, us=us), {"text": text})
            _mark_cache_synced(
                conn,
                key,
                subdir=subdir,
                us=us,
                source="text",
                last_sync_at=last_sync_at,
            )
    except Exception as exc:
        print(f"  DuckDB 文本写入跳过 ({key}): {exc}")


def load_text_from_duckdb(key: str, *, subdir: str = "", us: bool = False) -> str | None:
    if not _ENABLED or not MARKET_DUCKDB_PATH.exists():
        return None
    try:
        with _read_connection() as conn:
            payload = load_kv_snapshot(conn, _text_snapshot_key(key, subdir=subdir, us=us))
        if isinstance(payload, dict) and isinstance(payload.get("text"), str):
            return payload["text"]
    except Exception:
        return None
    return None


_CN_PERF_FIELDS = {
    "close": "close",
    "rolling_pe": "rolling_pe",
    "trading_value": "trading_value",
    "open": "open",
    "high": "high",
    "low": "low",
    "changePct": "change_pct",
    "tradingVol": "trading_vol",
}

_CYB_MAPPINGS: dict[str, tuple[str, str, dict[str, str]]] = {
    "cyb_dividend": (
        "cyb_board",
        "399006",
        {"dividend_yield": "dividend_yield"},
    ),
    "cyb_price": (
        "cyb_index",
        "399006",
        {"open": "open", "high": "high", "low": "low", "close": "close", "volume": "volume"},
    ),
}

_US_PRICE_FILES = {
    "ndx_price_akshare.csv": ("ndx", "akshare"),
    "spx_price_akshare.csv": ("spx", "akshare"),
}

_FRED_FILES = {
    "fred_NASDAQ100.csv": "NASDAQ100",
    "fred_SP500.csv": "SP500",
    "fred_DGS10.csv": "DGS10",
}


def infer_cache_params(path: Path) -> tuple[str, str, bool]:
    """从缓存路径推断 (key, subdir, us)。"""
    name = path.stem if path.suffix else path.name
    parent = path.parent.name
    if parent == "us":
        return name, "us", True
    if parent in ("cn", "cyb"):
        return name, parent, False
    return name, "", False


def sync_dataframe_to_duckdb(
    key: str,
    frame: pd.DataFrame,
    *,
    subdir: str = "",
    us: bool = False,
    last_sync_at: datetime | None = None,
) -> None:
    if not _ENABLED or frame is None or frame.empty:
        return
    try:
        with _write_connection() as conn:
            written = False
            if subdir == "cn":
                if key == "bond_yield_history":
                    upsert_wide_frame(
                        conn,
                        frame,
                        domain="cn_bond_yield",
                        entity_key="cn",
                        fields={"bond_yield": "bond_yield"},
                        source="eastmoney",
                    )
                    written = True
                code = _parse_index_perf_key(key)
                if code:
                    upsert_wide_frame(
                        conn,
                        frame,
                        domain="cn_index_perf",
                        entity_key=code,
                        fields=_CN_PERF_FIELDS,
                        source="csindex_api",
                    )
                    written = True
                code = _parse_indicator_key(key)
                if code:
                    upsert_cn_index_indicator(conn, frame, code)
                    written = True

            if subdir == "cyb" and key in _CYB_MAPPINGS:
                domain, entity, fields = _CYB_MAPPINGS[key]
                upsert_wide_frame(
                    conn,
                    frame,
                    domain=domain,
                    entity_key=entity,
                    fields=fields,
                    source="akshare",
                )
                written = True

            dj = _parse_danjuan_key(key) if not subdir and not us else None
            if dj:
                code, kind = dj
                if kind == "detail":
                    row = frame.iloc[-1].to_dict()
                    row["date"] = str(row["date"])[:10]
                    upsert_kv_snapshot(conn, f"danjuan:{code}:detail", row)
                else:
                    upsert_wide_frame(
                        conn,
                        frame,
                        domain="danjuan",
                        entity_key=code,
                        fields={"close": "close"} if kind == "price" else {kind: kind},
                        source="danjuan",
                        frequency="daily" if kind == "price" else "weekly",
                    )
                written = True

            if us or subdir == "us":
                name = key if key.endswith(".csv") else f"{key}.csv"
                if name in _US_PRICE_FILES:
                    index_key, source = _US_PRICE_FILES[name]
                    _upsert_us_canonical(
                        conn,
                        frame,
                        domain="us_price",
                        entity_key=index_key,
                        field="close",
                        overwrite=(source == "akshare"),
                        source="akshare+fred",
                    )
                    written = True
                if name in _FRED_FILES:
                    series = _FRED_FILES[name]
                    value_col = "value" if "value" in frame.columns else [
                        c for c in frame.columns if c not in ("date", "observation_date")
                    ][0]
                    date_col = "date" if "date" in frame.columns else "observation_date"
                    if series == "DGS10":
                        tmp = frame.rename(columns={date_col: "date", value_col: "us10y"})
                        tmp["us10y"] = pd.to_numeric(tmp["us10y"], errors="coerce") / 100
                        _upsert_us_canonical(
                            conn,
                            tmp,
                            domain="us10y",
                            entity_key="us",
                            field="us10y",
                            overwrite=True,
                            source="fred+akshare",
                        )
                    else:
                        tmp = frame.rename(columns={date_col: "date", value_col: "close"})
                        index_key = {"NASDAQ100": "ndx", "SP500": "spx"}[series]
                        _upsert_us_canonical(
                            conn,
                            tmp,
                            domain="us_price",
                            entity_key=index_key,
                            field="close",
                            overwrite=False,
                            source="akshare+fred",
                        )
                    written = True
                if name == "us10y_akshare.csv":
                    _upsert_us_canonical(
                        conn,
                        frame,
                        domain="us10y",
                        entity_key="us",
                        field="us10y",
                        overwrite=False,
                        source="fred+akshare",
                    )
                    written = True
            if written:
                _mark_cache_synced(
                    conn,
                    key,
                    subdir=subdir,
                    us=us,
                    source="duckdb",
                    row_count=len(frame),
                    last_sync_at=last_sync_at,
                )
    except Exception as exc:
        print(f"  DuckDB 写入跳过 ({key}): {exc}")


def _upsert_us_canonical(
    conn,
    frame: pd.DataFrame,
    *,
    domain: str,
    entity_key: str,
    field: str,
    overwrite: bool,
    source: str,
) -> None:
    """把 US 多源数据合并写入唯一规范序列；overwrite 决定同日冲突谁优先。"""
    incoming = frame[["date", field]].copy()
    incoming["date"] = pd.to_datetime(incoming["date"], errors="coerce")
    incoming[field] = pd.to_numeric(incoming[field], errors="coerce")
    incoming = incoming.dropna(subset=["date", field]).sort_values("date")
    existing = load_wide_frame(conn, domain=domain, entity_key=entity_key, fields=[field])
    if existing is not None and not existing.empty:
        if overwrite:
            old_dates = set(existing["date"]) - set(incoming["date"])
            merged = pd.concat(
                [existing[existing["date"].isin(old_dates)], incoming],
                ignore_index=True,
            )
        else:
            new_dates = set(incoming["date"]) - set(existing["date"])
            merged = pd.concat(
                [existing, incoming[incoming["date"].isin(new_dates)]],
                ignore_index=True,
            )
    else:
        merged = incoming
    upsert_wide_frame(
        conn,
        merged,
        domain=domain,
        entity_key=entity_key,
        fields={field: field},
        source=source,
    )


def load_dataframe_from_duckdb(
    key: str,
    *,
    subdir: str = "",
    us: bool = False,
) -> pd.DataFrame | None:
    if not _ENABLED or not MARKET_DUCKDB_PATH.exists():
        return None
    try:
        with _read_connection() as conn:
            if subdir == "cn":
                if key == "bond_yield_history":
                    return load_wide_frame(
                        conn,
                        domain="cn_bond_yield",
                        entity_key="cn",
                        fields=["bond_yield"],
                    )
                code = _parse_index_perf_key(key)
                if code:
                    return load_wide_frame(
                        conn,
                        domain="cn_index_perf",
                        entity_key=code,
                        fields=list(_CN_PERF_FIELDS.values()),
                    )
                code = _parse_indicator_key(key)
                if code:
                    return load_cn_index_indicator(conn, code)

            if subdir == "cyb" and key in _CYB_MAPPINGS:
                domain, entity, fields = _CYB_MAPPINGS[key]
                return load_wide_frame(
                    conn,
                    domain=domain,
                    entity_key=entity,
                    fields=list(fields.values()),
                )

            dj = _parse_danjuan_key(key) if not subdir and not us else None
            if dj:
                code, kind = dj
                if kind == "detail":
                    payload = load_kv_snapshot(conn, f"danjuan:{code}:detail")
                    return pd.DataFrame([payload]) if isinstance(payload, dict) else None
                return load_wide_frame(
                    conn,
                    domain="danjuan",
                    entity_key=code,
                    fields=["close" if kind == "price" else kind],
                )

            if us or subdir == "us":
                name = key if key.endswith(".csv") else f"{key}.csv"
                if name in _US_PRICE_FILES:
                    index_key, _ = _US_PRICE_FILES[name]
                    return load_wide_frame(
                        conn,
                        domain="us_price",
                        entity_key=index_key,
                        fields=["close"],
                    )
                if name == "us10y_akshare.csv" or name == "fred_DGS10.csv":
                    return load_wide_frame(
                        conn,
                        domain="us10y",
                        entity_key="us",
                        fields=["us10y"],
                    )
                if name in _FRED_FILES:
                    series = _FRED_FILES[name]
                    if series == "DGS10":
                        return None
                    index_key = {"NASDAQ100": "ndx", "SP500": "spx"}[series]
                    df = load_wide_frame(
                        conn,
                        domain="us_price",
                        entity_key=index_key,
                        fields=["close"],
                    )
                    if df is None:
                        return None
                    return df.rename(columns={"close": series.lower()})
    except Exception as exc:
        print(f"  DuckDB 读取回退 CSV ({key}): {exc}")
    return None


def sync_json_to_duckdb(
    key: str,
    payload,
    *,
    subdir: str = "",
    us: bool = False,
    last_sync_at: datetime | None = None,
) -> None:
    if not _ENABLED or payload is None:
        return
    try:
        with _write_connection() as conn:
            snapshot_key = f"{'us' if us else subdir or 'root'}:{key}"
            upsert_kv_snapshot(conn, snapshot_key, payload)
            _mark_cache_synced(
                conn,
                key,
                subdir=subdir,
                us=us,
                source="json",
                last_sync_at=last_sync_at,
            )
    except Exception as exc:
        print(f"  DuckDB JSON 写入跳过 ({key}): {exc}")


def load_json_from_duckdb(key: str, *, subdir: str = "", us: bool = False):
    if not _ENABLED or not MARKET_DUCKDB_PATH.exists():
        return None
    try:
        with _read_connection() as conn:
            snapshot_key = f"{'us' if us else subdir or 'root'}:{key}"
            return load_kv_snapshot(conn, snapshot_key)
    except Exception:
        return None


def import_csv_tree(
    cache_root: Path | None = None,
    *,
    last_sync_at: datetime | None = None,
) -> list[str]:
    """一次性把 cache/cn、cache/cyb、cache/us 导入 DuckDB。"""
    from config import DATA_CACHE_DIR

    root = cache_root or DATA_CACHE_DIR
    lines: list[str] = []
    mappings = [
        (root / "cn", False),
        (root / "cyb", False),
        (root / "us", True),
    ]
    for folder, us in mappings:
        if not folder.exists():
            continue
        for path in sorted(folder.glob("*.csv")):
            if us and path.stem.startswith("fred_"):
                text = path.read_text(encoding="utf-8")
                sync_text_to_duckdb(
                    path.stem,
                    text,
                    us=True,
                    last_sync_at=last_sync_at or datetime.fromtimestamp(path.stat().st_mtime),
                )
                lines.append(f"  us/{path.name}: 文本已导入")
                continue
            key = path.stem
            try:
                df = pd.read_csv(path)
                sync_dataframe_to_duckdb(
                    key,
                    df,
                    subdir=folder.name,
                    us=us,
                    last_sync_at=last_sync_at or datetime.fromtimestamp(path.stat().st_mtime),
                )
                lines.append(f"  {path.name}: {len(df)} 行")
            except Exception as exc:
                lines.append(f"  {path.name}: 失败 {exc}")
        for path in sorted(folder.glob("*.json")):
            try:
                payload = path.read_text(encoding="utf-8")
                import json

                sync_json_to_duckdb(
                    path.stem,
                    json.loads(payload),
                    subdir=folder.name,
                    us=us,
                    last_sync_at=last_sync_at or datetime.fromtimestamp(path.stat().st_mtime),
                )
                lines.append(f"  {path.name}: JSON 已导入")
            except Exception as exc:
                lines.append(f"  {path.name}: JSON 失败 {exc}")

    for path in sorted(root.glob("*.csv")):
        key = path.stem
        if not _parse_danjuan_key(key) and not key.startswith("danjuan_"):
            continue
        try:
            df = pd.read_csv(path)
            sync_dataframe_to_duckdb(
                key,
                df,
                last_sync_at=last_sync_at or datetime.fromtimestamp(path.stat().st_mtime),
            )
            lines.append(f"  {path.name}: {len(df)} 行")
        except Exception as exc:
            lines.append(f"  {path.name}: 失败 {exc}")

    if US_DATA_CACHE_DIR.exists() and US_DATA_CACHE_DIR != root / "us":
        for path in sorted(US_DATA_CACHE_DIR.glob("*")):
            if path.suffix not in (".csv", ".json"):
                continue
            try:
                if path.suffix == ".csv":
                    df = pd.read_csv(path)
                    sync_dataframe_to_duckdb(
                        path.name,
                        df,
                        us=True,
                        last_sync_at=last_sync_at or datetime.fromtimestamp(path.stat().st_mtime),
                    )
                    lines.append(f"  us/{path.name}: {len(df)} 行")
                else:
                    import json

                    sync_json_to_duckdb(
                        path.stem,
                        json.loads(path.read_text(encoding="utf-8")),
                        us=True,
                        last_sync_at=last_sync_at or datetime.fromtimestamp(path.stat().st_mtime),
                    )
                    lines.append(f"  us/{path.name}: JSON 已导入")
            except Exception as exc:
                lines.append(f"  us/{path.name}: 失败 {exc}")
    return lines
