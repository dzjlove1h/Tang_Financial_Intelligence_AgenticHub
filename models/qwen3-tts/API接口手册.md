# Qwen3-TTS 本地服务接口手册

本文描述 `models/qwen3-tts` 的本机语音服务，默认地址为 `http://127.0.0.1:8008`，交互文档为 [Swagger UI](http://127.0.0.1:8008/docs)。这是独立的本地模型接口，不是数据中台的 `/v1/speech` 接口：本服务默认仅监听本机、不使用成员令牌。

服务使用单个后台工作线程。普通任务返回任务 ID，文本、任务状态和音频保存在本机。实时朗读只在内存中处理。除音频下载和流式响应外，请求及响应均为 JSON。普通任务当前不会自动清理。

## 接口一览

| 方法和路径 | 功能 |
| --- | --- |
| `GET /health` | 查询模型加载状态。 |
| `POST /tts/tasks` | 创建普通语音任务，完成后下载 WAV。 |
| `POST /tts/live` | 单次内存朗读，没有任务和音频文件。 |
| `POST /tts/stream` | 创建模型级流式任务。 |
| `GET /tts/tasks` | 分页列出任务，可按状态筛选。 |
| `GET /tts/tasks/{task_id}` | 查询任务状态和结果。 |
| `GET /tts/tasks/{task_id}/stream` | 接收或重放流式任务的 PCM 音频片段。 |
| `GET /tts/tasks/{task_id}/audio` | 下载已完成任务的 WAV。 |
| `DELETE /tts/tasks/{task_id}` | 删除任务及其音频文件。 |

## 健康检查

`GET /health` 返回 `status`（`loading`、`ready` 或 `error`）、`error` 和本机模型目录 `model`。HTTP 200 只表示接口可访问；`status=ready` 才表示模型已加载并完成预热。

## 实时朗读

`POST /tts/live` 用于单次内存朗读。请求 JSON 含 `text`、`language` 和 `speaker`，音色及语言规则与普通任务相同。去除首尾空白后正文限 1–6,000 字符，禁止 `interrupt_current=true`。在已有模型工作线程内与普通队列交替处理，最多 4 个实时请求等待。

- 返回 `application/x-ndjson` 和 `Cache-Control: private, no-store`。先发 `start`，再发带 `sequence`、`sample_rate`、`channels=1`、`encoding=pcm_s16le` 和 `audio_base64` 的 `audio`。用 `completed` 与 `next_sequence` 确认成功。
- 输入无效返回 422，队列满返回 429，模型未就绪返回 503。首行之后的失败使用 `error` 事件。断开连接会取消本次输出，不中断其他普通任务。
- 不分配任务 ID，不写 SQLite、PCM 文件或 WAV。不能查询、重放或下载。无需该特性的原文朗读仍可用普通任务接口。服务监听本机回环地址，不验证平台成员。阅读端通过[实时摘要网关](../../Data_Platform/docs/020-实时摘要与朗读.md)核权后再调用，不要向公网暴露此端口。

## 创建任务

普通任务使用 `POST /tts/tasks`，流式任务使用 `POST /tts/stream`。两者请求体相同：

```json
{
  "text": "今天的财经新闻播报开始。",
  "language": "Chinese",
  "speaker": "Serena"
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `text` | 字符串，必填 | 非空，最多 20000 个字符。 |
| `language` | 字符串 | 默认 `Chinese`；还支持 `Auto`、`English`、`Japanese`、`Korean`、`German`、`French`、`Russian`、`Portuguese`、`Spanish`、`Italian`。 |
| `speaker` | 字符串 | 默认 `Serena`，可选音色见下表；语言和音色值不区分大小写。 |
| `interrupt_current` | 布尔值 | 默认 `false`。为 `true` 时请求打断当前生成的任务，并让新任务优先于普通排队任务执行。两个创建接口都支持。 |

| 音色值 | 描述 | 推荐语言 |
| --- | --- | --- |
| `Serena` | 温柔女声 | 中文 |
| `Vivian` | 明亮女声 | 中文 |
| `Uncle_Fu` | 成熟男声 | 中文 |
| `Dylan` | 青年男声 | 中文，北京方言特色 |
| `Eric` | 男声 | 中文，四川方言特色 |
| `Ryan` | 男声 | 英语 |
| `Aiden` | 男声 | 美式英语 |
| `Ono_Anna` | 女声 | 日语 |
| `Sohee` | 女声 | 韩语 |

创建成功返回 HTTP 202。普通任务返回 `task_id` 和初始 `status`；流式任务还返回流地址和模式，例如：

```json
{
  "task_id": "0123456789abcdef0123456789abcdef",
  "status": "queued",
  "stream_url": "/tts/tasks/0123456789abcdef0123456789abcdef/stream",
  "stream_mode": "model"
}
```

任务 ID 是服务生成的 32 位小写十六进制字符串。模型仍在加载时可以排队；已进入 `error` 状态时提交返回 HTTP 503。输入或参数不合法返回 HTTP 422。

### 打断当前任务并切换音色

```json
{
  "text": "改用这个音色朗读。",
  "language": "Chinese",
  "speaker": "Vivian",
  "interrupt_current": true
}
```

服务会请求停止全局当前正在生成的任务，并将新任务放在普通排队任务之前；已排队的其他任务保留。多个带打断标记的排队任务按提交顺序处理。`interrupt_current=false` 或省略时，既不打断，也不插队。

开启打断时，创建响应还包含 `interrupted_task_id`：如果提交时存在正在生成的任务，该字段为其 ID；否则为 `null`。这表示**打断请求已接受**，不是旧任务已经停止。旧任务会在模型下一个可中断的音频片段边界停止，状态变为 `cancelled`，随后新任务开始生成。若旧任务恰好已完成，则没有可打断的当前任务。

被打断任务已经产生的流式片段保留，可继续读取并最终收到 `error` 事件（`status: "cancelled"`）；不会产生完整 WAV，`audio_url` 为 `null`。后续可通过删除任务清理片段。服务无法收回客户端已经接收或缓存的音频：切换音色时，客户端若要立即停止旧声音，应同时停止自己的播放器并丢弃旧音频缓冲。

## 模型级流式音频

通过 `POST /tts/stream` 创建任务后，对返回的 `stream_url` 发起 `GET`。响应是 `application/x-ndjson`，每行一个 JSON 对象，事件按顺序出现：

| 事件 `type` | 字段 | 含义 |
| --- | --- | --- |
| `start` | `task_id`、`from_chunk`、`stream_mode` | 流连接建立；新任务的 `stream_mode` 为 `model`。 |
| `audio` | `task_id`、`sequence`、`sample_rate`、`channels`、`encoding`、`audio_base64` | 一段音频；`sequence` 从 0 开始递增。 |
| `completed` | `task_id`、`next_sequence`、`audio_url` | 生成完成，`audio_url` 指向完整 WAV。 |
| `error` | `task_id`、`error`，部分事件含 `status` | 生成或读取失败，或任务被打断，流终止。被打断时 `status` 为 `cancelled`。 |

`audio_base64` 解码后是单声道、有符号 16 位小端 PCM（`encoding=pcm_s16le`）。客户端应读取每段的 `sample_rate`，将 PCM 按 `sequence` 排序播放或拼接；每段是原始 PCM，并非独立 WAV。当前模型通常输出 24000 Hz。流在模型生成过程中逐段发送；为控制上下文，长文本会拆成约 100 字以内的文本段，每段内部仍为模型级流式生成。

连接状态为 HTTP 200 只表示流已建立；只有收到 `completed` 才表示任务成功。若收到 `error` 或连接中断，应查询任务状态。断线不会取消生成；客户端记录已接收的最后一个 `sequence`，用 `?from_chunk=下一序号` 重连，也可在任务完成后重放。例如，已收到 0 和 1，可请求：

```text
GET /tts/tasks/0123456789abcdef0123456789abcdef/stream?from_chunk=2
```

如果 `from_chunk` 大于当前可用片段数，返回 HTTP 416；等于当前片段数时会等待下一段或任务结束。普通任务不支持流式读取，返回 HTTP 409。升级前的分句流式任务仍可重放，其 `stream_mode` 为 `sentence`。

Python 流式读取示例（在 `models/qwen3-tts` 目录执行）：

```powershell
.\.venv-stream\Scripts\python.exe examples\stream_client.py '第一句话。第二句话。' --speaker Serena
```

该示例展示如何接收和解码片段；客户端可将 PCM 送入自己的播放器。[试听页面](http://127.0.0.1:8008/preview)提供自动播放和耗时显示。

## 查询、下载与删除

`GET /tts/tasks?status=completed&limit=20&offset=0` 返回 `{ "total", "limit", "offset", "items" }`。`status` 可省略，或为 `queued`、`processing`、`completed`、`failed`、`cancelled`；`limit` 为 1–100，默认 20；`offset` 为非负整数，默认 0。任务按创建顺序倒序返回。

`GET /tts/tasks/{task_id}` 返回原文、语言、音色、状态、错误、音频路径、时长和创建/更新时间。时间字符串为 UTC。`queued` 是等待中，`processing` 是生成中，`completed` 是成功，`failed` 是失败，`cancelled` 是被打断；`cancel_requested=true` 表示已收到打断请求，旧任务仍可能正在停止。成功时 `audio_url` 可用于下载 WAV，失败或被打断时 `error` 说明原因。响应的 `file_path` 是服务所在机器的绝对路径，不适用于其他机器直接读取。

`GET /tts/tasks/{task_id}/audio` 对完成的任务返回 `audio/wav`；任务未完成返回 HTTP 409，不存在或音频文件缺失返回 HTTP 404。

`DELETE /tts/tasks/{task_id}` 删除任务记录、WAV 和流式片段，成功返回：

```json
{"task_id":"0123456789abcdef0123456789abcdef","status":"deleted"}
```

排队任务可直接删除并取消；正在生成的任务返回 HTTP 409，需等待结束。任务不存在返回 404。文件已缺失时仍可删除记录；文件删除失败返回 500 并保留任务记录。删除操作不可撤销。

## 错误处理

常见 HTTP 状态：`202` 已接受任务、`404` 任务或文件不存在、`409` 任务状态不允许该操作、`416` 流式片段序号超出当前范围、`422` 请求字段不合法、`503` 模型加载或运行失败。普通错误响应通常包含 `detail`；`422` 的 `detail` 是校验错误列表。流式连接建立后的错误通过 `error` 事件传递。
