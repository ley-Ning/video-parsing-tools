# web/index.html 页面说明（已支持拖拽上传）

这个页面是“NAS 视频兼容测试台”的前端入口。

核心目标：

- 常用命令可视化
- 上传/检查/转码一条链路在一个页面里完成
- 执行结果和报错都在页面直接看

---

## 本次新增能力：拖拽上传视频

页面新增了一个上传卡片：

- 支持把视频文件直接拖拽到区域内
- 也支持点击区域打开文件选择器
- 上传后会自动回填：
  - `单文件检查` 的 `input`
  - `单文件转码` 的 `input`
- `单文件转码` 的 `output` 如果为空，会自动给一个默认值：`原路径 + _nas.mp4`

上传走接口：`POST /api/upload?filename=xxx.mp4`

---

## 页面包含哪些功能块

### 1) 拖拽上传

- 对应接口：`/api/upload`
- 输入：浏览器本地视频文件
- 输出：服务端落盘路径（会自动填到表单）

### 2) 单文件检查（inspect）

- 对应接口：`/api/inspect`
- 输入：视频文件路径
- 输出：容器信息、视频流、音频流、兼容性结论

### 3) 单文件转码（transcode）

- 对应接口：`/api/transcode`
- 输入：输入/输出路径、CRF、preset
- 支持：覆盖、dry-run

### 4) 目录扫描（batch-inspect）

- 对应接口：`/api/batch-inspect`
- 输入：目录、扩展名、可选报告路径

### 5) 目录转码（batch-transcode）

- 对应接口：`/api/batch-transcode`
- 支持：`only-incompatible`、`resume`、`retry`、`workers`

### 6) 失败重跑（retry-failed）

- 对应接口：`/api/retry-failed`
- 输入：上次失败报告 JSON

---

## 交互实现细节（大白话）

上传交互怎么做的：

- 给拖拽区绑定 `dragenter/dragover/drop` 事件
- 上传中会切换状态样式（边框和底色变化）
- 上传结果回写到统一的结果面板（就是下面黑色日志区）

统一请求怎么做的：

- 原有表单依旧走 `form -> payload -> fetch(JSON)` 的通道
- 上传是文件流，不走 JSON
- 所有结果都统一显示在 `执行结果` 区，状态条显示执行中/成功/失败

---

## 设计思考

为什么要做“上传后自动回填”？

- 少一次复制粘贴路径
- 测试流程更顺：拖进去就能马上点检查或转码
- 对不熟命令行的人更友好

为什么没有把 batch 也做成拖目录？

- 浏览器对本地目录权限和兼容性处理更复杂
- 当前先把高频的“单视频测试”做顺，后续再扩展目录上传更稳

---

## 思维导图

```mermaid
mindmap
  root((index.html))
    页面目标
      上传+检查+转码一站式
      结果集中展示
    结构
      Hero说明
      状态条
      上传卡片
      功能表单卡片
      结果面板
    上传卡片
      拖拽事件
      点击选择文件
      上传中状态样式
      自动回填input/output
    业务表单
      inspect
      transcode
      batch-inspect
      batch-transcode
      retry-failed
    JS主线
      upload(二进制流)
      postJson(JSON)
      统一状态提示
      统一结果渲染
```
