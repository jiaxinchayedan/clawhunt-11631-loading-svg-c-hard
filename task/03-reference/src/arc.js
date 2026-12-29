/* 环形：暗槽 + 描边 + 百分比。
 * 描边长度用 strokeDasharray 驱动，朝向用 rotate 驱动；两条动画与阶段条共用同一时长，
 * 由 Web Animations API 统一控制（播放、暂停、倍速、跳转都作用在同一组动画上）。
 * 几何常量与 task/tools/make_trace.py 里的同名常量一致（check.py 会核对）。 */
(function (root) {
  'use strict';

  var NS = 'http://www.w3.org/2000/svg';
  var VIEW = 296;      // viewBox 边长
  var CENTER = 148;    // 圆心
  var RADIUS = 118;    // 描边中线半径
  var STROKE = 18;     // 暗槽与描边的线宽
  var TURNS = 3;       // 描边起点随进度顺时针转的圈数
  var START_DEG = -90; // 起点在正上方

  function el(name, attrs) {
    var node = document.createElementNS(NS, name);
    Object.keys(attrs).forEach(function (key) { node.setAttribute(key, attrs[key]); });
    return node;
  }

  function create(svg, clock) {
    var total = clock.total;

    var group = el('g', { transform: 'translate(' + CENTER + ' ' + CENTER + ')' });
    var channel = el('circle', { 'class': 'ring-channel', r: RADIUS, cx: 0, cy: 0 });
    var arc = el('circle', { 'class': 'ring-arc', r: RADIUS, cx: 0, cy: 0 });
    group.appendChild(channel);
    group.appendChild(arc);

    var text = el('text', { 'class': 'pct', x: CENTER, y: CENTER, 'text-anchor': 'middle' });
    var numNode = el('tspan', { 'class': 'pct-num' });
    var unitNode = el('tspan', { 'class': 'pct-unit' });
    numNode.textContent = '0.0';
    unitNode.textContent = '%';
    text.appendChild(numNode);
    text.appendChild(unitNode);

    svg.appendChild(group);
    svg.appendChild(text);

    // 进度 0 → 1：描边从 0 伸到整圈（strokeDasharray 的第一项是描边长度，第二项是间隔），
    // 同时整条描边从 -90° 顺时针转 3 圈到 990°，终点回到正上方，环形闭合。
    var timing = { duration: total, fill: 'both', easing: 'linear' };
    var circumference = 2 * Math.PI * RADIUS;
    var lengthAnim = arc.animate([
      { strokeDasharray: '0 ' + circumference },
      { strokeDasharray: circumference + ' ' + circumference }
    ], timing);
    var rotateAnim = arc.animate([
      { transform: 'rotate(' + START_DEG + 'deg)' },
      { transform: 'rotate(' + (START_DEG + 360 * TURNS) + 'deg)' }
    ], timing);

    function read() {
      var style = getComputedStyle(arc);
      var dash = style.strokeDasharray.trim().split(/[\s,]+/).map(parseFloat);
      var matched = /matrix\(([^)]+)\)/.exec(style.transform);
      var matrix = matched ? matched[1].split(',').map(Number) : [1, 0, 0, 1, 0, 0];
      var angle = Math.atan2(matrix[1], matrix[0]) * 180 / Math.PI;
      return {
        length: dash[0],
        gap: dash[1],
        matrix: matrix,
        angle: ((angle % 360) + 360) % 360,
        radius: arc.r.baseVal.value,
        percentText: numNode.textContent + unitNode.textContent
      };
    }

    function setPercent(value) {
      var shown = value.toFixed(1);
      if (numNode.textContent !== shown) { numNode.textContent = shown; }
    }

    return {
      animations: [lengthAnim, rotateAnim],
      read: read,
      setPercent: setPercent
    };
  }

  root.WarmArc = {
    create: create,
    VIEW: VIEW,
    RADIUS: RADIUS,
    STROKE: STROKE,
    TURNS: TURNS
  };
})(window);
