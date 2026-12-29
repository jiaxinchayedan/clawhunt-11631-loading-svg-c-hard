#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""11631 · 边缘节点资源预热加载动画 · 自动判定程序

用法（两种位置都行）：
    python task/04-rubric/check.py      仓库根目录
    python 04-rubric/check.py           task/ 目录

先做结构检查（不需浏览器），再用 Playwright 打开成品，逐条判定 04-rubric/rubric.md 里的 14 条判据。
每条判据在 file:// 与静态站点两种打开方式下各判一遍，输出 pass/fail 与实测值。

退出码：全部通过 0；任一条不通过 1；缺 Playwright 或判定环境起不来 2（判据不判定，不假装通过）。
输出里只出现相对仓库根目录的路径，不含时间戳；时间相关的断言只打印差值或范围结论，所以两次运行的输出逐字节相同。
"""
import csv
import hashlib
import math
import os
import re
import sys
import threading
import time
import xml.etree.ElementTree as ET
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

# 输出统一为 UTF-8 + LF：重定向到文件时逐字节可复现，不受控制台代码页影响。
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', newline='\n')

ROOT = Path(__file__).resolve().parents[2]
TASK = ROOT / 'task'
INPUTS = TASK / '02-inputs'
REF = TASK / '03-reference'

REQUIRED_FILES = [
    'task/01-brief/需求原文.md',
    'task/02-inputs/load_trace.csv',
    'task/02-inputs/参考图-终态.svg',
    'task/03-reference/index.html',
    'task/03-reference/src/arc.js',
    'task/03-reference/src/segments.js',
    'task/03-reference/src/clock.js',
    'task/03-reference/assets/loader.css',
    'task/03-reference/README.md',
    'task/04-rubric/rubric.md',
    'task/04-rubric/check.py',
    'task/05-licenses/来源与授权.md',
    'task/tools/make_trace.py',
    '.gitattributes',
]
EXPECTED_INPUTS = ['load_trace.csv', '参考图-终态.svg']
EXPECTED_REFERENCE = ['README.md', 'assets/loader.css', 'index.html', 'src/arc.js', 'src/clock.js', 'src/segments.js']
GENERATED = ['02-inputs/load_trace.csv', '03-reference/src/clock.js', '02-inputs/参考图-终态.svg']

STAGE_ORDER = [('probe', '探测'), ('route', '选路'), ('shard', '分片'),
               ('sign', '验签'), ('index', '建索引'), ('warm', '预热')]
MS_MIN, MS_MAX = 120, 2400
TOPIC = ['加载动画', 'Visual Coding SVG 与动画', '困难']
R_KEYWORDS = {1: '环形', 2: '阶段条', 3: '暂停', 4: '倍速', 5: '跳转', 6: '悬停', 7: '百分比', 8: '初始态', 9: '打开'}
CONTRACT_EXAMPLES = [
    '1024 宽窗口下 scrollWidth 不大于 clientWidth，环形与阶段条同屏，阶段条的六段包围盒互不相交',
    '暂停后环形朝向与阶段条宽度不变，再播放从当前帧接着走',
    '环形描边长度与进度比例乘周长相差不超过 1 像素，剩余时间读数与总时长减已播时长再除以倍速相差不超过 0.1 秒',
]
LICENSE_SENTENCE = ('本单样本许可：授权委托方将本仓库的全部内容用于 AI 模型训练与评测，允许改写加工；'
                    '样本仅供委托方评测与训练，不转售、不再分发。')
PRINT_ORDER = ['V1', 'V2', 'V3', 'V4', 'F1', 'F2', 'F3', 'F4', 'F5', 'F6', 'Q1', 'Q2', 'Q3', 'Q4']
RUN_ORDER = ['V1', 'V2', 'V3', 'V4', 'F2', 'F3', 'F4', 'F5', 'F6', 'Q1', 'Q2', 'Q3', 'Q4', 'F1']  # F1 最后跑，覆盖整段会话
THRESHOLD_KEYS = {
    'V1': ('viewport_w', 'viewport_h', 'contrast', 'font_px', 'edge_px', 'overlap_pct'),
    'V2': ('min_gap_px',),
    'V3': ('zero_px',),
    'V4': ('close_px',),
    'F1': ('max_console_errors', 'max_external_requests'),
    'F2': ('angle_deg', 'width_px'),
    'F3': ('rate_tol', 'hold_ms'),
    'F4': ('remain_s', 'switch_ms', 'rate_tol'),
    'F5': ('jump_ms', 'width_px', 'pct_pp'),
    'F6': ('share_pp', 'edge_px'),
    'Q1': ('arc_px',),
    'Q2': ('width_px', 'ratio_px'),
    'Q3': ('remain_s',),
    'Q4': ('pct_pp',),
}
CONTRACT_FIXED = {('V1', 'viewport_w'): 1024.0, ('Q1', 'arc_px'): 1.0, ('Q3', 'remain_s'): 0.1}
CONTRACT_FILES = [rel for rel in REQUIRED_FILES if rel != '.gitattributes']  # 合同点名的 13 个文件
JUNK_NAMES = {'__pycache__', '.DS_Store', 'Thumbs.db', 'desktop.ini', '.idea', '.vscode', '.git'}
JUNK_SUFFIXES = ('.pyc', '.pyo', '.bak', '.swp', '.swo', '.orig', '.rej', '.tmp', '~')


# ---------------------------------------------------------------- 小工具

def read(path):
    return Path(path).read_text(encoding='utf-8')


def is_junk(rel):
    return any(part in JUNK_NAMES for part in rel.parts) or rel.name.endswith(JUNK_SUFFIXES)


def list_files(base):
    """列出目录下的文件（相对路径，POSIX 分隔），忽略系统杂文件。"""
    out = []
    for path in base.rglob('*'):
        if path.is_file() and not is_junk(path.relative_to(base)):
            out.append(path.relative_to(base).as_posix())
    return sorted(out)


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def median(values):
    ordered = sorted(values)
    n = len(ordered)
    return float(ordered[(n - 1) // 2]) if n % 2 else (ordered[n // 2 - 1] + ordered[n // 2]) / 2


def fmt_num(x):
    return str(int(round(x))) if abs(x - round(x)) < 1e-9 else '%.1f' % x


def fmt_ms(x):
    return str(int(x)) if float(x).is_integer() else '%.1f' % x


def yes(flag):
    return '是' if flag else '否'


def box_text(box):
    return '(%s,%s)-(%s,%s)' % tuple(fmt_num(v) for v in box)


def clamp01(x):
    return max(0.0, min(1.0, x))


def circ_diff(a, b):
    return abs((a - b + 180.0) % 360.0 - 180.0)


def parse_num(text):
    matched = re.match(r'\s*(-?\d+(?:\.\d+)?)', text or '')
    return float(matched.group(1)) if matched else float('nan')


def js_const(text, name):
    matched = re.search(r'var %s = (-?[\d.]+);' % name, text)
    return float(matched.group(1)) if matched else None


def bar_layout(stages, total, bar_w, gap):
    """与 src/segments.js 同一套取整规则：各段左边界取整，末段右端是阶段条右端。"""
    n = len(stages)
    room = bar_w - gap * (n - 1)
    xs = [int(math.floor(i * gap + room * st['start'] / total + 0.5)) for i, st in enumerate(stages)]
    xs.append(bar_w)
    widths = [xs[i + 1] - xs[i] - gap for i in range(n - 1)] + [bar_w - xs[n - 1]]
    return xs[:-1], widths


# ---------------------------------------------------------------- 数据模型（只从 CSV 算，不信 clock.js）

def load_model():
    problems = []
    stages = []
    with open(INPUTS / 'load_trace.csv', encoding='utf-8', newline='') as handle:
        rows = list(csv.reader(handle))
    if not rows or rows[0] != ['stage', 'label', 'attempt', 'ms']:
        problems.append('表头不是 stage,label,attempt,ms')
        return {'stages': [], 'total': 0.0, 'problems': problems, 'rows': len(rows)}
    body = rows[1:]
    if len(body) != 24:
        problems.append('数据行 %d 行，应为 24 行' % len(body))
    seen = set()
    start = 0.0
    for stage, label in STAGE_ORDER:
        mine = [r for r in body if len(r) == 4 and r[0] == stage]
        if [r[1] for r in mine] != [label] * 4:
            problems.append('%s 的 label 不是 %s × 4' % (stage, label))
        if [r[2] for r in mine] != ['1', '2', '3', '4']:
            problems.append('%s 的 attempt 不是 1–4' % stage)
        samples = []
        for row in mine:
            if not re.fullmatch(r'\d+', row[3]):
                problems.append('%s 有非整数 ms：%s' % (stage, row[3]))
                continue
            ms = int(row[3])
            if not MS_MIN <= ms <= MS_MAX:
                problems.append('%s 的 ms=%d 超出 %d–%d' % (stage, ms, MS_MIN, MS_MAX))
            samples.append(ms)
        seen.update(r[0] for r in mine)
        if len(samples) != 4:
            problems.append('%s 的采样不是 4 次' % stage)
            continue
        med = median(samples)
        stages.append({'stage': stage, 'label': label, 'samples': samples,
                       'median': med, 'start': start, 'end': start + med})
        start += med
    extra = sorted(set(r[0] for r in body if len(r) == 4) - seen)
    if extra:
        problems.append('出现约定外的 stage：%s' % '、'.join(extra))
    return {'stages': stages, 'total': start, 'problems': problems, 'rows': len(body)}


# ---------------------------------------------------------------- 结构检查

def parse_brief():
    text = read(TASK / '01-brief' / '需求原文.md')
    reqs = [(int(n), title.strip()) for n, title in re.findall(r'^- \*\*R(\d+) ([^*]+)\*\*', text, re.M)]
    matched = re.search(r'^## 选题\s*\n\s*\n(.+?)\s*$', text, re.M)
    topic = [token.strip() for token in matched.group(1).split(' · ')] if matched else []
    return reqs, topic


def parse_rubric():
    text = read(TASK / '04-rubric' / 'rubric.md')
    heads = list(re.finditer(r'^### ([VFQ])(\d+) · (.+?)（(R[0-9R、]+)）\s*$', text, re.M))
    criteria = []
    for i, head in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        body = text[head.end():end]

        def line(prefix, body=body):
            matched = re.search(r'^- ' + prefix + r'：(.+?)\s*$', body, re.M)
            return matched.group(1) if matched else None

        thresholds = {}
        for key, value in re.findall(r'([a-z_]+)=([0-9.]+(?:\|[0-9.]+)*)', line('阈值') or ''):
            thresholds[key] = [float(v) for v in value.split('|')] if '|' in value else float(value)
        criteria.append({
            'id': head.group(1) + head.group(2),
            'group': head.group(1),
            'title': head.group(3),
            'refs': re.findall(r'R\d+', head.group(4)),
            'method': line('判定办法'),
            'condition': line('达标条件'),
            'thresholds': thresholds,
        })
    table = dict((rid, refs.split('、')) for rid, refs in
                 re.findall(r'^\| (R\d+) [^|]*\| ([^|]+) \|$', text, re.M))
    return criteria, table, text


def s1_files():
    missing = [rel for rel in CONTRACT_FILES if not (ROOT / rel).is_file()]
    inputs = list_files(INPUTS)
    reference = list_files(REF)
    extra = ([p for p in inputs if p not in EXPECTED_INPUTS]
             + [p for p in reference if p not in EXPECTED_REFERENCE])
    gitattributes = read(ROOT / '.gitattributes') if (ROOT / '.gitattributes').is_file() else ''
    ok = (not missing and inputs == sorted(EXPECTED_INPUTS)
          and reference == sorted(EXPECTED_REFERENCE) and gitattributes == '* text=auto eol=lf\n')
    return ok, [
        '合同点名文件 %d/%d 齐备%s' % (len(CONTRACT_FILES) - len(missing), len(CONTRACT_FILES),
                                  '；缺 ' + '、'.join(missing) if missing else ''),
        '02-inputs %d/%d、03-reference %d/%d，无多余文件%s'
        % (len([p for p in inputs if p in EXPECTED_INPUTS]), len(EXPECTED_INPUTS),
           len([p for p in reference if p in EXPECTED_REFERENCE]), len(EXPECTED_REFERENCE),
           '；多余 ' + '、'.join(extra) if extra else ''),
        '仓库根目录另有 .gitattributes，为 `* text=auto eol=lf`：%s' % yes(gitattributes == '* text=auto eol=lf\n'),
    ]


def s2_mapping():
    reqs, _ = parse_brief()
    criteria, table, text = parse_rubric()
    ids = [c['id'] for c in criteria]
    groups = {g: len([c for c in criteria if c['group'] == g]) for g in 'VFQ'}
    req_ok = ([n for n, _ in reqs] == list(range(1, 10))
              and all(R_KEYWORDS[n] in title for n, title in reqs))
    count_ok = ids == PRINT_ORDER and (groups['V'], groups['F'], groups['Q']) == (4, 6, 4)
    complete = [c['id'] for c in criteria
                if not c['method'] or not c['condition'] or '是；否则否' not in c['condition']
                or not set(THRESHOLD_KEYS.get(c['id'], ())) <= set(c['thresholds'])]
    covered = set(r for c in criteria for r in c['refs'])
    refs_ok = covered == {'R%d' % n for n in range(1, 10)} and all(c['refs'] for c in criteria)
    by_head = {rid: sorted(c['id'] for c in criteria if rid in c['refs']) for rid in covered}
    table_ok = (set(table) == {'R%d' % n for n in range(1, 10)}
                and all(sorted(refs) == by_head.get(rid, []) for rid, refs in table.items()))
    examples_ok = all(example in text for example in CONTRACT_EXAMPLES)
    asserted = [cid for cid in ids if cid in CRITERIA]
    fixed_ok = all(criteria_by_id(criteria, cid)['thresholds'].get(key) == value
                   for (cid, key), value in CONTRACT_FIXED.items() if cid in ids)
    ok = all([req_ok, count_ok, not complete, refs_ok, table_ok, examples_ok,
              asserted == ids, fixed_ok])
    return ok, [
        '需求原文 R1–R9：%d/9，顺序正确且标题与合同要点对应：%s' % (len(reqs), yes(req_ok)),
        '判据条数：视觉 %d / 功能 %d / 定量 %d，编号连续：%s' % (groups['V'], groups['F'], groups['Q'], yes(count_ok)),
        '每条判据都有判定办法、达标条件（是/否）与阈值：%d/%d%s'
        % (len(criteria) - len(complete), len(criteria), '；缺 ' + '、'.join(complete) if complete else ''),
        'R1–R9 都有判据、每条判据都指向 R：%s；对照表与判据标题一致：%s' % (yes(refs_ok), yes(table_ok)),
        '合同三条判据例逐字出现在 rubric.md：%s；合同写死的阈值（1024 宽、1 像素、0.1 秒）一致：%s'
        % (yes(examples_ok), yes(fixed_ok)),
        '每条判据在 check.py 里都有断言：%d/%d' % (len(asserted), len(ids)),
    ]


def criteria_by_id(criteria, cid):
    for c in criteria:
        if c['id'] == cid:
            return c
    return {'thresholds': {}}


def s3_licenses():
    text = read(TASK / '05-licenses' / '来源与授权.md')
    files = ['02-inputs/' + p for p in list_files(INPUTS)] + ['03-reference/' + p for p in list_files(REF)]
    missing = [rel for rel in files if rel not in text]
    lines = text.splitlines()
    stale = [rel for rel in GENERATED
             if not any(rel in ln and sha256(TASK / rel) in ln for ln in lines)]
    ok = (not missing and LICENSE_SENTENCE in text and '需求原文是自拟委托，不是真实委托脱敏' in text
          and 'tools/make_trace.py' in text and not stale)
    return ok, [
        '02-inputs 与 03-reference 下每个文件都列在来源与授权.md：%d/%d%s'
        % (len(files) - len(missing), len(files), '；缺 ' + '、'.join(missing) if missing else ''),
        '三份生成物的 sha256 与文件一致：%s%s' % (yes(not stale), '；不一致 ' + '、'.join(stale) if stale else ''),
        '授权段逐字出现：%s；写明「需求原文是自拟委托，不是真实委托脱敏」：%s'
        % (yes(LICENSE_SENTENCE in text), yes('需求原文是自拟委托，不是真实委托脱敏' in text)),
    ]


def s4_topic():
    _, topic = parse_brief()
    matched = re.search(r'<title>(.+?)</title>', read(REF / 'index.html'), re.S)
    title = [token.strip() for token in matched.group(1).split(' · ')] if matched else []
    ok = topic == TOPIC and title[-3:] == TOPIC
    return ok, [
        '需求原文选题段：%s' % ' · '.join(topic),
        '页面标题：%s' % ' · '.join(title),
        '场景、题型、难度三处吻合：%s' % yes(ok),
    ]


def s5_data(model):
    problems = list(model['problems'])
    stages, total = model['stages'], model['total']
    clock = read(REF / 'src' / 'clock.js')
    entries = re.findall(r"\{ stage: '(\w+)', label: '([^']+)', median: ([\d.]+), start: ([\d.]+), end: ([\d.]+) \}", clock)
    expected = [(st['stage'], st['label'], fmt_ms(st['median']), fmt_ms(st['start']), fmt_ms(st['end'])) for st in stages]
    if entries != expected:
        problems.append('clock.js 的阶段表与 CSV 中位数不一致')
    matched = re.search(r'var TOTAL = ([\d.]+);', clock)
    if not matched or abs(float(matched.group(1)) - total) > 1e-9:
        problems.append('clock.js 的 TOTAL 与六个中位数之和不一致')
    samples = dict((name, [int(v) for v in values.split(', ')]) for name, values in
                   re.findall(r'^\s*(\w+): \[([\d, ]+)\],?$', clock, re.M))
    if samples != {st['stage']: st['samples'] for st in stages}:
        problems.append('clock.js 的采样值与 CSV 不一致')

    # 终态参考图：合法 XML，版式常量与页面一致
    svg_text = read(INPUTS / '参考图-终态.svg')
    try:
        root = ET.fromstring(svg_text)
    except ET.ParseError as exc:
        problems.append('参考图不是合法 XML：%s' % exc)
        root = None
    if root is not None:
        ns = '{http://www.w3.org/2000/svg}'
        radius = js_const(read(REF / 'src' / 'arc.js'), 'RADIUS')
        seg = read(REF / 'src' / 'segments.js')
        bar_w, gap, track_h = js_const(seg, 'BAR_W'), js_const(seg, 'GAP'), js_const(seg, 'TRACK_H')
        css = read(REF / 'assets' / 'loader.css')
        accent = re.search(r'--accent:\s*(#[0-9A-Fa-f]{6})', css)
        accent = accent.group(1).upper() if accent else ''
        declared = dict((int(n), value.upper()) for n, value in re.findall(r'--seg-(\d):\s*(#[0-9A-Fa-f]{6})', css))
        texts = ''.join(root.itertext())
        if not root.get('viewBox'):
            problems.append('参考图没有 viewBox')
        if not all(st['label'] in texts for st in stages) or '100.0' not in texts:
            problems.append('参考图缺少六个阶段名或 100.0%')
        rings = [c for c in root.iter(ns + 'circle') if c.get('r') == fmt_ms(radius or -1)]
        if len(rings) != 2 or (accent and rings[-1].get('stroke', '').upper() != accent):
            problems.append('参考图的环形半径或主色与页面不一致')
        if None not in (bar_w, gap, track_h) and len(stages) == 6:
            xs, widths = bar_layout(stages, total, bar_w, gap)
            rects = [(float(r.get('x')), float(r.get('width'))) for r in root.iter(ns + 'rect')
                     if r.get('height') == fmt_ms(track_h)]
            origin = rects[0][0] if rects else 0.0  # 参考图里阶段条有整体横偏移，先归零再比
            if [(x - origin, w) for x, w in rects] != [(float(x), float(w)) for x, w in zip(xs, widths)]:
                problems.append('参考图的阶段条几何与页面不一致')
            bar_rects = [r for r in root.iter(ns + 'rect') if r.get('height') == fmt_ms(track_h)]
            if [r.get('fill', '').upper() for r in bar_rects] != [declared.get(n, '') for n in range(1, 7)]:
                problems.append('参考图的六段填充色与样式表声明不一致')
    ok = not problems
    return ok, [
        'load_trace.csv：%d 行，6 阶段 × 4 次采样，字段 stage,label,attempt,ms，ms 取值 %d–%d：%s'
        % (model['rows'], MS_MIN, MS_MAX, yes(not model['problems'])),
        'clock.js 的阶段、中位数、起点、总时长、采样值与 CSV 一致：%s'
        % yes(not [p for p in problems if p.startswith('clock.js')]),
        '参考图-终态.svg 为合法 SVG，环形与阶段条几何、主色与六段填充色和页面一致：%s'
        % yes(not [p for p in problems if p.startswith('参考图')]),
    ] + (['问题：' + '；'.join(problems)] if problems else [])


def s6_static():
    html = read(REF / 'index.html')
    css = read(REF / 'assets' / 'loader.css')
    favicon = '<link rel="icon" href="data:,">' in html
    banned = re.findall(r'<(canvas|img)\b', html, re.I)
    allowed = {'http://www.w3.org/2000/svg', 'http://127.0.0.1:4173/'}
    external = []
    for rel in EXPECTED_REFERENCE:
        for url in re.findall(r'https?://[^\s"\'<>)]+', read(REF / rel)):
            if url not in allowed:
                external.append('%s → %s' % (rel, url))
    css_links = re.findall(r'url\(|@import', css)
    ok = favicon and not banned and not external and not css_links
    return ok, [
        'index.html 有 <link rel="icon" href="data:,">：%s；没有 canvas 与 img 标签：%s'
        % (yes(favicon), yes(not banned)),
        '03-reference 的源码里没有外链地址：%s%s' % (yes(not external), '；' + '、'.join(external) if external else ''),
        'loader.css 不引用外部资源（无 url()、无 @import）：%s' % yes(not css_links),
    ]


STRUCTURE = [('S1', '目录与合同点名文件', s1_files),
             ('S2', 'R1–R9 与判据彼此对得上', s2_mapping),
             ('S3', '来源与授权.md 覆盖每个文件', s3_licenses),
             ('S4', '选题三处吻合', s4_topic),
             ('S5', '采样表、clock.js 与参考图一致', s5_data),
             ('S6', '零外链、favicon、无 canvas 与 img（静态扫描）', s6_static)]


# ---------------------------------------------------------------- 浏览器侧

class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class Server(ThreadingHTTPServer):
    request_queue_size = 32  # 默认 5 太小：浏览器并发连接多了会被重置


def start_server(directory):
    handler = partial(QuietHandler, directory=str(directory))
    for port in [4173] + list(range(4174, 4184)):
        try:
            server = Server(('127.0.0.1', port), handler)
        except OSError:
            continue
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server, 'http://127.0.0.1:%d/' % port
    raise RuntimeError('127.0.0.1 的 4173–4183 端口都被占用')


READY_JS = '() => !!window.__WARM__'
FRAMES_JS = """() => new Promise(resolve => {
  let frames = 0;
  const tick = () => { if (++frames >= 3) { resolve(true); } else { requestAnimationFrame(tick); } };
  requestAnimationFrame(tick);
  setTimeout(() => resolve(false), 2000);
})"""
STATE_JS = """() => ({
  ready: document.readyState, warm: typeof window.__WARM__, clock: typeof window.__WARM_CLOCK__,
  arc: typeof window.WarmArc, segments: typeof window.WarmSegments
})"""


class OpenError(Exception):
    """页面打不开。product=True 是成品自身的问题（脚本缺失，或脚本都加载了但页面报错），False 是环境抖动。"""

    def __init__(self, product, detail):
        super().__init__(detail)
        self.product = product
        self.detail = detail


def playwright_timeout():
    from playwright.sync_api import TimeoutError
    return TimeoutError


class Probe:
    """一个打开方式下的页面：记录 console error、页面异常与请求，并提供读数与操作。"""

    def __init__(self, browser, label, url, allowed):
        self.label = label
        self.allowed = allowed
        self.url = url
        self.console_errors = []
        self.page_errors = []
        self.requests = []
        self.responses = []
        self.failed = []
        self.dropped_console = 0
        self.dropped_requests = 0
        self.page = browser.new_page(viewport={'width': 1024, 'height': 720})
        self.page.on('console', lambda msg: self.console_errors.append(msg.text) if msg.type == 'error' else None)
        self.page.on('pageerror', lambda err: self.page_errors.append(str(err)))
        self.page.on('request', lambda req: self.requests.append(req.url))
        self.page.on('response', lambda res: self.responses.append((res.url, res.status)))
        self.page.on('requestfailed', lambda req: self.failed.append((req.url, req.failure)))
        self.open(url)

    def local_path(self, url):
        if not url.startswith(self.allowed):
            return None
        rel = unquote(url[len(self.allowed):].split('?')[0].split('#')[0])
        return Path(rel.lstrip('/')) if self.allowed == 'file://' else REF / rel

    def missing_files(self):
        out = set()
        for url, status in self.responses:
            if status >= 400:
                path = self.local_path(url)
                if path is not None and not path.is_file():
                    out.add(path.name)
        for url, _ in self.failed:
            path = self.local_path(url)
            if path is not None and not path.is_file():
                out.add(path.name)
        return sorted(out)

    def open(self, url):
        """打开页面并等到可以判定。成品问题立刻报；环境抖动最多试 3 次。
        失败那一次的记录不计入 console error 与请求总数（那是环境噪声，不是成品的问题）。"""
        detail = ''
        for attempt in (1, 2, 3):
            marks = (len(self.console_errors), len(self.page_errors), len(self.requests))
            self.responses = []
            self.failed = []
            try:
                self.page.goto(url)
                self.page.wait_for_function(READY_JS, polling=100, timeout=10000)
                if self.page.evaluate(FRAMES_JS):
                    return
                detail = '页面没有产生渲染帧（requestAnimationFrame 不触发）'
            except Exception as exc:
                detail = str(exc).splitlines()[0]
            errors = self.page_errors[marks[1]:]
            missing = self.missing_files()
            load_failed = bool(self.failed) or any(status >= 400 for _, status in self.responses)
            try:
                state = self.page.evaluate(STATE_JS)
            except Exception:
                state = {}
            detail = '%s；状态 %s；加载失败的请求 %d 个；磁盘上缺失的文件 %s；页面异常 %s' % (
                detail, state, len(self.failed), '、'.join(missing) or '无', '、'.join(errors) or '无')
            if os.environ.get('WARM_CHECK_DEBUG'):
                print('[debug] %s 第 %d 次打开失败：%s' % (self.label, attempt, detail), file=sys.stderr)
            self.dropped_console += len(self.console_errors) - marks[0]
            self.dropped_requests += len(self.requests) - marks[2]
            del self.console_errors[marks[0]:]
            del self.page_errors[marks[1]:]
            del self.requests[marks[2]:]
            if missing or (errors and not load_failed):
                raise OpenError(True, detail)
            if attempt < 3:
                time.sleep(0.5)
        raise OpenError(False, detail)

    def reload(self):
        self.open(self.url)

    def snap(self):
        return self.page.evaluate('() => window.__WARM__.snapshot()')

    def snap_frame(self):
        """在 requestAnimationFrame 回调里读快照：动画时间与 performance.now() 落在同一帧，测速误差最小。"""
        return self.page.evaluate(
            '() => new Promise(resolve => requestAnimationFrame(() => resolve(window.__WARM__.snapshot())))')

    def render(self, ms):
        return self.page.evaluate('t => window.__WARM__.renderAt(t)', ms)

    def click(self, selector):
        try:
            self.page.click(selector, timeout=10000)
        except playwright_timeout():
            self.page.click(selector, timeout=10000)  # 自动化层偶发超时：动作没发出，重试一次

    def hover(self, selector):
        try:
            self.page.hover(selector, timeout=10000)
        except playwright_timeout():
            self.page.hover(selector, timeout=10000)

    def wait(self, expression, arg=None):
        self.page.wait_for_function(expression, arg=arg, polling=50, timeout=5000)

    def watch_click(self, selector):
        """给下一次点击装前后探针：捕获阶段（处理函数之前）与冒泡阶段（处理函数之后）在同一事件内各读一次状态。"""
        self.page.evaluate("""selector => {
          const target = document.querySelector(selector);
          window.__CLICK_PROBE__ = new Promise(resolve => {
            let before = null;
            const capture = event => {
              if (event.target !== target) { return; }
              document.removeEventListener('click', capture, true);
              before = window.__WARM__.snapshot();
            };
            const bubble = event => {
              if (event.target !== target) { return; }
              document.removeEventListener('click', bubble, false);
              resolve({ before, after: window.__WARM__.snapshot() });
            };
            document.addEventListener('click', capture, true);
            document.addEventListener('click', bubble, false);
          });
        }""", selector)

    def external_requests(self):
        return [url for url in self.requests
                if not (url.startswith(self.allowed) or url.startswith('data:') or url.startswith('blob:'))]

    def reset(self):
        if self.snap()['rate'] != 1:
            self.click('.btn.rate[data-rate="1"]')
        self.render(0)


VIEW_JS = """() => {
  const de = document.documentElement;
  const r = document.getElementById('ring').getBoundingClientRect();
  const b = document.getElementById('bar').getBoundingClientRect();
  return { sw: de.scrollWidth, cw: de.clientWidth, vw: window.innerWidth, vh: window.innerHeight,
           ring: [r.left, r.top, r.right, r.bottom], bar: [b.left, b.top, b.right, b.bottom] };
}"""

TIP_JS = """() => {
  const el = document.getElementById('tip');
  const values = el.querySelectorAll('.tip-row .tip-v');
  const box = el.getBoundingClientRect();
  const ring = document.getElementById('ring').getBoundingClientRect();
  const arc = document.querySelector('.ring-arc');
  return { open: el.getAttribute('data-open'), visible: getComputedStyle(el).visibility,
           text: el.innerText, name: el.querySelector('.tip-name').textContent,
           cost: values[0].textContent, share: values[1].textContent,
           box: [box.left, box.top, box.right, box.bottom],
           cx: ring.left + ring.width / 2, cy: ring.top + ring.height / 2,
           outer: arc.r.baseVal.value + parseFloat(getComputedStyle(arc).strokeWidth) / 2,
           vw: window.innerWidth };
}"""

TEXT_JS = """() => {
  const parse = value => {
    const m = /rgba?\\(([^)]+)\\)/.exec(value || '');
    if (!m) { return null; }
    const p = m[1].split(',').map(parseFloat);
    return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 };
  };
  const lum = c => {
    const f = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b);
  };
  const bgOf = el => {
    let node = el;
    while (node && node.nodeType === 1) {
      const c = parse(getComputedStyle(node).backgroundColor);
      if (c && c.a > 0) { return c; }
      node = node.parentElement;
    }
    return { r: 255, g: 255, b: 255, a: 1 };
  };
  const items = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let node;
  while ((node = walker.nextNode())) {
    const text = node.nodeValue.trim();
    if (!text) { continue; }
    const el = node.parentElement;
    if (!el) { continue; }
    const cs = getComputedStyle(el);
    if (cs.visibility !== 'visible' || cs.display === 'none' || parseFloat(cs.opacity) === 0) { continue; }
    const box = el.getBoundingClientRect();
    if (box.width <= 0 || box.height <= 0) { continue; }
    const fg = parse(el.namespaceURI === 'http://www.w3.org/2000/svg' ? cs.fill : cs.color) || { r: 0, g: 0, b: 0 };
    const l1 = lum(fg);
    const l2 = lum(bgOf(el));
    items.push({
      text: text.slice(0, 20), size: parseFloat(cs.fontSize),
      contrast: (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05),
      box: [box.left, box.top, box.right, box.bottom]
    });
  }
  return { items, vw: window.innerWidth, vh: window.innerHeight };
}"""

PALETTE_JS = """() => {
  const rgb = value => {
    const m = /rgba?\\(([^)]+)\\)/.exec(value || '');
    return m ? m[1].split(',').slice(0, 3).map(v => Math.round(parseFloat(v))).join(',') : '';
  };
  return {
    fills: Array.from(document.querySelectorAll('#bar .seg-fill')).map(r => rgb(getComputedStyle(r).fill)),
    arc: rgb(getComputedStyle(document.querySelector('.ring-arc')).stroke)
  };
}"""


def hex_to_rgb(value):
    value = value.lstrip('#')
    return ','.join(str(int(value[i:i + 2], 16)) for i in (0, 2, 4))


def circumference(snapshot):
    return 2 * math.pi * snapshot['arc']['radius']


def expected_fills(ctx, snapshot, t):
    return [w['track'] * clamp01((t - st['start']) / st['median'])
            for w, st in zip(snapshot['widths'], ctx.stages)]


def crit_V1(ctx, probe, th):
    width, height = int(th['viewport_w']), int(th['viewport_h'])
    probe.page.set_viewport_size({'width': width, 'height': height})
    m = probe.page.evaluate(VIEW_JS)

    def inside(box):
        return box[0] >= 0 and box[1] >= 0 and box[2] <= m['vw'] and box[3] <= m['vh']

    no_overflow = m['sw'] <= m['cw']
    both = inside(m['ring']) and inside(m['bar'])

    # 视觉质量：全部可见文字的对比度、字号层级、离边与两两重叠（提示框此时隐藏，不纳入）
    t = probe.page.evaluate(TEXT_JS)
    items = t['items']
    min_contrast = min(i['contrast'] for i in items)
    sizes = sorted(set(round(i['size'], 2) for i in items))
    allowed = sorted(float(v) for v in th['font_px'])
    edge = min(min(b[0], b[1], t['vw'] - b[2], t['vh'] - b[3]) for b in (i['box'] for i in items))
    worst = 0.0
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            a, b = items[i]['box'], items[j]['box']
            w = min(a[2], b[2]) - max(a[0], b[0])
            h = min(a[3], b[3]) - max(a[1], b[1])
            if w > 0 and h > 0:
                area = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
                worst = max(worst, w * h / area)
    contrast_ok = min_contrast >= th['contrast']
    sizes_ok = set(sizes) <= set(allowed)
    edge_ok = edge >= th['edge_px']
    overlap_ok = worst * 100 <= th['overlap_pct']
    return [
        (no_overflow and both,
         '%d×%d：scrollWidth=%d clientWidth=%d；环形 %s；阶段条 %s；两者都在视口内：%s'
         % (width, height, m['sw'], m['cw'], box_text(m['ring']), box_text(m['bar']), yes(both))),
        (contrast_ok and sizes_ok and edge_ok and overlap_ok,
         '可见文字 %d 处：最小对比度 %.2f:1（阈值 %s:1）：%s；字号 %s px，都在声明的五级内：%s；'
         '离视口四边最小 %s px（阈值 %s px）：%s；文字两两重叠最大 %.1f%%（阈值 %s%%）：%s'
         % (len(items), min_contrast, fmt_num(th['contrast']), yes(contrast_ok),
            '/'.join(fmt_num(s) for s in sizes), yes(sizes_ok),
            fmt_num(edge), fmt_num(th['edge_px']), yes(edge_ok),
            worst * 100, fmt_num(th['overlap_pct']), yes(overlap_ok))),
    ]


def crit_V2(ctx, probe, th):
    boxes = [w['box'] for w in probe.snap()['widths']]
    overlap = 0
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            a, b = boxes[i], boxes[j]
            if a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]:
                overlap += 1
    gaps = [boxes[i + 1][0] - boxes[i][2] for i in range(len(boxes) - 1)]
    min_gap = min(gaps) if gaps else float('nan')
    ok = len(boxes) == 6 and overlap == 0 and min_gap >= th['min_gap_px']

    # 色板纪律：六段填充色与描边主色都取自样式表声明的取值
    css = read(REF / 'assets' / 'loader.css')
    declared = dict((int(n), value.upper()) for n, value in re.findall(r'--seg-(\d):\s*(#[0-9A-Fa-f]{6})', css))
    accent = re.search(r'--accent:\s*(#[0-9A-Fa-f]{6})', css)
    accent = accent.group(1).upper() if accent else ''
    palette = probe.page.evaluate(PALETTE_JS)
    palette_ok = (palette['fills'] == [hex_to_rgb(declared.get(n, '')) for n in range(1, 7)]
                  and palette['arc'] == hex_to_rgb(accent))
    return [
        (ok, '六段包围盒两两相交 %d 对；相邻间隙 %s px，最小 %s px（阈值 %s px）'
         % (overlap, '/'.join(fmt_num(g) for g in gaps), fmt_num(min_gap), fmt_num(th['min_gap_px']))),
        (palette_ok, '六段填充色 %s 与描边主色 %s 都等于样式表声明的取值：%s'
         % ('/'.join(declared.get(n, '?') for n in range(1, 7)), accent or '?', yes(palette_ok))),
    ]


def crit_V3(ctx, probe, th):
    probe.reload()
    s = probe.snap()
    fills = [w['fill'] for w in s['widths']]
    ok = (s['t'] == 0 and s['arc']['length'] <= th['zero_px'] and all(f <= th['zero_px'] for f in fills)
          and s['percentText'] == '0.0%' and s['phase'] == 'idle' and s['playState'] == 'paused')
    return [(ok, '打开后未操作：时间 %s ms；描边 %.3f px；六段填充 %s px；百分比 %s；状态 %s'
             % (fmt_num(s['t']), s['arc']['length'], '/'.join('%.2f' % f for f in fills),
                s['percentText'], s['phase']))]


def crit_V4(ctx, probe, th):
    s = probe.render(ctx.total)
    ring = circumference(s)
    fill_sum = sum(w['fill'] for w in s['widths'])
    track_sum = sum(w['track'] for w in s['widths'])
    d_ring = abs(s['arc']['length'] - ring)
    d_bar = abs(fill_sum - track_sum)
    ok = (d_ring <= th['close_px'] and d_bar <= th['close_px']
          and s['percentText'] == '100.0%' and s['phase'] == 'done')
    return [(ok, '终态：描边 %.3f px（周长 %.3f px，差 %.3f）；填充总和 %.3f px（轨道总和 %.3f px，差 %.3f）；百分比 %s；状态 %s'
             % (s['arc']['length'], ring, d_ring, fill_sum, track_sum, d_bar, s['percentText'], s['phase']))]


def crit_F1(ctx, probe, th):
    external = probe.external_requests()
    counts = probe.page.evaluate('() => [document.querySelectorAll("canvas").length, document.querySelectorAll("img").length]')
    clean = (len(probe.console_errors) <= th['max_console_errors'] and not probe.page_errors
             and len(external) <= th['max_external_requests'] and counts == [0, 0])
    lines = [(clean, 'console error %d 条、页面异常 %d 条、对外请求 %d 个、canvas %d 个、img %d 个'
              % (len(probe.console_errors), len(probe.page_errors), len(external), counts[0], counts[1]))]
    if probe.dropped_console or probe.dropped_requests:
        lines.append((True, '重试时丢弃的记录（不计入 F1）：console error %d 条、请求 %d 个'
                      % (probe.dropped_console, probe.dropped_requests)))
    if probe is ctx.probes[0]:
        # 静态断言：README.md 要写明两种打开方式与判定指令（三串缺一即 FAIL）
        readme = read(REF / 'README.md')
        hits = [('03-reference/index.html', '03-reference/index.html' in readme),
                ('python -m http.server 4173 --directory 03-reference',
                 'python -m http.server 4173 --directory 03-reference' in readme),
                ('python 04-rubric/check.py',
                 'python 04-rubric/check.py' in readme or 'python task/04-rubric/check.py' in readme)]
        lines.append((all(hit for _, hit in hits),
                      'README.md 写明打开与判定指令：' + '；'.join('%s %s' % (name, yes(hit)) for name, hit in hits),
                      ''))
    return lines


def crit_F2(ctx, probe, th):
    probe.reset()
    ok = True
    prev = -1.0
    lens, angles, order = [], [], True
    for p in (0.0, 0.25, 0.5, 0.75, 1.0):
        s = probe.render(p * ctx.total)
        exp_len = p * circumference(s)
        d_angle = circ_diff(s['arc']['angle'], (-90 + 1080 * p) % 360)
        fills = [w['fill'] for w in s['widths']]
        tracks = [w['track'] for w in s['widths']]
        fills_ok = all(abs(fill - exp) <= th['width_px']
                       for fill, exp in zip(fills, expected_fills(ctx, s, p * ctx.total)))
        # 按页面读数数出「正在填」的段：填充宽度既大于 0 又小于轨道宽度
        partial = sum(1 for fill, track in zip(fills, tracks) if fill > 1e-6 and fill < track - 1e-6)
        ok = ok and s['arc']['length'] > prev and abs(s['arc']['length'] - exp_len) <= th['width_px'] \
            and d_angle <= th['angle_deg'] and fills_ok and partial <= 1
        prev = s['arc']['length']
        lens.append('%.2f' % s['arc']['length'])
        angles.append('%.2f' % s['arc']['angle'])
        order = order and fills_ok and partial <= 1
    return [(ok, '进度 0/25/50/75/100%%：描边 %s px；朝向 %s°；六段按序填满、按页面读数至多一段在填：%s'
             % ('/'.join(lens), '/'.join(angles), yes(order)))]


def crit_F3(ctx, probe, th):
    probe.reset()
    probe.render(ctx.total * 0.2)
    probe.click('#btnPlay')
    probe.wait('t => window.__WARM__.snapshot().t >= t', ctx.total * 0.3)
    label_running = probe.snap()['buttonText']
    probe.click('#btnPlay')
    # Chrome 里 pause() 调用后播放态立刻是 paused，但要等起播时间被清空才真正冻结在当前帧。
    probe.wait('() => window.__WARM__.snapshot().startTime === null')
    a = probe.snap()
    time.sleep(th['hold_ms'] / 1000.0)
    b = probe.snap()
    d_time = abs(b['t'] - a['t'])
    d_matrix = max(abs(x - y) for x, y in zip(a['arc']['matrix'], b['arc']['matrix']))
    d_width = max(abs(x['fill'] - y['fill']) for x, y in zip(a['widths'], b['widths']))
    frozen = (d_time == 0 and d_matrix == 0 and d_width == 0 and a['phase'] == 'paused'
              and a['playState'] == 'paused' and a['buttonText'] == '播放' and label_running == '暂停')

    probe.watch_click('#btnPlay')
    probe.click('#btnPlay')
    before, after = probe.page.evaluate('() => window.__CLICK_PROBE__').values()
    probe.wait('() => window.__WARM__.snapshot().startTime !== null')
    c = probe.snap_frame()
    time.sleep(0.6)
    d = probe.snap_frame()
    in_event = abs(after['t'] - before['t'])
    since = c['t'] - before['t']
    elapsed = (c['wall'] - before['wall']) * before['rate']
    advance = d['t'] - c['t']
    real = (d['perf'] - c['perf']) * c['rate']  # 独立时钟：performance.now() 的实际耗时 × 倍速
    from_frame = 0 <= since <= elapsed + 1e-6
    moving = c['playState'] == 'running' and d['phase'] == 'running' and advance > 0
    speed_ok = abs(advance - real) <= th['rate_tol'] * real
    resumed = in_event == 0 and from_frame and moving and speed_ok
    return [
        (frozen, '暂停 %d ms 前后：时间差 %.3f ms，朝向矩阵差 %.3f，六段条宽差 %.3f px；按钮「%s」/「%s」'
         % (int(th['hold_ms']), d_time, d_matrix, d_width, label_running, a['buttonText'])),
        (resumed, '续播：点击播放的同一事件内时间差 %.3f ms；起播后时间不早于暂停帧、也不超过时钟推进量：%s；'
                  '动画处于 running 且时间继续推进：%s；'
                  '按 performance.now() 实测，推进量与「实际耗时 × 倍速」相差不超过 %s%%：%s'
         % (in_event, yes(from_frame), yes(moving), fmt_num(th['rate_tol'] * 100), yes(speed_ok))),
    ]


def crit_F4(ctx, probe, th):
    probe.reset()
    t0 = ctx.total * 0.4
    probe.render(t0)
    ok = True
    shown, formula = [], []
    for r in (1, 2, 4):
        probe.click('.btn.rate[data-rate="%d"]' % r)
        s = probe.snap()
        exp = (ctx.total - t0) / r / 1000
        good = (s['rate'] == r and s['playbackRate'] == r and s['t'] == t0
                and abs(parse_num(s['remainText']) - exp) <= th['remain_s']
                and s['pressed'] == ['true' if x == r else 'false' for x in (1, 2, 4)])
        ok = ok and good
        shown.append(s['remainText'])
        formula.append('%.3f s' % exp)

    probe.click('.btn.rate[data-rate="1"]')
    probe.click('#btnPlay')
    probe.wait('t => window.__WARM__.snapshot().t >= t', t0 + 150)
    probe.watch_click('.btn.rate[data-rate="2"]')
    probe.click('.btn.rate[data-rate="2"]')
    before, after = probe.page.evaluate('() => window.__CLICK_PROBE__').values()
    e = probe.snap_frame()
    time.sleep(0.6)
    f = probe.snap_frame()
    gap = abs(after['t'] - before['t'])
    exp = (ctx.total - after['t']) / 2 / 1000
    remain_ok = after['rate'] == 2 and abs(parse_num(after['remainText']) - exp) <= th['remain_s']
    advance = f['t'] - e['t']
    real = (f['perf'] - e['perf']) * 2  # 独立时钟：performance.now() 的实际耗时 × 2
    moving = e['playState'] == 'running' and f['phase'] == 'running' and advance > 0
    speed_ok = abs(advance - real) <= th['rate_tol'] * real
    switched = (gap <= th['switch_ms'] and before['rate'] == 1 and before['playbackRate'] == 1
                and after['playbackRate'] == 2 and remain_ok and moving and speed_ok)
    return [
        (ok, '进度 40%%（%s ms）暂停：1× 剩余 %s；2× 剩余 %s；4× 剩余 %s（公式值 %s）'
         % (fmt_num(t0), shown[0], shown[1], shown[2], ' / '.join(formula))),
        (switched, '播放中点 2×：同一次点击内切换前后时间差 %.3f ms（阈值 %s ms）：%s；剩余读数同步变化：%s；'
                   '动画处于 running 且时间继续推进：%s；'
                   '按 performance.now() 实测，推进量与「实际耗时 × 2」相差不超过 %s%%：%s'
         % (gap, fmt_num(th['switch_ms']), yes(gap <= th['switch_ms']),
            yes(remain_ok), yes(moving), fmt_num(th['rate_tol'] * 100), yes(speed_ok))),
    ]


def crit_F5(ctx, probe, th):
    probe.reset()
    probe.render(ctx.total * 0.1)
    ok = True
    out = []
    for k in (5, 2):
        st = ctx.stages[k]
        probe.click('#bar .seg[data-index="%d"] .seg-hit' % k)
        s = probe.snap()
        p = st['start'] / ctx.total
        d_time = abs(s['t'] - st['start'])
        d_len = abs(s['arc']['length'] - p * circumference(s))
        d_width = max(abs(fill - exp) for fill, exp in zip([w['fill'] for w in s['widths']], expected_fills(ctx, s, st['start'])))
        d_pct = abs(parse_num(s['percentText']) - p * 100)
        good = (d_time <= th['jump_ms'] and d_len <= th['width_px'] and d_width <= th['width_px']
                and d_pct <= th['pct_pp'] and s['phase'] == 'paused')
        ok = ok and good
        out.append((good, '点第 %d 段：时间 %.3f ms（起点 %s ms）；描边 %.2f px；六段填充 %s px；百分比 %s'
                    % (k + 1, s['t'], fmt_ms(st['start']), s['arc']['length'],
                       '/'.join(fmt_num(w['fill']) for w in s['widths']), s['percentText'])))

    # 播放中跳转：仍为 running，时间继续推进
    probe.render(0)
    probe.click('#btnPlay')
    probe.wait('t => window.__WARM__.snapshot().t >= t', 500)
    probe.watch_click('#bar .seg[data-index="3"] .seg-hit')
    probe.click('#bar .seg[data-index="3"] .seg-hit')
    before, after = probe.page.evaluate('() => window.__CLICK_PROBE__').values()
    first = probe.snap()
    time.sleep(0.25)
    later = probe.snap()
    st = ctx.stages[3]
    landed = (before['phase'] == 'running' and before['t'] < st['start']
              and abs(after['t'] - st['start']) <= th['jump_ms'])
    keep = (after['phase'] == 'running' and first['phase'] == 'running' and later['phase'] == 'running'
            and later['t'] > first['t'])
    ok = ok and landed and keep
    out.append((landed and keep,
                '播放中点第 4 段：点击前 running、点击后时间 %.3f ms（起点 %s ms）、状态 running：%s；250 ms 后时间继续推进：%s'
                % (after['t'], fmt_ms(st['start']), yes(landed), yes(keep))))

    # 完成态跳转：停在起点且为 paused
    probe.render(ctx.total)
    done = probe.snap()
    probe.click('#bar .seg[data-index="1"] .seg-hit')
    s = probe.snap()
    time.sleep(0.2)
    s2 = probe.snap()
    st = ctx.stages[1]
    d_time = abs(s2['t'] - s['t'])
    done_ok = (done['phase'] == 'done' and abs(s['t'] - st['start']) <= th['jump_ms']
               and s['phase'] == 'paused' and d_time == 0)
    ok = ok and done_ok
    out.append((done_ok, '完成态点第 2 段：时间 %.3f ms（起点 %s ms），状态 paused；200 ms 前后时间差 %.3f ms：%s'
                % (s['t'], fmt_ms(st['start']), d_time, yes(done_ok))))
    return out


def crit_F6(ctx, probe, th):
    probe.reset()
    probe.render(ctx.total * 0.5)
    ok = True
    seen = []
    min_clear = float('inf')
    min_right = float('inf')
    for i, st in enumerate(ctx.stages):
        probe.hover('#bar .seg[data-index="%d"] .seg-hit' % i)
        tip = probe.page.evaluate(TIP_JS)
        exp_cost = fmt_ms(st['median']) + ' ms'
        exp_share = '%.1f%%' % (st['median'] / ctx.total * 100)
        good = (tip['open'] == '1' and tip['visible'] == 'visible' and tip['name'] == st['label']
                and tip['cost'] == exp_cost and abs(parse_num(tip['share']) - st['median'] / ctx.total * 100) <= th['share_pp']
                and st['label'] in tip['text'] and exp_cost in tip['text'] and exp_share in tip['text'])
        ok = ok and good
        seen.append('%s %s %s' % (tip['name'], tip['cost'], tip['share']))
        dx = max(tip['box'][0] - tip['cx'], 0, tip['cx'] - tip['box'][2])
        dy = max(tip['box'][1] - tip['cy'], 0, tip['cy'] - tip['box'][3])
        min_clear = min(min_clear, math.hypot(dx, dy) - tip['outer'])
        min_right = min(min_right, tip['vw'] - tip['box'][2])
    probe.page.mouse.move(4, 4)
    probe.wait('() => getComputedStyle(document.getElementById("tip")).visibility === "hidden"')
    gone = probe.page.evaluate(TIP_JS)
    hidden = gone['open'] == '0' and gone['visible'] == 'hidden'
    place_ok = min_clear >= 0 and min_right >= th['edge_px']
    return [
        (ok and hidden,
         '六段悬停提示框依次为「%s」，均可见且与采样表一致：%s；移开后隐藏：%s'
         % ('」「'.join(seen), yes(ok), yes(hidden))),
        (place_ok,
         '提示框距环形外缘最小 %s px（不相交）：%s；右缘离视口最小 %s px（阈值 %s px）：%s'
         % (fmt_num(min_clear), yes(min_clear >= 0), fmt_num(min_right), fmt_num(th['edge_px']),
            yes(min_right >= th['edge_px']))),
    ]


def crit_Q1(ctx, probe, th):
    probe.reset()
    worst = 0.0
    worst_gap = 0.0
    for i in range(9):
        p = i / 8
        s = probe.render(p * ctx.total)
        ring = circumference(s)
        worst = max(worst, abs(s['arc']['length'] - p * ring))
        worst_gap = max(worst_gap, abs(s['arc']['gap'] - ring))
    ok = worst <= th['arc_px'] and worst_gap <= th['arc_px']
    return [(ok, '9 个进度点：描边长度与「进度 × 周长」最大相差 %.3f px（阈值 %s 像素）；间隔与周长最大相差 %.3f px'
             % (worst, fmt_num(th['arc_px']), worst_gap))]


def crit_Q2(ctx, probe, th):
    probe.reset()
    s = probe.snap()
    tracks = [w['track'] for w in s['widths']]
    boxes = [w['box'] for w in s['widths']]
    gap = min(boxes[i + 1][0] - boxes[i][2] for i in range(len(boxes) - 1))
    room = (boxes[-1][2] - boxes[0][0]) - gap * (len(boxes) - 1)
    ratio_err = max(abs(w - room * st['median'] / ctx.total) for w, st in zip(tracks, ctx.stages))
    worst_fill = 0.0
    worst_sum = 0.0
    for i in range(9):
        p = i / 8
        s = probe.render(p * ctx.total)
        fills = [w['fill'] for w in s['widths']]
        worst_fill = max(worst_fill, max(abs(f - e) for f, e in zip(fills, expected_fills(ctx, s, p * ctx.total))))
        worst_sum = max(worst_sum, abs(sum(fills) - p * sum(tracks)))
    ok = ratio_err <= th['ratio_px'] and worst_fill <= th['width_px'] and worst_sum <= th['width_px']
    return [(ok, '轨道 %s px，与中位耗时比例最大相差 %.3f px（阈值 %s px）；9 个进度点填充宽度最大相差 %.3f px；'
                 '填充总和与「进度 × 轨道总宽」最大相差 %.3f px（阈值 %s 像素）'
             % ('/'.join(fmt_num(w) for w in tracks), ratio_err, fmt_num(th['ratio_px']),
                worst_fill, worst_sum, fmt_num(th['width_px'])))]


def crit_Q3(ctx, probe, th):
    probe.reset()
    worst = 0.0
    count = 0
    real = True
    for p in (0.0, 0.25, 0.5, 0.75, 1.0):
        for r in (1, 2, 4):
            probe.render(p * ctx.total)
            probe.click('.btn.rate[data-rate="%d"]' % r)
            s = probe.snap()
            exp = (ctx.total - p * ctx.total) / r / 1000
            worst = max(worst, abs(parse_num(s['remainText']) - exp))
            real = real and s['playbackRate'] == r
            count += 1
    return [(worst <= th['remain_s'] and real,
             '%d 组（5 个进度点 × 1×/2×/4×）：剩余读数与「（总时长 − 已播）÷ 倍速」最大相差 %.3f s（阈值 %s 秒）；'
             '动画实际播放速率与按钮一致：%s'
             % (count, worst, fmt_num(th['remain_s']), yes(real)))]


def crit_Q4(ctx, probe, th):
    probe.reset()
    worst = 0.0
    count = 0
    moments = [ctx.total * i / 8 for i in range(9)] + [st['start'] for st in ctx.stages]
    for t in moments:
        s = probe.render(t)
        worst = max(worst, abs(parse_num(s['percentText']) - t / ctx.total * 100))
        count += 1
    total_ok = abs(ctx.total - sum(st['median'] for st in ctx.stages)) < 1e-9 \
        and probe.page.evaluate('() => window.__WARM__.total') == ctx.total
    return [(worst <= th['pct_pp'] and total_ok,
             '%d 个时刻（9 个进度点 + 6 个阶段起点）：百分比读数最大相差 %.3f 个百分点（阈值 %s）；'
             '总时长 %s ms 等于六个中位数之和：%s'
             % (count, worst, fmt_num(th['pct_pp']), fmt_ms(ctx.total), yes(total_ok)))]


CRITERIA = {'V1': crit_V1, 'V2': crit_V2, 'V3': crit_V3, 'V4': crit_V4,
            'F1': crit_F1, 'F2': crit_F2, 'F3': crit_F3, 'F4': crit_F4, 'F5': crit_F5, 'F6': crit_F6,
            'Q1': crit_Q1, 'Q2': crit_Q2, 'Q3': crit_Q3, 'Q4': crit_Q4}


class Ctx:
    def __init__(self, model, thresholds, probes):
        self.stages = model['stages']
        self.total = model['total']
        self.thresholds = thresholds
        self.probes = probes


def run_criterion(cid, ctx):
    lines = []
    ok = True
    try:
        thresholds = ctx.thresholds[cid]
        for probe in ctx.probes:
            for item in CRITERIA[cid](ctx, probe, thresholds):
                good, text = item[0], item[1]
                label = item[2] if len(item) > 2 else probe.label  # 第三项为空表示这条不针对某个打开方式
                lines.append((good, '%s  %s' % (label, text) if label else text))
                ok = ok and good
    except Exception as exc:  # 成品被改坏时判 FAIL，而不是让脚本崩掉
        ok = False
        lines.append((False, '异常：%s: %s' % (type(exc).__name__, str(exc).splitlines()[0] if str(exc) else '')))
    return ok, lines


def run_browser(model, thresholds):
    """返回 (各判据结果, 环境说明)。环境起不来时结果为 None。"""
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return None, '未安装 Playwright：判据未判定（pip install playwright 后执行 playwright install chromium）'
    try:
        server, base = start_server(REF)
    except Exception as exc:
        return None, '静态站点起不来：%s' % exc
    results = {}
    try:
        with sync_playwright() as pw:
            try:
                browser = pw.chromium.launch()
            except Exception as exc:
                return None, 'Playwright 已装但 Chromium 启动失败：%s' % str(exc).splitlines()[0]
            try:
                try:
                    probes = [Probe(browser, 'file://', (REF / 'index.html').as_uri(), 'file://'),
                              Probe(browser, 'http://', base + 'index.html', base)]
                except OpenError as exc:
                    if not exc.product:
                        return None, '页面三次都没能打开（环境问题，判据未判定）：%s' % exc.detail
                    return dict((cid, (False, [(False, '页面打不开（成品问题）：%s' % exc.detail)]))
                                for cid in PRINT_ORDER), None
                ctx = Ctx(model, thresholds, probes)
                for cid in RUN_ORDER:
                    results[cid] = run_criterion(cid, ctx)
            except Exception as exc:
                return None, '判定过程异常中断（判据未判定）：%s: %s' % (
                    type(exc).__name__, str(exc).splitlines()[0] if str(exc) else '')
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()
    return results, None


# ---------------------------------------------------------------- 输出

def emit(cid, title, ok, lines):
    print('[%s] %s  %s' % (cid, 'PASS' if ok else 'FAIL', title))
    for good, text in lines:
        print('      %s%s' % ('' if good else '✗ ', text))


def main():
    print('11631 · 边缘节点资源预热加载动画 · 自动判定')
    model = load_model()
    try:
        criteria, _, _ = parse_rubric()
    except Exception:
        criteria = []
    thresholds = {c['id']: c['thresholds'] for c in criteria}
    titles = {c['id']: '%s（%s）' % (c['title'], '、'.join(c['refs'])) for c in criteria}

    print('== 结构检查 ==')
    passed = 0
    for cid, title, fn in STRUCTURE:
        try:
            ok, lines = fn(model) if fn is s5_data else fn()
        except Exception as exc:
            ok, lines = False, ['异常：%s: %s' % (type(exc).__name__, str(exc).splitlines()[0] if str(exc) else '')]
        emit(cid, title, ok, [(ok, line) for line in lines])
        passed += 1 if ok else 0
    structure_passed = passed
    print('结构检查：%d/%d PASS' % (structure_passed, len(STRUCTURE)))

    results, note = run_browser(model, thresholds)
    if results is None:
        print('== 判据 ==')
        print(note)
        print('RESULT: NOT JUDGED')
        return 2

    print('== 判据（rubric.md：视觉 4 条 / 功能 6 条 / 定量 4 条）==')
    passed = 0
    for cid in PRINT_ORDER:
        if cid in results:
            ok, lines = results[cid]
        else:
            ok, lines = False, [(False, 'rubric.md 里没有这条判据，check.py 未判定')]
        emit(cid, titles.get(cid, cid), ok, lines)
        passed += 1 if ok else 0
    print('判据检查：%d/%d PASS' % (passed, len(PRINT_ORDER)))
    all_ok = (structure_passed == len(STRUCTURE) and passed == len(PRINT_ORDER)
              and len(results) == len(PRINT_ORDER))
    print('RESULT: %s' % ('PASS' if all_ok else 'FAIL'))
    return 0 if all_ok else 1


if __name__ == '__main__':
    sys.exit(main())
