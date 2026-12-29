/* 阶段条：六段轨道 + 六段填充 + 阶段名，外加悬停提示框与点击跳转。
 * 每段轨道的宽度按该阶段中位耗时占总时长的比例排布（边界取整，间隙固定）；
 * 填充用 rect 的宽度表示该阶段已完成的累计比例，由 Web Animations API 与环形共用同一时长。
 * 几何常量与 task/tools/make_trace.py 里的同名常量一致（check.py 会核对）。 */
(function (root) {
  'use strict';

  var NS = 'http://www.w3.org/2000/svg';
  var BAR_W = 604;     // 阶段条总宽
  var BAR_H = 78;      // viewBox 高（轨道 + 阶段名）
  var TRACK_H = 34;    // 轨道高
  var GAP = 14;        // 相邻两段的间隙
  var LABEL_Y = 60;    // 阶段名基线

  function el(name, attrs) {
    var node = document.createElementNS(NS, name);
    Object.keys(attrs).forEach(function (key) { node.setAttribute(key, attrs[key]); });
    return node;
  }

  function span(className, text) {
    var node = document.createElement('span');
    node.className = className;
    if (text) { node.textContent = text; }
    return node;
  }

  // 各段左边界：按「阶段起点 ÷ 总时长 × 可用宽度」取整；最后一条边界是阶段条右端。
  function boundaries(stages, total) {
    var n = stages.length;
    var room = BAR_W - GAP * (n - 1);
    var xs = stages.map(function (st, i) {
      return Math.round(i * GAP + room * st.start / total);
    });
    xs.push(BAR_W);
    return xs;
  }

  function create(svg, clock, options) {
    options = options || {};
    var stages = clock.stages;
    var total = clock.total;
    var timing = { duration: total, fill: 'both', easing: 'linear' };
    var xs = boundaries(stages, total);
    var items = [];

    stages.forEach(function (st, i) {
      var x = xs[i];
      var w = i === stages.length - 1 ? BAR_W - x : xs[i + 1] - x - GAP;
      var group = el('g', { 'class': 'seg', 'data-index': i, 'data-stage': st.stage });
      var track = el('rect', { 'class': 'seg-track', x: x, y: 0, width: w, height: TRACK_H, rx: 6 });
      var fill = el('rect', { 'class': 'seg-fill', x: x, y: 0, width: 0, height: TRACK_H, rx: 6 });
      fill.style.fill = 'var(--seg-' + (i + 1) + ')'; // 填充色取自样式表声明的 --seg-1 … --seg-6
      var label = el('text', { 'class': 'seg-label', x: x, y: LABEL_Y });
      label.textContent = st.label;
      var hit = el('rect', { 'class': 'seg-hit', x: x, y: -8, width: w, height: TRACK_H + 16 + 30 });
      group.appendChild(track);
      group.appendChild(fill);
      group.appendChild(label);
      group.appendChild(hit);
      svg.appendChild(group);

      // 填充宽度：本阶段起点前为 0，阶段内线性长到整段宽度，之后保持。
      var from = st.start / total;
      var to = Math.min(1, st.end / total);
      var frames = [{ width: '0px', offset: 0 }];
      if (from > 0) { frames.push({ width: '0px', offset: from }); }
      frames.push({ width: w + 'px', offset: to });
      if (to < 1) { frames.push({ width: w + 'px', offset: 1 }); } // 末帧必须落在 100%，否则会回落到基础值
      var anim = fill.animate(frames, timing);

      items.push({ group: group, track: track, fill: fill, hit: hit, x: x, width: w, anim: anim });
    });

    // 提示框：阶段名 + 耗时 + 占比
    var tip = document.createElement('div');
    tip.className = 'tip';
    tip.id = 'tip';
    tip.setAttribute('role', 'tooltip');
    tip.setAttribute('data-open', '0');
    tip.setAttribute('aria-hidden', 'true');
    var head = document.createElement('p');
    head.className = 'tip-head';
    var nameNode = span('tip-name');
    var keyNode = span('tip-key');
    head.appendChild(nameNode);
    head.appendChild(keyNode);
    var row = document.createElement('p');
    row.className = 'tip-row';
    var costNode = span('tip-v');
    var shareNode = span('tip-v');
    row.appendChild(span('tip-k', '耗时'));
    row.appendChild(costNode);
    row.appendChild(span('tip-sep', '/'));
    row.appendChild(span('tip-k', '占比'));
    row.appendChild(shareNode);
    tip.appendChild(head);
    tip.appendChild(row);
    (options.host || document.body).appendChild(tip);

    function place(i) {
      var box = items[i].hit.getBoundingClientRect();
      var w = tip.offsetWidth;
      var h = tip.offsetHeight;
      var left = box.left + box.width / 2 - w / 2;
      // 左边不越过环形右缘（不压描边），右边离视口留 24 px。
      var ringRight = options.ring ? options.ring.getBoundingClientRect().right : 0;
      left = Math.max(ringRight + 8, Math.min(root.innerWidth - w - 24, left));
      var top = box.top - h - 30; // 抬到阶段条上方的说明文字之上，不遮住它
      if (top < 8) { top = box.bottom + 10; }
      tip.style.left = left + 'px';
      tip.style.top = top + 'px';
    }

    function show(i) {
      var st = stages[i];
      nameNode.textContent = st.label;
      keyNode.textContent = st.stage;
      costNode.textContent = st.median + ' ms';
      shareNode.textContent = (st.median / total * 100).toFixed(1) + '%';
      tip.setAttribute('data-open', '1');
      tip.setAttribute('aria-hidden', 'false');
      place(i);
    }

    function hide() {
      tip.setAttribute('data-open', '0');
      tip.setAttribute('aria-hidden', 'true');
    }

    items.forEach(function (item, i) {
      item.group.addEventListener('mouseenter', function () { show(i); });
      item.group.addEventListener('mouseleave', hide);
      item.group.addEventListener('click', function () {
        if (options.onJump) { options.onJump(i); }
      });
    });

    function read() {
      return items.map(function (item) {
        var box = item.track.getBoundingClientRect();
        return {
          fill: parseFloat(getComputedStyle(item.fill).width),
          track: parseFloat(getComputedStyle(item.track).width),
          x: item.x,
          box: [box.left, box.top, box.right, box.bottom]
        };
      });
    }

    return {
      animations: items.map(function (item) { return item.anim; }),
      read: read,
      show: show,
      hide: hide,
      tooltip: tip
    };
  }

  root.WarmSegments = {
    create: create,
    BAR_W: BAR_W,
    BAR_H: BAR_H,
    TRACK_H: TRACK_H,
    GAP: GAP,
    LABEL_Y: LABEL_Y
  };
})(window);
