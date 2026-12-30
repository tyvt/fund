/* web/indicator_engine.js 纯函数单测：node --test tests/indicator_engine.test.js */
const test = require('node:test');
const assert = require('node:assert/strict');
const E = require('../web/indicator_engine.js');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function rounded(values) {
  return values.map((v) => (v == null ? v : Number(v.toFixed(9))));
}

function metricRow(name, passed, detail, metric) {
  return { name, passed, detail, metric };
}

function sampleSeries() {
  const rows = [
    [
      metricRow('PE分位(日频)', true, '20%（需≤80%）', { k: 'compare', v: 20, t: 80, o: '≤', u: '%' }),
      metricRow('回撤加码', false, '当前 0 倍'),
    ],
    [
      metricRow('PE分位(日频)', false, '90%（需≤80%）', { k: 'compare', v: 90, t: 80, o: '≤', u: '%' }),
    ],
    [
      metricRow('PE分位(日频)', true, '20%（需≤80%）', { k: 'compare', v: 20, t: 80, o: '≤', u: '%' }),
      metricRow('卖出判据', false, '触发：PE>90%，本卖点走路径A'),
    ],
  ];
  return {
    dates: ['2024-01-02', '2024-01-03', '2024-01-04'],
    closes: [100, 98, 95],
    buys: [true, false, true],
    sells: [false, false, false],
    cond_by_date: {
      '2024-01-02': rows[0],
      '2024-01-03': rows[1],
      '2024-01-04': rows[2],
    },
  };
}

test('默认参数零失配', () => {
  assert.equal(E.baselineMismatch(sampleSeries()), 0);
});

test('display_only 硬门与 buy_meta 默认零失配', () => {
  const rowPb = metricRow('自身PB分位(日频)', true, '9%（需≤10%）', { k: 'compare', v: 9, t: 10, o: '≤', u: '%' });
  rowPb.hard_gate = true;
  const rowPe = metricRow('PE分位(日频)', false, '90%（需≤80%）', { k: 'compare', v: 90, t: 80, o: '≤', u: '%' });
  const s = {
    dates: ['2024-06-01'],
    closes: [100],
    buys: [true],
    sells: [false],
    cond_by_date: { '2024-06-01': [rowPe, rowPb] },
    buy_meta_by_date: { '2024-06-01': { is_buy: true, score: 4, total: 5 } },
  };
  assert.equal(E.baselineMismatch(s), 0);
  const r = E.recomputeBuys(s, {});
  assert.equal(r.mismatch, false);
  assert.deepEqual(r.buys, [true]);
});

test('关闭开关视为该门通过，产生新增买点', () => {
  const s = sampleSeries();
  const r = E.recomputeBuys(s, { 'PE分位(日频)': { enabled: false } });
  assert.deepEqual(r.buys, [true, true, true]);
  assert.deepEqual(r.added.map((p) => p[0]), ['2024-01-03']);
  assert.deepEqual(r.removed, []);
  assert.equal(r.mismatch, false);
});

test('收紧阈值产生减少买点，且基线不被修改', () => {
  const s = sampleSeries();
  const r = E.recomputeBuys(s, { 'PE分位(日频)': { enabled: true, threshold: 10 } });
  assert.deepEqual(r.buys, [false, false, false]);
  assert.deepEqual(r.removed.map((p) => p[0]), ['2024-01-02', '2024-01-04']);
  assert.deepEqual(s.buys, [true, false, true]);
});

test('区间筛选与缺失 cond_by_date 安全', () => {
  const s = sampleSeries();
  const r = E.recomputeBuys(s, {}, '2024-01-04', '2024-01-04');
  assert.deepEqual(r.dates, ['2024-01-04']);
  assert.deepEqual(r.buys, [true]);
  const empty = E.recomputeBuys({ dates: ['2024-01-02'], closes: [1], buys: [false], sells: [false] }, {});
  assert.deepEqual(empty.buys, [false]);
  assert.equal(E.baselineMismatch(null), 0);
});

test('三类派生指标与缺失读数', () => {
  const low = { k: 'low_pct', v: null, t: 18, o: '≤', u: '%', l: 100, h: null, c: 117 };
  const range = { k: 'range_pct', v: null, t: 55, o: '≤', u: '%', l: 100, h: 200, c: 155 };
  const dd = { k: 'high_dd', v: null, t: 14, o: '≥', u: '%', l: null, h: 200, c: 172 };
  assert.equal(E.evalMetric({ metric: low }, { enabled: true, threshold: 18 }), true);
  assert.equal(E.evalMetric({ metric: low }, { enabled: true, threshold: 10 }), false);
  assert.equal(E.evalMetric({ metric: range }, { enabled: true, threshold: 55 }), true);
  assert.equal(E.evalMetric({ metric: range }, { enabled: true, threshold: 50 }), false);
  assert.equal(E.evalMetric({ metric: dd }, { enabled: true, threshold: 14 }), true);
  assert.equal(E.evalMetric({ metric: dd }, { enabled: true, threshold: 20 }), false);
  assert.equal(E.evalMetric({ metric: { k: 'compare', v: '—', t: 80, o: '≤' } }, {}), false);
});

test('collectIndicatorDefs 跳过信息行与卖出判据行', () => {
  const s = sampleSeries();
  const defs = E.collectIndicatorDefs(s);
  assert.deepEqual(Object.keys(defs), ['PE分位(日频)']);
  assert.equal(defs['PE分位(日频)'].threshold, 80);
  assert.equal(defs['PE分位(日频)'].unit, '%');
});

test('collectIndicatorDefs 优先显式当日清单：保序并保留只读项', () => {
  const s = sampleSeries();
  s.indicators = [
    {
      name: '自身PE分位(日频)', role: 'gate', threshold: 32, op: '≤', unit: '%',
      kind: 'compare', hint: '需≤32%', detail: '5.8%（需≤32%）', tip: 'pe tip',
    },
    { name: '回撤加码', role: 'info', detail: '当前回撤 38.5%；规则；当前 3倍', tip: 'addon tip' },
    { name: '绝对PE(日频)', role: 'info', detail: '暂不可用', degraded: true },
    { name: '自身PB分位(周频)', role: 'gate', threshold: 20, op: '≤', unit: '%', hint: '需≤20%' },
  ];
  const defs = E.collectIndicatorDefs(s);
  assert.deepEqual(Object.keys(defs), ['自身PE分位(日频)', '回撤加码', '绝对PE(日频)', '自身PB分位(周频)']);
  assert.deepEqual(defs['自身PE分位(日频)'], {
    threshold: 32, op: '≤', unit: '%', kind: 'compare', hint: '需≤32%', role: 'gate',
    detail: '5.8%（需≤32%）', tip: 'pe tip', degraded: false,
  });
  assert.equal(defs['回撤加码'].role, 'info');
  assert.equal(defs['回撤加码'].threshold, null);
  assert.equal(defs['回撤加码'].detail, '当前回撤 38.5%；规则；当前 3倍');
  assert.equal(defs['绝对PE(日频)'].degraded, true);
});

test('collectIndicatorDefs 显式空清单不回退历史并集', () => {
  const s = sampleSeries();
  s.indicators = [];
  assert.deepEqual(E.collectIndicatorDefs(s), {});
});

test('多指数对比取最早起点，较短指数按自身起点归一化并仅在实际交易段连续', () => {
  const aligned = E.normalizeCompareSeries([
    {
      code: 'LONG', name: '长历史', color: '#1677ff',
      dates: ['2024-01-02', '2024-01-03', '2024-01-04', '2024-01-05', '2024-01-08'],
      closes: [100, 110, 120, 130, 140],
    },
    {
      code: 'SHORT', name: '短历史', color: '#fa8c16',
      dates: ['2024-01-03', '2024-01-05'], closes: [50, 60],
      buys: [true, false], sells: [false, true],
      removed: [false, false], added: [false, true],
    },
  ]);
  assert.deepEqual(aligned.labels, ['2024-01-02', '2024-01-03', '2024-01-04', '2024-01-05', '2024-01-08']);
  const [long, short] = aligned.series;
  assert.deepEqual(rounded(long.values), [100, 110, 120, 130, 140]);
  assert.deepEqual(rounded(short.values), [null, 100, 100, 120, null]);
  assert.deepEqual(short.raw, [null, 50, 50, 60, null]);
  assert.deepEqual(short.buys, [false, true, false, false, false]);
  assert.deepEqual(short.sells, [false, false, false, true, false]);
  assert.deepEqual(short.added, [false, false, false, true, false]);
  assert.deepEqual(short.removed, [false, false, false, false, false]);
});

test('多指数首日并列取交易日更多者，区间口径同时决定起点与终点', () => {
  const tie = E.normalizeCompareSeries([
    { code: 'FEW', dates: ['2024-01-02', '2024-01-05'], closes: [10, 12] },
    { code: 'MORE', dates: ['2024-01-02', '2024-01-03', '2024-01-05'], closes: [20, 22, 24] },
  ]);
  assert.deepEqual(tie.labels, ['2024-01-02', '2024-01-03', '2024-01-05']);
  assert.deepEqual(tie.series.map((s) => s.code), ['MORE', 'FEW']);
  assert.deepEqual(rounded(tie.series[0].values), [100, 110, 120]);
  assert.deepEqual(rounded(tie.series[1].values), [100, 100, 120]);
  const ranged = E.normalizeCompareSeries([
    { code: 'A', dates: ['2024-01-02', '2024-01-03', '2024-01-04'], closes: [100, 110, 121] },
    { code: 'B', dates: ['2024-01-02', '2024-01-03', '2024-01-04'], closes: [50, 60, 75] },
  ], '2024-01-03', '2024-01-04');
  assert.deepEqual(ranged.labels, ['2024-01-03', '2024-01-04']);
  assert.deepEqual(rounded(ranged.series[0].values), [100, 110]);
  assert.deepEqual(rounded(ranged.series[1].values), [100, 125]);
});

test('多指数对比忽略无效收盘、不修改入参，并允许首尾不重叠', () => {
  const input = [
    { code: 'A', dates: ['2024-01-02', '2024-01-03'], closes: [10, 11], buys: [true, false] },
    { code: 'B', dates: ['2024-01-02', '2024-01-03', '2024-01-04', '2024-01-05'], closes: [null, 0, 40, 50] },
  ];
  const before = JSON.stringify(input);
  const aligned = E.normalizeCompareSeries(input);
  assert.equal(JSON.stringify(input), before);
  assert.deepEqual(aligned.labels, ['2024-01-02', '2024-01-03']);
  assert.deepEqual(aligned.series[1].values, [null, null]);
  assert.deepEqual(aligned.series[1].raw, [null, null]);
  const invalidOnly = E.normalizeCompareSeries([
    input[0], { code: 'C', dates: ['2024-01-02'], closes: [null] },
  ]);
  assert.deepEqual(invalidOnly.series.map((s) => s.code), ['A']);
  assert.equal(E.normalizeCompareSeries([]), null);
});

test('SelfChart.setOption 保留增减买点标记与多指数曲线', () => {
  const arcs = [];
  const texts = [];
  let closePaths = 0;
  const ctx = {
    _stack: [],
    setTransform() {}, clearRect() {}, beginPath() {}, moveTo() {}, lineTo() {},
    closePath() { closePaths++; }, fill() {}, stroke() {},
    fillText(text, x, y) { texts.push({ text: String(text), fillStyle: this.fillStyle, x, y }); },
    save() {
      this._stack.push({
        fillStyle: this.fillStyle, strokeStyle: this.strokeStyle, lineWidth: this.lineWidth,
        font: this.font, textAlign: this.textAlign, textBaseline: this.textBaseline,
      });
    },
    restore() {
      const saved = this._stack.pop();
      if (saved) Object.assign(this, saved);
    },
    translate() {}, rotate() {}, setLineDash() {},
    arc(x, y, r) { arcs.push({ x, y, r }); },
  };
  const el = { appendChild() {}, style: {}, getBoundingClientRect() { return { width: 800, height: 400 }; } };
  const sandbox = {
    document: { createElement() { return { style: {}, appendChild() {}, addEventListener() {}, getContext() { return ctx; } }; } },
    window: { devicePixelRatio: 1, addEventListener() {} },
  };
  const src = fs.readFileSync(path.join(__dirname, '..', 'web', 'chart_canvas.js'), 'utf8');
  vm.runInNewContext(src, sandbox);
  const chart = sandbox.window.SelfChart.init(el);
  const removed = [['2024-01-02', 100]];
  const added = [['2024-01-03', 98]];
  const compareSeries = [
    {
      name: 'A', color: '#1677ff', values: [100, 98, 95],
      buys: [true, false, false], sells: [false, false, true],
      removed: [false, true, false], added: [false, false, true],
    },
    { name: 'B', color: '#fa8c16', values: [100, 101, 103] },
  ];
  chart.setOption({
    title: 't', labels: ['2024-01-02', '2024-01-03', '2024-01-04'],
    closes: [100, 98, 95], ma200: [null, null, null], buys: [], sells: [],
    removedPoints: removed, addedPoints: added,
  });
  assert.deepEqual(chart.opt.removedPoints, removed);
  assert.deepEqual(chart.opt.addedPoints, added);
  assert.equal(arcs.length, 4); // 空心绿圈 + 蓝点 + 对应图例圆点
  const closeBefore = closePaths;
  const textBefore = texts.length;
  chart.setOption({
    title: 'compare', labels: ['2024-01-02', '2024-01-03', '2024-01-04'],
    closes: [100, 98, 95], ma200: [null, null, null], buys: [], sells: [],
    compareSeries,
  });
  assert.deepEqual(chart.opt.compareSeries, compareSeries);
  assert.ok(arcs.length >= 6); // 对比模式 3 个圆点标记 + 3 个图例圆点
  assert.ok(closePaths > closeBefore); // 卖出红三角
  const legend = texts.slice(textBefore).filter((t) =>
    ['A', 'B', '买入信号', '卖出信号', '减少的买点', '新增买点'].includes(t.text));
  assert.deepEqual(legend.map((t) => t.text), ['A', 'B', '买入信号', '卖出信号', '减少的买点', '新增买点']);
  assert.ok(legend.every((t) => t.fillStyle === '#555'));
  assert.equal(ctx._stack.length, 0); // 标记和旋转标签的 Canvas 状态均已恢复
});

test('买入链内低点涨幅不再短路买点', () => {
  const chainRow = metricRow('买入链内低点涨幅', true, '5%（需≤10%）', {
    k: 'chain_exempt', v: 5, t: 10, o: '≤', u: '%',
  });
  const peFail = metricRow('PE分位(日频)', false, '90%（需≤80%）', {
    k: 'compare', v: 90, t: 80, o: '≤', u: '%',
  });
  const s = {
    dates: ['2024-06-01', '2024-06-02'],
    closes: [100, 105],
    buys: [true, false],
    sells: [false, false],
    cond_by_date: {
      '2024-06-01': [metricRow('PE分位', true, '20%（需≤80%）', { k: 'compare', v: 20, t: 80, o: '≤', u: '%' }), chainRow],
      '2024-06-02': [peFail, chainRow],
    },
    since_buy_pct_by_date: { '2024-06-01': 0, '2024-06-02': 0.05 },
  };
  const r = E.recomputeBuys(s, { '买入链内低点涨幅': { enabled: true, threshold: 10 } });
  assert.deepEqual(r.buys, [true, false]);
});

test('调整 PE 门可重放买点，链内涨幅上限不再影响买点', () => {
  const peOk = metricRow('PE分位', true, '20%（需≤80%）', {
    k: 'compare', v: 20, t: 80, o: '≤', u: '%',
  });
  const peFail = metricRow('PE分位', false, '90%（需≤80%）', {
    k: 'compare', v: 90, t: 80, o: '≤', u: '%',
  });
  const s = {
    dates: ['2024-06-01', '2024-06-02'],
    closes: [100, 112],
    buys: [true, false],
    sells: [false, false],
    cond_by_date: {
      '2024-06-01': [peOk],
      '2024-06-02': [peFail],
    },
    since_buy_pct_by_date: { '2024-06-01': 0, '2024-06-02': null },
  };
  const strict = E.recomputeBuys(s, {});
  assert.deepEqual(strict.buys, [true, false]);
  const loose = E.recomputeBuys(s, { '买入链内低点涨幅': { enabled: true, threshold: 15 } });
  assert.deepEqual(loose.buys, [true, false]);
  const peLoose = E.recomputeBuys(s, { 'PE分位': { enabled: true, threshold: 95 } });
  assert.deepEqual(peLoose.buys, [true, true]);
});

test('所有指数均不走买入链内低点涨幅短路', () => {
  delete globalThis.__ADVICE_INLINE__;
  const peRow = (passed, v) => metricRow('PE分位(日频)', passed, v + '%（需≤80%）', {
    k: 'compare', v, t: 80, o: '≤', u: '%',
  });
  const chainRow = metricRow('买入链内低点涨幅', true, '5%（需≤10%）', {
    k: 'chain_exempt', v: 5, t: 10, o: '≤', u: '%',
  });
  const makeSeries = (code) => ({
    code,
    dates: ['2024-06-01', '2024-06-02'],
    closes: [100, 105],
    buys: [true, false],
    sells: [false, false],
    cond_by_date: {
      '2024-06-01': [peRow(true, 20), chainRow],
      '2024-06-02': [peRow(false, 90), chainRow],
    },
    since_buy_pct_by_date: { '2024-06-01': 0, '2024-06-02': 0.05 },
  });
  const ov = { '买入链内低点涨幅': { enabled: true, threshold: 10 } };
  for (const code of ['H30269', 'NDX', 'SPX', '399006', '000852']) {
    const s = makeSeries(code);
    assert.equal(E.baselineMismatch(s), 0);
    assert.deepEqual(E.recomputeBuys(s, ov).buys, [true, false], code + ' 不得短路');
    assert.deepEqual(
      E.recomputeBuys(s, { 'PE分位(日频)': { enabled: true, threshold: 95 } }).buys,
      [true, true], code + ' 调整 PE 门应新增买点',
    );
  }
  delete globalThis.__ADVICE_INLINE__;
});

test('MA200点位开关：收盘高于当日MA200时不买，关闭开关则移除买点', () => {
  const maRow = metricRow('MA200点位', false, '收盘 110（MA200 100，需≤100点）', {
    k: 'compare', v: 110, t: 100, o: '≤', u: '点', c: 110,
  });
  maRow.indicator_id = 'ma200_point';
  maRow.hard_gate = true;
  const pe = metricRow('PE分位(日频)', true, '20%（需≤80%）', { k: 'compare', v: 20, t: 80, o: '≤', u: '%' });
  const s = {
    dates: ['2024-06-01', '2024-06-02'],
    closes: [110, 95],
    ma200: [100, 100],
    buys: [false, true],
    sells: [false, false],
    indicators: [{ name: 'MA200点位', role: 'toggle', kind: 'ma200_point', hint: '收盘≤当日MA200', op: '≤', unit: '点' }],
    cond_by_date: {
      '2024-06-01': [pe, maRow],
      '2024-06-02': [pe, { ...maRow, passed: true, metric: { ...maRow.metric, v: 95 } }],
    },
    buy_meta_by_date: {
      '2024-06-01': { is_buy: false },
      '2024-06-02': { is_buy: true },
    },
  };
  assert.equal(E.baselineMismatch(s), 0);
  assert.deepEqual(E.recomputeBuys(s, {}).buys, [false, true]);
  const off = E.recomputeBuys(s, { 'MA200点位': { enabled: false } });
  assert.deepEqual(off.buys, [true, true]);
  assert.deepEqual(off.added.map((p) => p[0]), ['2024-06-01']);
});

test('链高豁免优先于MA200点位门：收盘高于MA200时豁免日仍买，非豁免日禁买', () => {
  const maRow = metricRow('MA200点位', false, '收盘 110（MA200 100，需≤100点）', {
    k: 'compare', v: 110, t: 100, o: '≤', u: '点', c: 110,
  });
  maRow.indicator_id = 'ma200_point';
  maRow.hard_gate = true;
  const peRow = metricRow('PE分位(日频)', true, '20%（需≤80%）', { k: 'compare', v: 20, t: 80, o: '≤', u: '%' });
  const chainRow = metricRow('上次连续买入最高点', true, '收盘 110（需<上次连续买入最高点 120）', {
    k: 'chain_high', v: 110, t: 120,
  });
  const mk = (high, buy) => ({
    dates: ['2024-06-01'],
    closes: [110],
    ma200: [100],
    buys: [buy],
    sells: [false],
    indicators: [{ name: 'MA200点位', role: 'toggle', kind: 'ma200_point', hint: '收盘≤当日MA200', op: '≤', unit: '点' }],
    cond_by_date: { '2024-06-01': [peRow, maRow, chainRow] },
    buy_meta_by_date: { '2024-06-01': { is_buy: buy, close: 110 } },
    chain_high_by_date: { '2024-06-01': high },
  });
  // 链高 120 > 收盘 110：豁免成立，MA200 点位门不得拦截基线买点
  const exempt = mk(120, true);
  assert.equal(E.baselineMismatch(exempt), 0);
  assert.deepEqual(E.recomputeBuys(exempt, {}).buys, [true]);
  // 链高 100 < 收盘 110：非豁免日仍受 MA200 点位门约束
  const blocked = mk(100, false);
  assert.equal(E.baselineMismatch(blocked), 0);
  assert.deepEqual(E.recomputeBuys(blocked, { 'MA200点位': { enabled: false } }).buys, [true]);
});

test('阈值覆盖移除建仓买入后，动态重放的链高豁免同步失效', () => {
  const peRow = (v, passed) => metricRow('绝对PE(日频)', passed, v + '倍（需≤25倍）', {
    k: 'compare', v, t: 25, o: '≤', u: '倍',
  });
  const chainRow = metricRow('上次连续买入最高点', true, '收盘 90（需<上次连续买入最高点 100）', {
    k: 'chain_high', v: 90, t: 100,
  });
  const dates = ['2024-06-01', '2024-06-02', '2024-06-03'];
  const s = {
    dates,
    closes: [100, 90, 88],
    buys: [true, true, true],
    sells: [false, false, false],
    cond_by_date: {
      '2024-06-01': [peRow(20, true), chainRow],
      '2024-06-02': [peRow(30, false), chainRow],
      '2024-06-03': [peRow(30, false), chainRow],
    },
    buy_meta_by_date: {
      '2024-06-01': { is_buy: true, close: 100 },
      '2024-06-02': { is_buy: true, close: 90 },
      '2024-06-03': { is_buy: true, close: 88 },
    },
    chain_high_by_date: {
      '2024-06-01': 100, '2024-06-02': 100, '2024-06-03': 100,
    },
  };
  const strict = { '绝对PE(日频)': { enabled: true, threshold: 19 } };
  assert.equal(E.baselineMismatch(s), 0);
  assert.deepEqual(E.recomputeBuys(s, strict).buys, [false, false, false]);
  // 区间筛选也必须从全序列首日重放买入链，不能继承基线静态链高
  assert.deepEqual(E.recomputeBuys(s, strict, '2024-06-02').buys, [false, false]);
  assert.deepEqual(E.recomputeBuys(s, {}, '2024-06-02').buys, [true, true]);
});

test('recomputeSells 未调卖门时沿用基线 sells', () => {
  const s = {
    dates: ['2024-01-01', '2024-01-02', '2024-01-03'],
    closes: [100, 110, 105],
    buys: [true, false, false],
    sells: [false, true, false],
    sell_indicators: [
      { name: '最低浮盈', role: 'threshold', threshold: 50, op: '≥', unit: '%',
        cfgKey: 'sell_min_unrealized_gain_pct', sellMode: 'trailing' },
      { name: '峰值回撤', role: 'threshold', threshold: 10, op: '≥', unit: '%',
        cfgKey: 'sell_trailing_drawdown_pct', sellMode: 'trailing' },
    ],
  };
  assert.deepEqual(E.recomputeSells(s, s.buys, {}), [false, true, false]);
});

test('recomputeSells 调高最低浮盈可消除卖点', () => {
  const s = {
    dates: ['2024-01-01', '2024-01-02', '2024-01-03'],
    closes: [100, 120, 108],
    buys: [true, false, false],
    sells: [false, false, true],
    sell_indicators: [
      { name: '最低浮盈', role: 'threshold', threshold: 50, op: '≥', unit: '%',
        cfgKey: 'sell_min_unrealized_gain_pct', sellMode: 'trailing' },
      { name: '峰值回撤', role: 'threshold', threshold: 10, op: '≥', unit: '%',
        cfgKey: 'sell_trailing_drawdown_pct', sellMode: 'trailing' },
    ],
  };
  const out = E.recomputeSells(s, s.buys, { '最低浮盈': { threshold: 80 } });
  assert.deepEqual(out, [false, false, false]);
});

test('recomputeSells pe_clear 调高清仓线可消除卖点', () => {
  const s = {
    dates: ['2024-01-01', '2024-01-02'],
    closes: [100, 100],
    buys: [true, false],
    sells: [false, true],
    sell_indicators: [
      { name: '双PE清仓', role: 'toggle', sellMode: 'pe_clear' },
      { name: '双PE清仓线', role: 'gate', threshold: 90, op: '≥', unit: '%',
        cfgKey: 'DUAL_PE_CLEAR_SELL_PCT', sellMode: 'pe_clear' },
    ],
    cond_by_date: {
      '2024-01-02': [
        { name: '自身PE分位(日频)', detail: '95.0%（触发：>90%）' },
      ],
    },
  };
  assert.deepEqual(E.recomputeSells(s, s.buys, {}), [false, true]);
  assert.deepEqual(E.recomputeSells(s, s.buys, { '双PE清仓线': { threshold: 99 } }), [false, false]);
});

test('recomputeSellCriteria 给出卖出日三项指标实测值与触发阈值', () => {
  const s = {
    dates: ['2024-01-01', '2024-01-02', '2024-01-03', '2024-01-04'],
    closes: [100, 120, 116, 130],
    buys: [true, false, false, false],
    sells: [false, false, false, false],
    sell_indicators: [
      { name: '自买入峰值回撤', role: 'gate', threshold: 3, unit: '%',
        cfgKey: 'sell_trailing_drawdown_pct', sellMode: 'trailing' },
      { name: '浮盈', role: 'gate', threshold: 10, unit: '%',
        cfgKey: 'sell_min_unrealized_gain_pct', sellMode: 'trailing' },
      { name: '持有天数', role: 'gate', threshold: 1, unit: '日',
        cfgKey: 'sell_trailing_min_hold_days', sellMode: 'trailing' },
    ],
  };
  const rows = E.recomputeSellCriteria(s, s.buys, {})['2024-01-03'];
  assert.deepEqual(rows.map((r) => [r.name, r.passed, r.detail]), [
    ['浮盈', true, '16.00%（触发：≥10%）'],
    ['自买入峰值回撤', true, '-3.33%（触发：≤-3%）'],
    ['持有天数', true, '2日（触发：≥1日）'],
  ]);
  const strict = E.recomputeSellCriteria(s, s.buys, { '自买入峰值回撤': { threshold: 5 } });
  assert.deepEqual(strict, {});
  const loose = E.recomputeSellCriteria(s, s.buys, { '自买入峰值回撤': { threshold: 2 } });
  assert.equal(loose['2024-01-03'][1].detail, '-3.33%（触发：≤-2%）');
});

test('动量卖点按开关/阈值重放，并给出实测值与触发阈值', () => {
  const s = {
    dates: ['2024-01-01', '2024-01-02', '2024-01-03', '2024-01-04'],
    closes: [100, 110, 105, 95],
    buys: [true, false, false, false],
    sells: [false, false, false, false],
    sell_indicators: [
      { name: '自身PE分位(日频)·估值高位线', role: 'gate', threshold: 90, unit: '%',
        cfgKey: 'sell_momentum_trim_pe_pct', sellMode: 'momentum' },
      { name: '自身PE分位(日频)·高档清仓线', role: 'gate', threshold: 95, unit: '%',
        cfgKey: 'sell_momentum_clear_pe_pct', sellMode: 'momentum' },
      { name: 'PE高位连续确认', role: 'gate', threshold: 3, unit: '日',
        cfgKey: 'sell_momentum_confirm_days', sellMode: 'momentum' },
      { name: '自买入峰值回撤', role: 'gate', threshold: 12.5, unit: '%',
        cfgKey: 'sell_momentum_trail_drawdown_pct', sellMode: 'momentum' },
      { name: '路径A·20日收益', role: 'gate', threshold: 0, unit: '%',
        cfgKey: 'sell_momentum_weak_ret20_pct', sellMode: 'momentum' },
      { name: '路径B·60日回撤', role: 'gate', threshold: -8, unit: '%',
        cfgKey: 'sell_momentum_weak_dd60_pct', sellMode: 'momentum' },
    ],
    momentum_features: {
      '2024-01-01': { pe_percentile: 50, ret20: 0.05, ma20: 100, dd60: -0.05 },
      '2024-01-02': { pe_percentile: 95, ret20: 0.05, ma20: 100, dd60: -0.05 },
      '2024-01-03': { pe_percentile: 96, ret20: -0.02, ma20: 108, dd60: -0.09 },
      '2024-01-04': { pe_percentile: 97, ret20: -0.10, ma20: 110, dd60: -0.20 },
    },
  };
  const active = { 'PE高位连续确认': { threshold: 3 } };
  assert.deepEqual(E.recomputeSells(s, s.buys, active), [false, false, false, true]);
  const criteria = E.recomputeSellCriteria(s, s.buys, active)['2024-01-04'];
  assert.equal(criteria[0].detail, '97.0%（需≥95%，高档线）');
  assert.equal(criteria[1].detail, '连续 3 个交易日≥90%（需≥3 日）');
  assert.ok(criteria.some((r) => r.detail === '-10.00%（路径A 需<0.00%）'));
  assert.ok(criteria.some((r) => r.detail === '-13.64%（触发：≤-12.5%）'));
  assert.deepEqual(E.recomputeSells(s, s.buys, { 'PE高位连续确认': { threshold: 4 } }),
    [false, false, false, false]);
  assert.deepEqual(E.recomputeSells(s, s.buys, { '路径A·20日收益': { threshold: -20 } }),
    [false, false, false, true]); // 仍走路径B
  assert.deepEqual(E.recomputeSells(s, s.buys, {
    '路径A·20日收益': { threshold: -20 }, '路径B·60日回撤': { threshold: -30 },
  }), [false, false, false, false]);
  assert.deepEqual(E.recomputeSells(s, s.buys, { '自身PE分位(日频)·估值高位线': { enabled: false } }),
    [false, false, false, false]);
});

test('动量卖点持仓链不按252日截断，长持仓仍可触发并给出实测值', () => {
  const n = 300;
  const dates = Array.from({ length: n }, (_, i) => '2024-' + String(Math.floor(i / 30) + 1).padStart(2, '0') + '-' + String((i % 30) + 1).padStart(2, '0'));
  const closes = Array(n).fill(100);
  const buys = Array(n).fill(false);
  buys[0] = true;
  const sells = Array(n).fill(false);
  const mf = {};
  for (let i = 0; i < n; i++) {
    mf[dates[i]] = { pe_percentile: i < n - 3 ? 50 : 96, ret20: 0.05, ma20: 105, dd60: -0.02 };
  }
  mf[dates[n - 1]] = { pe_percentile: 96, ret20: 0.05, ma20: 105, dd60: -0.10 };
  const s = {
    dates, closes, buys, sells, momentum_features: mf,
    sell_indicators: [
      { name: '自身PE分位(日频)·估值高位线', role: 'gate', threshold: 90, unit: '%',
        cfgKey: 'sell_momentum_trim_pe_pct', sellMode: 'momentum' },
      { name: 'PE高位连续确认', role: 'gate', threshold: 3, unit: '日',
        cfgKey: 'sell_momentum_confirm_days', sellMode: 'momentum' },
      { name: '路径B·60日回撤', role: 'gate', threshold: -8, unit: '%',
        cfgKey: 'sell_momentum_weak_dd60_pct', sellMode: 'momentum' },
    ],
  };
  const active = { 'PE高位连续确认': { threshold: 3 } };
  const rec = E.recomputeSells(s, s.buys, active);
  assert.equal(rec.filter(Boolean).length, 1);
  assert.equal(rec[n - 1], true);
  const rows = E.recomputeSellCriteria(s, s.buys, active)[dates[n - 1]];
  assert.equal(rows[0].detail, '96.0%（需≥90%，估值高位线）');
  assert.equal(rows[1].detail, '连续 3 个交易日≥90%（需≥3 日）');
  assert.ok(rows.some((r) => r.detail === '-10.00%（路径B 需≤-8.00% 且同时收盘<MA20）'));
});

test('移动止盈每个门禁用视为不要求，阈值各自生效且判据行同步省略', () => {
  const s = {
    dates: ['2024-01-01', '2024-01-02', '2024-01-03', '2024-01-04'],
    closes: [100, 150, 180, 160],
    buys: [true, false, false, false],
    sells: [false, false, false, true],
    buy_amounts: [50, 0, 0, 0],
    sell_indicators: [
      { name: '自买入峰值回撤', role: 'gate', threshold: 10, unit: '%',
        cfgKey: 'sell_trailing_drawdown_pct', sellMode: 'trailing' },
      { name: '浮盈', role: 'gate', threshold: 50, unit: '%',
        cfgKey: 'sell_min_unrealized_gain_pct', sellMode: 'trailing' },
      { name: '持有天数', role: 'gate', threshold: 1, unit: '日',
        cfgKey: 'sell_trailing_min_hold_days', sellMode: 'trailing' },
    ],
    sell_replay_state: [
      [null, null, null, 50],
      [100, 150, 1, 0],
      [100, 180, 2, 0],
      [100, 180, 3, 0],
    ],
  };
  // 默认播种状态复现基线卖点（浮盈 60%、回撤 11.11%、持有 3 日）
  assert.deepEqual(E.recomputeSells(s, s.buys, { '自买入峰值回撤': { threshold: 10 } }),
    [false, false, false, true]);
  const rows = E.recomputeSellCriteria(s, s.buys, { '自买入峰值回撤': { threshold: 10 } })['2024-01-04'];
  assert.equal(rows.length, 3);
  assert.equal(rows[0].detail, '60.00%（触发：≥50%）');
  // 关闭任一门都不得回退默认值，也不得清空卖点；判据行省略该门
  for (const name of ['自买入峰值回撤', '浮盈', '持有天数']) {
    const off = { [name]: { enabled: false } };
    assert.equal(E.resolveTrailingSellThresholds(s, off)[
      name === '自买入峰值回撤' ? 'ddPct' : name === '浮盈' ? 'minGain' : 'minHold'
    ], null, name + ' 禁用应为 null');
    assert.equal(E.recomputeSells(s, s.buys, off).filter(Boolean).length > 0, true,
      name + ' 禁用不应清除卖点');
    const allRows = Object.values(E.recomputeSellCriteria(s, s.buys, off)).flat();
    assert.equal(allRows.some(r => r.name === name), false, name + ' 禁用应省略判据行');
  }
  // 每个门阈值收紧到实测值以上都可消除该卖点
  for (const [name, threshold] of [['自买入峰值回撤', 20], ['浮盈', 70], ['持有天数', 5]]) {
    assert.deepEqual(E.recomputeSells(s, s.buys, { [name]: { threshold } }),
      [false, false, false, false], name + ' 收紧应消除卖点');
  }
});

test('移动止盈仅在决策与基线分歧时按图表买点分叉，否则沿用基线持仓状态', () => {
  const s = {
    dates: ['2024-01-01', '2024-01-02', '2024-01-03', '2024-01-04', '2024-01-05', '2024-01-06'],
    closes: [100, 150, 180, 160, 170, 130],
    buys: [true, false, false, true, false, false], // 第 4 日为图表额外买点，基线模拟未买
    sells: [false, false, false, true, false, false],
    buy_amounts: [50, 0, 0, 0, 0],
    sell_indicators: [
      { name: '自买入峰值回撤', role: 'gate', threshold: 10, unit: '%',
        cfgKey: 'sell_trailing_drawdown_pct', sellMode: 'trailing' },
      { name: '浮盈', role: 'gate', threshold: 50, unit: '%',
        cfgKey: 'sell_min_unrealized_gain_pct', sellMode: 'trailing' },
      { name: '持有天数', role: 'gate', threshold: 1, unit: '日',
        cfgKey: 'sell_trailing_min_hold_days', sellMode: 'trailing' },
    ],
    sell_replay_state: [
      [null, null, null, 50],
      [100, 150, 1, 0],
      [100, 180, 2, 0],
      [100, 180, 3, 0],
      [null, null, null, 0],
      [null, null, null, 0],
      [null, null, null, 0],
    ],
  };
  // 基线卖点后沿用基线清仓状态，不被图表额外买点污染
  assert.deepEqual(E.recomputeSells(s, s.buys, { '自买入峰值回撤': { threshold: 10 } }), s.sells);
  // 回撤阈值收紧到 15% 时第 4 日（索引 3）与基线分歧，随后第 4 日图表买点重新建仓
  const changed = E.recomputeSells(s, s.buys, {
    '自买入峰值回撤': { threshold: 15 }, '浮盈': { enabled: false },
  });
  assert.equal(changed[3], false);
  assert.equal(changed[5], true); // 新仓 160→130 触发回撤 18.75%
});

test('动量卖出六个门逐一开关或调阈值均改变卖点或判据', () => {
  const s = {
    dates: ['2024-01-01', '2024-01-02', '2024-01-03', '2024-01-04'],
    closes: [100, 110, 95, 90],
    buys: [true, false, false, false],
    sells: [false, false, false, false],
    sell_indicators: [
      { name: '自身PE分位(日频)·估值高位线', role: 'gate', threshold: 90, unit: '%',
        cfgKey: 'sell_momentum_trim_pe_pct', sellMode: 'momentum' },
      { name: '自身PE分位(日频)·高档清仓线', role: 'gate', threshold: 95, unit: '%',
        cfgKey: 'sell_momentum_clear_pe_pct', sellMode: 'momentum' },
      { name: 'PE高位连续确认', role: 'gate', threshold: 3, unit: '日',
        cfgKey: 'sell_momentum_confirm_days', sellMode: 'momentum' },
      { name: '自买入峰值回撤', role: 'gate', threshold: 12.5, unit: '%',
        cfgKey: 'sell_momentum_trail_drawdown_pct', sellMode: 'momentum' },
      { name: '路径A·20日收益', role: 'gate', threshold: 0, unit: '%',
        cfgKey: 'sell_momentum_weak_ret20_pct', sellMode: 'momentum' },
      { name: '路径B·60日回撤', role: 'gate', threshold: -8, unit: '%',
        cfgKey: 'sell_momentum_weak_dd60_pct', sellMode: 'momentum' },
    ],
    momentum_features: {
      '2024-01-01': { pe_percentile: 50, ret20: 0.05, ma20: 100, dd60: -0.05 },
      '2024-01-02': { pe_percentile: 95, ret20: 0.05, ma20: 100, dd60: -0.05 },
      '2024-01-03': { pe_percentile: 96, ret20: -0.02, ma20: 108, dd60: -0.09 },
      '2024-01-04': { pe_percentile: 97, ret20: -0.10, ma20: 110, dd60: -0.20 },
    },
  };
  const active = { 'PE高位连续确认': { threshold: 3 } };
  const baseSells = E.recomputeSells(s, s.buys, active);
  const baseRows = E.recomputeSellCriteria(s, s.buys, active)['2024-01-04'].map(r => r.detail).join('|');
  // 关闭确认或估值高位门均短路，提前触发卖点
  assert.equal(E.recomputeSells(s, s.buys,
    Object.assign({}, active, { 'PE高位连续确认': { enabled: false } }))[2], true);
  assert.equal(E.recomputeSells(s, s.buys,
    Object.assign({}, active, {
      'PE高位连续确认': { enabled: false },
      '自身PE分位(日频)·估值高位线': { enabled: false },
    }))[2], true);
  assert.equal((E.recomputeSellCriteria(s, s.buys,
    Object.assign({}, active, { '自身PE分位(日频)·估值高位线': { enabled: false } }))['2024-01-04'] || [])
    .some(r => r.name === '自身PE分位(日频)'), false);
  // 其余各门关闭或阈值变化时，卖点或判据明细必须变化
  for (const [name, ov] of [
    ['自身PE分位(日频)·高档清仓线', { '自身PE分位(日频)·高档清仓线': { enabled: false } }],
    ['自买入峰值回撤', { '自买入峰值回撤': { enabled: false } }],
    ['路径A·20日收益', { '路径A·20日收益': { enabled: false } }],
    ['路径B·60日回撤', { '路径B·60日回撤': { enabled: false } }],
  ]) {
    const sells = E.recomputeSells(s, s.buys, Object.assign({}, active, ov));
    const rows = (E.recomputeSellCriteria(s, s.buys, Object.assign({}, active, ov))['2024-01-04'] || [])
      .map(r => r.detail).join('|');
    assert.ok(sells.join(',') !== baseSells.join(',') || rows !== baseRows,
      name + ' 关闭后应改变卖点或判据');
  }
  assert.equal(E.recomputeSellCriteria(s, s.buys,
    Object.assign({}, active, { '自买入峰值回撤': { threshold: 30 } }))['2024-01-04']
    .some(r => r.detail === '-18.18%（触发：≤-30%）'), true);
  assert.equal(E.recomputeSells(s, s.buys,
    Object.assign({}, active, { '路径A·20日收益': { threshold: -20 },
      '路径B·60日回撤': { threshold: -30 } })).filter(Boolean).length, 0);
});

test('双PE清仓卖出开关与清仓线均生效', () => {
  const s = {
    dates: ['2024-01-01', '2024-01-02'],
    closes: [100, 100],
    buys: [true, false],
    sells: [false, true],
    sell_indicators: [
      { name: '双PE清仓', role: 'toggle', sellMode: 'pe_clear' },
      { name: '双PE清仓线', role: 'gate', threshold: 90, op: '≥', unit: '%',
        cfgKey: 'DUAL_PE_CLEAR_SELL_PCT', sellMode: 'pe_clear' },
    ],
    cond_by_date: {
      '2024-01-02': [{ name: '自身PE分位(日频)', detail: '95.0%（触发：>90%）' }],
    },
  };
  assert.deepEqual(E.recomputeSells(s, s.buys, {}), [false, true]);
  assert.deepEqual(E.recomputeSells(s, s.buys, { '双PE清仓线': { threshold: 99 } }), [false, false]);
});
