/* 由 task/tools/make_trace.py 生成，请勿手改。
 * 固定随机源 SEED=36497；ms 取值 120–2400，自拟数据，无真实接口耗时。
 * 每阶段取 4 次采样的中位数（中间两项的平均）作驱动时长。
 */
(function (root) {
  'use strict';
  var STAGES = [
    { stage: 'probe', label: '探测', median: 674.5, start: 0, end: 674.5 },
    { stage: 'route', label: '选路', median: 901, start: 674.5, end: 1575.5 },
    { stage: 'shard', label: '分片', median: 1605.5, start: 1575.5, end: 3181 },
    { stage: 'sign', label: '验签', median: 950.5, start: 3181, end: 4131.5 },
    { stage: 'index', label: '建索引', median: 1195.5, start: 4131.5, end: 5327 },
    { stage: 'warm', label: '预热', median: 789, start: 5327, end: 6116 }
  ];
  var TOTAL = 6116;
  var SAMPLES = {
    probe: [421, 726, 623, 740],
    route: [1188, 858, 906, 896],
    shard: [1567, 1417, 1644, 2333],
    sign: [1253, 704, 836, 1065],
    index: [1050, 982, 1341, 1374],
    warm: [1032, 803, 741, 775]
  };
  function medianOf(list) {
    var s = list.slice().sort(function (a, b) { return a - b; });
    var n = s.length;
    return n % 2 ? s[(n - 1) / 2] : (s[n / 2 - 1] + s[n / 2]) / 2;
  }
  function locate(ms) {
    var t = Math.max(0, Math.min(TOTAL, ms));
    for (var i = STAGES.length - 1; i >= 0; i--) {
      if (t >= STAGES[i].start) {
        var st = STAGES[i];
        return { index: i, local: t - st.start, ratio: st.median > 0 ? (t - st.start) / st.median : 1 };
      }
    }
    return { index: 0, local: 0, ratio: 0 };
  }
  root.__WARM_CLOCK__ = {
    seed: 36497,
    attempts: 4,
    stages: STAGES,
    total: TOTAL,
    samples: SAMPLES,
    medianOf: medianOf,
    locate: locate
  };
})(typeof window !== 'undefined' ? window : globalThis);
