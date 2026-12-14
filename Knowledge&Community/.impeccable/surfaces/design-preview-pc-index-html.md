---
version: 1
slug: "design-preview-pc-index-html"
primary_target: "design-preview/pc/index.html"
related_targets: []
---

# PC 运营台设计原型

范围：design-preview/pc 可点击原型（示例数据，未接后端），桌面 1280px 及以上，浅色为主并提供深色。
模式：Operate（阅读页按 Read 处理）。
使用者与任务：平台负责人本人运维采集链路；第一眼判断采集是否健康，几步内定位来源与失败原因并重试或改频率；其次看统计、读文章划线写见解、转发到广场、把材料交给 Tang-Bot。
约束：平台数量会增长（计划接入财联社电报、金十数据等快讯类来源），列表与统计不写死四个平台；Tang-Bot 由智能体平台单独开发，这里只做入口与对话外壳；不触发计费任务；示例数据须标明。
要避开：通用后台模板感、与手机端割裂、信息过密、信息过稀。

## Direction contract

- **THESIS:** 采集健康先于一切。全站用同一条「24 小时采集带」回答"现在有没有问题"，拒绝统计卡片墙加表格的通用后台。
- **OWN-WORLD:** 沿用手机端：浅色宋体标题、深色黑体标题，暖纸 #fbf9f5 主区、下沉纸面 #f3eee6 侧栏、墨色 #26221e、砖红 #873c29 只给导航选中与主操作；状态色只表达状态（#b2372e 失败、#a2611b 待核对、#3d7a4f 正常、灰色暂停）；宋体标题、系统黑体正文、等宽数字；细线 #e6e0d6 分区，圆角 8/12；深色沿用手机端石墨主题。
- **STORY:** 打开即读一句宋体结论，扫平台健康表看哪条采集带发红，点开异常在右侧检查器看每次尝试与阶段耗时，重试或改频率；再去统计看入库与质量，去阅读页划线写见解并转发到广场，或把文章交给 Tang-Bot。
- **FIRST VIEWPORT:** 左侧 216px 侧栏（品牌、工作区导航、可增长的平台健康列表、Tang-Bot 入口）；主区顶部宋体结论句与更新时间；其下「需要处理」列表（平台会持续增加，异常必须先于平台表出现，2026-12-14 构建时调整）；再下平台健康表，每行一条 24 小时采集带，含待接入平台行；来源表与各检查器复用同一条采集带；右侧 368px 检查器显示选中异常，主操作「重试失败任务」在检查器底部。
- **FORM:** 来源总表（左侧栏 + 可排序表 + 右侧检查器），掷出的首选结构；seed:2011488f536235e9
- **FINISH:** "unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance"
