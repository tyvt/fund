/* 纯 Canvas 回测图表：无第三方依赖。SelfChart.init(el) -> { setOption, resize }。 */
(function () {
  'use strict';

  var PAD = { left: 56, right: 24, top: 40, bottom: 62 };

  function finite(v) { return typeof v === 'number' && isFinite(v); }
  function yLabel(v) { return v >= 1000 ? (v / 1000).toFixed(1) + 'k' : String(v); }

  function SelfChart(el) {
    this.el = el;
    this.canvas = document.createElement('canvas');
    this.canvas.style.display = 'block';
    this.canvas.style.width = '100%';
    this.canvas.style.height = '100%';
    el.appendChild(this.canvas);
    this.ctx = this.canvas.getContext('2d');

    this.opt = { title: '', labels: [], closes: [], ma200: [], buyPoints: [], sellPoints: [] };
    this.view = { start: 0, end: 0 };
    this.hover = null;
    this.drag = null;
    this.selectedIdx = null;
    this.tip = document.createElement('div');
    this.tip.style.cssText = 'position:absolute;pointer-events:none;display:none;z-index:5;'
      + 'background:rgba(255,255,255,.97);border:1px solid #d9d9d9;border-radius:4px;'
      + 'padding:6px 10px;font-size:12px;line-height:1.5;color:#1a1a1a;box-shadow:0 2px 6px rgba(0,0,0,.15);';
    this.tipBody = document.createElement('div');
    this.tipBody.style.cssText = 'white-space:pre-line;';
    this.tip.appendChild(this.tipBody);
    this.tipSignal = document.createElement('span');
    this.tipSignal.style.cssText = 'position:absolute;top:5px;right:8px;display:none;'
      + 'padding:2px 8px;border-radius:3px;color:#fff;font-size:12px;font-weight:700;'
      + 'line-height:1.35;letter-spacing:.5px;box-shadow:0 1px 3px rgba(0,0,0,.18);';
    this.tip.appendChild(this.tipSignal);
    el.style.position = 'relative';
    el.appendChild(this.tip);

    this._bind();
  }

  SelfChart.prototype.setOption = function (opt) {
    var o = opt || {};
    var labels = Array.isArray(o.labels) ? o.labels : [];
    var closes = Array.isArray(o.closes) ? o.closes : [];
    var n = Math.min(labels.length, closes.length);
    var ma200 = Array.isArray(o.ma200) ? o.ma200 : [];
    var buys = Array.isArray(o.buys) ? o.buys : [];
    var sells = Array.isArray(o.sells) ? o.sells : [];
    var dates = Array.isArray(o.dates) ? o.dates : [];
    this.tipLines = typeof o.tipLines === 'function' ? o.tipLines : null;
    this.onSelectDay = typeof o.onSelectDay === 'function' ? o.onSelectDay : null;
    this.opt = {
      title: o.title || '',
      labels: labels.slice(0, n),
      closes: closes.slice(0, n),
      ma200: ma200.slice(0, n),
      buys: buys.slice(0, n),
      sells: sells.slice(0, n),
      dates: dates.slice(0, n),
      buyPoints: Array.isArray(o.buyPoints) ? o.buyPoints : [],
      sellPoints: Array.isArray(o.sellPoints) ? o.sellPoints : [],
      removedPoints: Array.isArray(o.removedPoints) ? o.removedPoints : [],
      addedPoints: Array.isArray(o.addedPoints) ? o.addedPoints : [],
      compareSeries: Array.isArray(o.compareSeries) ? o.compareSeries : [],
    };
    this.view = { start: 0, end: Math.max(1, n) };
    this.hover = null;
    this.selectedIdx = null;
    this.tip.style.display = 'none';
    this.draw();
  };

  SelfChart.prototype.resize = function () { this.draw(); };

  SelfChart.prototype._indexAtPlotX = function (plotX) {
    var labels = this.opt.labels;
    var n = labels.length;
    if (!n) return null;
    var v0 = this.view.start;
    var span = Math.max(0.0001, this.view.end - v0);
    var rect = this.el.getBoundingClientRect();
    var w = Math.max(1, Math.floor(rect.width));
    var plotW = Math.max(1, w - PAD.left - PAD.right);
    var idx = Math.round(v0 + plotX / plotW * span);
    if (idx < 0) idx = 0;
    if (idx >= n) idx = n - 1;
    return idx;
  };

  SelfChart.prototype._dateForIndex = function (idx) {
    var dates = this.opt.dates;
    if (Array.isArray(dates) && idx >= 0 && idx < dates.length && dates[idx]) {
      return String(dates[idx]);
    }
    var labels = this.opt.labels;
    if (idx >= 0 && idx < labels.length) return String(labels[idx]);
    return null;
  };

  SelfChart.prototype._bind = function () {
    var self = this;
    this.canvas.addEventListener('mousemove', function (e) {
      if (self.drag) {
        var dx = e.clientX - self.drag.x;
        var dy = e.clientY - self.drag.y;
        if (Math.abs(dx) > 3 || Math.abs(dy) > 3) self.drag.moved = true;
        if (self.drag.moved) {
          var rect = self.canvas.getBoundingClientRect();
          var span = self.drag.end - self.drag.start;
          var plotW = Math.max(1, rect.width - PAD.left - PAD.right);
          var delta = -dx / plotW * span;
          var n = self.opt.labels.length;
          var start = self.drag.start + delta;
          if (start < 0) { start = 0; }
          if (start + span > n) { start = n - span; }
          self.view = { start: start, end: start + span };
          self.draw();
          return;
        }
      }
      self.hover = { x: e.clientX, y: e.clientY };
      self.draw();
    });
    this.canvas.addEventListener('mousedown', function (e) {
      self.drag = {
        x: e.clientX,
        y: e.clientY,
        start: self.view.start,
        end: self.view.end,
        moved: false,
      };
    });
    window.addEventListener('mouseup', function (e) {
      var d = self.drag;
      if (d && !d.moved) {
        var rect = self.canvas.getBoundingClientRect();
        var hx = e.clientX - rect.left;
        var hy = e.clientY - rect.top;
        var plotW = Math.max(1, rect.width - PAD.left - PAD.right);
        var plotH = Math.max(1, rect.height - PAD.top - PAD.bottom);
        if (hx >= PAD.left && hx <= PAD.left + plotW
          && hy >= PAD.top && hy <= PAD.top + plotH) {
          var idx = self._indexAtPlotX(hx - PAD.left);
          if (idx != null) {
            self.selectedIdx = idx;
            self.draw();
            var date = self._dateForIndex(idx);
            if (date && typeof self.onSelectDay === 'function') {
              self.onSelectDay(date, idx);
            }
          }
        }
      }
      self.drag = null;
    });
    this.canvas.addEventListener('mouseleave', function () {
      self.hover = null;
      self.tip.style.display = 'none';
      self.draw();
    });
    this.canvas.addEventListener('wheel', function (e) {
      e.preventDefault();
      var rect = self.canvas.getBoundingClientRect();
      var plotW = Math.max(1, rect.width - PAD.left - PAD.right);
      var ratio = Math.min(1, Math.max(0, (e.clientX - rect.left - PAD.left) / plotW));
      var span = self.view.end - self.view.start;
      var n = self.opt.labels.length;
      var newSpan = e.deltaY > 0 ? span * 1.2 : span / 1.2;
      newSpan = Math.max(2, Math.min(n, newSpan));
      var anchor = self.view.start + ratio * span;
      var start = anchor - ratio * newSpan;
      if (start < 0) { start = 0; }
      if (start + newSpan > n) { start = n - newSpan; }
      self.view = { start: start, end: start + newSpan };
      self.draw();
    }, { passive: false });
  };

  SelfChart.prototype._range = function () {
    var s = Math.max(0, Math.floor(this.view.start));
    var e = Math.min(this.opt.labels.length, Math.ceil(this.view.end));
    var lo = Infinity, hi = -Infinity;
    var comp = this.opt.compareSeries;
    if (Array.isArray(comp) && comp.length) {
      for (var c = 0; c < comp.length; c++) {
        var arr = comp[c].values || [];
        for (var j = s; j < e; j++) {
          var cv = arr[j];
          if (!finite(cv)) continue;
          if (cv < lo) lo = cv;
          if (cv > hi) hi = cv;
        }
      }
    } else {
    for (var i = s; i < e; i++) {
      var v = this.opt.closes[i];
      if (!finite(v)) continue;
      if (v < lo) lo = v;
      if (v > hi) hi = v;
      var m = this.opt.ma200[i];
      if (finite(m)) {
        if (m < lo) lo = m;
        if (m > hi) hi = m;
      }
    }
    }
    if (!finite(lo) || !finite(hi)) { lo = 0; hi = 1; }
    if (lo === hi) { lo -= 1; hi += 1; }
    var pad = (hi - lo) * 0.08;
    return { lo: lo - pad, hi: hi + pad };
  };

  SelfChart.prototype.draw = function () {
    var ctx = this.ctx;
    var rect = this.el.getBoundingClientRect();
    var w = Math.max(1, Math.floor(rect.width));
    var h = Math.max(1, Math.floor(rect.height));
    var dpr = window.devicePixelRatio || 1;
    this.canvas.width = Math.floor(w * dpr);
    this.canvas.height = Math.floor(h * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    var labels = this.opt.labels;
    var closes = this.opt.closes;
    var ma200 = this.opt.ma200;
    var n = labels.length;
    var plotW = Math.max(1, w - PAD.left - PAD.right);
    var plotH = Math.max(1, h - PAD.top - PAD.bottom);

    ctx.fillStyle = '#333';
    ctx.font = '15px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(this.opt.title, w / 2, 20);

    if (!n) {
      ctx.fillStyle = '#888';
      ctx.fillText('无可用图表数据', w / 2, h / 2);
      return;
    }

    var range = this._range();
    var comp = this.opt.compareSeries;
    var compareMode = Array.isArray(comp) && comp.length > 0;
    var v0 = this.view.start;
    var v1 = this.view.end;
    var span = Math.max(0.0001, v1 - v0);
    var self = this;
    var dateIndex = {};
    for (var di = 0; di < n; di++) { dateIndex[labels[di]] = di; }
    function X(i) { return PAD.left + (i - v0) / span * plotW; }
    function Y(v) { return PAD.top + (range.hi - v) / (range.hi - range.lo) * plotH; }

    ctx.strokeStyle = '#e8e8e8';
    ctx.fillStyle = '#888';
    ctx.lineWidth = 1;
    ctx.font = '10px sans-serif';
    ctx.textAlign = 'right';
    ctx.textBaseline = 'middle';
    for (var g = 0; g <= 4; g++) {
      var gy = PAD.top + plotH * g / 4;
      ctx.beginPath();
      ctx.moveTo(PAD.left, gy);
      ctx.lineTo(PAD.left + plotW, gy);
      ctx.stroke();
      var gv = range.hi - (range.hi - range.lo) * g / 4;
      ctx.fillText(yLabel(gv), PAD.left - 6, gy);
    }

    ctx.textAlign = 'right';
    ctx.textBaseline = 'top';
    var step = Math.max(1, Math.ceil(n / Math.max(2, Math.floor(plotW / 70))));
    for (var k = 0; k < n; k += step) {
      var lx = X(k);
      if (lx < PAD.left - 2 || lx > PAD.left + plotW + 2) continue;
      ctx.save();
      ctx.translate(lx - 4, PAD.top + plotH + 8);
      ctx.rotate(-Math.PI / 6);
      ctx.fillText(labels[k], 0, 0);
      ctx.restore();
    }

    var started = false;
    ctx.font = '11px sans-serif';
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    var lx = PAD.left + 8;
    var ly = PAD.top + 10;
    function drawMarker(px, py, mode, r) {
      ctx.save();
      var rad = r || 5;
      ctx.beginPath();
      if (mode === 'sell') {
        ctx.fillStyle = '#ff4d4f';
        ctx.moveTo(px, py - rad - 1);
        ctx.lineTo(px + rad + 1, py + rad);
        ctx.lineTo(px - rad - 1, py + rad);
        ctx.closePath();
        ctx.fill();
      } else if (mode === 'removed') {
        ctx.fillStyle = '#fff';
        ctx.strokeStyle = '#52c41a';
        ctx.lineWidth = 2;
        ctx.arc(px, py, rad, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
      } else {
        ctx.fillStyle = mode === 'added' ? '#1677ff' : '#52c41a';
        ctx.arc(px, py, rad, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.restore();
    }
    if (compareMode) {
      for (var ci = 0; ci < comp.length; ci++) {
        var item = comp[ci];
        var vals = item.values || [];
        started = false;
        ctx.beginPath();
        for (var k2 = 0; k2 < n; k2++) {
          var cv2 = vals[k2];
          if (!finite(cv2)) { started = false; continue; }
          if (!started) { ctx.moveTo(X(k2), Y(cv2)); started = true; } else { ctx.lineTo(X(k2), Y(cv2)); }
        }
        ctx.lineWidth = 1.7;
        ctx.strokeStyle = item.color || '#1677ff';
        ctx.stroke();
        var lxx = lx + (ci % 4) * 140;
        var lyy = ly + Math.floor(ci / 4) * 16;
        ctx.strokeStyle = item.color || '#1677ff';
        ctx.lineWidth = 2;
        ctx.beginPath(); ctx.moveTo(lxx, lyy); ctx.lineTo(lxx + 16, lyy); ctx.stroke();
        ctx.fillStyle = '#555';
        ctx.fillText(item.name || '', lxx + 20, lyy);
        var dx = (ci - (comp.length - 1) / 2) * 3;
        var markGroups = [
          ['removed', item.removed], ['added', item.added],
          ['buy', item.buys], ['sell', item.sells],
        ];
        for (var mg = 0; mg < markGroups.length; mg++) {
          var flags = markGroups[mg][1];
          if (!Array.isArray(flags)) continue;
          for (var k3 = 0; k3 < n; k3++) {
            if (!flags[k3] || !finite(vals[k3])) continue;
            drawMarker(X(k3) + dx, Y(vals[k3]), markGroups[mg][0], 3.5);
          }
        }
      }
      var legY = ly + Math.ceil(comp.length / 4) * 16;
      drawMarker(lx + 5, legY, 'buy', 3.5);
      ctx.fillStyle = '#555'; ctx.fillText('买入信号', lx + 12, legY);
      drawMarker(lx + 78, legY, 'sell', 3.5);
      ctx.fillStyle = '#555'; ctx.fillText('卖出信号', lx + 86, legY);
      drawMarker(lx + 160, legY, 'removed', 3.5);
      ctx.fillStyle = '#555'; ctx.fillText('减少的买点', lx + 168, legY);
      drawMarker(lx + 260, legY, 'added', 3.5);
      ctx.fillStyle = '#555'; ctx.fillText('新增买点', lx + 268, legY);
    } else {
      ctx.beginPath();
      for (var i = 0; i < n; i++) {
        var c = closes[i];
        if (!finite(c)) { started = false; continue; }
        var x = X(i), y = Y(c);
        if (!started) { ctx.moveTo(x, y); started = true; } else { ctx.lineTo(x, y); }
      }
      ctx.lineWidth = 1.5;
      ctx.strokeStyle = '#1677ff';
      ctx.stroke();

      // MA200 均线：跳过 null，前 199 日不连线
      started = false;
      ctx.beginPath();
      for (var mi = 0; mi < n; mi++) {
        var mv = ma200[mi];
        if (!finite(mv)) { started = false; continue; }
        if (!started) { ctx.moveTo(X(mi), Y(mv)); started = true; } else { ctx.lineTo(X(mi), Y(mv)); }
      }
      ctx.lineWidth = 1.3;
      ctx.strokeStyle = '#fa8c16';
      ctx.stroke();

      // 图例：收盘价 / MA200
      ctx.strokeStyle = '#1677ff';
      ctx.lineWidth = 2;
      ctx.beginPath(); ctx.moveTo(lx, ly); ctx.lineTo(lx + 16, ly); ctx.stroke();
      ctx.fillStyle = '#555';
      ctx.fillText('收盘价', lx + 20, ly);
      ctx.strokeStyle = '#fa8c16';
      ctx.beginPath(); ctx.moveTo(lx + 66, ly); ctx.lineTo(lx + 82, ly); ctx.stroke();
      ctx.fillText('MA200', lx + 86, ly);
      if (this.opt.removedPoints && this.opt.removedPoints.length) {
        var rx = lx + 146;
        ctx.beginPath();
        ctx.fillStyle = '#fff';
        ctx.strokeStyle = '#52c41a';
        ctx.lineWidth = 2;
        ctx.arc(rx + 5, ly, 5, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
        ctx.fillStyle = '#555';
        ctx.fillText('减少的买点', rx + 14, ly);
      }
      if (this.opt.addedPoints && this.opt.addedPoints.length) {
        var ax = lx + 246;
        ctx.beginPath();
        ctx.fillStyle = '#1677ff';
        ctx.arc(ax + 5, ly, 5, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = '#555';
        ctx.fillText('新增买点', ax + 14, ly);
      }

      ctx.beginPath();
      started = false;
      for (var i2 = 0; i2 < n; i2++) {
        var c2 = closes[i2];
        if (!finite(c2)) { started = false; continue; }
        if (!started) { ctx.moveTo(X(i2), Y(c2)); started = true; } else { ctx.lineTo(X(i2), Y(c2)); }
      }
      if (n > 0) {
        var lastValid = -1;
        for (var j = n - 1; j >= 0; j--) { if (finite(closes[j])) { lastValid = j; break; } }
        var firstValid = -1;
        for (var j2 = 0; j2 < n; j2++) { if (finite(closes[j2])) { firstValid = j2; break; } }
        if (firstValid >= 0 && lastValid >= 0) {
          ctx.lineTo(X(lastValid), PAD.top + plotH);
          ctx.lineTo(X(firstValid), PAD.top + plotH);
          ctx.closePath();
          ctx.fillStyle = 'rgba(22,119,255,0.06)';
          ctx.fill();
        }
      }
    }

    function drawPoints(points, mode) {
      if (!Array.isArray(points)) return;
      for (var p = 0; p < points.length; p++) {
        var item = points[p];
        if (!Array.isArray(item)) continue;
        var idx = Object.prototype.hasOwnProperty.call(dateIndex, item[0])
          ? dateIndex[item[0]] : -1;
        if (idx < 0) continue;
        var py = finite(item[1]) ? Y(item[1]) : (finite(closes[idx]) ? Y(closes[idx]) : NaN);
        if (!finite(py)) continue;
        drawMarker(X(idx), py, mode, 5);
      }
    }
    if (!compareMode) {
      drawPoints(this.opt.buyPoints, 'buy');
      drawPoints(this.opt.sellPoints, 'sell');
      drawPoints(this.opt.removedPoints, 'removed');
      drawPoints(this.opt.addedPoints, 'added');
    }

    if (this.selectedIdx != null && this.selectedIdx >= 0 && this.selectedIdx < n) {
      var si = this.selectedIdx;
      var sv = closes[si];
      if (finite(sv)) {
        var sx = X(si);
        ctx.strokeStyle = 'rgba(22, 119, 255, 0.55)';
        ctx.lineWidth = 2;
        ctx.setLineDash([5, 4]);
        ctx.beginPath();
        ctx.moveTo(sx, PAD.top);
        ctx.lineTo(sx, PAD.top + plotH);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.fillStyle = '#1677ff';
        ctx.beginPath();
        ctx.arc(sx, Y(sv), 7, 0, Math.PI * 2);
        ctx.fill();
        ctx.strokeStyle = '#fff';
        ctx.lineWidth = 2;
        ctx.stroke();
      }
    }

    if (this.hover && !this.drag) {
      var hx = this.hover.x - rect.left;
      var hy = this.hover.y - rect.top;
      if (hx >= PAD.left && hx <= PAD.left + plotW && hy >= PAD.top && hy <= PAD.top + plotH) {
        var idx2 = Math.round(v0 + (hx - PAD.left) / plotW * span);
        if (idx2 >= 0 && idx2 < n) {
          ctx.strokeStyle = '#999';
          ctx.setLineDash([4, 4]);
          ctx.beginPath();
          ctx.moveTo(X(idx2), PAD.top);
          ctx.lineTo(X(idx2), PAD.top + plotH);
          ctx.moveTo(PAD.left, hy);
          ctx.lineTo(PAD.left + plotW, hy);
          ctx.stroke();
          ctx.setLineDash([]);

          var cv = closes[idx2];
          var mv2 = ma200[idx2];
          var isBuy = idx2 < this.opt.buys.length && !!this.opt.buys[idx2];
          var isSell = idx2 < this.opt.sells.length && !!this.opt.sells[idx2];
          var tipLines = typeof this.tipLines === 'function'
            ? this.tipLines(labels[idx2], closes[idx2], isBuy, isSell) : null;
          var badge = isBuy && isSell ? '买入 / 卖出' : (isBuy ? '买入' : (isSell ? '卖出' : ''));
          if (badge) {
            this.tipSignal.textContent = badge;
            this.tipSignal.style.background = isBuy && isSell ? '#fa8c16' : (isSell ? '#ff4d4f' : '#52c41a');
            this.tipSignal.style.display = 'inline-block';
          } else {
            this.tipSignal.textContent = '';
            this.tipSignal.style.display = 'none';
          }
          var hasAdvice = Array.isArray(tipLines) && tipLines.length > 0;
          if (Array.isArray(tipLines) && tipLines.length) {
            this.tipBody.textContent = tipLines.join('\n');
          } else {
            var txt = labels[idx2] + (finite(cv) ? '  收盘 ' + cv.toLocaleString('zh-CN') : '  无数据');
            if (finite(mv2)) txt += '  MA200 ' + mv2.toLocaleString('zh-CN');
            this.tipBody.textContent = txt;
          }
          this.tipBody.style.paddingRight = badge && !hasAdvice ? '72px' : '0px';
          this.tip.style.display = 'block';
          var tw = this.tip.offsetWidth || 120;
          var th = this.tip.offsetHeight || 40;
          var left = hx + 12 + tw > w - 6 ? hx - tw - 12 : hx + 12;
          if (left < 4) left = 4;
          if (left + tw > w - 4) left = Math.max(4, w - tw - 4);
          var top = hy - th - 12;
          if (top < 4) top = hy + 12;
          if (top + th > h - 4) top = Math.max(4, h - th - 4);
          this.tip.style.left = left + 'px';
          this.tip.style.top = top + 'px';
        } else {
          this.tip.style.display = 'none';
        }
      } else {
        this.tip.style.display = 'none';
      }
    }
  };

  window.SelfChart = {
    init: function (el) { return new SelfChart(el); },
  };
})();
