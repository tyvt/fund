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

  function dayDiffDays(a, b) {
    var ta = Date.parse(String(a).slice(0, 10) + 'T00:00:00Z');
    var tb = Date.parse(String(b).slice(0, 10) + 'T00:00:00Z');
    return isFinite(ta) && isFinite(tb) ? Math.round((ta - tb) / 86400000) : null;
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
    // 勾选关闭的门槛视为「不要求」，而非恢复默认值或拦截全部卖出
    if (minGainPct != null && (close - cost) / cost < minGainPct / 100.0 - 1e-9) return false;
    if (minHold != null && daysHeld != null && daysHeld < minHold) return false;
    if (ddPct != null && (peak - close) / peak < ddPct / 100.0 - 1e-9) return false;
    return true;
  }

  /** 卖点重算（当前以移动止盈阈值为主；未调卖门时沿用基线 sells）。 */
  function resolveTrailingSellThresholds(series, sellOverrides) {
    var defs = collectSellIndicatorDefs(series);
    if (sellModeFromDefs(defs) !== 'trailing') return null;
    var sellOv = sellOverrides || {};
    function resolveGate(names, cfgKey) {
      var disabled = false;
      var threshold = null;
      for (var i = 0; i < names.length; i++) {
        var o = sellOv[names[i]] || sellOv[cfgKey];
        if (o && o.enabled === false) disabled = true;
        if (o && o.threshold != null && Number(o.threshold) === Number(o.threshold)) {
          threshold = num(o.threshold);
        }
        if (defs[names[i]] && defs[names[i]].threshold != null && threshold == null) {
          threshold = num(defs[names[i]].threshold);
        }
      }
      return disabled ? null : threshold;
    }
    var minGain = resolveGate(['浮盈', '最低浮盈'], 'sell_min_unrealized_gain_pct');
    var ddPct = resolveGate(['自买入峰值回撤', '峰值回撤'], 'sell_trailing_drawdown_pct');
    var minHold = resolveGate(['持有天数', '最短持有'], 'sell_trailing_min_hold_days');
    return { minGain: minGain, ddPct: ddPct, minHold: minHold };
  }

  function trailingSellCriteriaRows(close, cost, peak, minGain, ddPct, minHold, daysHeld) {
    var gainPct = (close - cost) / cost * 100;
    var dd = peak > 0 ? (peak - close) / peak * 100 : 0;
    var rows = [];
    if (minGain != null) {
      rows.push({
        name: '浮盈',
        passed: gainPct >= minGain - 1e-7,
        detail: gainPct.toFixed(2) + '%（触发：≥' + minGain + '%）',
      });
    }
    if (ddPct != null) {
      rows.push({
        name: '自买入峰值回撤',
        passed: dd >= ddPct - 1e-7,
        detail: '-' + dd.toFixed(2) + '%（触发：≤-' + ddPct + '%）',
      });
    }
    if (minHold != null) {
      rows.push({
        name: '持有天数',
        passed: daysHeld >= minHold,
        detail: daysHeld + '日（触发：≥' + minHold + '日）',
      });
    }
    return rows;
  }

  function replayTrailingSell(series, buys, th, start, end) {
    var dates = series.dates;
    var closes = series.closes || [];
    var baseSells = series.sells || [];
    var buyArr = buys || series.buys || [];
    var state = Array.isArray(series.sell_replay_state) ? series.sell_replay_state : [];
    var useSeed = state.length === dates.length;
    var out = [];
    var detailsByDate = {};
    var cost = 0;
    var units = 0;
    var peak = 0;
    var lastBuyDate = null;
    var soldSince = true;
    var diverged = !useSeed;
    for (var i = 0; i < dates.length; i++) {
      var d = String(dates[i]);
      var inRange = (!start || d >= start) && (!end || d <= end);
      var close = num(closes[i]);
      var isBuy = !!buyArr[i];
      var row = state[i] || [];
      var avgCost = null;
      var daysHeld = null;
      if (!diverged) {
        // 以 Python simulate_trades_trailing 的逐日持仓状态播种，
        // 确保默认阈值下重放结果与 charts JSON 基线卖点完全一致。
        if (row[0] != null && Number(row[0]) > 0) {
          avgCost = Number(row[0]);
          cost = 1;
          units = 1 / avgCost;
          peak = Number(row[1]) || close;
          daysHeld = row[2] != null ? Number(row[2]) : null;
          soldSince = false;
        } else {
          cost = 0;
          units = 0;
          peak = 0;
          soldSince = true;
        }
      } else {
        if (!soldSince && units > 0 && close != null) peak = Math.max(peak, close);
        avgCost = units > 0 ? cost / units : null;
        daysHeld = lastBuyDate != null ? dayDiffDays(d, lastBuyDate) : null;
      }
      var isSell = false;
      if (!soldSince && close != null && avgCost != null && avgCost > 0 && peak > 0) {
        isSell = trailingSellHit(close, avgCost, peak, th.minGain, th.ddPct, th.minHold, daysHeld);
      }
      if (isSell) {
        if (avgCost != null && daysHeld != null) {
          detailsByDate[d] = trailingSellCriteriaRows(
            close, avgCost, peak, th.minGain, th.ddPct, th.minHold, daysHeld);
        }
        cost = 0;
        units = 0;
        peak = 0;
        lastBuyDate = null;
        soldSince = true;
      }
      if (isSell !== !!baseSells[i]) diverged = true;
      if (diverged && !isSell && isBuy && close != null && close > 0) {
        var fallbackAmt = series.buy_amount && series.buy_amount[i] != null
          ? num(series.buy_amount[i]) : 50;
        var amt = row[3] > 0 ? Number(row[3]) : (fallbackAmt || 50);
        if (amt != null && amt > 0) {
          var fresh = soldSince || units <= 0;
          cost += amt;
          units += amt / close;
          peak = fresh ? close : Math.max(peak, close);
          lastBuyDate = d;
          soldSince = false;
        }
      }
      out.push(inRange ? isSell : !!baseSells[i]);
    }
    return { sells: out, detailsByDate: detailsByDate };
  }

  function resolveMomentumSellThresholds(series, sellOverrides) {
    var defs = collectSellIndicatorDefs(series);
    if (sellModeFromDefs(defs) !== 'momentum') return null;
    var sellOv = sellOverrides || {};
    var trimName = '自身PE分位(日频)·估值高位线';
    var clearName = '自身PE分位(日频)·高档清仓线';
    var confirmName = 'PE高位连续确认';
    var ddName = '自买入峰值回撤';
    var retName = '路径A·20日收益';
    var weakDdName = '路径B·60日回撤';
    function ovOf(name, cfgKey) {
      return sellOv[name] || (cfgKey && sellOv[cfgKey]) || {};
    }
    var trimOff = ovOf(trimName, 'sell_momentum_trim_pe_pct').enabled === false;
    return {
      trimEnabled: !trimOff,
      trim: resolvedSellThreshold(sellOv, trimName, 'sell_momentum_trim_pe_pct',
        (defs[trimName] || {}).threshold),
      clear: resolvedSellThreshold(sellOv, clearName, 'sell_momentum_clear_pe_pct',
        (defs[clearName] || {}).threshold),
      confirm: resolvedSellThreshold(sellOv, confirmName, 'sell_momentum_confirm_days',
        (defs[confirmName] || {}).threshold),
      trailDd: resolvedSellThreshold(sellOv, ddName, 'sell_momentum_trail_drawdown_pct',
        (defs[ddName] || {}).threshold),
      weakRet: resolvedSellThreshold(sellOv, retName, 'sell_momentum_weak_ret20_pct',
        (defs[retName] || {}).threshold),
      weakDd: resolvedSellThreshold(sellOv, weakDdName, 'sell_momentum_weak_dd60_pct',
        (defs[weakDdName] || {}).threshold),
    };
  }

  function fmtPct(v, digits) {
    return Number(v).toFixed(digits == null ? 2 : digits) + '%';
  }

  function fmtNum(v) {
    return Number(v).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  /** 与 sell_criteria_display.momentum_sell_criteria_rows 同口径的实测值行。 */
  function momentumSellCriteriaRows(close, peak, feat, streak, th, pathA, pathB) {
    var pe = feat.pe, ret20 = feat.ret20, ma20 = feat.ma20, dd60 = feat.dd60;
    var rows = [];
    var isHigh = pe != null && th.clear != null && pe >= th.clear;
    var needPe = isHigh ? th.clear : th.trim;
    if (th.trimEnabled !== false && pe != null && needPe != null) {
      rows.push({
        name: '自身PE分位(日频)',
        passed: pe >= needPe - 1e-9,
        detail: fmtPct(pe, 1) + '（需≥' + Math.round(needPe) + '%，'
          + (isHigh ? '高档线' : '估值高位线') + '）',
        indicator_id: 'pe_pct_self',
      });
    }
    if (streak != null && th.confirm != null) {
      rows.push({
        name: 'PE高位连续确认',
        passed: streak >= th.confirm,
        detail: '连续 ' + streak + ' 个交易日≥' + Math.round(th.trim)
          + '%（需≥' + th.confirm + ' 日）',
      });
    }
    var comboOk = !!(pathA || pathB);
    var activePathB = !!(pathB && !pathA); // 与 sell_criteria_display._weak_quant_rows 一致：路径A优先
    rows.push({
      name: '转弱判定规则',
      passed: comboOk,
      detail: '转弱=路径A或路径B（满足其一即可，未走路径的子项不要求）',
    });
    if (ret20 != null && th.weakRet != null) {
      var retHit = ret20 * 100 < th.weakRet;
      rows.push({
        name: '路径A·20日收益',
        passed: activePathB ? true : retHit,
        detail: fmtPct(ret20 * 100) + (activePathB
          ? '（本卖点走路径B，不要求<' + th.weakRet.toFixed(2) + '%）'
          : '（路径A 需<' + th.weakRet.toFixed(2) + '%）'),
      });
    }
    if (close != null && ma20 != null) {
      var belowMa = close < ma20;
      rows.push({
        name: '路径B·收盘vs MA20',
        passed: pathA ? true : belowMa,
        detail: '收盘 ' + fmtNum(close) + '，MA20 ' + fmtNum(ma20)
          + (pathA ? '（本卖点走路径A，不要求收盘<MA20）' : '（路径B 需收盘<MA20）'),
      });
    }
    if (dd60 != null && th.weakDd != null) {
      var ddDeep = dd60 * 100 <= th.weakDd;
      rows.push({
        name: '路径B·60日回撤',
        passed: pathA ? true : ddDeep,
        detail: fmtPct(dd60 * 100) + (pathA
          ? '（本卖点走路径A，不要求≤' + th.weakDd.toFixed(2) + '%）'
          : '（路径B 需≤' + th.weakDd.toFixed(2) + '% 且同时收盘<MA20）'),
      });
    }
    rows.push({
      name: '趋势转弱',
      passed: comboOk,
      detail: pathA ? '已满足路径A（20日收益转弱）'
        : pathB ? '已满足路径B（收盘<MA20 且 60日回撤达标）'
          : '路径A、B 均未达阈值',
    });
    if (peak != null && peak > 0 && close != null && th.trailDd != null) {
      var dd = close / peak - 1;
      rows.push({
        name: '自买入峰值回撤',
        passed: dd <= -th.trailDd / 100.0,
        detail: fmtPct(dd * 100) + '（触发：≤-' + th.trailDd + '%）',
      });
    }
    return rows;
  }

  /** 动量卖点逐日重放：对齐 cn_broad_signal.CnBroadMomentumSellTracker。 */
  function replayMomentumSell(series, buys, th, start, end) {
    var dates = series.dates || [];
    var closes = series.closes || [];
    var baseSells = series.sells || [];
    var buyArr = buys || series.buys || [];
    var featByDate = series.momentum_features || {};
    // 与 backtest_buy_signals._replay_chart_sell_reason 的持仓链一致：成本均价在卖出前持续累积，不按 252 日截断
    var lookback = Infinity;
    var out = [];
    var detailsByDate = {};
    var streak = 0;
    var holding = false;
    var sellLocked = false;
    var peak = 0;
    var recentBuys = [];
    for (var i = 0; i < dates.length; i++) {
      var d = String(dates[i]);
      var inRange = (!start || d >= start) && (!end || d <= end);
      var close = num(closes[i]);
      var isBuy = !!buyArr[i];
      if (isBuy && close != null) {
        recentBuys.push([i, close]);
        holding = true;
        sellLocked = false;
        peak = close;
        streak = 0; // 买入快照无 pe_percentile，tracker 归零后重计
      }
      recentBuys = recentBuys.filter(function (p) { return i - p[0] < lookback; });
      var avgCost = null;
      if (recentBuys.length) {
        var sum = 0;
        for (var j = 0; j < recentBuys.length; j++) sum += recentBuys[j][1];
        avgCost = sum / recentBuys.length;
      }
      if (holding && close != null) peak = Math.max(peak, close);
      var canSell = holding && !sellLocked && avgCost != null && close != null
        && close > 0 && avgCost > 0;
      var f = featByDate[d] || {};
      var feat = {
        pe: f.pe_percentile != null ? num(f.pe_percentile) : null,
        ret20: f.ret20 != null ? num(f.ret20) : null,
        ma20: f.ma20 != null ? num(f.ma20) : null,
        dd60: f.dd60 != null ? num(f.dd60) : null,
      };
      if (!isBuy) {
        if (!th.trimEnabled) streak = 1;
        else if (feat.pe == null || (th.trim != null && feat.pe < th.trim)) streak = 0;
        else streak += 1;
      }
      var pathA = th.weakRet != null && feat.ret20 != null && feat.ret20 * 100 < th.weakRet;
      var pathB = th.weakDd != null && feat.ma20 != null && feat.dd60 != null
        && close != null && close < feat.ma20 && feat.dd60 * 100 <= th.weakDd;
      var weak = pathA || pathB;
      var confirmed = th.confirm == null || streak >= th.confirm;
      var isSell = false;
      var peOk = !th.trimEnabled || th.trim == null
        || (feat.pe != null && feat.pe >= th.trim);
      if (canSell && peOk && weak && confirmed) {
        isSell = true;
        detailsByDate[d] = momentumSellCriteriaRows(
          close, peak, feat, th.confirm != null ? Math.min(streak, th.confirm) : null,
          th, pathA, pathB);
        holding = false;
        sellLocked = true;
        peak = 0;
        recentBuys = [];
        streak = 0;
      }
      out.push(inRange ? isSell : !!baseSells[i]);
    }
    return { sells: out, detailsByDate: detailsByDate };
  }

  function recomputeSellCriteria(series, buys, sellOverrides, start, end) {
    var th = resolveTrailingSellThresholds(series, sellOverrides);
    if (th) return replayTrailingSell(series, buys, th, start, end).detailsByDate;
    var mth = resolveMomentumSellThresholds(series, sellOverrides);
    if (mth) return replayMomentumSell(series, buys, mth, start, end).detailsByDate;
    return {};
  }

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
      if (mode === 'momentum' && series.momentum_features) {
        var mth = resolveMomentumSellThresholds(series, sellOv);
        if (mth) return replayMomentumSell(series, buyArr, mth, start, end).sells;
      }
      for (var z2 = 0; z2 < dates.length; z2++) out.push(!!baseSells[z2]);
      return out;
    }
    var th = resolveTrailingSellThresholds(series, sellOv);
    return replayTrailingSell(series, buyArr, th, start, end).sells;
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
        var defClear = (defs['自身PE分位(日频)·高档清仓线'] || defs['清仓PE分位'] || {}).threshold;
        var c = resolvedSellThreshold(sellOv, '自身PE分位(日频)·高档清仓线',
          'sell_momentum_clear_pe_pct', defClear);
        if (c == null) c = resolvedSellThreshold(sellOv, '清仓PE分位',
          'sell_momentum_clear_pe_pct', defClear);
        return c != null ? '（需≥' + Math.round(c) + '%，高档线）' : m;
      });
    }
    if (confirmDays != null) {
      s = s.replace(/需≥\d+ 日/g, '需≥' + Math.round(confirmDays) + ' 日');
      s = s.replace(/（需≥\d+ 日）/g, '（需≥' + Math.round(confirmDays) + ' 日）');
    }
    var weakRet = resolvedSellThreshold(sellOv, '路径A·20日收益', 'sell_momentum_weak_ret20_pct',
      (defs['路径A·20日收益'] || {}).threshold);
    var weakDd = resolvedSellThreshold(sellOv, '路径B·60日回撤', 'sell_momentum_weak_dd60_pct',
      (defs['路径B·60日回撤'] || {}).threshold);
    var trailDd = resolvedSellThreshold(sellOv, '自买入峰值回撤', 'sell_momentum_trail_drawdown_pct',
      (defs['自买入峰值回撤'] || {}).threshold);
    if (weakRet != null) {
      s = s.replace(/<\d+(?:\.\d+)?%([）)])/g, function (m, tail) {
        return /路径A|不要求/.test(s) ? '<' + weakRet.toFixed(2) + '%' + tail : m;
      });
    }
    if (weakDd != null) {
      s = s.replace(/≤-?\d+(?:\.\d+)?%([）)])/g, function (m, tail) {
        return /路径B|60日回撤/.test(s) ? '≤' + weakDd.toFixed(2) + '%' + tail : m;
      });
    }
    if (trailDd != null) {
      s = s.replace(/触发：≤-\d+(?:\.\d+)?%/g, '触发：≤-' + trailDd + '%');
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
    resolveTrailingSellThresholds: resolveTrailingSellThresholds,
    trailingSellCriteriaRows: trailingSellCriteriaRows,
    recomputeSellCriteria: recomputeSellCriteria,
    sellOverridesActive: sellOverridesActive,
    formatSellConditionDetail: formatSellConditionDetail,
    baselineMismatch: baselineMismatch,
    normalizeCompareSeries: normalizeCompareSeries,
  };

  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.IndicatorEngine = api;
})(typeof window !== 'undefined' ? window : globalThis);
