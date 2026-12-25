# 金色透明倒计时 MOV（代码仓库，无视频文件）

用于生成与参考视频同款的**真透明底金色倒计时叠加层**：只有金色立体数字、低位小方点分隔符和数字自身的柔和阴影，没有黑底、白底或底板。

显示格式为 `MM.SS.CC`（分.秒.百分秒，最后两位 00–99），从 `59:59:99` 倒数到 `00:00:00`。每个真实整秒，整组数字膨胀一次：`1.09 → 1.20 → 1.10 → 1.037 → 1.004 → 1.00`（峰值 1.20×，约 0.15 秒回弹）。

> 本仓库**只包含代码、字体与文档**，不包含任何视频成品。`output/` 已被 `.gitignore` 忽略。

---

## 给另一台电脑的 Agent：下一步任务（先看这里）

### 你的最终交付物

在当前机器上生成并验证下面这一个文件（不要提交到 Git，交给用户即可）：

```
output/gold_countdown_FULL_1h_1600x360_30fps_prores4444.mov
```

必须满足的规格：

| 项目 | 要求 |
|---|---|
| 容器/编码 | QuickTime `.mov`，**ProRes 4444**（`ap4h`，`profile=4444`），像素格式 `yuva444p12le`，**真实 Alpha 透明** |
| 分辨率/帧率 | **1600×360，30fps** |
| 帧数/时长 | **108,001 帧 / 3600.033 秒**（最后一帧 `00:00:00` 额外保留 1 帧 / 33ms，确保 `00:00:00` 被显示） |
| 时间内容 | 第 0 帧 `59:59:99` → 逐帧倒数 → 最后一帧 `00:00:00`；无音频轨 |
| 动效 | 每个真实整秒（每 30 帧）整组膨胀一次；首帧自带起胀；末帧 `00:00:00` 不再触发新膨胀 |
| 背景 | 透明；Alpha>0 的只有金色数字、低位方点、立体边和数字自身的半透明柔影，没有底板/色块 |
| 预计大小 | 约 **28–31 GB**（本次源机器 12 个分片合计 28.52 GiB；以实际生成结果为准） |
| 分隔符 | 低位金色方点（和参考视频一致），不是双点冒号 |

行为说明：

- 单次播放：`59:59:99 → … → 00:00:00` 后文件结束。
- 在 OBS/播放器里开启循环播放：末帧 `00:00:00` 后回到首帧 `59:59:99`（首帧本来就是回绕膨胀帧），继续倒计时，形成无限循环。
- 30fps 下最后两位每帧跳 3–4 个百分秒（和参考 30fps 的观感一致）；这是需求指定的规格，不要擅自改成 60/100fps。

### 步骤 0：检查环境

需要 Python 3.10+。建议先进入仓库根目录：

```bash
python -m pip install -r requirements.txt
```

依赖：Pillow、numpy、opencv-python、imageio-ffmpeg、av（仅验证用）。

> 下文命令用 `\` 作换行排版，复制时合成一行即可；Windows PowerShell 不支持 `\` 续行，请直接写成一行（或把 `\` 换成反引号 `` ` ``）。

- **ffmpeg 不需要手工安装**：脚本依次查找 `--ffmpeg` 参数、环境变量 `FFMPEG`、仓库下 `bin/ffmpeg(.exe)`、`PATH` 里的 `ffmpeg`，最后回退到 `imageio-ffmpeg` 自带 ffmpeg（源机器用 v9.0.2，已验证 ProRes 4444 带 Alpha 编码）。
- 源机器环境：Windows 11、Python 3.11、i5-13420H（8 核 12 线程）。Linux/macOS 只需把 `python` 换成 `python3`。
- 磁盘空间：
  - **并行渲染器（推荐）**：分片 + 最终文件同时存在，峰值约 **57 GiB**，请预留 **≥65 GB** 空闲。
  - 单进程 `make_countdown.py`：不产生分片，峰值约等于最终文件（约 30GB），请预留 **≥35 GB**。

### 步骤 1：先做 12 秒冒烟测试（1–2 分钟）

```bash
python make_countdown.py --out output/smoke_12s.mov \
  --width 1600 --height 360 --fps 30 --duration 12 --start 59:59:99 \
  --codec prores --qscale 9
python verify_mov.py output/smoke_12s.mov
```

期望看到：

- `prores (ap4h) profile=4444 pix_fmt=yuva444p12le`，1600×360，30fps，**360 帧 / 12.000s**；
- `alpha : min=0 max=255`，`RESULT : real transparency present...`；
- 如果这步失败，先修环境/字体/ffmpeg，不要直接跑一小时全量。

可选：再测一次并行+拼接+断点续跑（约 20–60 秒，取决于 CPU 占用）：

```bash
python render_full_mov.py --out output/smoke_parallel_8s.mov \
  --test-frames 240 --part-frames 60 --workers 3 --threads-per-worker 1 \
  --parts-dir output/_smoke_parts
```

期望：文件为 240 帧 / 8.0s / 1600×360 / ProRes 4444 带 Alpha。测试完可删除这些临时输出（本来也不会入库）。

### 步骤 2：生成完整 1600×360 / 30fps / 1 小时 MOV

#### 方案 A（推荐，多核并行、可中断续跑、速度快）：

```bash
python render_full_mov.py \
  --out output/gold_countdown_FULL_1h_1600x360_30fps_prores4444.mov \
  --workers 6 --threads-per-worker 1 --part-frames 9000 --qscale 9
```

说明：

- 将 108,001 帧拆成 12 个分片（前 11 片各 9000 帧，最后一片 9001 帧），6 个 worker 并行。每个 worker 先用 `FastComposer` 预缩放数字精灵（避免逐帧 OpenCV 重采样），再直接管道给 ffmpeg 编码 ProRes 4444 分片。
- 最后用 `ffmpeg -f concat -safe 0 -i concat.txt -c copy -movflags +faststart` **流拷贝合并**（不重编码，Alpha 不变）。
- **分片目录默认**：`<输出文件名去掉.mov>_parts/`，即 `output/gold_countdown_FULL_1h_1600x360_30fps_prores4444_parts/`。每个分片成功后会写 `seg_xxx.done`。
- **断点续跑**：如果分片阶段或合并阶段被中断，**原样重跑上面这条命令**即可。已完成的 `seg_xxx.mov + seg_xxx.done` 会被复用，不完整的会自动重渲，然后重新合并。不要手动删除分片目录（除非想从头来）。合并成功后脚本才会自动删除分片目录（除非加 `--keep-parts`）。
- **不要中断最后的合并（concat）阶段**；如果被迫中断，按上面方法重跑即可复用所有分片。
- 源机器实测耗时（12 线程，**同时有另一个高 CPU 占用任务**）：12 个分片总计约 **25–30 分钟**渲染完成；合并流拷贝实测约 650fps，整段合并约 2.5–3 分钟。空闲 CPU 上会明显更快。
- 合并阶段需要同时容纳“分片 ~28.5GiB + 最终文件 ~28.5GiB”，请确认 ≥65GB 空闲。合并成功且不加 `--keep-parts` 时会删除分片释放空间。
- `--workers` 可按 CPU 调整：12 逻辑线程 → 6 个 worker×1 编码线程（源机器验证配置）；8 线程 → 4 个 worker；16 线程 → 8 个 worker。`--threads-per-worker 2` 也可以试，但总 CPU 需求会上升。
- **保持进程存活**：不要用关掉终端就杀子进程的方式运行；用你所在 agent 环境的后台任务/`nohup`/`tmux`/`Start-Process` 等方式，并定期查看进度直到合并完成。

#### 方案 B（单进程兜底，慢但不需要分片空间）：

```bash
python make_countdown.py \
  --out output/gold_countdown_FULL_1h_1600x360_30fps_prores4444.mov \
  --width 1600 --height 360 --fps 30 --start 59:59:99 --codec prores --qscale 9
```

- 默认省略 `--duration` 就是完整小时：108,001 帧（含末帧 `00:00:00`），与方案 A 的画面规格一致。
- 单进程版在每个脉冲帧用 OpenCV 对整帧重采样，1600×360 下很慢（源机器预览约 42fps，推算全小时 **约 45–60 分钟以上**，取决于 CPU）。没有断点续跑，中断需重来。只在并行版不可用或磁盘不够同时放分片+成品时用。
- 进度每 600 帧打印一次；以 `完成: ...` 和最终文件出现为准。

**不要加的选项**：

- 不要加 `--duration`（那会只生成指定秒数，不是一小时完整版）。
- 不要加 `--loop-skip-zero-hold`（那会删掉末尾 `00:00:00` 那一帧；本次交付要求**包含**它）。
- 不要加 `--no-initial-pulse`（首帧应带回绕膨胀，且之后若播放器循环，首帧就是回绕帧）。
- 不要把 `--codec` 改成 `qtrle`：本次交付要求标准 ProRes 4444 透明 MOV（QTRLE 是给 800×180 小体积版本用的）。
- 不要改 `--sep`：默认低位方点才是参考视频样式。

### 步骤 3：验收（必须做）

```bash
python verify_mov.py output/gold_countdown_FULL_1h_1600x360_30fps_prores4444.mov
python verify_full.py output/gold_countdown_FULL_1h_1600x360_30fps_prores4444.mov
```

`verify_full.py` 会顺序解码全部 108,001 帧并自动写出 `output/verification_report_1600x360_full.txt`，检查：

- 容器为 MOV，编码 `prores (ap4h)`、`profile=4444`、`pix_fmt=yuva444p12le`；
- 1600×360、30fps、108,001 帧、3600.033s；
- 抽样帧 Alpha 范围 0–255（真实透明），与预期渲染 Alpha 的平均误差 < 2/255（预期约 0.04–0.06）；
- 所有 9000 帧分片接缝前后帧（`f8999/f9000`、`f17999/f18000` …）时间戳步长连续（ProRes MOV 通常 step=512 ticks @ time_base=1/15360），没有跳帧/重复帧；
- 首帧 59:59:99、峰值帧 59:59:96、末段 00:00:99→00:00:96→…→00:00:03→00:00:00 的状态与脉冲幅度。

**通过标准：命令退出码 0，最后输出 `RESULT: PASS`。**

完成后向用户汇报（用中文）：

1. 最终 MOV 的完整路径、实际大小（GB/GiB）；
2. `verify_full.py` 的 `RESULT` 以及报告路径；
3. 使用了方案 A 还是 B、实际耗时；
4. 如需循环，提醒在 OBS/播放器勾选“循环”，并说明循环时是末帧 `00:00:00` → 首帧 `59:59:99`。

**不要把 `output/`、任何 `.mov`、报告里的媒体文件提交到 Git。** 本仓库只保留代码、字体许可与文档。

### 下一步相关检查表（照着打勾）

- [ ] `pip install -r requirements.txt` 成功
- [ ] 冒烟测试 `smoke_12s.mov` 生成并验证通过（360 帧 / 12s / ProRes 4444 / Alpha 0–255）
- [ ] 完整版 MOV 生成到 `output/gold_countdown_FULL_1h_1600x360_30fps_prores4444.mov`
- [ ] `verify_mov.py` 检查通过
- [ ] `verify_full.py` 输出 `RESULT: PASS`，报告已生成
- [ ] 核对实际文件大小并汇报用户
- [ ] 没有把任何媒体文件加入 Git（`git status --short` 干净）

### 如果出问题

| 现象 | 处理 |
|---|---|
| 找不到 ffmpeg | `python -m pip install -r requirements.txt`（会装 imageio-ffmpeg）；或把 ffmpeg 放到 `bin/`；或 `--ffmpeg /path/to/ffmpeg` |
| 普通播放器里显示黑底/白底 | 先看 `verify_mov.py` 是否报真透明；播放器不合成 Alpha 属正常。用 OBS 媒体源/剪辑软件上层轨道验证；OBS 黑底时关闭该媒体源的“硬件解码”再试 |
| 并行渲染磁盘不足 | 合并阶段需要约 57GiB 空闲；清理空间，或改用方案 B（峰值约 30GB）。不要手动删未完成的分片，否则续跑时会重渲该分片 |
| 渲染中断 | 方案 A：原命令重跑，自动复用已完成分片并重新合并；方案 B：只能从头重跑 |
| `verify_full.py` 报 seam/MAE/PTS 失败 | 删除分片目录并重跑方案 A（确保没有混用旧版本代码/旧分片）；确认输出路径就是指定的 1600×360 文件名（不是 800×180 版本） |
| 渲染很慢 | 确认运行的是 `render_full_mov.py` 并行版；用 `Get-Process`/`ps` 看是否有其它占 CPU 的任务；源机器在严重 CPU 争用下并行版约 25–30 分钟完成 12 个分片 |
| 合并到一半被中断 | 不要重新渲染全部：原命令重跑，`done` 标记会让它直接进入合并（前提是分片目录还在） |

---

## 参考式样与实现要点

参考视频倒计时在画面中间，原片是两段 `SS.CC`：

- **字体/质感**：粗体偏窄无衬线数字；暖金到琥珀渐变、浅金高光斜面、深金立体挤出边、柔和暗影。本实现用 OFL 开源字体 Barlow SemiCondensed ExtraBold + 程序化金色分层自绘。
- **分隔符**：不是上下双点冒号，而是**底部小方点**。本实现默认同款低位方点；`--sep colon` 可切换双点冒号（本次不要改）。
- **动效**：数字直接切换，没有翻牌/滚动；每次整数秒跳变，**整组同时膨胀再回弹**。参考逐帧量到约 `1.09 → 1.20 → 1.10 → 1.04 → 1.00`（峰值 1.20×，约 0.15 秒），本实现按同一曲线、绕整组中心缩放。
- **节奏**：参考录屏的表比现实时间快（约 1.3×），本实现按用户要求做成**真实 1.000 秒膨胀一次**（30fps 下每 30 帧一次）。
- **透明度**：每帧从全透明 RGBA 画布重新合成；透明像素 Alpha=0；只有数字、方点、立体边和自身半透明柔影 Alpha>0。ProRes 4444 编码保留真实 Alpha。
- **归零**：`59:59:99 → … → 00:00:00`，末帧 `00:00:00` 保留 1 帧；循环播放时回到首帧 `59:59:99`（自带回绕膨胀），随后继续。

### 时间/脉冲数学（排错时对照）

30fps，全局帧号 `i` 从 0 到 108000：

```
elapsed_cs = min(359999, floor(i * 100 / 30))
remaining  = (359999 - elapsed_cs) mod 360000
MM, SS, CC = remaining // 6000, (remaining % 6000) // 100, remaining % 100
```

脉冲由相位 `i % 30` 决定（末帧 `i=108000` 强制 1.0×）：

- 相位 0：1.090×；相位 1：1.200×（峰值）；相位 2：1.102×；相位 3：1.037×；相位 4：1.004×；其余：1.000×。
- 首帧 `i=0` 就是相位 0（回绕/起始膨胀）；之后每个 30 的倍数帧再次触发。
- 关键帧对照：

```
f0       = 59:59:99   scale 1.090
f1       = 59:59:96   scale 1.200  (峰值)
f2..f4   = 1.102 / 1.037 / 1.004
f5       = 59:59:83   scale 1.000
f30      = 59:58:99   scale 1.090  (下一秒开始)
f31      = 59:58:96   scale 1.200
f107970  = 00:00:99   scale 1.090  (最后一秒开始)
f107971  = 00:00:96   scale 1.200
f107999  = 00:00:03   scale 1.000
f108000  = 00:00:00   scale 1.000  (末帧保留 1 帧，不再起胀)
```

全循环共 3,600 次膨胀：首帧回绕 1 次 + 中间每整秒（f30, f60, …, f107970）3,599 次。

---

## 仓库文件说明

| 文件 | 作用 |
|---|---|
| `make_countdown.py` | 主生成器：`Artwork`（金色数字/方点精灵与固定宽度排布）、`pulse_scale()`、`scaled_frame()`、CLI 单进程渲染。支持 `--width/--height/--fps/--start/--duration/--codec/--qscale/--sep` 等 |
| `render_full_mov.py` | 1600×360 完整小时版的多进程快速渲染器：`FastComposer` 预缩放精灵 + 分片并行 + ffmpeg concat 流拷贝 + 断点续跑。推荐用它完成本次任务 |
| `verify_mov.py` | 快速检查任意 MOV 的元数据和实际解码 Alpha（默认只解码前 12 帧，`--all` 可全部解码） |
| `verify_full.py` | 1600×360 一小时 ProRes 4444 成品的自动验收脚本：全片顺序解码、Alpha 对比、脉冲/归零状态、分片接缝 PTS，输出实测报告并给出 PASS/FAIL |
| `requirements.txt` | Python 依赖 |
| `fonts/BarlowSemiCondensed-ExtraBold.ttf`、`fonts/OFL.txt` | 渲染字体及 SIL OFL 1.1 许可 |
| `.gitignore` | 排除 `output/`、所有视频/图片/日志/缓存，保证仓库只含代码与文档 |
| `AGENTS.md` | 给接手 Agent 的简短入口说明 |

## 可选：更小的版本 / 调试命令（不是本次主交付）

```bash
# 12 秒高清预览(1600×360, ProRes 4444, 约 100MB)
python make_countdown.py --out output/preview_12s.mov --fps 30 --duration 12 --start 59:59:99 --codec prores --qscale 9

# 归零回绕演示(从 00:06:00 开始, 7.2 秒; 起始整秒不重复脉冲)
python make_countdown.py --out output/reset_demo.mov --fps 30 --duration 7.2 --start 00:06:00 --codec prores --qscale 9 --no-initial-pulse

# 800×180 小体积完整小时版(QTRLE透明, 约 7.46GB, 源机器实测约 11 分钟)
python make_countdown.py --out output/full_800x180_qtrle.mov --width 800 --height 180 --fps 30 --start 59:59:99 --codec qtrle --threads 10

# 双点冒号分隔符版本
python make_countdown.py --out output/colon_12s.mov --fps 30 --duration 12 --sep colon
```

颜色/形状参数在 `make_countdown.py` 顶部的 `STYLE`、`FACE_STOPS`、`EXT_STOPS`、`OUTLINE_STOPS`；脉冲曲线在 `pulse_scale()`。本次任务不要改动这些视觉参数，除非用户明确要求并重新验收。

## 已知边界

- 这是两位“毫秒”字段：实际为**百分秒 00–99**（10ms 分辨率），不是三位毫秒 000–999。
- 30fps 下最后两位每帧跳 3–4 个百分秒；60fps 每帧 1–2 个；100fps 才能每位单独成帧，但文件更大、耗时约 3.3 倍。本次固定 30fps。
- MOV 是有限文件，“无限循环”需要播放器/直播软件开启循环播放；不循环时停在 `00:00:00`。
- 阴影是数字自身的半透明柔影，不是背景底板；若 `verify_mov.py` 显示透明像素约一半以上且 `alpha min=0 max=255`，说明背景是真透明。
- 源机器上曾生成并验证过 800×180 QTRLE 完整小时版、1600×360 的 12 秒预览与 7.2 秒归零演示；它们不在本仓库中。**目标机器上的 1600×360 完整小时版必须按上面步骤重新生成并用 `verify_full.py` 验收。**
