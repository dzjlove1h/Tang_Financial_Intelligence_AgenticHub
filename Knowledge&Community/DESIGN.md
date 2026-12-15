---
name: 领宽科技 · 信息广场（移动端）
description: 暖纸与石墨两套主题的研究阅读流：信息广场、阅读页、企业广场与「我的」共用一张纸。
colors:
  paper: "#fbf9f5"
  raised: "#fffdf9"
  sunk: "#f3eee6"
  ink: "#26221e"
  body: "#3f3a34"
  muted: "#726b63"
  faint: "#a39b91"
  line: "#e6e0d6"
  line-strong: "#d6cec2"
  brick: "#873c29"
  brick-ink: "#ffffff"
  brick-soft: "#f4e6df"
  seal-red: "#a73538"
  ai-violet: "#6b4fa0"
  ai-violet-soft: "#efe9f7"
  ok-green: "#3d7a4f"
  warn-amber: "#a2611b"
  danger: "#b2372e"
  danger-soft: "#f8e4e1"
  player: "#2f2729"
  player-ink: "#fbf6f1"
  player-muted: "#cdbfbb"
  desk: "#e9e4dc"
  hl-yellow: "#ce9410"
  hl-green: "#24865c"
  hl-blue: "#3778be"
  hl-pink: "#c85178"
  graphite-paper: "#191b1c"
  graphite-raised: "#222526"
  graphite-sunk: "#232627"
  graphite-ink: "#eceeea"
  graphite-body: "#d4d7d3"
  graphite-muted: "#9da2a1"
  graphite-faint: "#757b7b"
  graphite-line: "#2f3334"
  graphite-line-strong: "#3d4243"
  graphite-accent: "#e7d3c9"
  graphite-accent-ink: "#231d1b"
  graphite-accent-soft: "#33302f"
  graphite-mark: "#e1e5e6"
  graphite-desk: "#0f1112"
typography:
  article-title:
    fontFamily: "\"Songti SC\", \"Noto Serif CJK SC\", \"Source Han Serif SC\", SimSun, serif"
    fontSize: "clamp(22px, 6.2vw, 26px)"
    fontWeight: 700
    lineHeight: 1.42
    letterSpacing: "0.01em"
  item-title:
    fontFamily: "\"Songti SC\", \"Noto Serif CJK SC\", \"Source Han Serif SC\", SimSun, serif"
    fontSize: "17px"
    fontWeight: 650
    lineHeight: 1.46
  cite-title:
    fontFamily: "\"Songti SC\", \"Noto Serif CJK SC\", \"Source Han Serif SC\", SimSun, serif"
    fontSize: "14.5px"
    fontWeight: 650
    lineHeight: 1.45
  quote:
    fontFamily: "\"Songti SC\", \"Noto Serif CJK SC\", \"Source Han Serif SC\", SimSun, serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.72
  reading:
    fontFamily: "-apple-system, BlinkMacSystemFont, \"PingFang SC\", \"Microsoft YaHei\", sans-serif"
    fontSize: "17px"
    fontWeight: 400
    lineHeight: 1.86
    letterSpacing: "0.015em"
  body:
    fontFamily: "-apple-system, BlinkMacSystemFont, \"PingFang SC\", \"Microsoft YaHei\", sans-serif"
    fontSize: "15px"
    fontWeight: 400
    lineHeight: 1.66
  ui-title:
    fontFamily: "-apple-system, BlinkMacSystemFont, \"PingFang SC\", \"Microsoft YaHei\", sans-serif"
    fontSize: "16px"
    fontWeight: 650
    lineHeight: 1.55
  label:
    fontFamily: "-apple-system, BlinkMacSystemFont, \"PingFang SC\", \"Microsoft YaHei\", sans-serif"
    fontSize: "13px"
    fontWeight: 400
    lineHeight: "20px"
  meta:
    fontFamily: "-apple-system, BlinkMacSystemFont, \"PingFang SC\", \"Microsoft YaHei\", sans-serif"
    fontSize: "12px"
    fontWeight: 400
    lineHeight: 1.5
    fontFeature: "\"tnum\" 1"
rounded:
  hair: "2px"
  xs: "4px"
  sm: "6px"
  md: "10px"
  field: "12px"
  lg: "14px"
  bar: "16px"
  sheet: "20px"
  pill: "22px"
spacing:
  gutter: "clamp(16px, 4.6vw, 22px)"
  gutter-wide: "40px"
  frame: "480px"
  frame-wide: "720px"
  masthead: "50px"
  bar: "48px"
  strip: "44px"
  dock: "54px"
  touch: "44px"
  row: "52px"
components:
  button-primary:
    backgroundColor: "{colors.brick}"
    textColor: "{colors.brick-ink}"
    rounded: "{rounded.pill}"
    padding: "0 18px"
    height: "44px"
  button-secondary:
    backgroundColor: "{colors.sunk}"
    textColor: "{colors.ink}"
    rounded: "{rounded.pill}"
    padding: "0 18px"
    height: "44px"
  button-small:
    rounded: "{rounded.pill}"
    padding: "0 13px"
    height: "34px"
  button-danger:
    backgroundColor: "{colors.danger}"
    textColor: "{colors.brick-ink}"
    rounded: "{rounded.pill}"
    height: "44px"
  fab-write:
    backgroundColor: "{colors.brick}"
    textColor: "{colors.brick-ink}"
    rounded: "{rounded.pill}"
    padding: "0 18px 0 14px"
    height: "44px"
  chip:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.body}"
    rounded: "{rounded.bar}"
    padding: "0 12px"
    height: "32px"
  chip-selected:
    backgroundColor: "{colors.brick-soft}"
    textColor: "{colors.brick}"
  group-tag:
    backgroundColor: "{colors.brick-soft}"
    textColor: "{colors.brick}"
    rounded: "6px"
    padding: "0 6px"
  cite-block:
    backgroundColor: "{colors.sunk}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "9px 12px 10px"
  input:
    backgroundColor: "{colors.raised}"
    textColor: "{colors.ink}"
    rounded: "{rounded.field}"
    padding: "0 14px"
    height: "46px"
  banner:
    backgroundColor: "{colors.sunk}"
    textColor: "{colors.body}"
    rounded: "{rounded.md}"
    padding: "10px 12px"
  unread-count:
    backgroundColor: "{colors.seal-red}"
    textColor: "{colors.brick-ink}"
    rounded: "9px"
    padding: "0 4px"
    height: "17px"
  dock:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.muted}"
    height: "54px"
  bottom-sheet:
    backgroundColor: "{colors.paper}"
    textColor: "{colors.ink}"
    rounded: "{rounded.sheet}"
---

# Design System: 领宽科技 · 信息广场（移动端）

> **状态：第一阶段设计预览，等待用户确认。** 本文件记录的是 `design-preview/mobile-community/` 里已经搭出来的系统：`base.css` 是正式样式 `web/mobile/app.css` 的只读快照，`design.css` 是企业广场、我的、身份页和阅读页整合新增的组件层。`web/mobile/` 下的正式页面**尚未改动**。
>
> - **U-01（提议的正式版改动，尚未上线）：** 浅色 `--muted` 由正式版的 `#7a736b`（纸面 4.45:1，不达 AA）调到 `#726b63`（纸面 4.99:1，下沉纸 4.55:1）；时间、计数、阅读信息等文字（`.byline time`、`.item-meta`、`.read-facts`、`.note-meta`、`.me-row em`、`.sum-foot`、列表末尾的 `.end`、AI 摘要步骤 `.steps`）从 `--faint` 改为 `--muted`，AI 摘要已完成的步骤用 `--body`。暗灰主题 `--muted` 已达标，不变。frontmatter 里的 `muted` 记的是提议值。
> - **仅限预览的标注，正式页面不得上线：** 「示例数据」标签 `.demo-tag`（警示色细框小字）和接口缺口标注 `.gap-tag`（虚线框小字）。

## Overview

**Creative North Star: "同一张研究纸"**

企业广场、阅读页和「我的」不是三个产品，而是信息广场那张暖纸的延续：同事的观点、被引的原文、自己的划线和笔记都排在同一张纸上，用细线分段，用下沉纸托起引用，用砖红标出此刻该看、该按的那一处。它首先是研究阅读流，其次才是讨论区：热门以三行宋体短句做成索引，最新观点按日排开，讨论数和作者在旁边，而不是让头像和点赞数占主角。

深色是石墨，不是反色的暖纸：同名令牌换成一组冷灰，砖红退为浅肉色 `#e7d3c9`，标题字体从宋体换回系统黑体，保证屏幕发光时笔画不发虚。两套主题共用一份组件代码，组件只引用令牌。

明确拒绝：卡片墙、无意义渐变、巨型标题、大面积留白、后台模板感，以及朋友圈 / 微博 / 小红书式的社交流（大头像卡片、点赞优先、无限嵌套评论）。

**Key Characteristics:**
- 暖纸三层：纸面 / 浮起 / 下沉，靠底色深浅分层，几乎不用阴影。
- 细线分隔代替卡片；列表分隔线从左边距起画，不通栏。
- 宋体只给内容标题与引文，界面一律系统黑体。
- 砖红稀缺：选中、主操作、热门序号、链接；印章红只给未读。
- 单手优先：触控区不小于 44px，主操作悬浮在底栏之上。

## Colors

暖纸、墨、砖红三色撑起全部界面，AI 紫与四色划线是仅有的旁支，状态色只在真正表达状态时出现。

### Primary
- **砖红 Brick**（#873c29，令牌 `--accent`）：主按钮、「写观点」悬浮钮、选中的频道下划线与筛选、热门序号、文本链接、话题、群组标签文字、输入框聚焦边。深色主题为浅肉色 #e7d3c9，配深字 #231d1b。
- **砖红浅底 Brick Soft**（#f4e6df，`--accent-soft`）：群组标签、角色标签、选中 chip、新观点闪现底色、热门序号圆底。
- **印章红 Seal Red**（#a73538，`--mark`）：品牌帆形标识，以及未读数、未读圆点（`.count`、`.pill-n`、`.dot-u`）。深色为 #e1e5e6。

### Secondary
- **AI 紫 AI Violet**（#6b4fa0，`--ai`；浅底 #efe9f7）：只用于 AI 摘要入口、摘要徽标、生成中状态与摘要要点圆点。
- **划线四色**（`--hl-yellow` #ce9410 / `--hl-green` #24865c / `--hl-blue` #3778be / `--hl-pink` #c85178）：只用于正文划线、选色色板和划线列表里的内联高亮，经 `.c-*` 设置 `--c` 后以 26%（深色 34%）混入透明使用。

### Neutral
- **暖纸 Paper**（#fbf9f5）：页面与抽屉底色。**浮起 Raised**（#fffdf9）：输入框、浮动操作条、选中菜单。**下沉 Sunk**（#f3eee6）：引用块、提示条、搜索框、按压态、分区粗分隔。
- **墨 Ink**（#26221e）：标题与强调文字。**正文 Body**（#3f3a34）：长文与观点正文。**辅助 Muted**（#726b63，U-01 提议值；正式版为 #7a736b）：作者行、时间、计数、说明文字。**淡 Faint**（#a39b91）：分隔点、箭头、禁用态，不承载需要阅读的文字。
- **细线 Line**（#e6e0d6）与**粗线 Line Strong**（#d6cec2）：分隔线与描边按钮、输入框边。
- **桌面 Desk**（#e9e4dc，深色 #0f1112）：宽屏时版心外的底色。
- **状态**：成功 #3d7a4f、警示 #a2611b、危险 #b2372e（浅底 #f8e4e1），只在提示条、状态文字和危险操作里出现。
- **播放器**：#2f2729 底、#fbf6f1 字、#cdbfbb 辅助，迷你播放条与播放抽屉专用。

### Named Rules
**The 砖红稀缺 Rule.** 一屏之内砖红只落在「选中、主操作、序号、链接」上；未读一律用印章红 `--mark`，两种红不互换。

**The 淡色不载字 Rule.** `--faint` 只给分隔点、箭头、禁用态；任何需要读的时间、计数、说明都用 `--muted`（U-01）。

**The 同名换值 Rule.** 深色主题只换令牌值、不换组件；新组件不得写只在浅色成立的字面色，确需字面色时同时给出 `[data-theme="dark"]` 值。

## Typography

**Display / 内容标题：** 宋体栈 `"Songti SC","Noto Serif CJK SC","Source Han Serif SC",SimSun,serif`（令牌 `--serif`，经 `--title-face` 使用）。像纸本研报的标题，只出现在文章标题、信息流标题、热门短句、被引文章标题和头像字。深色主题下 `--title-face` 切为黑体，标题字重相应降一档（650→600，700→650）。

**Body / 界面：** 系统黑体栈 `-apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif`（`--sans`），正文、按钮、标签、导航全部用它。

**引文：** 引用原文片段（`.cite-quote`、`.cmt-quote`、划线列表 `q`）固定用 `--serif` 常规字重，加中文引号，不随深色切换。

**数字：** 时间、计数、序号一律 `font-variant-numeric: tabular-nums`；验证码与播放时钟用等宽栈 `ui-monospace, "SF Mono", Consolas, monospace`。

### Hierarchy
- **Article Title**（700，clamp(22px, 6.2vw, 26px)，1.42，0.01em）：阅读页文章标题；超长标题降到 19px / 1.55。
- **Item Title**（650，17px，1.46）：信息流标题、继续阅读标题，最多三行截断。
- **Rank / Cite Title**（650，15.5px / 14.5px，1.45）：热门短句（两行截断）与引用块里的文章标题。
- **UI Title**（650，16px）：子页顶栏标题、范围按钮、抽屉标题。
- **Reading**（400，`--reading` 17px，1.86，0.015em，两端对齐）：长文正文；读者可切 15.5 / 17 / 19px。观点详情正文同用 `--reading`，行高 1.8。
- **Body**（400，15px，1.62–1.66）：观点正文（列表中三行截断）、评论正文、列表行。
- **Label**（400，13px，20px 行高）：作者行；作者名 550–600 墨色，其余 `--muted`。
- **Meta**（400，12–12.5px，等宽数字）：时间、计数、分区副标题、提示。
- **Section Head**（650，13px）：分区标题 `.sec-h`、热门标题 `.hot-h`，后跟 12px muted 副注。

**The 宋体只给内容 Rule.** 宋体只出现在「别人写的内容」的标题与引文上；按钮、导航、表单、标签永远用黑体。

## Layout

单栏手机版心：`--frame` 480px，居中，两侧边距 `--gutter` clamp(16px, 4.6vw, 22px)，并与安全区取大（`--left` / `--right`）。≥900px 时版心放宽到 720px、边距 40px，信息流缩略图 112→150px；≤359px 时频道、标题和缩略图各收一档。

垂直骨架固定：品牌刊头 50px（随内容滚走）→ 吸顶条 44px（频道栏、范围栏或子页签）→ 内容 → 底栏 `--dock` 54px + 底部安全区。子页顶栏 `--bar` 48px。吸顶条在刘海机型上用同色投影补满安全区。

节奏：列表条目上下 12–14px；分区标题上 18px、下 4px；分区之间用 8px 下沉色粗线（`.sec-h.rule`）；表单字段间距 16px；列表行最小高 52px，设备 64px，成员 60px。所有可点目标不小于 44px，视觉较小的链接、chip、关闭钮用 `::after` 把命中区扩到约 44px。

悬浮层叠：吸顶条 z 4–5 → 「写观点」7 → 底栏 8 → 迷你播放条 / 选中菜单 9 → 提示 20。阅读页与无底栏页（`.app.reading`、`.app.no-dock`）隐藏底栏，悬浮钮随之下移。

## Elevation & Depth

整体是平的，靠纸面三层（paper / raised / sunk）和 1px 细线分层；阴影只给真正浮在内容之上的东西。

**Shadow Vocabulary:**
- `--shadow` 浅色 `0 6px 24px #2a1f1a1f, 0 1px 3px #2a1f1a14`；深色 `0 6px 24px #0008, 0 0 0 1px #ffffff10`：浮动操作条、「写观点」、新观点提示胶囊、选中菜单、字号弹层、迷你播放条、底部抽屉。
- `0 1px 3px #0000001a`：分段控件的选中段。
- `0 0 0 1px var(--line)`：版心外缘。
- `0 0 0 2px var(--paper)`：未读数徽标的纸色描边，让它从图标上「切」出来。
- `0 0 0 3px color-mix(in srgb, var(--accent) 18%, transparent)`：输入框聚焦光圈。

吸顶条、底栏和评论输入条用 92–95% 纸色加 `blur(14px)` 毛玻璃，下沿或上沿配 1px 细线，不加阴影。

**The 只有浮层才有影 Rule.** 列表、引用块、提示条、表单一律无阴影；出现阴影即表示它浮在内容之上且可被收起。

## Shapes

圆角按用途分档（实际构建）：2px 文字标记与划线；4px 平台标识、示例标签；6px 群组 / 角色标签、缩略图与正文图；10px 引用块、提示条、搜索框、分段控件、观点配图；12px 输入框、AI 入口、验证码框；14px 弹层与预览框；16px chip、选中菜单、迷你播放条；20px 抽屉顶角、评论输入框、互动按钮按压底；22px 按钮与「写观点」胶囊；头像、图标按钮、计数点为正圆。

形状语言：细线分隔从左边距起画（`left: var(--left)`），带图标或头像的行从图标后起画；划线列表内用虚线 `1px dashed var(--line)` 区分同一篇的多条划线。引用一律是整块下沉纸底色，不用侧边竖条（长文里原作者的 `blockquote` 例外，保留 3px 左边线）。

## Components

### Buttons
沉稳的胶囊。高 44px（小号 34px），圆角 22px，左右 18px（小号 13px），15px / 600。
- **主按钮** `.btn.primary`：砖红底、白字。**次按钮** `.btn` / `.btn.quiet`：下沉纸底、墨字。**描边** `.btn.ghost`：透明底、1px `--line-strong`。**危险** `.btn.danger`：危险红底。**AI** `.btn.ai`：紫底。
- 状态：禁用透明度 .4；忙碌 `aria-busy` 透明度 .7；焦点为全局 2px 砖红外框、偏移 2px。
- **顶栏文字钮** `.tb-text`：砖红字 15px；`.primary` 变为 34px 高砖红胶囊（发布），禁用时 `--line-strong` 底、muted 字。
- **图标钮** `.icon-btn`：44px 正圆，按压下沉纸底；`aria-pressed` 时砖红并填充图标。

### Chips 与标签
- **筛选 chip** `.chip`：32px 高、16px 圆角、1px 粗线描边、纸底、13px 正文色；选中去边、砖红浅底砖红字 600。横向滚动成一行。
- **群组标签** `.grp`：11.5px 砖红字、砖红浅底、6px 圆角、带锁形小图标。**类型字** `.kind`：12px 砖红纯文字（「转发文章」「引用观点」）。**角色** `.role`：同群组标签。
- **状态字** `.st`：已启用绿、待激活警示、已停用 muted，只用文字色不加底。

### Cards / 引用块（Signature）
`.cite`：观点里引用的文章、划线或另一条观点。整块下沉纸底、10px 圆角、内边距 9px 12px 10px，无边框无阴影。首行 12px muted 来源（平台标识 + 公众号 + 版本），其下宋体 14.5px 文章标题，或带中文引号的宋体引文；引用观点时首行为小头像 + 作者。按压时底色混入 20% 粗线色。原文撤回时变为一行 muted 说明（`.cite.gone`）。

### 观点条目（Signature）
`.op`：36px 头像列 + 内容列，上 12px 下 6px，条目间细线。作者行 13px：墨色作者名、砖红类型字或群组标签、右对齐时间。正文 15px / 1.66，三行截断后接「全文」。互动行 `.act`：赞 / 讨论 / 收藏 / 更多，40px 高，muted 图标加数字，按下后砖红并 16% 填充。头像 `.av`：宋体首字，五种暖色调（`t1`–`t4`），深色各有对应暗调。

### 热门索引（Signature）
`.hot`：「近 7 天讨论最多」13px 650 标题 + muted 副注 + 右侧砖红「全部热门」链接；三行 `.rank`：17px 宋体砖红序号、15.5px 宋体短句（两行截断）、右侧 12px muted 讨论数、下方作者与范围。

### Inputs
`.input`：46px 高、12px 圆角、1px 粗线、浮起纸底、16px 字（防 iOS 缩放）。聚焦砖红边 + 3px 18% 砖红光圈；`aria-invalid` 危险红边，下方 13px 红字；只读下沉纸底、muted 字。字段名 13px / 550 muted。评论框 `.cbox textarea` 为 20px 圆角胶囊，旁配 40px 砖红「发送」。搜索 `.search`：38px、10px 圆角、下沉纸底，无边框。

### 提示条
`.banner`：10px 圆角、10px 12px、13.5px / 1.55，前置 17px 图标；默认下沉纸底，`.warn` / `.ok` 为状态色 13% 混入纸色、文字状态色混入墨色，`.danger` 用危险浅底。行内操作为下划线同色文字。

### Navigation
- **底栏** `.dock`：四项「信息广场 / 财经电报 / 企业广场 / 我的」，54px + 安全区，94% 纸色毛玻璃、上细线；11px muted 标签，当前项砖红 650、图标描边加粗到 2.1；未读用印章红小圆点。
- **频道 / 子页签**：44px 吸顶，选中墨色 650 并在下方画 16×3px 砖红短线。
- **范围栏** `.scope-bar`：44px 吸顶，16px / 650「全部可见」加下拉箭头，切换企业公开或群组。
- **「写观点」** `.fab-write`：44px 砖红胶囊，右下悬浮在底栏与迷你播放条之上，向下滚动时收起。

### 阅读页整合
- **划线** `mark.hl`：划线色 26% 混入透明，跨行 `box-decoration-break: clone`；带笔记时加同色点状下划线；定位到时闪一次 60%。
- **选中菜单** `.sel-bar`：底部悬浮、16px 圆角、浮起纸底加 `--shadow`；上排 40px 色板（选中外圈双环），上排点颜色即划线（仅自己可见）；下排「笔记 · 仅自己」「见解 · 文章讨论」「复制 · 带出处」三格，「见解」用砖红表示会公开。重新关联失效划线时只显示「关联到这里」一格。
- **浮动操作条** `.fab-bar`：听 / 原 / 评论，46px 圆钮。「评」上的评论数是总数不是未读，用下沉纸底、墨色字、2px 浮起纸外圈，不用红色；红色 `--mark` 只给未读。

### 底部抽屉与提示
`.sheet`：顶角 20px、纸底、`--shadow`，38×4px 把手，遮罩 #1d17148c，上滑 .26s 进入；选项行 52px，选中砖红加对勾。`.toast`：10px 圆角深底白字（深色反转），可带下划线操作。

### 仅限预览（不进正式版）
`.demo-tag`「示例数据」：11px 警示色、1px 同色边、4px 圆角。`.gap-tag` 接口缺口：11.5px muted、1px 虚线粗线边、6px 圆角。两者只在设计预览里说明示例与缺口，正式页面不得渲染。

## Do's and Don'ts

### Do:
- **Do** 只引用令牌：颜色、字体、版心、边距都从 `:root` 取，深色只换值。
- **Do** 用细线（1px `--line`，从 `var(--left)` 起画）分隔条目，用 8px 下沉色粗线分隔大段。
- **Do** 引用文章、划线、观点时用整块下沉纸 `.cite`（10px 圆角），不加边框和竖条。
- **Do** 把宋体留给内容标题和引文，界面文字一律黑体。
- **Do** 时间、计数、序号用等宽数字，辅助文字用 `--muted`（#726b63，U-01 提议）。
- **Do** 保证触控区不小于 44px，视觉小的控件用 `::after` 扩命中区。
- **Do** 让状态同时有文字或图标，不只靠颜色（已启用 / 待激活 / 已停用写成字）。

### Don't:
- **Don't** 做卡片墙：列表条目不加圆角底框和阴影。
- **Don't** 用砖红表示未读，也不用印章红 #a73538 做主操作。
- **Don't** 用 `--faint`（#a39b91）承载需要阅读的文字。
- **Don't** 把点赞数、头像放大成条目主角，也不做无限嵌套评论；回复只展开一层。
- **Don't** 用渐变、巨型标题或大面积留白装饰页面。
- **Don't** 在正式页面上线 `.demo-tag` 或 `.gap-tag`。
- **Don't** 为后端尚不支持的能力做假入口。
