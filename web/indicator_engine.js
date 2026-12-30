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
  var MA200_POINT_NAME = 'MA200点位';

  function isMa200PointRow(row) {
    if (!row) return false;
    return row.name === MA200_POINT_NAME
      || row.indicator_id === 'ma200_point'
      || !!(row.metric && row.metric.k === 'ma200_point');
  }

  function ma200PointGateEnabled(ov) {
    var o = ov && ov[MA200_POINT_NAME];
    return !(o && o.enabled === false);
  }

  /** 从 cond 行或序列取当日 MA200（短序列无 rolling 时回退 metric.t）。 */
  function ma200ForDay(rows, ma200Val) {
    var m = ma200Val != null ? num(ma200Val) : null;
    if (m != null) return m;
    for (var i = 0; i < (rows || []).length; i++) {
      var r = rows[i];
      if (isMa200PointRow(r) && r.metric && r.metric.t != null) return num(r.metric.t);
    }
    return null;
  }

  /** 当日收盘 ≤ 当日 MA200 点位（逐日动态，不用固定 spinbutton 阈值）。 */
  function ma200PointPassed(closeVal, ma200Val, rows, override) {
    if (override && override.enabled === false) return true;
    var c = num(closeVal);
    var m = ma200ForDay(rows, ma200Val);
    if (c == null || m == null) return false;
    return c <= m + 1e-9;
  }

  function isGateRow(row) {
    if (!row || typeof row !== 'object') return false;
    if (row.aux) return false;
    if (isMa200PointRow(row)) return false;
    var name = String(row.name || '');
    var detail = String(row.detail || '');
    if (SKIP_NAMES[name]) return false;
    if (name === CHAIN_HIGH_NAME || row.indicator_id === 'chain_high_exempt') return false;
    if (SELL_HINT.test(detail)) return false;
    return GATE_HINT.test(detail);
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

  /** 与 Python 硬门 AND 同口径；链高豁免优先，MA200点位按当日 close vs ma200 动态判定。 */
  function evaluateDayBuy(rows, ov, buyMeta, chainHighVal, closeVal, ma200Val, applyMa200Point) {
    rows = rows || [];
    ov = ov || {};
    var close = closeVal != null ? num(closeVal) : (buyMeta && buyMeta.close != null ? num(buyMeta.close) : null);
    var high = chainHighVal != null ? num(chainHighVal) : null;
    var ma200 = ma200Val != null ? num(ma200Val) : null;
    if (chainHighEnabled(ov) && close != null && high != null && close < high - 1e-9) return true;
    if (applyMa200Point && ma200PointGateEnabled(ov) && !ma200PointPassed(close, ma200, rows, ov[MA200_POINT_NAME])) {
      return false;
    }
    if (!overridesActive(ov) && buyMeta && typeof buyMeta.is_buy === 'boolean') {
      return buyMeta.is_buy;
    }
    var gates = [];
    for (var i = 0; i < rows.length; i++) {
      var r = rows[i];
      if (!r || r.aux) continue;
      if (isChainHighExemptRow(r)) continue;
      if (isMa200PointRow(r)) continue;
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
    if (isMa200PointRow(row)) return null;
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
        if (!r || isChainHighExemptRow(r)) continue;
        if (isMa200PointRow(r)) {
          if (!defs[MA200_POINT_NAME]) {
            defs[MA200_POINT_NAME] = {
              threshold: null,
              op: '≤',
              unit: '点',
              kind: 'ma200_point',
              role: 'toggle',
              hint: '收盘≤当日MA200（逐日动态）',
            };
          }
          continue;
        }
        if (!isGateRow(r) || !r.metric || !r.metric.k) continue;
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

  function collectSellIndicatorDefs(series) {
    var defs = {};
    if (series && Array.isArray(series.sell_indicators)) {
      for (var k = 0; k < series.sell_indicators.length; k++) {
        var it = series.sell_indicators[k];
        if (!it || !it.name) continue;
        var isGate = it.role === 'gate';
        defs[it.name] = {
          threshold: isGate ? num(it.threshold) : null,
          op: it.op || (isGate ? '≥' : ''),
          unit: it.unit || '',
          kind: it.kind || '',
          cfgKey: it.cfgKey || '',
          sellMode: it.sellMode || '',
          hint: it.hint || '',
          role: it.role || 'gate',
          tip: it.tip || '',
        };
      }
    }
    return defs;
  }

  function sellModeFromDefs(defs) {
    var keys = Object.keys(defs);
    for (var i = 0; i < keys.length; i++) {
      var m = defs[keys[i]].sellMode;
      if (m) return m;
    }
    return 'trailing';
  }

  function sellOverridesActive(ov) {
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

  function resolvedSellThreshold(sellOv, name, cfgKey, defaultTh) {
    var o = sellOv && (sellOv[name] || (cfgKey && sellOv[cfgKey]));
    if (o && o.enabled === false) return null;
    if (o && o.threshold != null) return num(o.threshold);
    return defaultTh;
  }

  function trailingSellHit(close, cost, peak, minGainPct, ddPct, minHold, daysHeld) {
    if (close == null || cost == null || cost <= 0 || peak == null || peak <= 0) return false;
    if (minGainPct == null || ddPct == null) return false;
    var gain = (close - cost) / cost;
    if (gain < minGainPct / 100.0 - 1e-9) return false;
    if (minHold != null && daysHeld != null && daysHeld < minHold) return false;
    return (peak - close) / peak >= ddPct / 100.0 - 1e-9;
  }

  /** 卖点重算（当前以移动止盈阈值为主；未调卖门时沿用基线 sells）。 */
  function recomputeSells(series, buys, sellOverrides, start, end) {
    var out = [];
    if (!series || !Array.isArray(series.dates)) return out;
    var dates = series.dates;
    var closes = series.closes || [];
    var baseSells = series.sells || [];
    var buyArr = buys || series.buys || [];
    var defs = collectSellIndicatorDefs(series);
    var sellOv = sellOverrides || {};
    if (!Object.keys(defs).length || !sellOverridesActive(sellOv)) {
      for (var z = 0; z < dates.length; z++) out.push(!!baseSells[z]);
      return out;
    }
    var mode = sellModeFromDefs(defs);
    if (mode === 'pe_clear') {
      var defPeLine = defs['双PE清仓线'] && defs['双PE清仓线'].threshold;
      var threshold = resolvedSellThreshold(sellOv, '双PE清仓线', 'DUAL_PE_CLEAR_SELL_PCT', defPeLine);
      var cbd = series.cond_by_date || {};
      if (threshold == null || !isFinite(Number(threshold))) {
        for (var zp2 = 0; zp2 < dates.length; zp2++) out.push(!!baseSells[zp2]);
        return out;
      }
      for (var ip = 0; ip < dates.length; ip++) {
        var dp = String(dates[ip]);
        var inRangeP = (!start || dp >= start) && (!end || dp <= end);
        var dayRows = cbd[dp] || [];
        var peHit = false;
        for (var rp = 0; rp < dayRows.length; rp++) {
          var row = dayRows[rp];
          if (row && !row.aux && /PE分位/.test(String(row.name || ''))
              && /触发：|需[≥>]/.test(String(row.detail || ''))) {
            var reading = /^([0-9.]+)%/.exec(String(row.detail || '').trim());
            if (reading && Number(reading[1]) > threshold) {
              peHit = true;
              break;
            }
          }
        }
        out.push(inRangeP ? peHit : !!baseSells[ip]);
      }
      return out;
    }
    if (mode !== 'trailing') {
      for (var z2 = 0; z2 < dates.length; z2++) out.push(!!baseSells[z2]);
      return out;
    }
    var defGain = (defs['浮盈'] && defs['浮盈'].threshold)
      || (defs['最低浮盈'] && defs['最低浮盈'].threshold);
    var defDd = (defs['自买入峰值回撤'] && defs['自买入峰值回撤'].threshold)
      || (defs['峰值回撤'] && defs['峰值回撤'].threshold);
    var defHold = (defs['持有天数'] && defs['持有天数'].threshold)
      || (defs['最短持有'] && defs['最短持有'].threshold);
    var minGain = resolvedSellThreshold(sellOv, '浮盈', 'sell_min_unrealized_gain_pct', defGain);
    if (minGain == null) {
      minGain = resolvedSellThreshold(sellOv, '最低浮盈', 'sell_min_unrealized_gain_pct', defGain);
    }
    var ddPct = resolvedSellThreshold(sellOv, '自买入峰值回撤', 'sell_trailing_drawdown_pct', defDd);
    if (ddPct == null) {
      ddPct = resolvedSellThreshold(sellOv, '峰值回撤', 'sell_trailing_drawdown_pct', defDd);
    }
    var minHold = resolvedSellThreshold(sellOv, '持有天数', 'sell_trailing_min_hold_days', defHold);
    if (minHold == null) {
      minHold = resolvedSellThreshold(sellOv, '最短持有', 'sell_trailing_min_hold_days', defHold);
    }
    var cost = 0;
    var peak = 0;
    var buyDay = null;
    var soldSince = true;
    for (var i = 0; i < dates.length; i++) {
      var d = String(dates[i]);
      var inRange = (!start || d >= start) && (!end || d <= end);
      var close = num(closes[i]);
      var isBuy = !!buyArr[i];
      if (isBuy && close != null) {
        if (cost <= 0 || soldSince) {
          cost = close;
          peak = close;
          buyDay = i;
          soldSince = false;
        } else {
          cost = (cost + close) / 2;
          peak = Math.max(peak, close);
        }
      } else if (cost > 0 && close != null) {
        peak = Math.max(peak, close);
      }
      var isSell = false;
      if (cost > 0 && !soldSince && close != null) {
        var daysHeld = buyDay != null ? i - buyDay : null;
        if (trailingSellHit(close, cost, peak, minGain, ddPct, minHold, daysHeld)) {
          isSell = true;
          cost = 0;
          peak = 0;
          buyDay = null;
          soldSince = true;
        }
      }
      out.push(inRange ? isSell : !!baseSells[i]);
    }
    return out;
  }

  function formatSellConditionDetail(detail, series, sellOverrides) {
    if (!detail) return detail;
    var defs = collectSellIndicatorDefs(series);
    if (!Object.keys(defs).length) return detail;
    var sellOv = sellOverrides || {};
    var s = String(detail);
    var defGainF = (defs['浮盈'] || defs['最低浮盈'] || {}).threshold;
    var defDdF = (defs['自买入峰值回撤'] || defs['峰值回撤'] || {}).threshold;
    var defHoldF = (defs['持有天数'] || defs['最短持有'] || {}).threshold;
    var gain = resolvedSellThreshold(sellOv, '浮盈', 'sell_min_unrealized_gain_pct', defGainF);
    if (gain == null) gain = resolvedSellThreshold(sellOv, '最低浮盈', 'sell_min_unrealized_gain_pct', defGainF);
    var dd = resolvedSellThreshold(sellOv, '自买入峰值回撤', 'sell_trailing_drawdown_pct', defDdF);
    if (dd == null) dd = resolvedSellThreshold(sellOv, '峰值回撤', 'sell_trailing_drawdown_pct', defDdF);
    var hold = resolvedSellThreshold(sellOv, '持有天数', 'sell_trailing_min_hold_days', defHoldF);
    if (hold == null) hold = resolvedSellThreshold(sellOv, '最短持有', 'sell_trailing_min_hold_days', defHoldF);
    if (gain != null) s = s.replace(/浮盈[≥>]\s*\d+(?:\.\d+)?%/g, '浮盈≥' + Math.round(gain) + '%');
    if (dd != null) {
      s = s.replace(/自峰值回撤[≥>]\s*\d+(?:\.\d+)?%/g, '自峰值回撤≥' + Math.round(dd) + '%');
      s = s.replace(/回撤[≥>]\s*\d+(?:\.\d+)?%/g, '回撤≥' + Math.round(dd) + '%');
    }
    if (hold != null) s = s.replace(/持有[≥>]\s*\d+日/g, '持有≥' + Math.round(hold) + '日');
    if (/触发需浮盈[≥>]\s*\d+(?:\.\d+)?%/.test(s)) {
      var parts = [];
      if (gain != null) parts.push('浮盈≥' + Math.round(gain) + '%');
      if (dd != null) parts.push('自峰值回撤≥' + Math.round(dd) + '%');
      if (hold != null) parts.push('持有≥' + Math.round(hold) + '日');
      if (parts.length) s = '触发需' + parts.join('、') + '（当前未触发）';
    }
    var peLine = resolvedSellThreshold(sellOv, '双PE清仓线', 'DUAL_PE_CLEAR_SELL_PCT',
      defs['双PE清仓线'] && defs['双PE清仓线'].threshold);
    if (peLine != null) {
      s = s.replace(/PE分位>\d+(?:\.\d+)?%/g, 'PE分位>' + Math.round(peLine) + '%');
      s = s.replace(/触发：>\s*\d+(?:\.\d+)?%/g, '触发：>' + Math.round(peLine) + '%');
      if (/全指或自身PE分位>/.test(s)) {
        s = '全指或自身PE分位>' + Math.round(peLine) + '%';
      }
    }
    var trimPe = resolvedSellThreshold(sellOv, '自身PE分位(日频)·估值高位线', 'sell_momentum_trim_pe_pct',
      (defs['自身PE分位(日频)·估值高位线'] || defs['减仓PE分位'] || {}).threshold);
    var confirmDays = resolvedSellThreshold(sellOv, '高位确认天数', 'sell_momentum_confirm_days',
      (defs['PE高位连续确认'] || defs['高位确认天数'] || {}).threshold);
    if (confirmDays == null) {
      confirmDays = resolvedSellThreshold(sellOv, 'PE高位连续确认', 'sell_momentum_confirm_days',
        (defs['PE高位连续确认'] || {}).threshold);
    }
    if (trimPe != null) {
      s = s.replace(/需≥\d+(?:\.\d+)?%，估值高位线/g, '需≥' + Math.round(trimPe) + '%，估值高位线');
      s = s.replace(/（需≥\d+(?:\.\d+)?%，高档线）/g, function (m) {
        var c = resolvedSellThreshold(sellOv, '清仓PE分位', 'sell_momentum_clear_pe_pct',
          defs['清仓PE分位'] && defs['清仓PE分位'].threshold);
        return c != null ? '（需≥' + Math.round(c) + '%，高档线）' : m;
      });
    }
    if (confirmDays != null) {
      s = s.replace(/需≥\d+ 日/g, '需≥' + Math.round(confirmDays) + ' 日');
      s = s.replace(/（需≥\d+ 日）/g, '（需≥' + Math.round(confirmDays) + ' 日）');
    }
    return s;
  }

  /** 逐日重算买点；removed/added 始终相对基线 series.buys。 */
  function recomputeBuys(series, overrides, start, end) {
    var out = { dates: [], closes: [], buys: [], sells: [], removed: [], added: [], mismatch: false };
    if (!series || !Array.isArray(series.dates)) return out;
    var cbd = series.cond_by_date || {};
    var metaByDate = series.buy_meta_by_date || {};
    var chainHighBy = series.chain_high_by_date || {};
    var ov = overrides || {};
    var dates = series.dates, closes = series.closes, baseBuys = series.buys, sells = series.sells;
    var ma200s = series.ma200 || [];
    var chainHighActive = false;
    var chainHighVal = null;
    var hasOverrides = overridesActive(ov);
    var applyMa200Point = !!collectIndicatorDefs(series)[MA200_POINT_NAME];

    for (var i = 0; i < dates.length; i++) {
      var d = String(dates[i]);
      var inRange = (!start || d >= start) && (!end || d <= end);
      var isSell = !!(sells && sells[i]);
      var base = !!(baseBuys && baseBuys[i]);
      if (isSell) {
        chainHighActive = false;
        chainHighVal = null;
      }
      var close = closes ? num(closes[i]) : null;
      // 有阈值覆盖时买入链状态必须从全序列首日按当前阈值重放，
      // 不能沿用基线静态 chain_high_by_date（否则已移除的建仓买入会残留旧链高）。
      var chainHighNow = hasOverrides ? (chainHighActive ? chainHighVal : null)
        : (chainHighBy[d] != null ? num(chainHighBy[d]) : null);
      var ma200 = ma200s[i] != null ? num(ma200s[i]) : null;
      var now = !isSell && evaluateDayBuy(cbd[d], ov, metaByDate[d], chainHighNow, close, ma200, applyMa200Point);
      if (hasOverrides && now && close != null) {
        if (!chainHighActive) {
          chainHighActive = true;
          chainHighVal = close;
        } else {
          chainHighVal = Math.max(chainHighVal, close);
        }
      }
      if (!inRange) continue;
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
    var chainHighBy = series.chain_high_by_date || {};
    var dates = series.dates, baseBuys = series.buys, sells = series.sells;
    var ma200s = series.ma200 || [];
    var closes = series.closes || [];
    var applyMa200Point = !!collectIndicatorDefs(series)[MA200_POINT_NAME];
    var bad = 0;
    for (var i = 0; i < dates.length; i++) {
      var d = String(dates[i]);
      if (start && d < start) continue;
      if (end && d > end) continue;
      if (sells && sells[i]) continue; // 卖出日 cond_json 为卖出判据，不参与买门
      var ch = chainHighBy[d] != null ? num(chainHighBy[d]) : null;
      var close = closes[i] != null ? num(closes[i]) : null;
      var ma200 = ma200s[i] != null ? num(ma200s[i]) : null;
      var now = evaluateDayBuy(cbd[d], {}, metaByDate[d], ch, close, ma200, applyMa200Point);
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
    isMa200PointRow: isMa200PointRow,
    ma200PointPassed: ma200PointPassed,
    isChainHighExemptRow: isChainHighExemptRow,
    chainHighEnabled: chainHighEnabled,
    gatePassed: gatePassed,
    evalMetric: evalMetric,
    impliedHigh: impliedHigh,
    collectIndicatorDefs: collectIndicatorDefs,
    recomputeBuys: recomputeBuys,
    collectSellIndicatorDefs: collectSellIndicatorDefs,
    recomputeSells: recomputeSells,
    formatSellConditionDetail: formatSellConditionDetail,
    baselineMismatch: baselineMismatch,
    normalizeCompareSeries: normalizeCompareSeries,
  };

  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.IndicatorEngine = api;
})(typeof window !== 'undefined' ? window : globalThis);
