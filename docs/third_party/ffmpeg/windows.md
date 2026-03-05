# third_party/ffmpeg/windows 目录说明

这个目录是给 Windows 打包用的 ffmpeg 二进制存放点。

请放这两个文件：

- `ffmpeg.exe`
- `ffprobe.exe`

可选：

- `ffplay.exe`

---

## 为什么放这里

`build_windows_exe.py` 默认会从这里读取 ffmpeg，然后把它们打包进 exe。

这样客户机器不需要再单独安装 ffmpeg。

---

## 思维导图

```mermaid
mindmap
  root((third_party/ffmpeg/windows))
    内容
      ffmpeg.exe
      ffprobe.exe
      ffplay.exe(可选)
    用途
      windows 打包输入
      客户免安装 ffmpeg
    被谁使用
      scripts/build_windows_exe.py
```
