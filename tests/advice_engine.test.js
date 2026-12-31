/* web/advice_engine.js 严格一致单测：node --test tests/advice_engine.test.js */
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ENGINE = path.join(__dirname, '..', 'web', 'advice_engine.js');

function loadEngine(inline) {
  const sandbox = {
    window: {
      __ADVICE_INLINE__: inline,
      getIndicatorOverrides: () => ({}),
    },
    document: {
      readyState: 'complete',
      getElementById: () => null,
      createElement: () => ({}),
      body: { appendChild: () => {}, removeChild: () => {} },
      addEventListener: () => {},
    },
    setTimeout: () => 0,
    clearTimeout: () => {},
    console,
  };
  sandbox.globalThis = sandbox;
  vm.runInNewContext(fs.readFileSync(ENGINE, 'utf8'), sandbox, { filename: ENGINE });
  return sandbox.window.AdviceEngine;
}

// 与 backtest_html.py:2018-2046 buildAdviceTipLines 的指标行格式完全一致
function tipLines(conditions) {
  return (conditions || []).map(
    (c) => (c.passed ? '✓' : '✗') + ' ' + c.name + (c.detail ? '  ' + c.detail : '')
  );
}

function hoverLines(hoverRows) {
  return tipLines(hoverRows);
}

test('建议卡不再包含买入链内低点涨幅与上次连续买入最高点豁免', () => {
  const htmlPath = path.join(__dirname, '..', 'output', 'backtest', 'trade_inception_present.html');
  if (!fs.existsSync(htmlPath)) return;
  const html = fs.readFileSync(htmlPath, 'utf8');
  const inline = JSON.parse(html.match(/window\.__ADVICE_INLINE__=(\{.*?\});<\/script>/s)[1]);
  assert.equal(inline.config.BUY_LOW_DROP_EXEMPT_MAX_PCT, undefined);
  for (const [code, basis] of Object.entries(inline.basis)) {
    const panel = basis.panelIndicators || [];
    assert.ok(!panel.some((p) => p.id === 'chain_low_exempt' || (p.recompute || {}).kind === 'chain_exempt'), code);
    assert.ok(!panel.some((p) => p.id === 'chain_high_exempt' || (p.recompute || {}).kind === 'chain_high'), code);
  }
  const engine = loadEngine(inline);
  const card = engine.computeCard('399006', { price: inline.basis['399006'].baseClose, pct: 0 }, {});
  assert.ok(card.conditions.length > 0);
});

test('旧 chain_exempt 重算退化为静态读数，不再按实时价重算豁免', () => {
  const basis = {
    code: '399006',
    baseClose: 2200,
    conditions: [{
      name: '买入链内低点涨幅', passed: true, detail: '5%（需≤10%）',
      recompute: { kind: 'chain_exempt', on_chain: true, low: 2000, threshold: 10 },
    }],
    buyConditions: [],
    panelIndicators: [],
  };
  const engine = loadEngine({ basis: { '399006': basis }, config: { BUY_AMOUNT_DEFAULT: 50 } });
  const card = engine.computeCard('399006', { price: 2300, pct: 0 }, {});
  assert.equal(card.conditions[0].detail, '5%（需≤10%）');
});

test('旧链高豁免字段不再放行硬门未过的买入', () => {
  const basis = {
    code: '399006',
    baseClose: 2199,
    signal: '观望',
    conditions: [
      { name: 'PB分位(周频)', passed: false, detail: '19%（需≤15%）' },
      { name: 'MA200点位', passed: false, detail: '收盘 2,199（需≤2,207）' },
      {
        name: '上次连续买入最高点', passed: true,
        detail: '收盘 2,199（需<上次连续买入最高点 2,444）',
        indicator_id: 'chain_high_exempt',
        recompute: { kind: 'chain_high', high: 2444 },
      },
    ],
    buyConditions: [],
    panelIndicators: [],
    decision: {
      mode: 'enriched',
      is_sell: false,
      cooldown_ok: true,
      strength: 10,
      strong_min: 60,
      eligible_min: 40,
    },
  };
  const engine = loadEngine({ basis: { '399006': basis }, config: { BUY_AMOUNT_DEFAULT: 50 } });
  const card = engine.computeCard('399006', { price: 2199, pct: 0 }, {});
  assert.equal(card.signal, '观望');
});

test('趋势熔断小数精度与 Python signal_format.pct_text 一致（含 half 边界）', () => {
  const htmlPath = path.join(__dirname, '..', 'output', 'backtest', 'trade_inception_present.html');
  if (!fs.existsSync(htmlPath)) return;
  const html = fs.readFileSync(htmlPath, 'utf8');
  const inline = JSON.parse(html.match(/window\.__ADVICE_INLINE__=(\{.*?\});<\/script>/s)[1]);
  const engine = loadEngine(inline);
  const high = inline.basis.SPX.conditions[0].recompute.high;
  // 期望值来自 Python pct_text((1 - high*(1-v/100)/high)*100) 对同一 IEEE double 的输出
  const cases = [
    [4.96, '4.96%'],
    [4.95, '4.9%'],
    [9.95, '9.95%'],
    [10.3, '10.3%'],
    [50.0, '50.0%'],
    [-4.96, '-4.96%'],
  ];
  for (const [v, expected] of cases) {
    const card = engine.computeCard('SPX', { price: high * (1 - v / 100), pct: 0 }, {});
    assert.equal(card.conditions[0].detail, `${expected}（需≥5%）`, `pctText(${v})`);
  }
});

test('7 指数基准收盘下卡片与悬停弹窗逐行严格一致', () => {
  const htmlPath = path.join(__dirname, '..', 'output', 'backtest', 'trade_inception_present.html');
  if (!fs.existsSync(htmlPath)) return;
  const html = fs.readFileSync(htmlPath, 'utf8');
  const inline = JSON.parse(html.match(/window\.__ADVICE_INLINE__=(\{.*?\});<\/script>/s)[1]);
  const adviceByDate = JSON.parse(html.match(/const ADVICE_BY_DATE = (\{.*?\});\s*\n/s)[1]);
  const engine = loadEngine(inline);
  for (const code of Object.keys(adviceByDate)) {
    const byDate = adviceByDate[code] || {};
    const lastDate = Object.keys(byDate).sort().at(-1);
    const card = engine.computeCard(code, { price: inline.basis[code].baseClose, pct: 0 }, {});
    const basisNames = new Set(card.conditions.map((c) => c.name));
    const hoverRows = (byDate[lastDate].conditions || []).filter((c) => basisNames.has(c.name));
    assert.equal(hoverRows.length, basisNames.size, `${code} ${lastDate} 悬停缺少基础指标`);
    assert.deepEqual(tipLines(card.conditions), hoverLines(hoverRows), `${code} ${lastDate} 卡片/悬停必须严格一致`);
  }
});

test('近30日低点涨幅保留收盘前缀并随实时价更新', () => {
  const condition = {
    name: '近30日低点涨幅', passed: true,
    detail: '收盘 2,195.34（近30日低 1,900.00，买入需≤2,100.00，较该低点涨幅≤10.5%）',
    recompute: { kind: 'low', low: 1900, lookback: 30, threshold: 10.5 },
  };
  const engine = loadEngine({
    basis: { '399006': { code: '399006', baseClose: 2195.336, conditions: [condition], buyConditions: [], panelIndicators: [] } },
    config: { BUY_AMOUNT_DEFAULT: 50 },
  });
  const card = engine.computeCard('399006', { price: 2195.336, pct: 0 }, {});
  assert.equal(card.conditions[0].detail, condition.detail);
  const moved = engine.computeCard('399006', { price: 2200.123, pct: 0 }, {});
  assert.ok(moved.conditions[0].detail.startsWith('收盘 2,200.12（近30日低 '));
});
