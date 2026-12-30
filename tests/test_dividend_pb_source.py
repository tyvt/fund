"""红利指数真实 PB 源与 930955/000922 移除回归单测。"""

import pandas as pd
import pytest

from config import INDICES, DIVIDEND_B_GATE_INDEX_CODES, describe_dividend_b_gate
from danjuan_data import DIVIDEND_PB_CODES, align_dividend_pb, fetch_dividend_pb_detail, fetch_dividend_pb_history
from data_cache import cache_path, load_dataframe


def test_930955_removed_from_configs():
    assert [item["code"] for item in INDICES] == ["H30269"]
    assert DIVIDEND_B_GATE_INDEX_CODES == ("H30269",)
    assert describe_dividend_b_gate("930955") == {"mode": "veto"}


@pytest.mark.parametrize("code", ("H30269",))
def test_dividend_pb_history_and_detail_consistent(code, monkeypatch):
    """周频 PB 缓存与当日详情原值一致，前向对齐无前视。"""
    monkeypatch.setenv("FUND_OFFLINE", "1")
    dj_code = DIVIDEND_PB_CODES[code]
    assert load_dataframe(cache_path(f"danjuan_{dj_code}_pb.csv")) is not None
    history = fetch_dividend_pb_history(code)
    detail = fetch_dividend_pb_detail(code)
    assert len(history) >= 500
    assert history["pb"].iloc[-1] == pytest.approx(detail["pb"])

    before = align_dividend_pb(code, ["2016-01-04", "2016-12-21"])
    assert before.isna().all()  # 首个 PB 发布日之前不得填充
    latest = align_dividend_pb(code, ["2026-12-23"])
    assert latest.iloc[0] == pytest.approx(detail["pb"])
