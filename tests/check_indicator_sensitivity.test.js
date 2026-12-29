/* 回测 HTML 全量可调买入指标敏感度回归（依赖 output/backtest/trade_inception_present.html）。
 * 用 node --test tests/check_indicator_sensitivity.test.js 运行；HTML 缺失时跳过。
 */
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const E = require('../web/indicator_engine.js');

const HTML = path.join(__dirname, '..', 'output', 'backtest', 'trade_inception_present.html');

function grab(html, prefix, suffix) {
  const start = html.indexOf(prefix) + prefix.length;
  let j = start;
  while (j < html.length) {
    j = html.indexOf(suffix, j);
    if (j < 0) throw new Error('未找到片段结束标记: ' + suffix);
    try { return JSON.parse(html.slice(start, j)); } catch (_) { j += suffix.length; }
  }
  throw new Error('未找到片段: ' + prefix);
}

function load() {
  if (!fs.existsSync(HTML)) return null;
  const html = fs.readFileSync(HTML, 'utf8');
  const data = grab(html, 'const ALL_DATA = ', ';\r\n    const ADVICE_BY_DATE');
  const advice = grab(html, 'window.__ADVICE_INLINE__=', ';</script>');
  globalThis.__ADVICE_INLINE__ = advice;
  return { data, advice };
}

test('回测 HTML 所有可调买入门均具备买点敏感度', () => {
  const loaded = load();
  if (!loaded) return; // HTML 尚未生成，跳过
  const { data, advice } = loaded;
  assert.equal(advice.config.chain_exempt_codes, undefined);
  for (const code of Object.keys(advice.basis)) {
    assert.equal(
      (advice.basis[code].panelIndicators || []).filter(
        p => p.id === 'chain_low_exempt' || p.name === '买入链内低点涨幅'
      ).length,
      0, code + ' 不应注入链内低点涨幅豁免控件',
    );
  }
  for (const [code, s] of Object.entries(data)) {
    assert.equal(E.baselineMismatch(s), 0, code + ' 默认阈值基线零失配');
    const defs = E.collectIndicatorDefs(
      Object.assign({}, s, { indicators: (advice.basis[code] || {}).panelIndicators }),
    );
    const gates = Object.entries(defs).filter(([, d]) => d.role === 'gate' && d.threshold != null);
    assert.ok(gates.length > 0, code + ' 应有可调门');
    for (const [name, d] of gates) {
      const t = Number(d.threshold);
      const base = s.buys.filter(Boolean).length;
      const up = t + 10 <= 100
        ? E.recomputeBuys(s, { [name]: { enabled: true, threshold: t + 10 } }).buys.filter(Boolean).length - base
        : 0;
      const down = E.recomputeBuys(s, { [name]: { enabled: true, threshold: t - 10 } }).buys.filter(Boolean).length - base;
      assert.ok(up !== 0 || down !== 0, code + ' / ' + name + ' 调大或调小应改变买点');
    }
  }
  // MA200 斜率读数（带「近60日MA斜率 ±x%」前缀）必须解析为数值，不能因正则漏读而失效
  const slope = (data['399330'].cond_by_date || {});
  let slopeCount = 0;
  for (const rows of Object.values(slope)) {
    for (const r of rows || []) {
      if (r.name !== 'MA200斜率' || !r.metric) continue;
      slopeCount++;
      assert.equal(typeof r.metric.v, 'number', 'MA200 斜率读数应为数值: ' + r.detail);
    }
  }
  assert.ok(slopeCount > 0);
});
