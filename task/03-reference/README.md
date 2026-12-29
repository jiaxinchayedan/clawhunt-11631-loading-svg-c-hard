# 边缘节点资源预热 · 加载动画（参考成品）

零构建、零外链的 SVG 加载动画页：环形描边随进度伸缩，六段阶段条逐段填满，播放暂停、倍速与阶段跳转联动。
原生脚本 + SVG DOM，Web Animations API 统一驱动；不用 canvas 与位图，未用任何外部库。

## 打开

- 双击 `03-reference/index.html`（file:// 直接打开）。
- 或在 `task/` 目录下执行 `python -m http.server 4173 --directory 03-reference`，然后访问 <http://127.0.0.1:4173/>。

页面打开即为初始态（进度 0，全部为空），点「播放」开始。

## 操作

| 操作 | 效果 |
|---|---|
| 播放 / 暂停 | 暂停后动画冻结在当前帧，再播放从这一帧接着走；播完后点播放从头再来 |
| 1× / 2× / 4× | 切换倍速，「预计剩余」同时按（总时长 − 已播时长）÷ 倍速 变化 |
| 点击阶段段 | 跳到该阶段起点，环形、阶段条与百分比同时变 |
| 悬停阶段段 | 弹出提示框：阶段名、耗时、占总时长的百分比 |

## 构建

没有构建步骤、依赖或打包。`src/clock.js` 由 `tools/make_trace.py` 生成（固定随机源，ms 取值 120–2400，自拟数据，无真实接口耗时）；要改数据只改脚本后重跑：

    python tools/make_trace.py

## 导出

本单不含视频导出与位图素材。终态静帧见 `../02-inputs/参考图-终态.svg`；在浏览器里把时间线定到终态：

    __WARM__.renderAt(__WARM__.total)

之后用浏览器截图即可得到终态画面。

## 判定

    python 04-rubric/check.py

（在 `task/` 目录下执行；在仓库根目录则是 `python task/04-rubric/check.py`。）需要 Python 3 与 Playwright（`pip install playwright` 后 `playwright install chromium`）；缺 Playwright 时脚本以退出码 2 结束并写明原因，不会假装通过。脚本用 file:// 与静态站点各打开一次，逐条输出判据的 pass/fail 与实测值。

## 调试接口

`window.__WARM__`：

- `renderAt(ms)`：把时间线冻结在指定时刻并同步刷新读数，返回当前状态快照。
- `snapshot()`：读当前时间、朝向、描边长度、六段宽度、百分比与读数。
- `play()` / `pause()` / `setRate(1|2|4)` / `seek(ms)`。

## 文件

| 文件 | 作用 |
|---|---|
| `index.html` | 页面骨架与总控脚本（播放、暂停、倍速、跳转、读数） |
| `src/clock.js` | 计时数据：六个阶段、中位耗时、起点、总时长（脚本生成） |
| `src/arc.js` | 环形：暗槽、描边、百分比；`strokeDasharray` 与 `rotate` 两条动画 |
| `src/segments.js` | 阶段条：六段轨道与填充、阶段名、悬停提示框、点击跳转 |
| `assets/loader.css` | 版式、配色与字号 |
