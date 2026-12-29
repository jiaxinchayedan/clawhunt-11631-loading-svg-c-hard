#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成加载动画页的三份输入：采样表、页面计时数据、终态参考图。

    python task/tools/make_trace.py          （仓库根目录）
    python tools/make_trace.py               （task/ 目录）

输出（相对 task/）：
    02-inputs/load_trace.csv          6 阶段 × 4 次采样 = 24 行，字段 stage,label,attempt,ms
    03-reference/src/clock.js         页面内联可用的计时数据（阶段、中位耗时、起点、总时长）
    02-inputs/参考图-终态.svg          终态参考图（环形闭合、六段全满、100.0%）

数据是自拟的：固定随机源 random.Random(SEED).random()，只调用 random() 这一个接口，
跨 Python 版本可复跑；ms 取值 120–2400，没有真实接口耗时。
"""
import argparse
import hashlib
import math
import random
import xml.etree.ElementTree as ET
from pathlib import Path

SEED = 36497
ATTEMPTS = 4
MS_MIN, MS_MAX = 120, 2400
JITTER = 0.30  # 每次采样相对该阶段中心值的抖动幅度（±30%）

# 六个阶段（stage → label）与各阶段的典型耗时区间（毫秒，自拟）
STAGES = [
    ("probe", "探测", (480, 760)),
    ("route", "选路", (700, 1100)),
    ("shard", "分片", (1450, 1900)),
    ("sign", "验签", (850, 1250)),
    ("index", "建索引", (1100, 1550)),
    ("warm", "预热", (560, 900)),
]

# 版式与配色（与 03-reference/src/arc.js、src/segments.js、assets/loader.css 保持一致）
RING_VIEW, RING_CENTER, RING_RADIUS, RING_STROKE, RING_TURNS = 296, 148, 118, 18, 3
BAR_W, BAR_H, TRACK_H, GAP, LABEL_Y = 604, 78, 34, 14, 60
COLORS = {
    "bg": "#141229",
    "panel": "#1E1B3C",
    "line": "#37326A",
    "track": "#2F2A5A",
    "ink": "#F1EEFF",
    "muted": "#ABA5D6",
    "dim": "#8F89BD",
    "accent": "#FF6FAE",
}
STAGE_COLORS = ["#8C7BFF", "#A276FF", "#BA72FB", "#D06FEF", "#E96FD6", "#FF73B4"]
FONT_STACK = ("-apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', "
              "'Hiragino Sans GB', 'Microsoft YaHei', 'Noto Sans CJK SC', sans-serif")
FS_DISPLAY, FS_TITLE, FS_LEAD, FS_BODY, FS_MICRO = 56, 32, 19, 17, 11


def draw_samples():
    """按固定随机源取 24 个 ms：每阶段先取中心值，再取 4 次带抖动的采样。"""
    rng = random.Random(SEED)
    rows = []
    for stage, label, (lo, hi) in STAGES:
        center = lo + rng.random() * (hi - lo)
        for attempt in range(1, ATTEMPTS + 1):
            raw = center * (1 + JITTER * (2 * rng.random() - 1))
            ms = max(MS_MIN, min(MS_MAX, int(round(raw))))
            rows.append({"stage": stage, "label": label, "attempt": attempt, "ms": ms})
    return rows


def median(values):
    """四次采样取中间两项的平均。"""
    ordered = sorted(values)
    n = len(ordered)
    if n % 2:
        return float(ordered[(n - 1) // 2])
    return (ordered[n // 2 - 1] + ordered[n // 2]) / 2


def build_model(rows):
    stages = []
    start = 0.0
    for stage, label, _ in STAGES:
        samples = [r["ms"] for r in rows if r["stage"] == stage]
        med = median(samples)
        stages.append({"stage": stage, "label": label, "samples": samples,
                       "median": med, "start": start, "end": start + med})
        start += med
    return {"stages": stages, "total": start}


def num(x):
    """整数不带小数点，.5 保留一位。"""
    return str(int(x)) if float(x).is_integer() else "%.1f" % x


def bar_boxes(stages, total):
    """各段的 (左边界, 宽度)，整数。与 src/segments.js 同一套取整规则：
    左边界 = round(段序 × 间隙 + 可用宽度 × 阶段起点 ÷ 总时长)，末段右端是阶段条右端。"""
    n = len(stages)
    room = BAR_W - GAP * (n - 1)
    xs = [int(math.floor(i * GAP + room * st["start"] / total + 0.5)) for i, st in enumerate(stages)]
    xs.append(BAR_W)
    return [(xs[i], xs[i + 1] - xs[i] - GAP) for i in range(n - 1)] + [(xs[n - 1], BAR_W - xs[n - 1])]


def write_csv(model, path):
    lines = ["stage,label,attempt,ms"]
    for st in model["stages"]:
        for i, ms in enumerate(st["samples"], start=1):
            lines.append("%s,%s,%d,%d" % (st["stage"], st["label"], i, ms))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def write_clock_js(model, path):
    out = []
    out.append("/* 由 task/tools/make_trace.py 生成，请勿手改。")
    out.append(" * 固定随机源 SEED=%d；ms 取值 %d–%d，自拟数据，无真实接口耗时。" % (SEED, MS_MIN, MS_MAX))
    out.append(" * 每阶段取 %d 次采样的中位数（中间两项的平均）作驱动时长。" % ATTEMPTS)
    out.append(" */")
    out.append("(function (root) {")
    out.append("  'use strict';")
    out.append("  var STAGES = [")
    for i, st in enumerate(model["stages"]):
        comma = "," if i < len(model["stages"]) - 1 else ""
        out.append("    { stage: '%s', label: '%s', median: %s, start: %s, end: %s }%s"
                   % (st["stage"], st["label"], num(st["median"]), num(st["start"]), num(st["end"]), comma))
    out.append("  ];")
    out.append("  var TOTAL = %s;" % num(model["total"]))
    out.append("  var SAMPLES = {")
    for i, st in enumerate(model["stages"]):
        comma = "," if i < len(model["stages"]) - 1 else ""
        out.append("    %s: [%s]%s" % (st["stage"], ", ".join(str(v) for v in st["samples"]), comma))
    out.append("  };")
    out.append("  function medianOf(list) {")
    out.append("    var s = list.slice().sort(function (a, b) { return a - b; });")
    out.append("    var n = s.length;")
    out.append("    return n % 2 ? s[(n - 1) / 2] : (s[n / 2 - 1] + s[n / 2]) / 2;")
    out.append("  }")
    out.append("  function locate(ms) {")
    out.append("    var t = Math.max(0, Math.min(TOTAL, ms));")
    out.append("    for (var i = STAGES.length - 1; i >= 0; i--) {")
    out.append("      if (t >= STAGES[i].start) {")
    out.append("        var st = STAGES[i];")
    out.append("        return { index: i, local: t - st.start, ratio: st.median > 0 ? (t - st.start) / st.median : 1 };")
    out.append("      }")
    out.append("    }")
    out.append("    return { index: 0, local: 0, ratio: 0 };")
    out.append("  }")
    out.append("  root.__WARM_CLOCK__ = {")
    out.append("    seed: %d," % SEED)
    out.append("    attempts: %d," % ATTEMPTS)
    out.append("    stages: STAGES,")
    out.append("    total: TOTAL,")
    out.append("    samples: SAMPLES,")
    out.append("    medianOf: medianOf,")
    out.append("    locate: locate")
    out.append("  };")
    out.append("})(typeof window !== 'undefined' ? window : globalThis);")
    path.write_text("\n".join(out) + "\n", encoding="utf-8", newline="\n")


def write_reference_svg(model, path):
    """画终态：环形闭合、六段全满、100.0%。版式与页面在宽窗口下的排布一致。"""
    W, H = 1120, 600
    card_x, card_y, card_w, card_h = 24, 112, 1072, 384
    ring_x, ring_y = 96, card_y + 24
    cx, cy = ring_x + RING_CENTER, ring_y + RING_CENTER
    bar_x = ring_x + RING_VIEW + 28
    bar_y = ring_y + 75 + 21
    ctrl_y = card_y + card_h + 16
    total_s = "%.2f s" % (model["total"] / 1000)
    p = []
    p.append('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" width="%d" height="%d" '
             'font-family="%s" role="img" aria-labelledby="refTitle refDesc">' % (W, H, W, H, FONT_STACK))
    p.append('  <title id="refTitle">终态参考图 · 边缘节点资源预热</title>')
    p.append('  <desc id="refDesc">环形闭合、六段阶段条全满、百分比 100.0% 的完成态。</desc>')
    p.append('  <rect width="%d" height="%d" fill="%s"/>' % (W, H, COLORS["bg"]))
    p.append('  <text x="24" y="60" font-size="%d" font-weight="650" fill="%s">边缘节点资源预热</text>'
             % (FS_TITLE, COLORS["ink"]))
    p.append('  <text x="24" y="90" font-size="%d" fill="%s">加载动画 · Visual Coding SVG 与动画 · 困难</text>'
             % (FS_BODY, COLORS["muted"]))
    p.append('  <rect x="%d" y="%d" width="%d" height="%d" rx="18" fill="%s" stroke="%s"/>'
             % (card_x, card_y, card_w, card_h, COLORS["panel"], COLORS["line"]))
    # 环形：暗槽 + 闭合的描边 + 百分比
    p.append('  <g transform="translate(%d %d)">' % (cx, cy))
    p.append('    <circle r="%d" cx="0" cy="0" fill="none" stroke="%s" stroke-width="%d"/>'
             % (RING_RADIUS, COLORS["track"], RING_STROKE))
    p.append('    <circle r="%d" cx="0" cy="0" fill="none" stroke="%s" stroke-width="%d"/>'
             % (RING_RADIUS, COLORS["accent"], RING_STROKE))
    p.append('  </g>')
    p.append('  <text x="%d" y="%d" text-anchor="middle" dominant-baseline="central" fill="%s">'
             '<tspan font-size="%d" font-weight="700">100.0</tspan>'
             '<tspan font-size="%d" font-weight="600" fill="%s">%%</tspan></text>'
             % (cx, cy, COLORS["ink"], FS_DISPLAY, FS_LEAD, COLORS["muted"]))
    status_y = ring_y + RING_VIEW + 12 + 26
    p.append('  <circle cx="%d" cy="%d" r="5" fill="%s"/>' % (cx - 150, status_y - 6, COLORS["accent"]))
    p.append('  <text x="%d" y="%d" font-size="%d" fill="%s">预热完毕 · 环形闭合 · 100.0%%</text>'
             % (cx - 135, status_y, FS_LEAD, COLORS["muted"]))
    # 阶段条：六段轨道 + 全满的填充 + 阶段名
    p.append('  <text x="%d" y="%d" font-size="%d" letter-spacing="0.8" fill="%s">阶段条 · 六段按中位耗时排布</text>'
             % (bar_x, bar_y - 11, FS_MICRO, COLORS["dim"]))
    boxes = bar_boxes(model["stages"], model["total"])
    for i, st in enumerate(model["stages"]):
        x, w = boxes[i]
        p.append('  <rect x="%d" y="%d" width="%d" height="%d" rx="6" fill="%s"/>'
                 % (bar_x + x, bar_y, w, TRACK_H, STAGE_COLORS[i]))
        p.append('  <text x="%d" y="%d" font-size="%d" fill="%s">%s</text>'
                 % (bar_x + x, bar_y + LABEL_Y, FS_BODY, COLORS["muted"], st["label"]))
    # 读数
    reads = [("已播", total_s), ("总时长", total_s), ("预计剩余", "0.00 s"), ("倍速", "1×")]
    read_y = bar_y + BAR_H + 26
    for i, (k, v) in enumerate(reads):
        rx = bar_x + i * 104
        p.append('  <text x="%d" y="%d" font-size="%d" letter-spacing="0.8" fill="%s">%s</text>'
                 % (rx, read_y + FS_MICRO, FS_MICRO, COLORS["dim"], k))
        p.append('  <text x="%d" y="%d" font-size="%d" fill="%s">%s</text>'
                 % (rx, read_y + FS_MICRO + 26, FS_LEAD, COLORS["ink"], v))
    # 控制条
    p.append('  <rect x="24" y="%d" width="84" height="40" rx="10" fill="%s"/>' % (ctrl_y, COLORS["accent"]))
    p.append('  <text x="66" y="%d" text-anchor="middle" font-size="%d" font-weight="600" fill="#1A0F1F">播放</text>'
             % (ctrl_y + 26, FS_BODY))
    for i, label in enumerate(["1×", "2×", "4×"]):
        bx = 124 + i * 56
        active = i == 0
        p.append('  <rect x="%d" y="%d" width="50" height="40" rx="10" fill="%s" stroke="%s"/>'
                 % (bx, ctrl_y, COLORS["panel"] if not active else "#292552",
                    COLORS["accent"] if active else COLORS["line"]))
        p.append('  <text x="%d" y="%d" text-anchor="middle" font-size="%d" fill="%s">%s</text>'
                 % (bx + 25, ctrl_y + 26, FS_BODY, COLORS["accent"] if active else COLORS["ink"], label))
    p.append('  <text x="%d" y="%d" text-anchor="end" font-size="%d" fill="%s">'
             '点击阶段段跳到该阶段起点 · 悬停阶段段看耗时与占比</text>'
             % (W - 24, ctrl_y + 26, FS_BODY, COLORS["dim"]))
    p.append('</svg>')
    text = "\n".join(p) + "\n"
    ET.fromstring(text)  # 写盘前确认是合法 XML
    path.write_text(text, encoding="utf-8", newline="\n")


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    here = Path(__file__).resolve()
    parser = argparse.ArgumentParser(description="生成 load_trace.csv、src/clock.js 与终态参考图")
    parser.add_argument("--root", default=str(here.parents[1]),
                        help="输出根目录（默认 task/）；只用于复跑比对")
    args = parser.parse_args()
    root = Path(args.root).resolve()

    rows = draw_samples()
    model = build_model(rows)
    targets = [
        (root / "02-inputs" / "load_trace.csv", write_csv),
        (root / "03-reference" / "src" / "clock.js", write_clock_js),
        (root / "02-inputs" / "参考图-终态.svg", write_reference_svg),
    ]
    for path, writer in targets:
        path.parent.mkdir(parents=True, exist_ok=True)
        writer(model, path)

    values = [r["ms"] for r in rows]
    print("SEED=%d  采样 %d 个  ms 范围 %d–%d" % (SEED, len(values), min(values), max(values)))
    for st in model["stages"]:
        print("  %-5s %-3s 采样 %s  中位数 %s ms  起点 %s ms"
              % (st["stage"], st["label"], st["samples"], num(st["median"]), num(st["start"])))
    print("总时长 %s ms（六个中位数之和）" % num(model["total"]))
    for path, _ in targets:
        print("sha256  %s  %s" % (sha256(path), path.relative_to(root).as_posix()))


if __name__ == "__main__":
    main()
