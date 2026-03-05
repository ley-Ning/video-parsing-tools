# video_nas_tool.py 做了什么

这个工具是给 NAS 播放兼容性排查用的，一句话说明：

- 先用 `ffprobe` 把视频元信息读出来
- 再按一套常见 NAS 规则判断能不能播
- 不能播就给出问题点和推荐转码命令
- 也可以直接调用 `ffmpeg` 做转码
- 现在还支持**整目录批量扫描 + 批量转码**

---

## 2026-03-05 修复记录：缺少 ffmpeg/ffprobe 时不再抛 500

这次线上现象是：网页调用 `/api/transcode` 时看到 `HTTP 500`。  
根因很直接：机器里没有 `ffmpeg`，代码抛的是 `FileNotFoundError`，web 层会把它当成“未知异常”返回 500。

这次在 `video_nas_tool.py` 做了两处兜底：

1. `run_command(...)` 增加缺命令捕获  
2. `transcode_video(...)` 启动 `ffmpeg` 时增加缺命令捕获

具体行为改成：

- 如果系统没装 `ffprobe` / `ffmpeg`，统一抛 `RuntimeError`
- 错误文案会明确提示：安装 `ffmpeg/ffprobe` 并检查 `PATH`

这样 web 层就会返回 400 + 明确错误，不会再给 500。

---

## 2026-03-05 新增：支持 EXE 内置 ffmpeg/ffprobe

这次为了“发给客户直接用”，工具层又加了一层能力：

- 不再只依赖系统 PATH
- 会优先在程序打包目录找 `ffmpeg` / `ffprobe`
- 找不到才回退到系统 PATH

### 二进制查找顺序（从高到低）

1. 环境变量：`VIDEO_NAS_FFMPEG_DIR`
2. PyInstaller onefile 解包目录：`_MEIPASS/ffmpeg-bin`
3. 可执行程序同级目录：`ffmpeg-bin`
4. 项目目录（开发态）：
   - `./ffmpeg-bin`
   - `./third_party/ffmpeg/windows`
   - `./third_party/ffmpeg`
5. 系统 PATH

### 有什么好处

- 客户机器不装 ffmpeg 也能跑
- 同一份 exe 在不同机器行为更一致
- 出错时文案更明确：会提示检查 `ffmpeg-bin` 或环境变量

---

## 为什么这样设计

主目标是把“能不能播”这件事拆成两个动作：

1. **看清楚**：容器、编码、像素格式、音频编码到底是什么
2. **能处理**：一条命令转成更稳的 H.264 + AAC + isom

这样排障和批量处理都快，出了问题也容易定位。

---

## 具体实现细节

文件位置：`src/video_nas_tool.py`

### 1) `inspect` 子命令

命令示例：

```bash
python3 src/video_nas_tool.py inspect /path/video.mp4
```

做的事：

- 调 `ffprobe -show_format -show_streams -of json`
- 读取容器标签：`major_brand`、`compatible_brands`、`encoder`
- 读取首个视频流：`codec_name`、`profile`、`pix_fmt`
- 读取首个音频流：`codec_name`、`channels`、`sample_rate`
- 输出人类可读结果，或 `--json` 输出结构化结果

### 2) 兼容性判定规则（当前版本）

判定逻辑（命中任一不符合就标记为不兼容）：

- 容器最好是 MP4/MOV
- `major_brand` 要是 `isom`
- `compatible_brands` 里建议有 `avc1` 或 `mp41`
- 视频编码建议 `h264`
- 像素格式建议 `yuv420p` 或 `nv12`
- 音频编码建议 `aac` 或 `mp3`

> 这套规则是偏“保守兼容”，目的是让老 NAS 更稳，不是媒体规范的唯一正确答案。

### 3) `transcode` 子命令

命令示例：

```bash
python3 src/video_nas_tool.py transcode input.mp4 output.mp4 --overwrite
```

实际转码策略：

- 视频：`libx264` + `-crf` + `-preset`
- 视频约束：`-profile:v high -level 4.1 -pix_fmt yuv420p`
- 音频：`aac 192k 2声道 48kHz`
- 字幕：`copy`
- 容器优化：`-movflags +faststart`
- 容器品牌：`-brand isom`

### 4) `batch-inspect` 子命令（新加）

命令示例：

```bash
python3 src/video_nas_tool.py batch-inspect /video/input --ext mp4,mov,mkv
```

做的事：

- 递归扫描目录里的视频文件
- 每个文件都复用 `inspect` 的同一套判定规则
- 输出每个文件的兼容状态和问题点
- 最后给总计：总数、兼容、不兼容、错误数
- 支持 `--json` 结构化输出
- 支持 `--report-json /path/report.json` 直接落盘报告

### 5) `batch-transcode` 子命令（新加）

命令示例：

```bash
python3 src/video_nas_tool.py batch-transcode /video/input /video/output --only-incompatible --overwrite
```

做的事：

- 递归扫描输入目录视频
- 输出目录保持原相对路径结构
- 目标文件统一输出成 `.mp4`
- 可选只转不兼容文件：`--only-incompatible`
- 可选演练模式不实际转码：`--dry-run`
- 可选覆盖已有文件：`--overwrite`
- 支持失败重试：`--retry 2`
- 支持并行转码：`--workers 4`
- 支持断点续跑：`--resume`
- 支持自定义状态文件：`--state-file /path/state.json`
- 支持落盘执行报告：`--report-json /path/transcode_report.json`

### 6) 失败重试 + 断点续跑（这次重点增强）

断点续跑机制怎么做的：

- 每个文件处理后都会写状态到 `state` 文件
- 默认状态文件位置：`输出目录/.video_nas_state.json`
- 重新运行时加 `--resume`，会先看 state 里是否已成功
- 已成功且目标文件存在就直接跳过，避免重复转码

失败重试机制怎么做的：

- 单文件转码最多尝试 `retry + 1` 次
- 比如 `--retry 2`，就是最多 3 次
- 每次失败都会打印当前第几次尝试

推荐批量命令（生产常用）：

```bash
python3 src/video_nas_tool.py batch-transcode /video/input /video/output \
  --only-incompatible \
  --retry 2 \
  --workers 4 \
  --resume \
  --report-json /video/output/transcode_report.json
```

### 7) `retry-failed` 子命令（新加）

这个是给“上次批量转码失败”准备的恢复工具：

- 读取 `batch-transcode` 的报告 JSON
- 自动挑出失败项重新转码
- 支持并发、重试、覆盖、dry-run
- 可再输出一份重试报告 JSON

命令示例：

```bash
python3 src/video_nas_tool.py retry-failed /video/output/transcode_report.json \
  --retry 2 \
  --workers 4 \
  --overwrite \
  --report-json /video/output/retry_report.json
```

---

## 你给的两张图怎么理解

从图里看，主要差异点在 `major_brand`：

- 可播放样本：`major_brand=isom`
- 不可播放样本：`major_brand=mp42`

这很像是 NAS 对品牌/封装兼容比较挑，特别是旧设备常见。  
所以工具里优先把这个项纳入了硬判定，并提供一键转码。

---

## 后续可扩展

- 增加“不同 NAS 型号规则模板”（群晖、威联通、电视盒子）
- 增加 CPU/GPU 编码自动策略（按机器能力走 libx264 或 h264_nvenc）
- 记录转码前后对比报告（码率、分辨率、时长、文件体积）

---

## 思维导图

```mermaid
mindmap
  root((video_nas_tool))
    输入
      单个视频文件
      目录批量处理
      inspect/transcode
      batch-inspect/batch-transcode
    元信息读取
      ffprobe JSON
      format tags
        major_brand
        compatible_brands
        encoder
      streams
        video codec
        pix_fmt
        audio codec
    兼容性判定
      容器 MP4 MOV
      major_brand isom
      compatible_brands 含 avc1/mp41
      video h264
      pix_fmt yuv420p 或 nv12
      audio aac 或 mp3
    转码
      ffmpeg
      libx264
      aac
      brand isom
      faststart
      only-incompatible
      dry-run
      retry
      workers
      resume
      state-file
      report-json
      retry-failed
      保持目录结构输出
    错误处理
      命令缺失捕获
      ffmpeg/ffprobe 未安装提示
      二进制多路径查找
      支持 VIDEO_NAS_FFMPEG_DIR
      统一抛 RuntimeError
    输出
      人类可读报告
      JSON 报告
      NAS 友好文件
```
