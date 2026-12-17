# 本地 Qwen3-TTS 服务

使用 Qwen3-TTS 0.6B CustomVoice 将文本生成 WAV 文件。服务仅监听本机 `127.0.0.1:8008`，模型加载一次，任务按顺序执行。推理后端为 `faster-qwen3-tts`，使用 `.venv-stream` 独立环境，模型权重仍为本地原有文件。

[实时摘要朗读](API接口手册.md#实时朗读)使用 `POST /tts/live`，在同一 GPU 工作线程中流式返回 PCM，不保存文本或音频。已有的普通任务及 WAV 下载接口保持不变。

## 首次安装

本地环境需要 Windows、NVIDIA CUDA 显卡和 `uv`。在仓库根目录的 PowerShell 中执行：

```powershell
cd models\qwen3-tts
uv venv --python 3.12 .venv-stream
uv pip install --python .venv-stream\Scripts\python.exe torch==2.11.0+cu128 torchaudio==2.11.0+cu128 --index-url https://download.pytorch.org/whl/cu128
uv pip install --python .venv-stream\Scripts\python.exe -r requirements-stream.lock.txt
uvx --from modelscope modelscope download --model Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice --local_dir .\model\Qwen3-TTS-12Hz-0.6B-CustomVoice
```

下载目录须包含模型文件及 `speech_tokenizer` 子目录；也可以将现有模型目录的绝对路径配置在环境变量 `QWEN_TTS_MODEL` 中。权重、虚拟环境和生成文件不在 Git 仓库内。已验证的依赖组合固定在 `requirements-stream.lock.txt`，其中的 `transformers` 版本不要随意升级。

## 启动

在 `models\qwen3-tts` 目录执行：

```powershell
.\start.ps1
```

打开 http://127.0.0.1:8008/docs 查看和调用接口。首次启动需要加载模型；`GET /health` 返回 `ready` 表示可以推理。服务不会自动随 Windows 启动；重启电脑后请重新执行启动命令。如果服务已经在运行，不要再次启动。

接口字段、音色、流式事件、断线续读和资源管理见 [Qwen3-TTS 本地服务接口手册](API接口手册.md)。

需要通过网页试听流式生成时，打开 http://127.0.0.1:8008/preview ，输入文字、选择音色并点击“开始生成”；音频到达后自动播放。页面显示从点击到浏览器开始播放的时间和总生成时间，生成的音频仍会保存在本机任务中。

## 调用

```powershell
$body = @{ text = '今天的财经新闻播报开始。'; language = 'Chinese'; speaker = 'Serena' } | ConvertTo-Json
$task = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8008/tts/tasks -ContentType 'application/json; charset=utf-8' -Body ([System.Text.Encoding]::UTF8.GetBytes($body))
Invoke-RestMethod "http://127.0.0.1:8008/tts/tasks/$($task.task_id)"
```

状态为 `completed` 后，`file_path` 是本机 WAV 路径；也可下载 `audio_url`。任务与结果保存在 `data/` 和 `output/`。运行中的任务在异常重启后标记失败，排队任务会继续处理。

两个创建任务接口均支持可选字段 `interrupt_current`，默认 `false`（排队）；设为 `true` 时请求打断当前生成并优先处理新任务。被打断任务的状态为 `cancelled`，已输出的流式片段会保留，直到删除任务。服务端停止后，客户端仍需自行停止已经缓存的音频。[请求示例和完整说明](API接口手册.md#打断当前任务并切换音色)

## 流式生成

1. 调用 `POST /tts/stream`，请求体与 `POST /tts/tasks` 相同，立即返回 `task_id`、`status`、`stream_url` 和 `stream_mode: "model"`。
2. 使用 `GET {stream_url}` 接收 `application/x-ndjson` 数据：每行是一个独立 JSON 对象。先收到 `start`，然后按序收到零个或多个 `audio`，最后收到 `completed` 或 `error`。
3. `audio` 事件包括从 0 开始的 `sequence`、`sample_rate`、`channels`、`encoding` 和 `audio_base64`。解码后为单声道 16 位小端有符号 PCM；片段直接按序拼接即可，不能当成单独的 WAV 文件。各段之间已包含停顿。
4. `completed.audio_url` 指向服务保存的完整 WAV，可继续用原有查询、下载和删除接口管理。分段也保存在本机，删除任务时一同删除。

断线不会取消生成；记录最后收到的 `sequence`，使用 `GET {stream_url}?from_chunk=下一序号` 重连。已完成的流式任务也可以重放；如果请求的序号超过当前分段数，返回 HTTP 416。普通任务未保存流式分段，其流接口返回 409。任务失败或被删除时通过 `error` 事件通知；HTTP 200 仅表示流已建立，必须读到 `completed` 才表示生成成功。连接意外断开而没有终止事件时，应查询任务状态并重连。升级前已经完成的分句流式任务仍可重放，`stream_mode` 为 `sentence`，新流式任务为 `model`。

```powershell
# 打印流式任务 ID 和收到的每段 PCM 信息
.\.venv-stream\Scripts\python.exe examples\stream_client.py '第一句话。第二句话。' --speaker Serena
```

服务在模型生成语音编码的过程中逐步解码和发送 PCM；客户端需要自行播放 PCM。很长的文本仍会按最多约 100 个字符分段，以限制模型上下文，每一段内部仍是模型级流式生成。首段延迟和能否连续播放受模型预热、排队和显卡性能影响。

## 管理音频

`POST /tts/tasks` 提交后立即返回 `task_id`，可用该 ID 查询、下载或删除：

| 接口 | 用途 |
| --- | --- |
| `GET /tts/tasks?limit=20&offset=0` | 分页列出任务和音频信息；可选 `status=completed` 等状态筛选 |
| `GET /tts/tasks/{task_id}` | 查询单个任务，包括原文、音色、状态、文件路径和下载地址 |
| `GET /tts/tasks/{task_id}/audio` | 下载生成完成的 WAV |
| `POST /tts/stream` / `GET /tts/tasks/{task_id}/stream` | 创建流式任务 / 接收或重放 PCM 分段 |
| `DELETE /tts/tasks/{task_id}` | 删除任务及其本地音频；成功返回 ID 和 `deleted` 状态 |

删除排队任务会取消它；正在生成的任务返回 HTTP 409，需要等生成结束或被打断后再删除。不存在的 ID 返回 HTTP 404。文件已不存在时仍可删除对应记录；如果删除文件失败，接口返回错误并保留记录。

```powershell
# 查看最近 20 条生成完成的记录
Invoke-RestMethod 'http://127.0.0.1:8008/tts/tasks?status=completed&limit=20&offset=0'

# 使用提交任务时返回的 ID 删除记录和音频
Invoke-RestMethod -Method Delete "http://127.0.0.1:8008/tts/tasks/$($task.task_id)"
```

任务时间字段是 UTC 时间。服务不自动删除任务和音频；使用删除接口管理时会同时删除两者。

常用中文音色：`Serena`、`Vivian`、`Uncle_Fu`、`Dylan`、`Eric`。每次提交最多 20000 字符；长文本按标点切分并拼接，音色和停顿效果需试听。0.6B 版本不支持通过 `instruct` 指定情绪。

服务依赖单进程：不要增加 Uvicorn workers，也不要同时启动多个服务实例。模型和输出目录默认不提交到 Git。模型使用 BF16 精度；模型、CUDA 环境或显存有问题时，请查看 `/health` 和启动窗口日志。发生 GPU 设备断言后必须重启服务。`requirements-stream.lock.txt` 记录当前服务的包版本；旧的 `.venv` 和 `requirements.lock.txt` 保留供排查使用。
