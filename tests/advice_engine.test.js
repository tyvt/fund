/* web/advice_engine.js 严格一致单测：node --test tests/advice_engine.test.js */
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const FIXTURE = path.join(__dirname, 'fixtures', 'chain_exempt_advice_consistency.json');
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

test('建议卡实时重算与悬停弹窗指标严格一致（上链/未上链/自定义阈值）', () => {
  const fixture = JSON.parse(fs.readFileSync(FIXTURE, 'utf8'));
  for (const c of fixture.cases) {
    const inline = { basis: { [c.code]: c.basis }, config: fixture.config };
    const engine = loadEngine(inline);
    const card = engine.computeCard(c.code, { price: c.close, pct: 0 }, {});
    assert.ok(card, c.label);
    assert.deepEqual(
      tipLines(card.conditions),
      hoverLines(c.hoverRows),
      `${c.label}: 左上角指标必须与悬停弹窗逐行一致`
    );
  }
});

test('买入链内低点涨幅随实时价重算且不使用滚动低点', () => {
  const fixture = JSON.parse(fs.readFileSync(FIXTURE, 'utf8'));
  const onChain = fixture.cases.find((c) => c.label === 'on_chain_pass');
  const engine = loadEngine({ basis: { [onChain.code]: onChain.basis }, config: fixture.config });
  const rc = onChain.basis.conditions[1].recompute;
  const low = rc.low;
  // 实时价上涨至 +12%（相对链内低点）时应翻为 ✗，且阈值仍为 10%
  const highCard = engine.computeCard(onChain.code, { price: low * 1.12, pct: 0 }, {});
  const highRow = highCard.conditions[1];
  assert.equal(highRow.name, '买入链内低点涨幅');
  assert.equal(highRow.passed, false);
  assert.equal(highRow.detail, '12.0%（需≤10%）');
  assert.ok(!highRow.detail.includes('近90日低'));

  // 手工放宽阈值到 15% 时同价通过，且不伪造「买入需≤—」
  const ovCard = engine.computeCard(onChain.code, { price: low * 1.12, pct: 0 }, {
    '买入链内低点涨幅': { enabled: true, threshold: 15 },
  });
  assert.equal(ovCard.conditions[1].passed, true);
  assert.equal(ovCard.conditions[1].detail, '12.0%（需≤15%）');

  // 未上链时价格变化不伪造读数
  const offChain = fixture.cases.find((c) => c.label === 'off_chain');
  const offEngine = loadEngine({ basis: { [offChain.code]: offChain.basis }, config: fixture.config });
  const offCard = offEngine.computeCard(offChain.code, { price: offChain.close * 0.95, pct: 0 }, {});
  assert.equal(offCard.conditions[1].passed, false);
  assert.equal(offCard.conditions[1].detail, '—（需≤10%；未在买入链）');
});

test('chain_exempt 阈值缺失时取 config.BUY_LOW_DROP_EXEMPT_MAX_PCT', () => {
  const fixture = JSON.parse(fs.readFileSync(FIXTURE, 'utf8'));
  const base = JSON.parse(JSON.stringify(fixture.cases[0].basis));
  base.conditions[1].recompute = { kind: 'chain_exempt', on_chain: false, low: null };
  const engine = loadEngine({
    basis: { [base.code]: base },
    config: { BUY_LOW_DROP_EXEMPT_MAX_PCT: 0.155, BUY_AMOUNT_DEFAULT: 50 },
  });
  const card = engine.computeCard(base.code, { price: base.baseClose, pct: 0 }, {});
  assert.equal(card.conditions[1].detail, '—（需≤15.5%；未在买入链）');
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
  const htmlPath = path.join(__dirname, '..', 'output', 'backtest', 'trade_inception_present.html');
  if (!fs.existsSync(htmlPath)) return;
  const html = fs.readFileSync(htmlPath, 'utf8');
  const inline = JSON.parse(html.match(/window\.__ADVICE_INLINE__=(\{.*?\});<\/script>/s)[1]);
  const engine = loadEngine(inline);
  const base = inline.basis['399006'];
  const card = engine.computeCard('399006', { price: base.baseClose, pct: 0 }, {});
  assert.equal(card.conditions[0].detail, base.conditions[0].detail);
  const moved = engine.computeCard('399006', { price: 2200.123, pct: 0 }, {});
  assert.ok(moved.conditions[0].detail.startsWith('收盘 2,200.12（近30日低 '));
});
