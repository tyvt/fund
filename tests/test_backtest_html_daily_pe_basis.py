"""当日建议内联 basis 动态周频闸门校验单测。"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import backtest_html
from export_advice_sqlite import _config_payload


def _block(basis):
    payload = {"config": _config_payload(), "basis": basis}
    return (
        "window.__ADVICE_INLINE__="
        + json.dumps(payload, ensure_ascii=False)
        + ";</script>"
    )


def test_000688_weekly_valuation_not_required_in_basis():
    """000688 周频/日频估值分位闸均关闭时，basis 无需含 PE/PB 分位判据。"""
    basis = {"000688": {"conditions": [{"name": "绝对PE(日频)"}]}}
    assert backtest_html._advice_block_is_fresh(_block(basis), {"000688"}) is True
    basis["000688"]["conditions"] = [{"name": "PB分位(周频)"}]
    assert backtest_html._advice_block_is_fresh(_block(basis), {"000688"}) is True


def test_399006_weekly_pb_gate_still_required():
    """399006 周频 PB 闸门仍启用（PE 周频闸关闭），basis 缺 PB分位(周频) 即判过期。"""
    basis = {"399006": {"conditions": [{"name": "自身PE分位(日频)"}]}}
    assert backtest_html._advice_block_is_fresh(_block(basis), {"399006"}) is False
    basis["399006"]["conditions"].append({"name": "PB分位(周频)"})
    assert backtest_html._advice_block_is_fresh(_block(basis), {"399006"}) is True
