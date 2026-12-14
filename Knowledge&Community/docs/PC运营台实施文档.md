# PC 运营台实施记录

**2026-12-14** · 代码在 `web/pc/`，本机服务 `scripts/serve-pc.mjs`，单测 `tests/pc/`。设计稿在 `design-preview/pc/`（示例数据，仅作对照）。

## 运行

```powershell
node scripts/serve-pc.mjs
```

打开 http://127.0.0.1:4178/ 。默认转发到 `http://127.0.0.1:18761`（`DATA_PLATFORM_URL` 可改）。未设 `PC_API_TOKEN` 时不带 Authorization，由中台本机免登录开发模式决定身份；设了则由服务端加 Bearer，浏览器始终拿不到令牌。

## 接了哪些接口

| 页面 | 读 | 写（执行前弹确认框） |
| --- | --- | --- |
| 采集总览 | `/v1/sources?include_latest=true`、`/v1/collectors/{platform}/settings`、`/v1/collection-failures?unresolved_only=true`、近 24 小时 `/v1/collection-jobs`、`/v1/monitoring` | 平台开关 `PUT /v1/collectors/{platform}/settings`；按原因批量重试 `POST .../retry` |
| 来源管理 | 同上，另加 `/v1/sources/{id}/collection-schedule`、`/v1/sources/{id}/collection-jobs`、任务详情 | 定时采集与频率 `PUT .../collection-schedule`（含批量）；立即采集 `POST .../collection-jobs`；重试 |
| 任务记录 | `/v1/collection-jobs` 游标分页、任务详情 `attempt_history` | 重试失败任务 |
| 内容统计 | `/v1/contents` 分页（最多 30 页）、近 7/14 天任务、全部失败尝试、`/v1/monitoring` | 无 |
| 阅读 | `/v1/contents`（平台、搜索、游标）、`/v2/contents/{id}` 与媒体 | 无 |

`serve-pc.mjs` 只放行上表路径，逐个检查查询参数；不转发 DeepSeek、Agent 工具和任意外链；写操作要求同源 `Origin` 与 JSON；只接受本机连接和本机 Host。

## 本机采集程序

中台只负责排队，任务要由本机的 `Data_Platform/scripts/run_collectors.py` 领取后才会真正采集。`scripts/pc-workers.mjs` 让运营台服务替你管理它：

- 「一键采集」提交任务后，自动为对应平台启动采集程序（每个平台一个进程，`--platform` 区分，不同平台可同时跑；同一平台一次一个任务由中台保证）。
- 公众号启动前检查电脑微信 `Weixin.exe`，没开就按注册表 `HKCU\Software\Tencent\Weixin\InstallPath` 打开。登录要在手机上确认，这里不代劳。原版采集器（`weixinmp_v1`）会调出微信窗口。
- 原版采集器按「公众号」分类搜索，但它点分类用的是 UIA Invoke，在当前微信版本上点了没反应，搜索落在「全部」里，只有名称完全一致的号能找到，其余报「没找到这个公众号」。临时办法：在微信「搜一搜」里手动点一次「公众号」分类，之后不关搜一搜、不重启微信就一直有效。根治要改采集器，属于中台。
- 公众号用原版采集器的鼠标模式：运营台启动公众号采集程序时设置 `DP_WEIXINMP_INPUT=mouse`，中台 `run_collectors.py` 据此不加 `--no-mouse`，采集器把微信切到前台、用真实鼠标点。原因是不抢鼠标模式在当前微信（4.2.1.52）上点不动「公众号」分类，主页「文章」标签和「更多」按钮在后台不排版、没有坐标，会报「微信控件不在可见区域」。代价是采集期间鼠标被占用。曾试过每次尝试后关掉微信内置浏览器窗口，没有改善，已撤回。
- 采集程序意外退出会按 5 秒起、最长 60 秒的间隔重启；3 分钟内退出 5 次就停下，总览显示「反复退出」和最后一行输出。
- 总览下方「本机采集程序」每 5 秒刷新：运行状态、本次成功/失败数、最后一行日志，可手动启动或停止。停止会中断正在采的那一个，中台约 15 分钟后按租约过期自动重试。
- 其他终端手动启动的采集程序会识别为「在其他终端运行」，不会重复启动。
- 运营台服务退出时，结束它启动的采集程序。需要定时采集长期生效，就保持运营台服务开着，或另外常驻运行采集程序。

接口 `GET /pc/workers`、`POST /pc/workers/{platform}/{start|stop}`，只在本机服务里，不经过中台；写请求同样要求同源 `Origin` 与 JSON，平台名走白名单，只执行固定命令。中台目录默认同仓 `../Data_Platform`，可用 `DATA_PLATFORM_DIR` 改。X 和小红书的会话变量（`DP_X_COOKIE`、`DP_XHS_COOKIE`）从启动运营台服务的环境继承。

## 暂不开放

- **我的划线、广场、转发、见解**：需要知识社区后端与统一登录，按 `Data_Platform/docs/021-统一登录与知识社区方案.md` 实施后再接。页面只显示说明，不在浏览器本地保存。
- **Tang-Bot**：只有入口和对话外壳，可带入文章；发送不调用任何模型。由智能体平台单独开发后接入。
- **财联社、金十数据**：在 `web/pc/model.mjs` 的 `PLATFORMS` 里登记为待接入，用字标占位，官方图标到位后替换。

## 验证

`node --test tests/pc/`：白名单、令牌注入、同源写入、Host 校验、静态文件范围，以及来源状态、失败合并、采集带、统计口径。联调时只点了确认框的「取消」，没有触发真实写入；截图含真实内容，放在不提交的 `.local/pc-live/`。
