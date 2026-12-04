"""backtest_html 当日建议区块与刷新逻辑单测。"""

import calendar
import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone

import pytest

from backtest_html import (
    DAILY_ADVICE_END,
    DAILY_ADVICE_START,
    _advice_change_and_amount,
    _write_block,
    build_advice_by_code,
    render_backtest_html,
    render_daily_advice_block,
)


def test_build_advice_by_code_parses_realtime():
    section = {
        "code": "399006",
        "name": "创业板指",
        "signal_short": "买入",
        "text": "\n实时 2,292.20 -1.20% 093000",
    }
    by = build_advice_by_code([section])
    assert "399006" in by
    assert by["399006"]["signal"] == "买入"
    assert by["399006"]["tencentSymbol"] == "sz399006"
    assert by["399006"]["amount"] == 56


def test_advice_amount_and_multiplier():
    up = _advice_change_and_amount({"text": "实时 1,221.19 +0.62% 20261117"})
    down = _advice_change_and_amount({"text": "实时 2,292.20 -1.20% 20261117"})
    missing = _advice_change_and_amount({"text": "无实时数据"})
    assert round(up[1], 2) == 0.94 and up[2] == 47
    assert round(down[1], 2) == 1.12 and down[2] == 56
    assert missing[1] == 1.0 and missing[2] == 50


def _html(with_advice=True, twice=False):
    block = render_daily_advice_block()
    advice = (block + block) if twice else (block if with_advice else "")
    return (
        "<!DOCTYPE html><html><body>"
        f"{advice}"
        '<div id="chart"></div><script>const ALL_DATA = {{"000688": {{}}}};</script>'
        "</body></html>"
    )


def test_render_block_has_unique_markers():
    block = render_daily_advice_block()
    assert block.count(DAILY_ADVICE_START) == 1
    assert block.count(DAILY_ADVICE_END) == 1
    assert 'id="daily-advice"' in block


def test_write_block_replace_marker(tmp_path):
    path = tmp_path / "a.html"
    original = _html()
    path.write_text(original, encoding="utf-8")
    new_block = render_daily_advice_block([{"code": "000688", "name": "科创50", "signal_short": "买入", "text": "买入文本"}])
    _write_block(path, new_block, strict=False, original=original)
    out = path.read_text(encoding="utf-8")
    assert out.count(DAILY_ADVICE_START) == 1
    assert "科创50" in out
    assert "const ALL_DATA" in out


def test_write_block_insert_when_missing(tmp_path):
    path = tmp_path / "b.html"
    original = _html(with_advice=False)
    path.write_text(original, encoding="utf-8")
    new_block = render_daily_advice_block()
    _write_block(path, new_block, strict=False, original=original)
    out = path.read_text(encoding="utf-8")
    assert out.index(DAILY_ADVICE_START) < out.index('<div id="chart"></div>')
    assert "const ALL_DATA" in out


def test_write_block_abort_on_duplicate_markers(tmp_path):
    path = tmp_path / "c.html"
    original = _html(twice=True)
    path.write_text(original, encoding="utf-8")
    try:
        _write_block(path, render_daily_advice_block(), strict=False, original=original)
    except RuntimeError:
        pass
    else:
        raise AssertionError("多标记应抛错中止")
    assert path.read_text(encoding="utf-8") == original


def test_nested_content_preserved(tmp_path):
    path = tmp_path / "d.html"
    original = _html()
    path.write_text(original, encoding="utf-8")
    nested = render_daily_advice_block([{"code": "X", "name": "带嵌套", "signal_short": "观望", "text": "<section>nested</section>"}])
    _write_block(path, nested, strict=False, original=original)
    out = path.read_text(encoding="utf-8")
    assert "带嵌套" in out
    assert "const ALL_DATA" in out


def _rendered_html():
    """渲染一份含最小 table 与 advice section 的 HTML（不落盘）。"""
    sections = [{
        "code": "000300", "name": "沪深300", "signal_short": "观望",
        "text": "实时 4,000.00 +0.10% 100000", "tencentSymbol": "sh000300",
    }]
    return render_backtest_html(
        "test", [{"code": "000300", "name": "沪深300", "table": None}],
        daily_sections=sections,
    )


def test_refresh_interval_and_label():
    html = _rendered_html()
    assert "setInterval(liveRefresh, 5000)" in html
    assert "setInterval(liveRefresh, 60000)" not in html
    assert "交易时段每 5s 刷新行情" in html
    assert "约 60s 刷新行情" not in html
    assert "isRefreshing" in html
    assert "isTradingTime" in html


def _extract_is_trading_time(html):
    m = re.search(r"function isTradingTime\(now\) \{.*?\n    \}", html, re.S)
    assert m, "未找到 isTradingTime 函数"
    return m.group(0)


def _utc_ms(y, mo, d, h, mi):
    return calendar.timegm(datetime(y, mo, d, h, mi, tzinfo=timezone.utc).timetuple()) * 1000


@pytest.mark.skipif(shutil.which("node") is None, reason="node 不可用")
def test_is_trading_time_boundaries(tmp_path):
    html = _rendered_html()
    fn = _extract_is_trading_time(html)
    # (label, UTC 时刻, 期望)：北京时间 = UTC+8；周一至周五 9:30-11:30 / 13:00-15:00
    cases = [
        ("周一 09:29 开盘前", _utc_ms(2026, 12, 7, 1, 29), False),
        ("周一 09:30 开盘", _utc_ms(2026, 12, 7, 1, 30), True),
        ("周一 11:30 上午收盘", _utc_ms(2026, 12, 7, 3, 30), True),
        ("周一 11:31 午休", _utc_ms(2026, 12, 7, 3, 31), False),
        ("周一 12:59 午休", _utc_ms(2026, 12, 7, 4, 59), False),
        ("周一 13:00 下午开盘", _utc_ms(2026, 12, 7, 5, 0), True),
        ("周一 15:00 收盘", _utc_ms(2026, 12, 7, 7, 0), True),
        ("周一 15:01 收盘后", _utc_ms(2026, 12, 7, 7, 1), False),
        ("周六 10:00", _utc_ms(2026, 12, 5, 2, 0), False),
        ("周日 10:00", _utc_ms(2026, 12, 6, 2, 0), False),
    ]
    js = (
        "const RealDate = Date;\n"
        + fn + "\n"
        + "const cases = " + json.dumps([
            {"label": c[0], "ms": c[1], "expect": c[2]} for c in cases
        ]) + ";\n"
        + "for (const c of cases) {\n"
        + "  const got = isTradingTime(new RealDate(c.ms));\n"
        + "  if (got !== c.expect) { console.error(c.label + ' got ' + got + ' want ' + c.expect); process.exit(1); }\n"
        + "}\n"
        + "console.log('OK');\n"
    )
    script = tmp_path / "check.js"
    script.write_text(js, encoding="utf-8")
    env = os.environ.copy()
    env["TZ"] = "Asia/Shanghai"
    proc = subprocess.run(
        [shutil.which("node"), str(script)],
        capture_output=True, text=True, timeout=30, env=env,
    )
    assert proc.returncode == 0, proc.stderr
    assert "OK" in proc.stdout


def _extract_parse_tencent_line(html):
    m = re.search(r"function parseTencentLine\(text\) \{.*?\n    \}", html, re.S)
    assert m, "未找到 parseTencentLine 函数"
    return m.group(0)


def _tencent_quote_text(ts):
    fields = [""] * 31
    fields[1] = "沪深300"
    fields[3] = "4000.00"
    fields[4] = "3996.00"
    fields[30] = ts
    return 'v_sh000300="' + "~".join(fields) + '"'


@pytest.mark.skipif(shutil.which("node") is None, reason="node 不可用")
def test_parse_tencent_line_time_format(tmp_path):
    fn = _extract_parse_tencent_line(_rendered_html())
    cases = [
        {"text": _tencent_quote_text("20261204135236"), "expect": "2026-12-04 13:52:36"},
        {"text": _tencent_quote_text(""), "expect": ""},
        {"text": _tencent_quote_text("093000"), "expect": "093000"},
        {"text": _tencent_quote_text("20261204135236000"), "expect": "20261204135236000"},
        {"text": _tencent_quote_text("abcd12efghijkl"), "expect": "abcd12efghijkl"},
    ]
    js = (
        fn + "\n"
        + "const cases = " + json.dumps(cases) + ";\n"
        + "for (const c of cases) {\n"
        + "  const p = parseTencentLine(c.text);\n"
        + "  if (!p) { console.error('parse failed: ' + c.text); process.exit(1); }\n"
        + "  if (p.time !== c.expect) { console.error('got ' + p.time + ' want ' + c.expect); process.exit(1); }\n"
        + "}\n"
        + "console.log('OK');\n"
    )
    script = tmp_path / "check_time.js"
    script.write_text(js, encoding="utf-8")
    proc = subprocess.run(
        [shutil.which("node"), str(script)],
        capture_output=True, text=True, timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert "OK" in proc.stdout


def test_advice_card_merges_status_line():
    """观望/卖出/数据不全等非买入信号不显示金额行；单行含信号与理由。"""
    html = _rendered_html()
    assert "advice-status" in html
    assert "advice-badge" not in html
    assert "advice-amount" not in html
    assert "advice-reason" not in html
    assert "BUY_INTENT_SIGNALS" in html


@pytest.mark.skipif(shutil.which("node") is None, reason="node 不可用")
def test_advice_status_detail_by_signal(tmp_path):
    """买入类显示金额合并行，其余显示去重的理由，且观望不出现金额。"""
    html = _rendered_html()
    fn = _extract_status_detail(html)
    js = (
        "const BUY_AMOUNT_BASE = 50;\n"
        "const BUY_INTENT_SIGNALS = new Set(['买入', '强买入', '可买']);\n"
        "function escapeHtml(s) { return String(s); }\n"
        "function formatAmountLine(d) { return '基准 ' + BUY_AMOUNT_BASE + ' 元 × ' + d.mult.toFixed(2) + ' = <strong>' + d.amount + ' 元</strong>'; }\n"
        + fn + "\n"
        + "const cases = " + json.dumps([
            {"signal": "买入", "reason": "条件达标，可考虑分批买入", "mult": 0.99, "amount": 50, "want": "基准"},
            {"signal": "强买入", "reason": "多项条件强达标，可考虑分批买入", "mult": 0.9, "amount": 45, "want": "基准"},
            {"signal": "可买", "reason": "条件达标，可考虑分批买入", "mult": 0.95, "amount": 48, "want": "基准"},
            {"signal": "观望", "reason": "条件未完全达标，暂观望", "mult": 0.99, "amount": 50, "want": "条件未完全达标"},
            {"signal": "波段卖出", "reason": "按信号与仓位自行决策", "mult": 1, "amount": 50, "want": "按信号与仓位自行决策"},
        ]) + ";\n"
        + "for (const c of cases) {\n"
        + "  const got = statusDetail(c, c.signal);\n"
        + "  if (!got.includes(c.want)) { console.error('got ' + got + ' want ' + c.want); process.exit(1); }\n"
        + "  if (c.signal === '观望' && got.includes('基准')) { console.error('观望不应含金额'); process.exit(1); }\n"
        + "}\n"
        + "console.log('OK');\n"
    )
    script = tmp_path / "check_status.js"
    script.write_text(js, encoding="utf-8")
    proc = subprocess.run(
        [shutil.which("node"), str(script)],
        capture_output=True, text=True, timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert "OK" in proc.stdout


def _extract_status_detail(html):
    m = re.search(r"function statusDetail\(data, signal\) \{.*?\n    \}", html, re.S)
    assert m, "未找到 statusDetail 函数"
    return m.group(0)
