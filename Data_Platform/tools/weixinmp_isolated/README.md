# 公众号采集第三版 · 独立桌面实验程序

对应 [016 任务恢复](../../docs/016-任务恢复.md#公众号独立桌面实验版)。Windows x64，目标客户端为微信 4.2.1.52。第三版单独运行，不改动原版、后台版、中台路由、定时任务或数据库。EXE 已打包依赖，源码复用原有的本机主页解析、原文校验和 UI Automation 控件操作。没有 RSS、合集或第三方数据 API。

## 保留当前微信在线时

在 Data_Platform 目录打开 PowerShell。以下两条命令都不会启动微信或向现有微信发送操作。

```powershell
$tool = '.\tools\weixinmp_isolated\WeixinMp-Isolated.exe'
& $tool status
& $tool probe '创业邦'
```

- `status` 只报告本会话的微信进程数、工作桌面是否有微信窗口、可见窗口数。最小化的窗口也计入可见数。
- `probe` 在独立的非输入桌面创建临时测试窗，通过 UI Automation 填写账号、提交、打开同名测试卡片。只读匹配本机微信已有的 6 小时内的主页索引，读取头条并核验微信公开原文。对于微信将短文全文写入卡片的情况，沿用原有短文校验规则，来源见 `bodySource`。指定 `--account-id` 可核对已知公众号原始 ID。
- `probe` 始终输出 `liveSearch=false`，结果在 `snapshot` 下，时效标记为 `snapshot_only`。没有主页记录就失败。它不能检验微信真实搜索结果，也不能证明文章在测试时仍为最新。
- 调试源码可在同一目录用 `uv run --python 3.12 tools/weixinmp_isolated/weixinmp_v3.py status`，依赖声明在脚本开头。

## 独立微信的待验流程

只适用于可以单独运行微信的 Windows 会话。微信已在工作桌面运行时，`search` 和 `latest` 在搜索前返回 `existing_client`。启动前还会检查本会话有无残留微信进程。程序不会迁移、关闭或重启现有微信，也不会切到独立桌面或退回前台执行。

- `search 公众号全名` 在独立桌面中查找搜一搜，必要时向已校验的微信主窗口定向发送导航消息。用 ValuePattern 写入关键词，回读一致后才用 InvokePattern 提交。校验搜索页查询词，按公众号全名唯一匹配。`--subject` 可追加认证主体关键词。
- `latest 公众号全名` 接着打开同名账号，核对主页名和账号 ID。可用 `--account-id` 指定预期 ID。要求本次点击后有新的本地写入，主页的服务端时间也须前进且与点击时刻相符。按发布时间选取头条，再核验公开原文的作者、ID、时间、链接、标题或短文原文。通过才返回 `liveSearch=true` 和 `freshness=profile_refreshed`。
- 默认只使用已在专用桌面运行的客户端。显式传入 `--start` 和已安装的 `Weixin.exe` 绝对路径，才允许在本会话没有任何微信进程时启动客户端。启动前核验腾讯签名、产品和版本。微信需要能够自行完成登录。若需扫码或手机确认，程序不会代点登录、切换到该桌面或主动关闭新进程。独立桌面上的微信可能保留在该会话中，建议在可独立管理的测试会话里验证。
- 真实微信的首次登录、搜索页加载、点击账号、主页刷新及对工作桌面的影响仍待实机验收。当前不要作为中台生产采集器使用。

仅在独立测试会话中，从 Data_Platform 目录执行以下 PowerShell 示例。先将环境变量 `WEIXIN_EXE` 设为本机微信绝对路径。

```powershell
$tool = '.\tools\weixinmp_isolated\WeixinMp-Isolated.exe'
& $tool search '创业邦' --start $env:WEIXIN_EXE
if ($LASTEXITCODE -eq 0) { & $tool latest '创业邦' }
```

## 输出与监测

成功时标准输出为一个 UTF-8 JSON 对象。失败时没有文章输出，进程以非零状态退出。标准错误的 `WEIXINMP_MONITOR` 行记录阶段、错误码、耗时、采样数、最小化窗口数和变化计数，不写窗口标题、鼠标坐标或文章内容。不要将标准输出直接写入公共日志。

在调用者的工作桌面，主线程用 WinEvent 监听顶层窗口显示和前台切换，同时采样输入桌面、物理光标位置和微信可见窗口状态。检测到微信或测试窗口在工作桌面出现、取得前台、微信窗口状态变化、输入桌面切换或监测失效，会停止本次任务。监测是观测和中止机制，不能保证拦截操作系统的每一次短暂变化。

| 字段或错误 | 含义 |
| --- | --- |
| `samples=0` | 只查询状态或在预检时退出，没有执行采集监测 |
| `client_popups` / `wechat_foreground` | 工作桌面出现新的微信或测试窗口，或这类窗口取得前台 |
| `foreground_changes` / `foreground_events` | 所有应用的前台变化采样及事件，两者不能相加 |
| `pointer_changes` | 相邻采样的物理光标位置不同，无法判断由哪个进程或用户引起 |
| `window_changes` / `desktop_changes` | 微信可见窗口或最小化状态变化，或输入桌面改变 |
| `existing_client` / `isolated_client_not_started` | 已有其他微信实例，或专用桌面没有微信且未请求启动 |
| `weixinmp_profile_not_rendered` / `weixinmp_profile_not_refreshed` | 缺少同名主页，或本次没有可信刷新证据 |
| `weixinmp_profile_identity_mismatch` / `weixinmp_article_identity_mismatch` | 主页身份或原文校验不一致 |
| `monitor_failed` / `cross_desktop_target` | 无法监测或目标窗口不属于指定桌面 |

## 构建和检查

需要 Windows x64、uv、Python 3.12 和项目内的原采集器源码。以下命令从 Data_Platform 目录运行，构建产物写到 `.local`，不覆盖任何已发布的程序。

```powershell
$src = 'tools/WeixinMp-Python-Collector-Verify-Windows-x64/WeixinMp-Windows-x64'
$out = '.local/wx-v3-build'
uv run --no-project --python 3.12 --with pyinstaller==6.22.3 --with pythonnet==3.2.1 --with comtypes==1.5.0 --with cramjam==2.15.0 --with pywin32==312 python -m PyInstaller --noconfirm --onefile --noupx --paths $src --collect-submodules comtypes.client --hidden-import comtypes.gen --name WeixinMp-Isolated --specpath $out --distpath "$out/dist" --workpath "$out/work" tools/weixinmp_isolated/weixinmp_v3.py
& "$out/dist/WeixinMp-Isolated.exe" status
uv run --no-project --python 3.12 --with pywin32==312 --with comtypes==1.5.0 --with cramjam==2.15.0 python -m unittest tests.check_weixinmp_isolated
```
