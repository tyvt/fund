"""面板/导出 cfg 与 describe_* 闸门单一真源一致。"""

from config import describe_dividend_b_gate, get_cn_broad_signal_config
from export_advice_sqlite import _config_payload


DIVIDEND_CODES = ("H30269", "000922", "930955")


def test_config_payload_dividend_gates_match_describe():
    cfg = _config_payload()["dividend"]
    for code in DIVIDEND_CODES:
        gate = describe_dividend_b_gate(code)
        assert gate["mode"] == "B"
        row = cfg[code]
        assert row["spread_floor"] == gate["spread_floor"]
        assert row["pe_ceil"] == gate["pe_ceil"]
        assert row["pct_below_high_floor"] == gate["pct_below_high_floor"]


def test_h30269_pe_ceil_60():
    assert describe_dividend_b_gate("H30269")["pe_ceil"] == 60.0
    assert describe_dividend_b_gate("H30269")["spread_floor"] == 30.0
    assert describe_dividend_b_gate("H30269")["pct_below_high_floor"] == 0.126


def test_dividend_spread_floor_unified_30():
    for code in DIVIDEND_CODES:
        assert describe_dividend_b_gate(code)["spread_floor"] == 30.0


def test_cn_broad_configs_export_numeric():
    cfg = _config_payload()["cn_broad"]
    for code in ("000688", "399330"):
        assert code in cfg
        py_cfg = get_cn_broad_signal_config(code)
        for key, val in cfg[code].items():
            if key == "addon_ladder":
                continue
            assert py_cfg.get(key) == val
