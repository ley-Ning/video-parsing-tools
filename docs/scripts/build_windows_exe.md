# build_windows_exe.py 怎么用（打包 Windows EXE）

这个脚本是给 `video_nas_web.py` 做 Windows 交付包的。

一句话：

- 用 PyInstaller 打成 `exe`
- 把 `web` 页面资源打进去
- 把 `ffmpeg.exe` + `ffprobe.exe` 一起打进去

---

## 对应文件

- 打包脚本：`scripts/build_windows_exe.py`
- 入口程序：`src/video_nas_web.py`
- ffmpeg 放置目录：`third_party/ffmpeg/windows`

---

## 打包前准备

1. 在 Windows 机器执行（建议）
2. 安装 PyInstaller

```bash
python -m pip install pyinstaller
```

3. 准备 ffmpeg 二进制：

- `third_party/ffmpeg/windows/ffmpeg.exe`
- `third_party/ffmpeg/windows/ffprobe.exe`

---

## 一键打包命令（推荐）

```bash
python scripts/build_windows_exe.py --clean-output
```

默认产物：

- `dist/video_nas_web.exe`

---

## 常用参数

- `--bundle-mode onefile|onedir`
  - 默认 `onefile`
- `--windowed`
  - 隐藏控制台窗口
- `--ffmpeg-dir <path>`
  - 自定义 ffmpeg 目录
- `--dry-run`
  - 只打印命令，不实际执行

示例：

```bash
python scripts/build_windows_exe.py \
  --bundle-mode onefile \
  --windowed \
  --clean-output
```

---

## 设计思考（大白话）

为什么用 `--add-data` 把 web 和 ffmpeg 都塞进去？

- 客户拿到一个程序就能跑
- 不依赖客户机器预装 ffmpeg
- 交付版本更可控，不容易“在你这能跑、在客户那不行”

为什么还保留 `VIDEO_NAS_FFMPEG_DIR`？

- 万一客户要替换 ffmpeg 版本，不用重打 exe
- 现场排障可以快速切换二进制目录

---

## 思维导图

```mermaid
mindmap
  root((build_windows_exe))
    输入
      src/video_nas_web.py
      web/
      ffmpeg.exe
      ffprobe.exe
    构建器
      PyInstaller
      onefile/onedir
      add-data(web)
      add-data(ffmpeg-bin)
    输出
      dist/video_nas_web.exe
    运行时
      web 从包内读取
      ffmpeg 从包内优先读取
      PATH 作为兜底
    排障
      dry-run 看命令
      ffmpeg-dir 可覆盖
      clean-output 清旧产物
```
