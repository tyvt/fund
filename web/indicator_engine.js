/* 回测面板指标开关/阈值实时重算引擎（纯函数，无外部依赖）。
 * 内嵌到单文件 HTML 时保留 INDICATOR_ENGINE_START/END 标记；Node 下可直接 require。
 * metric 结构（由 Python 侧 _parse_indicator_metric 生成）：
 *   {k: 'compare'|'low_pct'|'range_pct'|'high_dd'|'ceil_alias',
 *    v: 读数, t: 默认阈值, o: '≤'|'≥', u: 单位, l: 低点, h: 高点, c: 收盘,
 *    f: 趋势熔断默认阈值(仅 ceil_alias)}
 */
(function (root) {
  'use strict';

  var SKIP_NAMES = {
    '回撤加码': true,
    '转弱判定规则': true,
    '路径A·20日收益': true,
    '路径B·收盘vs MA20': true,
    '路径B·60日回撤': true,
    '趋势转弱': true,
    'PE高位连续确认': true,
    '买入上限': true, // 与「趋势熔断」同一条件的价格别名，由控件联动
  };

  var GATE_HINT = /需≤|需≥|买入需≤|收盘≤此价|需<|需>/;
  var SELL_HINT = /触发：|本卖点走|已满足路径/;
  var CHAIN_HIGH_NAME = '上次连续买入最高点';

  function isGateRow(row) {
    if (!row || typeof row !== 'object') return false;
    if (row.aux) return false;
    var name = String(row.name || '');
    var detail = String(row.detail || '');
    if (SKIP_NAMES[name]) return false;
    if (name === CHAIN_HIGH_NAME || row.indicator_id === 'chain_high_exempt') return false;
    if (SELL_HINT.test(detail)) return false;
    return GATE_HINT.test(detail);
  }

  function isChainLowExemptRow(row) {
    if (!row) return false;
    if (row.name === '买入链内低点涨幅') return true;
    var m = row.metric;
    return !!(m && m.k === 'chain_exempt');
  }

  function isChainHighExemptRow(row) {
    if (!row) return false;
    return row.name === CHAIN_HIGH_NAME
      || row.indicator_id === 'chain_high_exempt'
      || !!(row.metric && row.metric.k === 'chain_high');
  }

  function chainHighEnabled(ov) {
    var o = ov && ov[CHAIN_HIGH_NAME];
    return !(o && o.enabled === false);
  }

  function chainExemptThreshold(rows, ov) {
    var name = '买入链内低点涨幅';
    var o = ov && ov[name];
    if (o && o.enabled === false) return null;
    if (o && o.threshold != null) return num(o.threshold);
    for (var i = 0; i < (rows || []).length; i++) {
      var r = rows[i];
      if (!isChainLowExemptRow(r) || !r.metric) continue;
      return num(r.metric.t);
    }
    if (root.__ADVICE_INLINE__ && root.__ADVICE_INLINE__.config) {
      var g = num(root.__ADVICE_INLINE__.config.BUY_LOW_DROP_EXEMPT_MAX_PCT);
      if (g != null) return g * 100;
    }
    return 10;
  }

  /** 链内新低≤阈值豁免仅适用于 A 股宽基/创业板，代码集合由 Python 单一来源下发。
   *  有 code 但配置缺失时一律拒绝；无 code 的合成单测默认允许。 */
  function chainExemptEligible(series) {
    var code = series && series.code != null ? String(series.code) : '';
    if (!code) return true;
    var cfg = root.__ADVICE_INLINE__ && root.__ADVICE_INLINE__.config;
    var codes = cfg && cfg.chain_exempt_codes;
    return Array.isArray(codes) && codes.map(String).indexOf(code) >= 0;
  }

  function isHardGateRow(row) {
    return !!(row && (row.hard_gate || row.hardGate));
  }

  function overridesActive(ov) {
    if (!ov || typeof ov !== 'object') return false;
    var keys = Object.keys(ov);
    for (var i = 0; i < keys.length; i++) {
      var o = ov[keys[i]];
      if (!o || typeof o !== 'object') continue;
      if (o.enabled === false) return true;
      if (o.threshold != null && Number(o.threshold) === Number(o.threshold)) return true;
    }
    return false;
  }

  /** 与 Python 硬门 AND 同口径（无 overrides 时）；有 buy_meta 且默认参数则直接信任 is_buy。 */
  function evaluateDayBuy(rows, ov, buyMeta, sinceBuyPct, chainEligible, chainHighVal, closeVal) {
    rows = rows || [];
    ov = ov || {};
    var close = closeVal != null ? num(closeVal) : (buyMeta && buyMeta.close != null ? num(buyMeta.close) : null);
    var high = chainHighVal != null ? num(chainHighVal) : null;
    if (chainHighEnabled(ov) && close != null && high != null && close < high - 1e-9) return true;
    if (!overridesActive(ov) && buyMeta && typeof buyMeta.is_buy === 'boolean') {
      return buyMeta.is_buy;
    }
    if (chainEligible !== false && overridesActive(ov)) {
      var thPct = chainExemptThreshold(rows, ov);
      if (thPct != null && sinceBuyPct != null && isFinite(sinceBuyPct)) {
        if (sinceBuyPct <= thPct / 100 + 1e-9) return true;
      }
    }
    var gates = [];
    for (var i = 0; i < rows.length; i++) {
      var r = rows[i];
      if (!r || r.aux) continue;
      if (isChainLowExemptRow(r)) continue;
      if (isChainHighExemptRow(r)) continue;
      if (isHardGateRow(r) || isGateRow(r)) gates.push(r);
    }
    if (!gates.length) return false;
    for (var g = 0; g < gates.length; g++) {
      var gp = gatePassed(gates[g], ov[gates[g].name]);
      if (gp === false) return false;
      if (gp == null) return false;
    }
    return true;
  }

  function num(v) {
    if (v == null || v === '') return null;
    var n = Number(v);
    return isFinite(n) ? n : null;
  }

  /** 取某门当前通过态：默认阈值沿用基线 passed（避免展示四舍五入导致边界失配）；
   *  开关关闭视为通过；阈值改动后按结构化 metric 重算。 */
  function gatePassed(row, override) {
    var m = row && row.metric;
    if (!m || !m.k) return null;
    if (override && override.enabled === false) return true;
    var th = override && override.threshold != null ? num(override.threshold) : null;
    if (th == null || Math.abs(th - num(m.t)) < 1e-9) return !!row.passed;
    return evalMetric(row, { enabled: true, threshold: th });
  }

  /** 按给定阈值直接由结构化 metric 重算通过态（无 metric 返回 null）。 */
  function evalMetric(row, override) {
    var m = row && row.metric;
    if (!m || !m.k) return null;
    if (override && override.enabled === false) return true;
    var th = override && override.threshold != null ? num(override.threshold) : num(m.t);
    if (th == null) return null;
    var eps = 1e-9;
    if (m.k === 'compare') {
      var v = num(m.v);
      if (v == null) return false; // 读数缺失（例如 '—'）视为不通过
      return m.o === '≥' || m.o === '>' ? v >= th - eps : v <= th + eps;
    }
    var close = num(m.c), low = num(m.l), high = num(m.h);
    if (close == null) return false;
    if (m.k === 'low_pct') {
      if (low == null || low <= 0) return false;
      return (close / low - 1) * 100 <= th + eps;
    }
    if (m.k === 'range_pct') {
      if (low == null || high == null || high <= low) return false;
      return (close - low) / (high - low) * 100 <= th + eps;
    }
    if (m.k === 'high_dd') {
      if (high == null || high <= 0) return false;
      return (1 - close / high) * 100 >= th - eps;
    }
    if (m.k === 'chain_exempt') {
      var cv = num(m.v);
      if (cv == null) return true;
      return cv <= th + eps;
    }
    return null;
  }

  /** 计算某日期的隐含高点（供「买入上限」价格别名联动「趋势熔断」阈值）。 */
  function impliedHigh(rows) {
    var fuse = null, ceil = null;
    for (var i = 0; i < (rows || []).length; i++) {
      if (rows[i].name === '趋势熔断' && rows[i].metric) fuse = rows[i].metric;
      if (rows[i].name === '买入上限' && rows[i].metric) ceil = rows[i].metric;
    }
    if (!fuse || !ceil || fuse.t == null || ceil.t == null) return null;
    var f = num(fuse.t), c = num(ceil.t);
    if (f == null || c == null || f >= 100) return null;
    return c / (1 - f / 100);
  }

  /** 提取某指数默认阈值定义（按指标名，取最近一次定义）。 */
  function collectIndicatorDefs(series) {
    var defs = {};
    // 当日建议下发的显式清单是唯一来源：保留顺序，info 只读，空清单也不得回退扫历史。
    if (series && Array.isArray(series.indicators)) {
      for (var k = 0; k < series.indicators.length; k++) {
        var it = series.indicators[k];
        if (!it || !it.name) continue;
        var isGate = it.role === 'gate';
        defs[it.name] = {
          threshold: isGate ? num(it.threshold) : null,
          op: it.op || (isGate ? '≤' : ''),
          unit: it.unit || '',
          kind: it.kind || '',
          hint: it.hint || '',
          role: it.role || 'gate',
          detail: it.detail || '',
          tip: it.tip || '',
          degraded: !!it.degraded,
        };
      }
      return defs;
    }
    var cbd = (series && series.cond_by_date) || {};
    var dates = Object.keys(cbd).sort().reverse();
    for (var di = 0; di < dates.length; di++) {
      var rows = cbd[dates[di]] || [];
      for (var i = 0; i < rows.length; i++) {
        var r = rows[i];
        if (!r || isChainHighExemptRow(r) || !isGateRow(r) || !r.metric || !r.metric.k) continue;
        var name = r.name;
        if (!defs[name]) {
          defs[name] = {
            threshold: num(r.metric.t),
            op: r.metric.o || '≤',
            unit: r.metric.u || '',
            kind: r.metric.k,
          };
        }
      }
    }
    return defs;
  }

  /** 逐日重算买点；removed/added 始终相对基线 series.buys。 */
  function recomputeBuys(series, overrides, start, end) {
    var out = { dates: [], closes: [], buys: [], sells: [], removed: [], added: [], mismatch: false };
    if (!series || !Array.isArray(series.dates)) return out;
    var cbd = series.cond_by_date || {};
    var metaByDate = series.buy_meta_by_date || {};
    var sinceBy = series.since_buy_pct_by_date || {};
    var chainHighBy = series.chain_high_by_date || {};
    var ov = overrides || {};
    var dates = series.dates, closes = series.closes, baseBuys = series.buys, sells = series.sells;
    var chainEligible = chainExemptEligible(series);
    var coupled = overridesActive(ov) && chainEligible;
    var chainActive = false;
    var chainLow = null;
    var chainHighActive = false;
    var chainHighVal = null;
    var hasOverrides = overridesActive(ov);
    var sampleRows = cbd[dates[0]] || cbd[String(dates[0])] || [];
    for (var sk = 0; sk < dates.length && !sampleRows.length; sk++) {
      sampleRows = cbd[String(dates[sk])] || [];
    }
    var chainThPct = chainExemptThreshold(sampleRows, ov);
    var chainLimit = chainThPct != null ? chainThPct / 100 : 0.1;
    var chainGateOff = !!(ov['买入链内低点涨幅'] && ov['买入链内低点涨幅'].enabled === false);
    var eps = 1e-9;

    function clearChain() {
      chainActive = false;
      chainLow = null;
    }

    function sinceFromChain(close) {
      if (!chainActive || chainLow == null || close == null) return null;
      if (!(chainLow > 0)) return null;
      return close / chainLow - 1;
    }

    function breakChainIfOver(sincePct) {
      if (chainGateOff) return;
      if (sincePct != null && sincePct >= chainLimit - eps) clearChain();
    }

    for (var i = 0; i < dates.length; i++) {
      var d = String(dates[i]);
      if (start && d < start) continue;
      if (end && d > end) continue;
      var isSell = !!(sells && sells[i]);
      var base = !!(baseBuys && baseBuys[i]);
      if (isSell) {
        clearChain();
        chainHighActive = false;
        chainHighVal = null;
      }
      var close = closes ? num(closes[i]) : null;
      var chainHighNow = chainHighActive ? chainHighVal
        : (chainHighBy[d] != null ? num(chainHighBy[d]) : null);
      var sincePct = null;
      if (coupled) {
        sincePct = sinceFromChain(close);
        breakChainIfOver(sincePct);
        sincePct = sinceFromChain(close);
      } else {
        sincePct = sinceBy[d] != null ? num(sinceBy[d]) : null;
      }
      var now = !isSell && evaluateDayBuy(cbd[d], ov, metaByDate[d], sincePct, chainEligible, chainHighNow, close);
      if (hasOverrides && now && close != null) {
        if (!chainHighActive) {
          chainHighActive = true;
          chainHighVal = close;
        } else {
          chainHighVal = Math.max(chainHighVal, close);
        }
      }
      if (coupled && now && close != null) {
        if (!chainActive) {
          chainActive = true;
          chainLow = close;
        } else {
          chainLow = Math.min(chainLow, close);
        }
        var afterBuy = sinceFromChain(close);
        breakChainIfOver(afterBuy);
      }
      out.dates.push(d);
      out.closes.push(closes ? closes[i] : null);
      out.buys.push(now);
      out.sells.push(isSell);
      if (base && !now) out.removed.push([d, closes ? closes[i] : null]);
      if (!base && now) out.added.push([d, closes ? closes[i] : null]);
    }
    out.mismatch = baselineMismatch(series, start, end) > 0;
    return out;
  }

  /** 基线一致性校验：默认 overrides 下重算 buys 与 series.buys 逐日比对。 */
  function baselineMismatch(series, start, end) {
    if (!series || !Array.isArray(series.dates)) return 0;
    var cbd = series.cond_by_date || {};
    var metaByDate = series.buy_meta_by_date || {};
    var sinceBy = series.since_buy_pct_by_date || {};
    var chainHighBy = series.chain_high_by_date || {};
    var dates = series.dates, baseBuys = series.buys, sells = series.sells;
    var bad = 0;
    for (var i = 0; i < dates.length; i++) {
      var d = String(dates[i]);
      if (start && d < start) continue;
      if (end && d > end) continue;
      if (sells && sells[i]) continue; // 卖出日 cond_json 为卖出判据，不参与买门
      var sincePct = sinceBy[d] != null ? num(sinceBy[d]) : null;
      var ch = chainHighBy[d] != null ? num(chainHighBy[d]) : null;
      var now = evaluateDayBuy(cbd[d], {}, metaByDate[d], sincePct, chainExemptEligible(series), ch);
      if (now !== !!(baseBuys && baseBuys[i])) bad++;
    }
    return bad;
  }

  /** 多指数对比：以区间内有数据的最长历史为轴，各指数从自身首个有效收盘归一化为 100。
   *  较短指数在自身首末有效日之间沿用最近有效收盘，区间外留空；信号只取实际日期。 */
  function normalizeCompareSeries(entries, start, end) {
    var active = [];
    for (var e = 0; e < (entries || []).length; e++) {
      var entry = entries[e];
      if (!entry || !Array.isArray(entry.dates) || !Array.isArray(entry.closes)) continue;
      var byDate = new Map();
      var first = null, last = null, count = 0;
      for (var i = 0; i < entry.dates.length; i++) {
        var date = String(entry.dates[i]);
        if (start && date < start) continue;
        if (end && date > end) continue;
        var close = entry.closes[i];
        var valid = typeof close === 'number' && isFinite(close) && close > 0;
        byDate.set(date, { close: valid ? close : null, index: i });
        if (valid) {
          if (first == null || date < first) first = date;
          if (last == null || date > last) last = date;
          count++;
        }
      }
      if (first != null) active.push({ entry: entry, byDate: byDate, first: first, last: last, count: count });
    }
    if (!active.length) return null;
    active.sort(function (a, b) {
      if (a.first !== b.first) return a.first < b.first ? -1 : 1;
      return b.count - a.count;
    });
    var reference = active[0];
    var labels = reference.entry.dates.filter(function (date) {
      var d = String(date);
      if (start && d < start) return false;
      if (end && d > end) return false;
      var item = reference.byDate.get(d);
      return !!(item && item.close != null);
    }).map(String);
    if (!labels.length) return null;
    var series = [];
    for (var a = 0; a < active.length; a++) {
      var cur = active[a];
      var base = cur.byDate.get(cur.first).close;
      var lastClose = null;
      var out = { code: cur.entry.code, name: cur.entry.name || cur.entry.code,
        color: cur.entry.color, values: [], raw: [], buys: [], sells: [], removed: [], added: [] };
      for (var k = 0; k < labels.length; k++) {
        var d = labels[k];
        var item = cur.byDate.get(d);
        var actual = !!(item && item.close != null);
        if (actual) lastClose = item.close;
        var inside = d >= cur.first && d <= cur.last;
        var shown = actual ? item.close : (inside ? lastClose : null);
        out.values.push(shown == null ? null : shown / base * 100);
        out.raw.push(shown);
        out.buys.push(!!(actual && cur.entry.buys && cur.entry.buys[item.index]));
        out.sells.push(!!(actual && cur.entry.sells && cur.entry.sells[item.index]));
        out.removed.push(!!(actual && cur.entry.removed && cur.entry.removed[item.index]));
        out.added.push(!!(actual && cur.entry.added && cur.entry.added[item.index]));
      }
      series.push(out);
    }
    return { labels: labels, series: series };
  }

  var api = {
    SKIP_NAMES: SKIP_NAMES,
    isGateRow: isGateRow,
    isChainHighExemptRow: isChainHighExemptRow,
    chainHighEnabled: chainHighEnabled,
    gatePassed: gatePassed,
    evalMetric: evalMetric,
    impliedHigh: impliedHigh,
    collectIndicatorDefs: collectIndicatorDefs,
    recomputeBuys: recomputeBuys,
    baselineMismatch: baselineMismatch,
    normalizeCompareSeries: normalizeCompareSeries,
  };

  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.IndicatorEngine = api;
})(typeof window !== 'undefined' ? window : globalThis);
