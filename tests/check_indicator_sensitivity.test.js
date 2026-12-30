/* 回测 HTML 全量可调买卖指标敏感度回归（依赖 output/backtest/trade_inception_present.html）。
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

function sellDates(sells, dates) {
  return (sells || []).map((x, i) => x ? String(dates[i]) : null).filter(Boolean);
}

function criteriaSnapshot(rows, dates) {
  return dates.filter(d => (rows[String(d)] || []).length)
    .map(d => String(d) + '=' + rows[String(d)].map(r => r.detail).join('|')).join('\n');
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
});

test('回测 HTML 所有可调卖出指标均具备卖点或判据敏感度', () => {
  const loaded = load();
  if (!loaded) return; // HTML 尚未生成，跳过
  const { data, advice } = loaded;
  for (const [code, raw] of Object.entries(data)) {
    const s = Object.assign({}, raw, {
      sell_indicators: (advice.basis[code] || {}).panelSellIndicators || [],
    });
    const defs = E.collectSellIndicatorDefs(s);
    if (!Object.keys(defs).length) continue;
    const base = sellDates(s.sells, s.dates);
    assert.deepEqual(sellDates(E.recomputeSells(s, s.buys, {}), s.dates), base,
      code + ' 默认阈值基线卖点零失配');
    const baseRows = E.recomputeSellCriteria(s, s.buys, {});
    for (const date of base) {
      const rows = baseRows[date] || [];
      assert.ok(rows.length > 0, code + ' / ' + date + ' 卖出日应有指标判据');
      assert.ok(rows.some(r => /（触发：|（需|（本卖点走路径/.test(String(r.detail || ''))),
        code + ' / ' + date + ' 判据应注明实测值与触发阈值');
    }
    const gates = Object.entries(defs).filter(([, d]) => d.role === 'gate' && d.threshold != null);
    assert.ok(gates.length > 0, code + ' 应有可调卖出门');
    for (const [name, d] of gates) {
      const t = Number(d.threshold);
      const step = /天数|确认/.test(name) ? 5 : 10;
      const variants = [
        { [name]: { enabled: false } },
        { [name]: { enabled: true, threshold: t + step } },
        { [name]: { enabled: true, threshold: t - step } },
      ];
      const changed = variants.some(ov => {
        const sells = sellDates(E.recomputeSells(s, s.buys, ov), s.dates);
        const rows = E.recomputeSellCriteria(s, s.buys, ov);
        return sells.join(',') !== base.join(',')
          || criteriaSnapshot(rows, s.dates) !== criteriaSnapshot(baseRows, s.dates);
      });
      // 基线无卖点的指数：放宽其余门后再单独启用该门并调阈值，验证其独立约束力
      const relaxedChanged = base.length > 0 || variants.some(ov => {
        const relax = {};
        for (const [other] of gates) if (other !== name) relax[other] = { enabled: false };
        const ref = sellDates(E.recomputeSells(s, s.buys, relax), s.dates);
        const test = sellDates(E.recomputeSells(s, s.buys, Object.assign({}, relax, ov)), s.dates);
        return test.join(',') !== ref.join(',');
      });
      assert.ok(changed || relaxedChanged, code + ' / ' + name + ' 开关或调阈值应改变卖点或判据');
    }
  }
});
