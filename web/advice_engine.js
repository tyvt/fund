/* 纯前端建议重算引擎：读内联基准数据 + 腾讯实时价，重算金额/信号/动态条件。 */
(function () {
  'use strict';

  var state = { basis: {}, config: {} };

  function fmtPrice(v) {
    if (v == null || !isFinite(v)) return '—';
    if (v >= 1000) return v.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    if (v >= 100) return v.toFixed(2);
    return v.toFixed(4);
  }
  function pctText(v) {
    if (v == null || !isFinite(v)) return '—';
    return v.toFixed(1) + '%';
  }
  function changeMultiplier(pct) {
    var c = state.config || {};
    var sens = Number(c.BUY_AMOUNT_CHANGE_SENSITIVITY);
    var lo = Number(c.BUY_AMOUNT_CHANGE_MIN_MULT);
    var hi = Number(c.BUY_AMOUNT_CHANGE_MAX_MULT);
    if (!isFinite(sens)) sens = 10;
    if (!isFinite(lo)) lo = 0.5;
    if (!isFinite(hi)) hi = 2;
    if (pct == null || !isFinite(pct)) return 1;
    return Math.max(lo, Math.min(hi, 1 - sens * pct));
  }
  function drawdownMult(pctBelowHigh, code) {
    if (pctBelowHigh == null || !isFinite(pctBelowHigh)) return 1;
    var ladder = null;
    try {
      ladder = state.config.dividend[code].addon_ladder;
    } catch (e) { ladder = null; }
    if (Array.isArray(ladder)) {
      for (var i = 0; i < ladder.length; i++) {
        if (pctBelowHigh > Number(ladder[i][0])) return Number(ladder[i][1]);
      }
      return 1;
    }
    if (pctBelowHigh >= 0.35) return 2;
    if (pctBelowHigh >= 0.25) return 1.5;
    return 1;
  }

  // 腾讯实时价解析（复用现有 HTML 的 parseTencentLine 语义）。
  function parseTencentLine(raw) {
    var payload = raw.slice(raw.indexOf('="') + 2).replace(/"\s*;?\s*$/, '');
    var f = payload.split('~');
    if (f.length < 5) return null;
    var price = parseFloat(f[3]);
    var prev = parseFloat(f[4]);
    if (!isFinite(price) || price <= 0) return null;
    var pct = isFinite(prev) && prev > 0 ? price / prev - 1 : null;
    var rawTime = f.length > 30 ? f[30] : null;
    var time = rawTime;
    // 腾讯 A 股字段为 14 位紧凑串 YYYYMMDDHHMMSS，转成可读的年月日时分秒；
    // 美股等已是 "YYYY-MM-DD HH:MM:SS" 的保持不变。
    if (rawTime && /^\d{14}$/.test(rawTime)) {
      time = rawTime.slice(0, 4) + '-' + rawTime.slice(4, 6) + '-' + rawTime.slice(6, 8)
        + ' ' + rawTime.slice(8, 10) + ':' + rawTime.slice(10, 12) + ':' + rawTime.slice(12, 14);
    }
    return { price: price, prev: prev, pct: pct, time: time };
  }

  function recomputeCondition(entry, code, live, baseClose) {
    var rc = entry.recompute;
    if (!rc) return entry;
    var out = Object.assign({}, entry);
    var kind = rc.kind;
    if (kind === 'trend_aux') return out;
    var high = Number(rc.high);
    var low = Number(rc.low);
    var threshold = Number(rc.threshold);
    // null/空串 → Number 得 0 且 isFinite(0)=true，必须显式挡掉，否则阈值被 0 覆盖
    // （回显百分号归一、买入上限被算成高点本身）。
    if (rc.threshold == null || rc.threshold === '' || !isFinite(threshold)) {
      threshold = Number(state.config.US_TREND_STOP_NEAR_HIGH_PCT);
    }
    if (!isFinite(threshold) || threshold <= 0) threshold = 0.05;
    var lookback = Number(rc.lookback) || 252;

    if (kind === 'low') {
      if (!isFinite(low) || low <= 0) return out;
      var above = live / low - 1;
      // 买入上限口径：近N日低点 × (1 + 动态放宽)。导出端已把上限写入 detail 的解析中，
      // 这里用 detail 中「买入需≤X」的数值，保证与 Python 口径一致。
      var ceil = extractCeil(entry.detail);
      out.passed = ceil != null ? live <= ceil : above <= 0.07;
      out.detail = '近' + lookback + '日低 ' + fmtPrice(low) +
        '（买入需≤' + fmtPrice(ceil) + extractDerivation(entry.detail) + '）';
    } else if (kind === 'high') {
      if (!isFinite(high) || high <= 0) return out;
      var ceilH = extractCeil(entry.detail);
      out.passed = ceilH != null ? live <= ceilH : (1 - live / high) >= 0.1;
      out.detail = '近' + lookback + '日高 ' + fmtPrice(high) +
        '（买入需≤' + fmtPrice(ceilH) + extractDerivation(entry.detail) + '）';
    } else if (kind === 'range') {
      var ceilR = extractCeil(entry.detail);
      out.passed = ceilR != null ? live <= ceilR : out.passed;
      out.detail = '区间 ' + fmtPrice(low) + '–' + fmtPrice(high) +
        '（买入需≤' + fmtPrice(ceilR) + extractDerivation(entry.detail) + '）';
    } else if (kind === 'trend') {
      if (!isFinite(high) || high <= 0) return out;
      var below = 1 - live / high;
      out.passed = below >= threshold;
      // 只回显回撤读数与阈值；收盘价卡片头部已有、高点/买入上限由独立 detail 行展示，
      // 不再在此重复拼接，避免阈值归一错值与买入上限错显。
      out.detail = pctText(below * 100) + '（需≥' + (threshold * 100).toFixed(0) + '%）';
    }
    return out;
  }

  // 保留 Python 端拼好的推导后缀（如「，=低点×1.10，较该低点涨幅≤10%」），
  // 避免实时价重算把关系说明抹掉；旧 detail 无后缀时返回空串，兼容历史数据。
  function extractDerivation(detail) {
    if (!detail) return '';
    var s = String(detail);
    var marker = '买入需≤';
    var p = s.indexOf(marker);
    if (p < 0) return '';
    var tail = s.slice(p + marker.length);
    var i = 0;
    while (i < tail.length) {
      var c = tail.charAt(i);
      if ((c >= '0' && c <= '9') || c === ',' || c === '.') { i++; } else { break; }
    }
    var end = tail.indexOf('）');
    if (end < i) end = tail.length;
    return tail.slice(i, end);
  }

  function extractCeil(detail) {
    if (!detail) return null;
    var m = String(detail).match(/买入需≤\s*([\d,\.]+)/);
    if (!m) return null;
    var v = parseFloat(m[1].replace(/,/g, ''));
    return isFinite(v) ? v : null;
  }

  function computeCard(code, live) {
    var base = state.basis[code];
    if (!base) return null;
    var baseClose = Number(base.baseClose);
    var pct = live.pct;
    if (pct == null && isFinite(baseClose) && baseClose > 0) pct = live.price / baseClose - 1;
    var mult = changeMultiplier(pct);
    var baseAmount = Number((state.config || {}).BUY_AMOUNT_DEFAULT);
    if (!isFinite(baseAmount)) baseAmount = 50;
    var amount = Math.max(10, Math.round(baseAmount * mult));

    var conditions = (base.conditions || []).map(function (c) {
      return recomputeCondition(c, code, live.price, baseClose);
    });
    // 信号：以静态信号为基准；美股趋势熔断随实时价可翻转。
    var signal = base.signal;
    var signalClass = base.signalClass;
    if (code === 'NDX' || code === 'SPX') {
      var trend = conditions.find(function (c) { return c.name === '趋势熔断'; });
      if (trend) {
        signal = trend.passed ? '买入' : '观望';
        signalClass = trend.passed ? 'sig-buy' : 'sig-hold';
      }
    } else {
      var failed = conditions.filter(function (c) { return c.passed === false; });
      // 价格类条件实时翻转：若存在任何未达标项，保持/降级为观望；全部达标则买入。
      var staticAllPass = (base.conditions || []).every(function (c) { return c.passed !== false; });
      if (staticAllPass && failed.length === 0) {
        signal = '买入'; signalClass = 'sig-buy';
      } else if (!staticAllPass && failed.length === 0) {
        signal = base.signal; signalClass = base.signalClass;
      } else {
        signal = '观望'; signalClass = 'sig-hold';
      }
    }
    return {
      code: code,
      name: base.name,
      title: base.title,
      tencentSymbol: base.tencentSymbol,
      signal: signal,
      signalClass: signalClass,
      reason: base.reason,
      priceDisplay: fmtPrice(live.price),
      changePct: pct,
      mult: Math.round(mult * 100) / 100,
      amount: amount,
      conditions: conditions
    };
  }

  function renderCard(data) {
    var host = document.getElementById('advice-card-host');
    if (!host || !data) return;
    function esc(s) {
      return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
        return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c];
      });
    }
    var conds = (data.conditions || []).map(function (c) {
      var ok = !!c.passed;
      return '<li class="cond-row ' + (ok ? 'cond-ok' : 'cond-fail') + '">' +
        '<span class="cond-mark">' + (ok ? '✓' : '✗') + '</span>' +
        '<span class="cond-name">' + esc(c.name) + '</span>' +
        (c.tip ? '<span class="cond-info" data-tip="' + esc(c.tip) + '">ⓘ</span>' : '') +
        '<span class="cond-detail">' + esc(c.detail) + '</span></li>';
    }).join('');
    host.innerHTML = '<article class="advice-card ' + (data.signalClass || 'sig-hold') + '">' +
      '<div class="advice-head"><span class="advice-title">' + esc(data.title || data.name || data.code) + '</span>' +
      '<span class="advice-signal">' + esc(data.signal || '—') + '</span></div>' +
      '<ul class="advice-conditions">' + conds + '</ul></article>';
  }

  function setLiveLine(text) {
    var el = document.getElementById('advice-live-line');
    if (el) el.textContent = text;
  }

  function fetchQuote(symbol, cb) {
    var s = document.createElement('script');
    var done = false;
    var timer = setTimeout(function () { if (!done) { done = true; cb(null); } }, 6000);
    s.onload = function () {
      if (done) return; done = true; clearTimeout(timer);
      try { cb(window['v_' + symbol] || null); } catch (e) { cb(null); }
    };
    s.onerror = function () { if (done) return; done = true; clearTimeout(timer); cb(null); };
    s.src = 'https://qt.gtimg.cn/q=' + symbol + '&_=' + Date.now();
    document.body.appendChild(s);
    setTimeout(function () { if (s.parentNode) s.parentNode.removeChild(s); }, 8000);
  }

  function currentCode() {
    var s = document.getElementById('indexSelect');
    return (s && s.value && state.basis[s.value]) ? s.value : Object.keys(state.basis)[0];
  }

  function refresh() {
    var code = currentCode();
    var base = state.basis[code];
    if (!base) { renderCard(null); return; }
    var symbol = base.tencentSymbol;
    function fallback() {
      setLiveLine('行情暂不可用，展示最近收盘基准');
      renderCard(computeCard(code, { price: Number(base.baseClose), pct: 0 }));
    }
    if (!symbol) { fallback(); return; }
    fetchQuote(symbol, function (raw) {
      if (!raw) { fallback(); return; }
      var q = parseTencentLine(raw);
      if (!q) { fallback(); return; }
      setLiveLine('盘中 ' + fmtPrice(q.price) + '（' + (q.pct != null ? (q.pct * 100).toFixed(2) + '%' : '—') + '）' + (q.time ? ' · ' + q.time : ''));
      renderCard(computeCard(code, q));
    });
  }

  function loadDb() {
    var inline = window.__ADVICE_INLINE__;
    if (!inline || typeof inline !== 'object' || !inline.basis || !inline.config) {
      setLiveLine('内联基准数据缺失：请在回测生成 HTML 时写入 window.__ADVICE_INLINE__');
      return;
    }
    state.config = inline.config;
    state.basis = inline.basis;
    refresh();
  }

  window.AdviceEngine = {
    load: loadDb,
    refresh: refresh,
    parseTencentLine: parseTencentLine,
    computeCard: computeCard,
    _state: state
  };

  // 指数下拉切换时重算卡片：页面原有 indexSelect 的 change 监听器保留，这里只负责建议卡片。
  function bindIndexChange() {
    var s = document.getElementById('indexSelect');
    if (!s || s.dataset.adviceBound) return;
    s.dataset.adviceBound = '1';
    s.addEventListener('change', function () {
      if (Object.keys(state.basis).length) refresh();
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () { bindIndexChange(); loadDb(); });
  } else {
    bindIndexChange();
    loadDb();
  }
})();
