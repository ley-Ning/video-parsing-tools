# video_nas_web.py 现在做了什么（含拖拽上传）

这个脚本是整套网页测试台的后端入口。

一句话版本：

- 起一个本地 HTTP 服务
- 提供 `web/index.html`
- 接收页面请求并调用 `video_nas_tool.py` 的能力
- 新增了 `upload` 接口，支持网页拖拽上传视频

---

## 对应位置

- 服务脚本：`src/video_nas_web.py`
- 前端页面：`web/index.html`
- 上传落盘目录（开发态）：`项目根目录/.uploads`
- 上传落盘目录（EXE 态默认）：`用户目录/video-nas-uploads/.uploads`
- 可选覆盖上传目录：环境变量 `VIDEO_NAS_UPLOAD_DIR`

---

## 本次改动重点（拖拽上传链路）

### 1) 新增上传接口：`POST /api/upload`

前端上传方式是“原始二进制流”（不是 JSON）：

- URL 带文件名：`/api/upload?filename=demo.mp4`
- Body 直接是文件内容
- 服务端按流式写入，避免一次性把大文件全吃进内存

返回示例：

```json
{
  "result": {
    "file": "/Users/project/video-parsing-tools/.uploads/demo_upload_20260305_145607_ef2d9c98.mp4",
    "filename": "demo_upload_20260305_145607_ef2d9c98.mp4",
    "size": 18
  }
}
```

---

### 2) 上传安全和稳定策略

上传逻辑做了这些保护：

- 文件名只取 basename，防止路径穿越
- 必须有合法后缀：`mp4,mov,m4v,mkv,avi`
- 目标文件名自动加 `时间戳 + 随机 token`，避免重名冲突
- 如果写盘中断，会删除半截文件，防止脏数据残留

---

### 3) 现有 JSON API 保持不变

除了 upload，原接口全部保留：

- `GET /api/health`
- `POST /api/inspect`
- `POST /api/transcode`
- `POST /api/batch-inspect`
- `POST /api/batch-transcode`
- `POST /api/retry-failed`

也就是老命令不受影响，只是新增了一个“把本地文件先送到服务端”的入口。

---

## 2026-03-05 新增：打包后 Web 页面选择策略（支持直接用项目 web）

现在服务启动时会按优先级找 `web/index.html`，不是死板只用包内资源。

优先级如下（从高到低）：

1. 环境变量 `VIDEO_NAS_WEB_DIR` 指定目录（必须包含 `index.html`）
2. EXE 同级目录下的 `web/`
3. EXE 上级目录链里的 `web/`（最多往上找 4 层）
4. 开发态项目根目录的 `web/`
5. PyInstaller 解包目录 `_MEIPASS/web`（最后兜底）

这意味着：

- 你把 EXE 放在项目 `dist` 下运行时，会优先命中项目根目录的 `web/`
- 你改 `项目/web/index.html` 后，重启 EXE 就会直接看到新页面
- 只有外部找不到可用页面时，才回退到包内页面

另外保留了上传目录策略：

- `app_home_dir` 仍负责可写数据（上传视频）
- 可用 `VIDEO_NAS_UPLOAD_DIR` 覆盖上传落盘目录

---

## 2026-03-05 修复记录：`/api/transcode` 的 500 降级为可读 400

### 问题现象（大白话）

- 页面点“单文件转码”后返回 `HTTP 500`
- 错误接口：`POST /api/transcode`

### 根因

- 底层要调用 `ffmpeg`
- 机器没装 `ffmpeg`（或 PATH 找不到）
- Python 抛 `FileNotFoundError`
- web 层只把 `RuntimeError` 识别成参数类错误（400），其余异常会走 500

### 这次怎么修

在工具层把“命令不存在”统一转成 `RuntimeError`，让 web 层正常按 400 返回：

- 报错更直白：提示安装 `ffmpeg/ffprobe` 并检查 PATH
- 前端看到的是明确可处理错误，不再是笼统 500

另外 web 层也补了一道保险：

- 如果有遗漏路径抛出 `FileNotFoundError`，也会被转成 `HTTP 400`
- 避免“依赖缺失”这种环境问题再冒成 500

### 现在的返回示例

```json
{
  "error": "ffmpeg not found. install ffmpeg/ffprobe and ensure PATH is configured."
}
```

HTTP 状态码：`400`

### 排障提醒（容易忽略）

- 改完 Python 代码后，要重启 `video_nas_web.py` 进程
- 不重启的话，内存里还是旧版本逻辑，页面会继续看到旧错误（比如还报 500）

---

## 设计思考（大白话）

为什么不用 multipart 表单，而用二进制流上传？

- 现在页面只需要上传一个文件，原始流更直接
- 服务端更容易做“按块写盘”
- 出错点更少，调试也简单（`curl --data-binary` 就能复现）

为什么上传后不直接自动转码？

- 这层只做“上传”，业务动作（检查/转码）继续交给已有接口
- 分层清楚，后续排障快：先看上传是否成功，再看业务接口

---

## 常用联调命令

1) 起服务

```bash
python3 src/video_nas_web.py --host 127.0.0.1 --port 8765
```

2) 健康检查

```bash
curl -sS http://127.0.0.1:8765/api/health
```

3) 上传测试

```bash
curl -sS --data-binary @/tmp/demo.mp4 \
  "http://127.0.0.1:8765/api/upload?filename=demo.mp4"
```

---

## 思维导图

```mermaid
mindmap
  root((video_nas_web))
    服务层
      ThreadingHTTPServer
      静态资源 web/
      路由分发
    上传链路
      POST /api/upload
      二进制流写盘
      文件名净化
      扩展名校验
      时间戳+随机后缀
      失败回滚(删半截文件)
      返回 file 路径
    业务API
      inspect
      transcode
      batch-inspect
      batch-transcode
      retry-failed
    共享能力
      参数转换
      路径校验
      日志捕获
      运行时路径分离
      resolve_web_dir 多级查找
      VIDEO_NAS_WEB_DIR 手动指定
      runtime_root_dir 包内兜底
      app_home_dir 写上传
      RuntimeError -> 400
      FileNotFoundError -> 400
      未知异常 -> 500
    输出
      JSON响应
      exit_code/log
      前端统一展示
```
