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
    // 与 Python signal_format.pct_text 同口径：贴近整数边界（如 4.96%）多留一位防误判
    var one = Number(v.toFixed(1));
    if (Math.abs(v - one) >= 0.005 && Math.abs(one - Math.round(one)) < 1e-9) {
      return v.toFixed(2) + '%';
    }
    return one.toFixed(1) + '%';
  }
  // 与 Python format_dividend_gate_pct 同口径：整数不带 .0，非整数保留一位小数
  function gatePctText(v) {
    if (v == null || !isFinite(v)) return '—';
    var pct = Math.round(v * 10) / 10;
    return (pct === Math.round(pct) ? Math.round(pct).toString() : pct.toFixed(1)) + '%';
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

  function trimNum(v) {
    if (v == null || !isFinite(v)) return '';
    return String(Math.round(v * 10000) / 10000);
  }

  // 手工门槛覆盖与回测图共用同一份 override；没有覆盖时保持原有实时重算口径。
  function recomputeCondition(entry, code, live, baseClose, overrides) {
    var rc = entry.recompute;
    var ov = overrides && entry && entry.name ? overrides[entry.name] : null;
    var ovThreshold = ov && ov.threshold != null && isFinite(Number(ov.threshold))
      ? Number(ov.threshold) : null;
    var out;
    if (!rc) {
      if (!ov) return entry;
      out = Object.assign({}, entry);
      if (ovThreshold != null) {
        var detail = String(entry.detail || '');
        var m = detail.match(/^([\d.]+)(?:%|倍)?（需([≥≤<>]+)\s*([\d.]+)/);
        if (m) {
          var current = parseFloat(m[1]);
          var op = m[2];
          out.detail = detail.replace(/(需[≥≤<>]+\s*)[\d.]+/, '$1' + trimNum(ovThreshold));
          if (op === '≤') out.passed = current <= ovThreshold;
          else if (op === '<') out.passed = current < ovThreshold;
          else if (op === '≥') out.passed = current >= ovThreshold;
          else if (op === '>') out.passed = current > ovThreshold;
        }
      }
      if (ov.enabled === false) {
        out.passed = true;
        out.detail = String(out.detail || '') + '（已停用）';
      }
      return out;
    }
    out = Object.assign({}, entry);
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

    if (kind === 'chain_high') {
      var prevHigh = Number(rc.high);
      out.passed = isFinite(prevHigh) && prevHigh > 0 && isFinite(live) && live < prevHigh - 1e-9;
      out.detail = isFinite(prevHigh) && prevHigh > 0
        ? '收盘 ' + fmtPrice(live) + '（需<上次连续买入最高点 ' + fmtPrice(prevHigh) + '）'
        : '—（需<上次连续买入最高点；未在买入链）';
      if (ov && ov.enabled === false) {
        out.passed = true;
        out.detail += '（已停用）';
      }
      return out;
    }

    if (kind === 'low') {
      if (!isFinite(low) || low <= 0) return out;
      var above = live / low - 1;
      // 仅「近N日低点涨幅」(price_position.make_price_position_criterion) 的静态明细带
      // 「收盘 X（」前缀；旧「近N日低点」沿用无前缀格式，避免改变既有重算口径。
      var closePrefix = /^近\d+日低点涨幅$/.test(out.name || '') && hasClosePrefix(entry.detail)
        ? '收盘 ' + fmtPrice(live) + '（' : '';
      var sepBeforeCeil = closePrefix ? '，' : '（';
      if (ovThreshold != null) {
        var lowFactor = 1 + ovThreshold / 100;
        var lowCeil = low * lowFactor;
        out.passed = live <= lowCeil;
        out.detail = closePrefix + '近' + lookback + '日低 ' + fmtPrice(low) +
          sepBeforeCeil + '买入需≤' + fmtPrice(lowCeil) + '，=低点×' + trimNum(lowFactor) +
          '，较该低点涨幅≤' + trimNum(ovThreshold) + '%）';
      } else {
        // 买入上限口径：近N日低点 × (1 + 动态放宽)。导出端已把上限写入 detail 的解析中，
        // 这里用 detail 中「买入需≤X」的数值，保证与 Python 口径一致。
        var ceil = extractCeil(entry.detail);
        out.passed = ceil != null ? live <= ceil : above <= 0.07;
        out.detail = closePrefix + '近' + lookback + '日低 ' + fmtPrice(low) +
          sepBeforeCeil + '买入需≤' + fmtPrice(ceil) + extractDerivation(entry.detail) + '）';
      }
    } else if (kind === 'high') {
      if (!isFinite(high) || high <= 0) return out;
      var ceilH = extractCeil(entry.detail);
      out.passed = ceilH != null ? live <= ceilH : (1 - live / high) >= 0.1;
      out.detail = '近' + lookback + '日高 ' + fmtPrice(high) +
        '（买入需≤' + fmtPrice(ceilH) + extractDerivation(entry.detail) + '）';
    } else if (kind === 'range') {
      if (ovThreshold != null) {
        var rangeCeil = low + (high - low) * ovThreshold / 100;
        out.passed = live <= rangeCeil;
        out.detail = '区间 ' + fmtPrice(low) + '–' + fmtPrice(high) +
          '（买入需≤' + fmtPrice(rangeCeil) + '，=区间低+' + trimNum(ovThreshold) + '%×区间跨度）';
      } else {
        var ceilR = extractCeil(entry.detail);
        out.passed = ceilR != null ? live <= ceilR : out.passed;
        out.detail = '区间 ' + fmtPrice(low) + '–' + fmtPrice(high) +
          '（买入需≤' + fmtPrice(ceilR) + extractDerivation(entry.detail) + '）';
      }
    } else if (kind === 'trend') {
      if (!isFinite(high) || high <= 0) return out;
      if (ovThreshold != null) threshold = ovThreshold / 100;
      var below = 1 - live / high;
      out.passed = below >= threshold;
      // 只回显回撤读数与阈值；收盘价卡片头部已有、高点/买入上限由独立 detail 行展示，
      // 不再在此重复拼接，避免阈值归一错值与买入上限错显。
      out.detail = pctText(below * 100) + '（需≥' + gatePctText(threshold * 100) + '）';
    } else if (kind === 'trend_ceil') {
      if (!isFinite(high) || high <= 0) return out;
      var trendOv = overrides && overrides['趋势熔断'];
      if (trendOv && trendOv.threshold != null && isFinite(Number(trendOv.threshold))) {
        threshold = Number(trendOv.threshold) / 100;
      } else if (ovThreshold != null) {
        threshold = ovThreshold / 100;
      }
      var ceilT = high * (1 - threshold);
      out.passed = live <= ceilT;
      out.detail = fmtPrice(ceilT) + '（收盘≤此价方可定投）';
    } else if (kind === 'drawdown') {
      if (!isFinite(high) || high <= 0) return out;
      var ddTh = ovThreshold != null ? ovThreshold / 100 : num(rc.threshold);
      if (ddTh == null) {
        var mPct = String(entry.detail || '').match(/需≥\s*([\d.]+)\s*%/);
        ddTh = mPct ? parseFloat(mPct[1]) / 100 : 0.10;
      }
      var belowD = 1 - live / high;
      out.passed = belowD >= ddTh;
      out.detail = (belowD * 100).toFixed(1) + '%（需≥' + gatePctText(ddTh * 100) + '）';
    } else if (kind === 'addon') {
      if (!isFinite(high) || high <= 0) return out;
      var belowAddon = 1 - live / high;
      var ladder = Array.isArray(rc.ladder) ? rc.ladder : (function () {
        var cfg = state.config || {};
        return (cfg.cn_broad && cfg.cn_broad[code] && cfg.cn_broad[code].addon_ladder)
          || (cfg.cyb && cfg.cyb.addon_ladder) || [];
      })();
      var multAddon = 1;
      ladder.forEach(function (step) {
        if (!Array.isArray(step) || step.length < 2) return;
        // 配置阶梯可能按阈值降序（[[0.3,3],[0.2,2]]），取命中的最大倍数而非最后一项
        if (belowAddon > Number(step[0]) && Number(step[1]) > multAddon) {
          multAddon = Number(step[1]);
        }
      });
      out.passed = true;
      var ruleAddon = rc.ruleText || '>20%起每多跌10%加1倍（严格大于）';
      out.detail = '当前回撤 ' + (belowAddon * 100).toFixed(1) +
        '%；' + ruleAddon + '；当前 ' + multAddon + '倍';
    }
    if (ov && ov.enabled === false) {
      out.passed = true;
      out.detail = String(out.detail || '') + '（已停用）';
    }
    return out;
  }

  // 保留 Python 端拼好的推导后缀（如「，=低点×1.10，较该低点涨幅≤10%」），
  // 避免实时价重算把关系说明抹掉；旧 detail 无后缀时返回空串，兼容历史数据。
  function hasClosePrefix(detail) {
    return /^收盘\s*[\d,\.]+（/.test(String(detail || ''));
  }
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

  function num(v) {
    if (v == null || v === '') return null;
    var n = Number(v);
    return isFinite(n) ? n : null;
  }
  function clamp(v, lo, hi) {
    if (lo == null) lo = 0;
    if (hi == null) hi = 100;
    return Math.max(lo, Math.min(hi, v));
  }
  function avgOf(values) {
    var valid = values.filter(function (v) { return v != null; });
    return valid.length ? valid.reduce(function (a, b) { return a + b; }, 0) / valid.length : null;
  }

  var REASON_SIGNALS = {
    '强买入': '多项条件强达标，可考虑分批买入',
    '买入': '条件达标，可考虑分批买入',
    '可买': '条件达标，可考虑分批买入',
    '观望': '条件未完全达标，暂观望',
    '暂不买': '条件未达标，暂不买入'
  };
  function signalClassOf(signal) {
    if (signal === '买入') return 'sig-buy';
    if (signal === '波段卖出' || signal === '卖出') return 'sig-sell';
    return 'sig-hold';
  }
  function signalResult(signal) {
    return {
      signal: signal,
      signalClass: signalClassOf(signal),
      reason: REASON_SIGNALS[signal] || '按信号与仓位自行决策'
    };
  }

  // 与 Python signal_scoring.compute_signal_strength 同口径；价格位置按实时价刷新。
  function computeStrength(base, conditions, livePrice, decision) {
    var snap = Object.assign({}, (decision && decision.snapshot) || {});
    var live = num(livePrice);
    var low = num(snap.lookback_low_price);
    var high = num(snap.lookback_high_price);
    var rlow = num(snap.range_low_price);
    var rhigh = num(snap.range_high_price);
    if (live != null && live > 0) {
      if (rlow != null && rhigh != null && rhigh > rlow) {
        snap.year_range_position = (live - rlow) / (rhigh - rlow);
      }
      if (low != null && low > 0) snap.pct_above_low = live / low - 1;
      if (high != null && high > 0) snap.pct_below_high = 1 - live / high;
    }
    var valuationScores = [];
    ['pe_percentile', 'pb_percentile']
      .forEach(function (k) {
        var v = num(snap[k]);
        if (v != null) valuationScores.push(clamp(100 - v));
      });
    var us10y = num(snap.us10y_percentile);
    if (us10y != null) valuationScores.push(clamp(100 - us10y));
    var valAvg = avgOf(valuationScores);
    if (valAvg == null) {
      var valConds = conditions.filter(function (c) {
        return !c.aux && /PE|PB|利率/.test(c.name || '');
      });
      valAvg = valConds.length
        ? valConds.filter(function (c) { return c.passed; }).length / valConds.length * 100
        : 50;
    }
    var positionScores = [];
    var yr = num(snap.year_range_position);
    var above = num(snap.pct_above_low);
    var below = num(snap.pct_below_high);
    if (yr != null) positionScores.push((1 - clamp(yr, 0, 1)) * 100);
    if (above != null) positionScores.push(clamp((0.5 - above) / 0.5 * 100));
    if (below != null) positionScores.push(clamp(below / 0.40 * 100));
    var trendBase = 50;
    if (yr != null && yr <= 0.25) trendBase = Math.max(trendBase, 60);

    var gates = conditions.filter(function (c) { return !c.aux; });
    var baseGates = (base.conditions || []).filter(function (c) { return !c.aux; });
    var basePassed = baseGates.filter(function (c) { return c.passed; }).length;
    var livePassed = gates.filter(function (c) { return c.passed; }).length;
    var score = (num(decision.score) != null ? num(decision.score) : basePassed)
      + (livePassed - basePassed);
    var total = num(decision.total) != null ? num(decision.total) : gates.length;
    var readiness = total > 0 ? clamp(score / total * 10, 0, 10) : 5;

    return Math.round(clamp(valAvg * 0.40 + (avgOf(positionScores) == null ? 50 : avgOf(positionScores)) * 0.30
      + trendBase * 0.20 + readiness, 0, 100));
  }

  // 与 Python signal_scoring.detect_near_buy 同口径（仅识别百分比读数，价格上限条件不误判）
  function detectNearBuy(conditions, marginPct) {
    var gates = conditions.filter(function (c) { return !c.aux; });
    var failed = gates.filter(function (c) { return !c.passed; });
    if (!gates.length || !failed.length) return false;
    if ((gates.length - failed.length) / gates.length < 0.6) return false;
    for (var i = 0; i < failed.length; i++) {
      var detail = String(failed[i].detail || '').trim();
      var t = detail.match(/需([≥≤<>]+)\s*([\d.]+)%/)
        || detail.match(/需([≥≤<>]+)\s*([\d.]+)\)/);
      var cur = detail.match(/^([\d.]+)%/) || detail.match(/^([\d.]+)（/);
      if (!t || !cur) continue;
      var op = t[1], threshold = parseFloat(t[2]), current = parseFloat(cur[1]);
      if (op === '≤' || op === '<') { if (current - threshold <= marginPct) return true; }
      else if (op === '≥' || op === '>') { if (threshold - current <= marginPct) return true; }
    }
    return false;
  }

  // 与 Python enrich_signal_eval / 红利 B 闸 / 美股 C3 同口径，按盘中实时条件判定顶栏信号。
  function decideSignal(base, conditions, livePrice) {
    var decision = base.decision;
    if (!decision) return signalResult(base.signal || '观望');
    if (decision.mode === 'us') {
      var trend = conditions.filter(function (c) { return c.name === '趋势熔断' && !c.aux; })[0];
      return signalResult(trend && trend.passed ? '买入' : '观望');
    }
    var gates = conditions.filter(function (c) { return !c.aux; });
    var criteriaMet = gates.length > 0 && gates.every(function (c) { return c.passed; });
    // display_only 硬门（绝对PE/PB、缩量比等）不参与评分，但仍须全部通过才允许买入。
    var hardGatesOk = conditions.every(function (c) {
      return !c.hardGate || c.passed || c.name === '上次连续买入最高点';
    });
    if (decision.mode === 'dividend_b') {
      return signalResult(criteriaMet ? '买入' : '观望');
    }
    if (decision.is_sell) return signalResult('波段卖出');
    var chainHigh = conditions.filter(function (c) {
      return c.name === '上次连续买入最高点' || c.indicator_id === 'chain_high_exempt';
    })[0];
    if (chainHigh && chainHigh.passed) return signalResult('买入');
    var strength = computeStrength(base, conditions, livePrice, decision);
    var cooldownOk = decision.cooldown_ok !== false;
    var strongMin = num(decision.strong_min) != null ? num(decision.strong_min) : 60;
    var eligibleMin = num(decision.eligible_min) != null ? num(decision.eligible_min) : 40;
    var nearMargin = num(decision.near_buy_margin) != null ? num(decision.near_buy_margin) : 5;
    if (hardGatesOk && criteriaMet && cooldownOk && strength >= strongMin) return signalResult('买入');
    if (hardGatesOk && criteriaMet && (!cooldownOk || strength >= eligibleMin)) return signalResult('可买');
    if (detectNearBuy(conditions, nearMargin)) return signalResult('接近买入');
    return signalResult('观望');
  }

  function computeCard(code, live, overrides) {
    var base = state.basis[code];
    if (!base) return null;
    if (overrides == null && typeof window.getIndicatorOverrides === 'function') {
      overrides = window.getIndicatorOverrides(code);
    }
    var baseClose = Number(base.baseClose);
    var pct = live.pct;
    if (pct == null && isFinite(baseClose) && baseClose > 0) pct = live.price / baseClose - 1;
    var mult = changeMultiplier(pct);
    var baseAmount = Number((state.config || {}).BUY_AMOUNT_DEFAULT);
    if (!isFinite(baseAmount)) baseAmount = 50;
    var amount = Math.max(10, Math.round(baseAmount * mult));

    var allConditions = (base.conditions || []).concat(base.buyConditions || []);
    var conditions = allConditions.map(function (c) {
      return recomputeCondition(c, code, live.price, baseClose, overrides);
    });
    var decided = decideSignal(base, conditions, live.price);
    var isBuy = decided.signal === '买入';
    conditions = conditions.filter(function (c) {
      if (c.name === '回撤加码') return true;
      return !c.showIfBuy || isBuy;
    });
    var sellOv = readSellOverrides(code);
    var sellMetrics = mapSellConditions(base, code, sellOv);
    var isSellCard = decided.signal === '波段卖出' || decided.signal === '卖出'
      || decided.signalClass === 'sig-sell';
    return {
      code: code,
      name: base.name,
      title: base.title,
      tencentSymbol: base.tencentSymbol,
      signal: decided.signal,
      signalClass: decided.signalClass,
      reason: decided.reason,
      priceDisplay: fmtPrice(live.price),
      changePct: pct,
      mult: Math.round(mult * 100) / 100,
      amount: amount,
      conditions: isSellCard ? sellMetrics : conditions,
      sellMetrics: sellMetrics,
      intraday: base.intraday
    };
  }

  function renderCard(data) {
    state.lastCard = data || null;
    var host = document.getElementById('advice-card-host');
    if (!host || !data) return;
    function esc(s) {
      return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
        return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c];
      });
    }
    var isSellCard = data.signal === '卖出' || data.signal === '波段卖出'
      || data.signalClass === 'sig-sell';
    var mainConds = isSellCard
      ? (data.sellMetrics && data.sellMetrics.length ? data.sellMetrics : (data.conditions || []))
      : (data.conditions || []);
    var sellMetrics = Array.isArray(data.sellMetrics) ? data.sellMetrics : [];
    function condRowHtml(c) {
      var ok = !!c.passed;
      return '<li class="cond-row ' + (ok ? 'cond-ok' : 'cond-fail') + '">' +
        '<span class="cond-mark">' + (ok ? '✓' : '✗') + '</span>' +
        '<span class="cond-name">' + esc(c.name) + '</span>' +
        (c.tip ? '<span class="cond-info" data-tip="' + esc(c.tip) + '">ⓘ</span>' : '') +
        '<span class="cond-detail">' + esc(c.detail) + '</span></li>';
    }
    var conds = mainConds.map(condRowHtml).join('');
    var title = esc(data.title || data.name || data.code);
    var condList = function (html) {
      return html ? '<ul class="advice-conditions">' + html + '</ul>'
        : '<p class="advice-empty">暂无条件明细</p>';
    };
    function article(sigCls, sigLabel, rowsHtml) {
      return '<article class="advice-card ' + sigCls + '">' +
        '<div class="advice-head"><span class="advice-title">' + title + '</span>' +
        '<span class="advice-signal">' + esc(sigLabel) + '</span></div>' +
        condList(rowsHtml) + '</article>';
    }
    var bodyHtml = '';
    if (isSellCard) {
      bodyHtml = article(data.signalClass || 'sig-sell', data.signal || '卖出', conds);
    } else {
      if (sellMetrics.length) {
        var sellRows = sellMetrics.map(condRowHtml).join('');
        var sellTriggered = sellMetrics.some(function (c) { return c.passed; });
        var sellSig = sellTriggered ? '卖出' : '持有';
        var sellCls = sellTriggered ? 'sig-sell' : 'sig-hold';
        bodyHtml = '<div class="advice-card-row">' +
          article(data.signalClass || 'sig-hold', data.signal || '观望', conds) +
          article(sellCls, sellSig, sellRows) +
          '</div>';
      } else {
        bodyHtml = article(data.signalClass || 'sig-hold', data.signal || '观望', conds);
      }
    }
    var intraday = data.intraday;
    var intradayHtml = '';
    if (intraday && intraday.conclusion) {
      intradayHtml = '<p class="advice-intraday">' +
        '<span class="intraday-label">盘中预警（仅供参考）</span>' +
        '<span class="intraday-text">' + esc(intraday.conclusion) + '</span></p>';
    }
    host.innerHTML = bodyHtml + intradayHtml;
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
    return (s && s.value) ? s.value : Object.keys(state.basis)[0];
  }

  function readOverrides(code) {
    return typeof window.getIndicatorOverrides === 'function'
      ? window.getIndicatorOverrides(code) : null;
  }

  function readSellOverrides(code) {
    return typeof window.getSellIndicatorOverrides === 'function'
      ? window.getSellIndicatorOverrides(code) : {};
  }

  function sellCondMatchesPanelGate(cond, gateName, gateRow) {
    var cname = (cond && cond.name) ? String(cond.name).trim() : '';
    if (!cname || !gateName) return false;
    if (cname === gateName) return true;
    var detail = String((cond && cond.detail) || '');
    if (gateName === '自身PE分位(日频)·估值高位线') {
      return (cname === '自身PE分位(日频)' || cname === 'PE分位(日频)') &&
        (detail.indexOf('估值高位线') >= 0 || detail.indexOf('估值高位') >= 0);
    }
    if (gateName === '自身PE分位(日频)·高档清仓线') {
      return (cname === '自身PE分位(日频)' || cname === 'PE分位(日频)') &&
        (detail.indexOf('高档线') >= 0 || detail.indexOf('高档清仓') >= 0);
    }
    return false;
  }

  function projectSellDisplayRows(list, panelSell) {
    var rows = Array.isArray(list) ? list.slice() : [];
    var gates = (panelSell || []).filter(function (g) {
      return g && g.role === 'gate';
    });
    if (!gates.length) return rows;
    var out = [];
    var used = {};
    gates.forEach(function (gate) {
      var gname = String(gate.name || '').trim();
      if (!gname) return;
      for (var i = 0; i < rows.length; i++) {
        if (used[i]) continue;
        if (sellCondMatchesPanelGate(rows[i], gname, gate)) {
          var projected = Object.assign({}, rows[i]);
          projected.name = gname;
          out.push(projected);
          used[i] = true;
          break;
        }
      }
    });
    return out;
  }

  function mapSellConditions(base, code, sellOv) {
    var list = (base && base.sellConditions) || [];
    if (!list.length) return [];
    var series = (typeof window.ALL_DATA !== 'undefined' && window.ALL_DATA)
      ? window.ALL_DATA[code] : null;
    var E = window.IndicatorEngine;
    var mapped = list.map(function (c) {
      var row = { name: c.name, passed: !!c.passed, detail: c.detail || '', tip: c.tip };
      if (E && series && typeof E.formatSellConditionDetail === 'function') {
        row.detail = E.formatSellConditionDetail(c.detail, series, sellOv || {});
      }
      return row;
    });
    return projectSellDisplayRows(mapped, base.panelSellIndicators);
  }

  function collectBuyBrief(conditions) {
    var gates = (conditions || []).filter(function (c) { return !c.aux; });
    if (!gates.length) return '';
    return gates.map(function (c) { return (c.passed ? '✓' : '✗') + ' ' + (c.name || ''); }).join(' · ');
  }

  function collectSellBrief(items) {
    var rows = items || [];
    if (!rows.length) return '';
    return rows.map(function (c) { return (c.passed ? '✓' : '✗') + ' ' + (c.name || ''); }).join(' · ');
  }

  function hasManualOverrides(ov) {
    if (!ov) return false;
    for (var name in ov) {
      if (!Object.prototype.hasOwnProperty.call(ov, name)) continue;
      var item = ov[name] || {};
      if (item.enabled === false) return true;
      if (item.threshold != null && isFinite(Number(item.threshold))) return true;
    }
    return false;
  }

  function applyBaseSignal(card, code) {
    var base = state.basis[code];
    if (card && base) {
      card.signal = base.signal;
      card.signalClass = base.signalClass;
      card.reason = base.reason;
    }
    return card;
  }

  function refresh() {
    var code = currentCode();
    var base = state.basis[code];
    if (!base) { renderCard(null); return; }
    var symbol = base.tencentSymbol;
    function fallback() {
      setLiveLine('行情暂不可用，展示最近收盘基准');
      var close = num(base.baseClose);
      var ov = readOverrides(code);
      var card;
      if (close != null && close > 0) {
        var quote = { price: close, pct: 0 };
        state.lastLive = { code: code, quote: quote, fallback: true };
        card = computeCard(code, quote, ov);
        // 无手工覆盖时沿用基准结论；手工调整后必须展示重算后的结论。
        if (!hasManualOverrides(ov)) applyBaseSignal(card, code);
      } else {
        card = {
          code: code, name: base.name, title: base.title,
          tencentSymbol: base.tencentSymbol,
          signal: base.signal, signalClass: base.signalClass, reason: base.reason,
          priceDisplay: '—', changePct: null, mult: 1,
          amount: Number((state.config || {}).BUY_AMOUNT_DEFAULT) || 50,
          conditions: base.conditions || [],
          sellMetrics: mapSellConditions(base, code, readSellOverrides(code)),
          intraday: base.intraday
        };
      }
      renderCard(card);
    }
    if (!symbol) { fallback(); return; }
    fetchQuote(symbol, function (raw) {
      if (!raw) { fallback(); return; }
      var q = parseTencentLine(raw);
      if (!q) { fallback(); return; }
      state.lastLive = { code: code, quote: q };
      setLiveLine('盘中 ' + fmtPrice(q.price) + '（' + (q.pct != null ? (q.pct * 100).toFixed(2) + '%' : '—') + '）' + (q.time ? ' · ' + q.time : ''));
      renderCard(computeCard(code, q, readOverrides(code)));
    });
  }

  // 手工调整买入门槛后立即用最近一笔盘中报价重算卡片，不等下一次行情轮询。
  function refreshCard() {
    if (!state.lastLive) return;
    var code = currentCode();
    if (state.lastLive.code !== code) return;
    var ov = readOverrides(code);
    var card = computeCard(code, state.lastLive.quote, ov);
    if (state.lastLive.fallback && !hasManualOverrides(ov)) applyBaseSignal(card, code);
    if (card) renderCard(card);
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
    refreshCard: refreshCard,
    projectSellDisplayRows: projectSellDisplayRows,
    mapSellConditions: mapSellConditions,
    parseTencentLine: parseTencentLine,
    computeCard: computeCard,
    getCurrentCard: function () {
      return state.lastCard || null;
    },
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
