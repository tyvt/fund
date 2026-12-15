"""backtest_html 当日建议区块与刷新逻辑单测。"""

import calendar
import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone

import pandas as pd
import pytest

from backtest_html import (
    DAILY_ADVICE_END,
    DAILY_ADVICE_START,
    _advice_change_and_amount,
    _parse_conditions,
    _table_to_series,
    _write_block,
    build_advice_by_code,
    build_advice_by_date,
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


def test_build_advice_by_code_structured_criteria_keeps_price_pullback():
    """结构化 criteria 保留 B 闸「价格回撤」项，顶栏 signal 恒等 signal_short。"""
    section = {
        "code": "930955",
        "name": "中证红利低波动100",
        "signal_short": "观望",
        "text": "930955\n✓ 利差分位: 30%（需≥20%）\n✓ PE 分位: 25%（需≤40%）",
        "criteria": [
            {"name": "利差分位", "passed": True, "detail": "30%（需≥20%）", "applicable": True},
            {"name": "PE 分位", "passed": True, "detail": "25%（需≤40%）", "applicable": True},
            {"name": "价格回撤", "passed": False, "detail": "5.0%（需≥10%）", "applicable": True},
            {"name": "不适用项", "passed": False, "detail": "—", "applicable": False},
        ],
    }
    by = build_advice_by_code([section])
    card = by["930955"]
    assert card["signal"] == "观望"  # 顶栏恒用 Python 权威信号
    names = [c["name"] for c in card["conditions"]]
    assert "价格回撤" in names  # 文本被 strip 的项由结构化 criteria 补回
    assert "不适用项" not in names  # applicable=false 不当失败、不漏展示
    pullback = next(c for c in card["conditions"] if c["name"] == "价格回撤")
    assert pullback["passed"] is False


def test_build_advice_by_code_criteria_flattens_display_rows():
    """结构化 criteria 的 display_rows 展平为多条条件，与 append_signal_block 一致。"""
    section = {
        "code": "NDX",
        "name": "纳斯达克100",
        "signal_short": "买入",
        "text": "",
        "criteria": [{
            "name": "趋势熔断", "passed": True, "detail": "距高点 -8%", "applicable": True,
            "display_rows": [
                ("近252高点回撤", "-8%", True),
                ("收盘低于买入上限", "是", True),
            ],
        }],
    }
    names = [c["name"] for c in build_advice_by_code([section])["NDX"]["conditions"]]
    assert names == ["近252高点回撤", "收盘低于买入上限"]


def test_build_advice_by_code_criteria_fallback_to_text():
    """无结构化 criteria 时回退文本解析，保持旧行为。"""
    section = {
        "code": "399006",
        "name": "创业板指",
        "signal_short": "买入",
        "text": "✓ 距250日低点: 5%（需≥3%）",
    }
    card = build_advice_by_code([section])["399006"]
    assert [c["name"] for c in card["conditions"]] == ["距250日低点"]


def test_advice_engine_topbar_never_flips_signal():
    """前端 computeCard 顶栏恒用 base.signal，无升格/美股翻转（源码守卫）。"""
    import pathlib

    src = (pathlib.Path(__file__).resolve().parents[1] / "web" / "advice_engine.js").read_text(
        encoding="utf-8"
    )
    assert "staticAllPass" not in src  # 静态全绿升格已移除
    assert "code === 'NDX' || code === 'SPX'" not in src  # 美股趋势翻转已移除
    assert src.count("var signal = base.signal;") == 1
    assert "signal = trend.passed" not in src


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
        "code": "000688", "name": "科创50", "signal_short": "观望",
        "text": "实时 4,000.00 +0.10% 100000", "tencentSymbol": "sh000688",
    }]
    return render_backtest_html(
        "test", [{"code": "000688", "name": "科创50", "table": None}],
        daily_sections=sections,
    )


def test_refresh_interval_and_label():
    html = _rendered_html()
    assert "setInterval(liveRefresh, 5000)" in html
    assert "setInterval(liveRefresh, 60000)" not in html
    assert "交易时段每 5s 刷新行情" not in html
    assert "约 60s 刷新行情" not in html
    assert "自基准日指数买卖回测" not in html
    assert "固定基准金额" not in html
    assert "单次基准" not in html
    assert "<h2>当日买卖建议</h2>" not in html
    assert "isRefreshing" in html
    assert "isTradingTime" in html


def test_default_period_is_ytd():
    html = _rendered_html()
    # 默认区间为"当年"：下拉选中 ytd，all 不再带 selected
    assert "<option value=\"all\">全量</option>" in html
    assert "<option value=\"ytd\" selected>当年</option>" in html
    assert "const DEFAULT_PERIOD = 'ytd';" in html
    # 默认起始为当年 1/1（空数据兜底亦为当年 1/1）
    m = re.search(r"const DEFAULT_START = \"(\d{4}-01-01)\";", html)
    assert m, f"默认起始不是当年 1/1：{html[html.find('const DEFAULT_START'):html.find('const DEFAULT_START')+80]}"
    assert m.group(1).endswith("-01-01")


def test_holding_avg_cost_metric():
    html = _rendered_html()
    # result 初始化含 avgCost 字段，与折价率字段并列
    assert "avgCost: null, avgCostDiscountPct: null," in html
    # 计算并写入 result.avgCost，且与折价率共用同一 avgCost
    assert "result.avgCost = avgCost;" in html
    assert "const avgCost = totalBought / totalUnitsBought;" in html
    assert "result.avgCostDiscountPct = (marketAvg - avgCost) / marketAvg * 100;" in html
    # 指标区展示「持仓成本均价」，空值显示破折号
    assert "持仓成本均价 " in html
    assert "Math.round(stats.avgCost).toLocaleString('zh-CN') + ' 点' : '—'" in html


def test_capital_metrics():
    html = _rendered_html()
    # result 初始化含三项资金指标字段，除零/空序列保持 null
    assert "navMultiple: null, capitalUtilPct: null, maxFloatLoss: null," in html
    # 绝对收益净值 = 期末市值 ÷ 累计投入
    assert "result.navMultiple = (cash + units * lastClose) / totalBought;" in html
    # 资金使用率 = 平均持仓市值 ÷ 累计投入（持仓市值排除已兑现现金）
    assert "holdings.push(units * c);" in html
    assert "result.capitalUtilPct = holdSum / holdings.length / totalBought * 100;" in html
    # 最大浮亏 = 持仓期最大(成本 − 市值)，按真实买入金额；展示为负金额
    assert "const floatLoss = costBasis - units * c;" in html
    assert "if (floatLoss > maxFloatLoss) maxFloatLoss = floatLoss;" in html
    assert "result.maxFloatLoss = maxFloatLoss;" in html
    assert "parts.push('绝对收益净值 ' + formatRatio(stats.navMultiple));" in html
    assert "parts.push('资金使用率 ' + formatPct(stats.capitalUtilPct));" in html
    assert "Math.round(stats.maxFloatLoss).toLocaleString('zh-CN') + ' 元' : '—'" in html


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
    fields[1] = "科创50"
    fields[3] = "4000.00"
    fields[4] = "3996.00"
    fields[30] = ts
    return 'v_sh000688="' + "~".join(fields) + '"'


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


def test_advice_card_renders_conditions():
    """建议卡逐条渲染条件（✓/✗ + 名称 + 当前读数 + 信号徽标），旧金额/理由行已移除。"""
    html = _rendered_html()
    assert "advice-conditions" in html
    assert "cond-row" in html
    assert "cond-mark" in html
    assert "cond-name" in html
    assert "cond-detail" in html
    assert "advice-signal" in html
    assert "advice-status" not in html
    assert "advice-badge" not in html
    assert "advice-amount" not in html
    assert "advice-reason" not in html
    assert "BUY_INTENT_SIGNALS" not in html
    assert "statusDetail" not in html
    assert "formatAmountLine" not in html


def test_parse_conditions_from_text():
    """从 section 文本解析逐条判定：✓/✗ 名称: 当前读数（含阈值）。"""
    text = chr(10).join([
        "实时 2,292.20 -1.20% 093000",
        "✓ 股息-国债利差: 2.35%（需>0.50%）",
        "✗ PE 分位：85%（需<70%）",
        "噪声行不解析",
    ])
    conds = _parse_conditions(text)
    assert conds == [
        {"name": "股息-国债利差", "passed": True, "detail": "2.35%（需>0.50%）"},
        {"name": "PE 分位", "passed": False, "detail": "85%（需<70%）"},
    ]


def test_build_advice_by_code_has_conditions():
    """byCode 每条建议带 conditions 字段，供卡片逐条渲染。"""
    section = {
        "code": "000922", "name": "中证红利", "signal_short": "买入",
        "text": "✓ 股息-国债利差: 2.35%（需>0.50%）",
    }
    by = build_advice_by_code([section])
    assert by["000922"]["conditions"] == [
        {"name": "股息-国债利差", "passed": True, "detail": "2.35%（需>0.50%）"},
    ]


def _daily_frame(closes):
    """构造逐日表：closes 为收盘价列表，日期按自然日递增。"""
    from datetime import date, timedelta

    base = date(2020, 1, 1)
    return pd.DataFrame({
        "date": [(base + timedelta(days=i)).isoformat() for i in range(len(closes))],
        "close": closes,
        "buy": [""] * len(closes),
        "sell": [""] * len(closes),
    })


def test_table_to_series_ma200_values():
    """ma200 与 closes 等长；前 199 日为 None；第 200 项为前 200 日均值。"""
    closes = [float(i + 1) for i in range(205)]
    s = _table_to_series(_daily_frame(closes))
    assert len(s["ma200"]) == len(s["closes"]) == 205
    assert all(v is None for v in s["ma200"][:199])
    assert s["ma200"][199] == pytest.approx(sum(closes[:200]) / 200)
    # 第 200 日（下标 200）滚动窗口为 closes[1:201]
    assert s["ma200"][200] == pytest.approx(sum(closes[1:201]) / 200)


def test_table_to_series_ma200_short_and_empty():
    """不足 200 日时 ma200 全为 None；空表返回空 ma200。"""
    short = _table_to_series(_daily_frame([10.0, 11.0, 12.0]))
    assert short["ma200"] == [None, None, None]
    empty = _table_to_series(None)
    assert empty["ma200"] == []


def test_render_html_has_ma200_data_and_renderer():
    """生成 HTML 内联 ma200 数据，且 SelfChart 含均线绘制代码。"""
    frame = _daily_frame([float(i + 1) for i in range(210)])
    html = render_backtest_html(
        title="测试",
        daily_tables=[{"code": "000001", "name": "测试指数", "table": frame}],
    )
    assert '"ma200":' in html
    assert "ma200" in html  # render() 将 ma200 传入 setOption
    assert "MA200" in html  # 图例与 tooltip 文案
    assert "fa8c16" in html  # 均线颜色


def _legacy_hop1_render_html_advice_tooltip_hooks():
    """HTML 内联建议卡片 tooltip 链路：tipLines 回调 / getCurrentCard / buildAdviceTipLines。"""
    frame = _daily_frame([float(i + 1) for i in range(5)])
    html = render_backtest_html(
        title="测试",
        daily_tables=[{"code": "399006", "name": "创业板指", "table": frame}],
    )
    # render() 传入 tipLines 回调，按当前 code 取建议行
    assert "tipLines: function ()" in html
    assert "buildAdviceTipLines(code)" in html
    # buildAdviceTipLines 读 AdviceEngine.getCurrentCard()
    assert "function buildAdviceTipLines(code)" in html
    assert "AE.getCurrentCard" in html
    # 涨跌幅实时、条件逐行、仅双创追加建议倍数
    assert "涨跌幅" in html
    assert "c.passed ? '✓' : '✗'" in html
    assert "code === '399006' || code === '000688'" in html
    assert "建议倍数" in html
    # 多行渲染：pre-line + join('\n') + 越界收敛
    assert "white-space:pre-line" in html
    assert "tipLines.join('\\n')" in html

    # advice_engine.js 暴露 getCurrentCard，renderCard 保存 lastCard
    # 注：hop1 实时口径断言已作废，见下方 test_render_html_advice_tooltip_hooks_by_date
    assert "getCurrentCard" in html
    assert "state.lastCard = data || null" in html


def test_build_advice_by_date_per_day():
    """逐日快照：涨跌幅按 D 日算，倍投取当日回撤加码 detail，非双创无倍投，日期串为键。"""
    from backtest_html import build_chart_payload

    payload = build_chart_payload([
        {"code": "399006", "name": "创业板指", "table": _daily_frame([100.0, 110.0, 99.0])},
        {"code": "000001", "name": "上证指数", "table": _daily_frame([100.0, 110.0, 99.0])},
    ])
    inline = {"399006": {"conditions": []}, "000001": {"conditions": []}}
    out = build_advice_by_date(payload, inline)
    dates = payload["399006"]["dates"]
    # 首日无 D-1：涨跌幅 None；第二日 +10%；第三日 -10%
    assert out["399006"][dates[0]]["changePct"] is None
    assert out["399006"][dates[1]]["changePct"] == pytest.approx(0.10)
    assert out["399006"][dates[2]]["changePct"] == pytest.approx(-0.10)
    # 小数 mult 已整体移除：任何一天都不再有 mult 字段
    assert all("mult" not in out["399006"][d] for d in dates)
    assert all("mult" not in out["000001"][d] for d in dates)
    # 非双创无 addonMult 字段
    assert all("addonMult" not in out["000001"][d] for d in dates)
    assert set(out["399006"]) == set(dates)


def test_build_advice_by_date_addon_mult_from_detail():
    """双创倍投：仅从当日「回撤加码」detail 取整数倍数，>1 才落 addonMult；异常/缺失降级。"""
    from backtest_html import build_chart_payload

    frame = _daily_frame([100.0, 90.0, 80.0, 95.0])
    frame["cond_json"] = [
        json.dumps([{"name": "回撤加码", "passed": True,
                     "detail": "当前回撤 10%；>20%→2倍、>30%→3倍（严格大于）；当前 1倍"}]),
        json.dumps([{"name": "回撤加码", "passed": True,
                     "detail": "当前回撤 25%；>20%→2倍、>30%→3倍（严格大于）；当前 2倍"}]),
        json.dumps([{"name": "回撤加码", "passed": True,
                     "detail": "当前回撤 35%；>20%→2倍、>30%→3倍（严格大于）；当前 3倍"}]),
        json.dumps([{"name": "回撤加码", "passed": False, "detail": "无读数"}]),
    ]
    payload = build_chart_payload([{"code": "000688", "name": "科创50", "table": frame}])
    out = build_advice_by_date(payload, {})
    dates = payload["000688"]["dates"]
    assert "addonMult" not in out["000688"][dates[0]]  # 1倍不落字段
    assert out["000688"][dates[1]]["addonMult"] == 2.0
    assert out["000688"][dates[2]]["addonMult"] == 3.0
    assert "addonMult" not in out["000688"][dates[3]]  # detail 无读数降级


def test_build_advice_by_date_recompute_and_lookback():
    """回退口径：无逐日真实条件时，价格类条件按截至 D 的窗口滚动重算。"""
    from backtest_html import build_chart_payload

    closes = [100.0, 90.0, 80.0, 95.0]
    payload = build_chart_payload([
        {"code": "000001", "name": "上证指数", "table": _daily_frame(closes)}
    ])
    conds = [
        {"name": "近2日低点", "passed": False, "detail": "买入需≤90.00",
         "recompute": {"kind": "low", "lookback": 2, "low": 90.0}},
    ]
    out = build_advice_by_date(payload, {"000001": {"conditions": conds}})
    dates = payload["000001"]["dates"]
    d1 = out["000001"][dates[1]]["conditions"][0]
    d2 = out["000001"][dates[2]]["conditions"][0]
    assert "近2日低" in d2["detail"] and "80" in d2["detail"]
    assert d1["detail"] != d2["detail"]  # 窗口随日期变化


def test_build_advice_by_date_uses_daily_conditions():
    """逐日真实条件优先：detail/passed 随日期变化、买入日达标。"""
    from backtest_html import build_chart_payload

    closes = [100.0, 110.0, 99.0]
    frame = _daily_frame(closes)
    frame["cond_json"] = [
        json.dumps([{"name": "股债利差分位", "passed": False, "detail": "15%（需≥80%）"}]),
        json.dumps([{"name": "股债利差分位", "passed": False, "detail": "30%（需≥80%）"}]),
        json.dumps([{"name": "股债利差分位", "passed": True, "detail": "85%（需≥80%）"}]),
    ]
    payload = build_chart_payload([
        {"code": "000001", "name": "上证指数", "table": frame},
    ])
    # inline 给一个不同的静态条件，确认逐日 cond_json 优先。
    inline = {"000001": {"conditions": [
        {"name": "静态", "passed": False, "detail": "今天值"},
    ]}}
    out = build_advice_by_date(payload, inline)
    dates = payload["000001"]["dates"]
    c0 = out["000001"][dates[0]]["conditions"][0]
    c1 = out["000001"][dates[1]]["conditions"][0]
    c2 = out["000001"][dates[2]]["conditions"][0]
    assert c0["name"] == "股债利差分位"  # 逐日条件覆盖静态
    assert c0["detail"] != c1["detail"]  # 读数随日期变化
    assert c0["passed"] is False and c2["passed"] is True  # 买入日达标
    assert "85" in c2["detail"]


def test_render_html_advice_tooltip_hooks_by_date():
    """HTML 逐日 tooltip 链路：ADVICE_BY_DATE / 带参 tipLines / 多行渲染。"""
    frame = _daily_frame([float(i + 1) for i in range(5)])
    html = render_backtest_html(
        title="测试",
        daily_tables=[{"code": "399006", "name": "创业板指", "table": frame}],
    )
    assert "const ADVICE_BY_DATE =" in html
    assert "tipLines: function (date, close)" in html
    assert "buildAdviceTipLines(code, date, close)" in html
    assert "function buildAdviceTipLines(code, date, close)" in html
    assert "AE.getCurrentCard" not in html
    # 首两行日期+点位，涨跌幅与逐行条件保留
    assert "lines.push('日期  ' + date)" in html
    assert "lines.push('点位  '" in html
    assert "closes[idx2]" in html  # chart_canvas.js 透传当日点位
    assert "涨跌幅" in html
    assert "c.passed ? '✓' : '✗'" in html
    # 小数建议倍数与独立倍投行均已移除；倍数只在「回撤加码」明细的「当前 N倍」中展示
    assert "建议倍数" not in html
    assert "倍投  " not in html
    assert "card.addonMult" not in html
    assert "倍投仅双创" not in html
    assert "white-space:pre-line" in html
