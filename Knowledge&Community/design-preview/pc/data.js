// 设计原型的示例数据：来源名、人名和文章均为虚构，状态参照本机中台的真实情况（抖音主页列表不可用、
// 公众号主页快照过期、X 平台开关关闭）。接入后按 008 接口手册替换为真实接口。
export const NOW = { date: "12 月 14 日 周一", time: "14:32", hour: 14.53 };

const past = (pattern) => Array.from({ length: 24 }, (_, h) => (h > 14 ? "q" : pattern(h)));
export const platforms = [
  { id: "wechat", name: "公众号", icon: "assets/platform-wechat.svg", kind: "文章", enabled: true, sources: 32, today: 41, failing: 2, state: "warn", stateText: "2 个来源需核对",
    interval: "每 1 小时", note: "新版采集器", band: past((h) => (h === 9 || h === 13 ? "f" : "s")) },
  { id: "xiaohongshu", name: "小红书", icon: "assets/platform-xiaohongshu.svg", kind: "图文笔记", enabled: true, sources: 18, today: 27, failing: 0, state: "ok", stateText: "正常",
    interval: "每 3 小时", note: "会话已登录", band: past((h) => (h % 3 === 0 ? "s" : "n")) },
  { id: "douyin", name: "抖音", icon: "assets/platform-douyin.svg", kind: "视频", enabled: true, sources: 9, today: 0, failing: 9, state: "bad", stateText: "主页列表不可用",
    interval: "每 2 小时", note: "上次成功 昨天 22:10", band: past((h) => (h % 2 ? "n" : h >= 8 ? "f" : "s")) },
  { id: "x", name: "X", icon: "assets/platform-x.svg", kind: "短帖", enabled: false, sources: 6, today: 0, failing: 0, state: "off", stateText: "平台开关已关闭",
    interval: "每 30 分钟", note: "12 月 9 日起暂停派发", band: Array(24).fill("p") },
  { id: "cls", name: "财联社电报", mark: "财", tone: "#c8102e", kind: "快讯", planned: true, state: "planned", stateText: "待接入", note: "采集器开发中" },
  { id: "jin10", name: "金十数据", mark: "金十", tone: "#1f5fbf", kind: "快讯", planned: true, state: "planned", stateText: "待接入", note: "采集器开发中" },
];

const fail3 = (time, stage = "发现作品列表") => [
  { no: 3, ok: false, text: `${stage}失败`, sub: "重试次数已用完，等待手动处理", time },
  { no: 2, ok: false, text: `${stage}失败`, sub: "10 秒后自动重试", time },
  { no: 1, ok: false, text: `${stage}失败`, sub: "5 秒后自动重试", time },
];
const douyinStages = [["排队", 0.2], ["打开主页", 2.3], ["发现作品", 4.1, true], ["入库", null]];

export const sources = [
  { id: "s1", name: "财经老周", platform: "douyin", scope: "企业公共", followers: 4, state: "bad", stateText: "主页列表不可用", interval: 7200, lastOk: "昨天 22:10", next: "15:00", today: 0, fails: 3,
    reason: "发现阶段读不到作品列表，判定为可重试。", attempts: fail3("13:00"), stages: douyinStages },
  { id: "s2", name: "股市晚自习", platform: "douyin", scope: "企业公共", followers: 3, state: "bad", stateText: "主页列表不可用", interval: 7200, lastOk: "昨天 21:40", next: "15:20", today: 0, fails: 3,
    reason: "发现阶段读不到作品列表，判定为可重试。", attempts: fail3("13:20"), stages: douyinStages },
  { id: "s3", name: "基金经理手记", platform: "douyin", scope: "个人", followers: 1, state: "bad", stateText: "主页列表不可用", interval: 14400, lastOk: "昨天 18:05", next: "16:00", today: 0, fails: 2,
    reason: "发现阶段读不到作品列表，判定为可重试。", attempts: fail3("12:00").slice(1), stages: douyinStages },
  { id: "s4", name: "港股研究所", platform: "wechat", scope: "企业公共", followers: 6, state: "warn", stateText: "主页快照过期", interval: 3600, lastOk: "今天 08:12", next: "15:00", today: 1, fails: 2,
    reason: "主页快照超过 6 小时，需要在本机微信重新打开该公众号主页后重试。", attempts: [
      { no: 2, ok: false, text: "主页快照过期", sub: "weixinmp_profile_cache_stale", time: "13:00" },
      { no: 1, ok: false, text: "主页快照过期", sub: "weixinmp_profile_cache_stale", time: "09:00" }],
    stages: [["排队", 0.1], ["读取快照", 0.6, true], ["补充详情", null], ["入库", null]] },
  { id: "s5", name: "债市观察手记", platform: "wechat", scope: "企业公共", followers: 5, state: "warn", stateText: "最近更新未确认", interval: 3600, lastOk: "今天 12:03", next: "15:00", today: 2, fails: 1,
    reason: "只有主页快照，无法核对最近更新时间。", attempts: [
      { no: 1, ok: false, text: "最近更新未确认", sub: "weixinmp_latest_unconfirmed", time: "13:00" }],
    stages: [["排队", 0.1], ["读取快照", 0.8], ["核对更新", 1.2, true], ["入库", null]] },
  { id: "s6", name: "宏观札记", platform: "wechat", scope: "企业公共", followers: 9, state: "ok", stateText: "正常", interval: 3600, lastOk: "今天 14:01", next: "15:01", today: 3, fails: 0 },
  { id: "s7", name: "新能源产业链", platform: "wechat", scope: "个人", followers: 1, state: "ok", stateText: "正常", interval: 3600, lastOk: "今天 13:58", next: "14:58", today: 2, fails: 0 },
  { id: "s8", name: "理财小鹿", platform: "xiaohongshu", scope: "企业公共", followers: 3, state: "ok", stateText: "正常", interval: 10800, lastOk: "今天 12:30", next: "15:30", today: 4, fails: 0 },
  { id: "s9", name: "基金夜读", platform: "xiaohongshu", scope: "企业公共", followers: 2, state: "ok", stateText: "正常", interval: 10800, lastOk: "今天 12:26", next: "15:26", today: 3, fails: 0 },
  { id: "s10", name: "家庭资产配置", platform: "xiaohongshu", scope: "个人", followers: 1, state: "ok", stateText: "正常", interval: 21600, lastOk: "今天 09:40", next: "15:40", today: 1, fails: 0 },
  { id: "s11", name: "@macro_notes", platform: "x", scope: "企业公共", followers: 4, state: "off", stateText: "平台已关闭", interval: 1800, lastOk: "12 月 9 日", next: "暂停", today: 0, fails: 0 },
  { id: "s12", name: "@rates_desk", platform: "x", scope: "个人", followers: 1, state: "off", stateText: "平台已关闭", interval: 3600, lastOk: "12 月 9 日", next: "暂停", today: 0, fails: 0 },
];

export const intervals = [[60, "每 1 分钟"], [300, "每 5 分钟"], [1800, "每 30 分钟"], [3600, "每 1 小时"], [7200, "每 2 小时"], [10800, "每 3 小时"],
  [14400, "每 4 小时"], [21600, "每 6 小时"], [43200, "每 12 小时"], [86400, "每天"], [604800, "每 7 天"]];

export const jobs = [
  { id: "j-4f21", source: "s1", trigger: "定时", status: "failed", attempts: "3/3", created: "13:00", elapsed: "8.9 秒", added: 0 },
  { id: "j-4f1c", source: "s2", trigger: "定时", status: "failed", attempts: "3/3", created: "13:20", elapsed: "9.4 秒", added: 0 },
  { id: "j-4f0a", source: "s4", trigger: "定时", status: "failed", attempts: "2/3", created: "13:00", elapsed: "1.1 秒", added: 0 },
  { id: "j-4ef8", source: "s6", trigger: "定时", status: "succeeded", attempts: "1/3", created: "14:01", elapsed: "38.2 秒", added: 1 },
  { id: "j-4ef2", source: "s7", trigger: "手动", status: "succeeded", attempts: "1/3", created: "13:58", elapsed: "41.0 秒", added: 2 },
  { id: "j-4ee9", source: "s5", trigger: "定时", status: "retrying", attempts: "2/3", created: "14:30", elapsed: "进行中", added: 0 },
  { id: "j-4ee1", source: "s8", trigger: "定时", status: "succeeded", attempts: "1/3", created: "12:30", elapsed: "1 分 12 秒", added: 2 },
  { id: "j-4ed7", source: "s9", trigger: "定时", status: "succeeded", attempts: "1/3", created: "12:26", elapsed: "58.4 秒", added: 1 },
  { id: "j-4ec3", source: "s3", trigger: "重试", status: "failed", attempts: "2/3", created: "12:00", elapsed: "6.0 秒", added: 0 },
  { id: "j-4eb0", source: "s10", trigger: "定时", status: "queued", attempts: "0/3", created: "14:31", elapsed: "排队中", added: 0 },
];

// 统计：近 14 天（12 月 1 日至 14 日）每日入库篇数
export const days = Array.from({ length: 14 }, (_, i) => `12/${i + 1}`);
export const ingest = {
  wechat: [52, 47, 61, 58, 49, 22, 18, 55, 63, 57, 60, 46, 21, 41],
  xiaohongshu: [24, 31, 28, 26, 33, 29, 35, 30, 27, 32, 26, 34, 38, 27],
  douyin: [12, 9, 14, 11, 10, 13, 8, 12, 15, 11, 9, 10, 6, 0],
  x: [6, 5, 7, 4, 6, 3, 5, 6, 2, 0, 0, 0, 0, 0],
};
// 内容可读状态：可读 / 部分媒体不可读 / 只有暂不可读的媒体 / 缺正文
export const readability = {
  wechat: [612, 54, 3, 9], xiaohongshu: [318, 41, 12, 2], douyin: [96, 22, 31, 5], x: [41, 6, 0, 1],
};
export const successRate = { wechat: 0.93, xiaohongshu: 1, douyin: 0.31, x: null };
export const failureReasons = [
  { reason: "主页列表不可用", platform: "抖音", count: 27 },
  { reason: "主页快照超过 6 小时", platform: "公众号", count: 9 },
  { reason: "最近更新未确认", platform: "公众号", count: 4 },
  { reason: "媒体校验出错", platform: "小红书", count: 2 },
  { reason: "作者无法核实", platform: "X", count: 1 },
];

export const articles = [
  { id: "a1", title: "降准落地之后：银行间流动性的三个观察", source: "宏观札记", platform: "wechat", time: "今天 14:01", status: "ready", chars: 2860, version: 3, summary: true },
  { id: "a2", title: "港股科技板块回购潮能持续多久", source: "港股研究所", platform: "wechat", time: "今天 08:12", status: "partial", chars: 4120, version: 1, summary: true },
  { id: "a3", title: "年末理财怎么配：存款、债基和红利的取舍", source: "理财小鹿", platform: "xiaohongshu", time: "今天 12:30", status: "ready", chars: 0, images: 9, version: 1, summary: true },
  { id: "a4", title: "信用债利差收窄到历史低位意味着什么", source: "债市观察手记", platform: "wechat", time: "今天 12:03", status: "ready", chars: 3390, version: 2, summary: false },
  { id: "a5", title: "光伏组件价格止跌了吗", source: "新能源产业链", platform: "wechat", time: "今天 13:58", status: "ready", chars: 2210, version: 1, summary: true },
  { id: "a6", title: "一分钟看懂美联储点阵图", source: "财经老周", platform: "douyin", time: "昨天 22:10", status: "unavailable", chars: 0, version: 1, summary: true },
];

// 第 3 版正文。段落 ID 与中台一致（p1、p2…），划线按「版本 + 段落 + 码点区间 + 前后文」保存。
export const articleBody = {
  id: "a1", version: 3, author: "宏观札记", platform: "公众号", published: "12 月 14 日 14:01",
  summary: "作者认为降准释放的长期资金主要缓解了年末大行的负债压力，短端利率下行空间有限；同业存单利率是否回落、票据利率是否抬升、政府债供给节奏，是判断后续流动性的三个信号。",
  blocks: [
    { id: "p1", text: "本周降准正式落地，释放长期资金约一万亿元。市场的第一反应是短端利率明显下行，但拉长到两周看，资金面的变化可能没有想象中那么大。" },
    { id: "p2", style: "heading", text: "观察一：同业存单利率是关键" },
    { id: "p3", text: "大行年末的负债压力主要体现在同业存单的发行利率上。降准之后，一年期国股行存单利率从 1.85% 回落到 1.78%，下行幅度并不大，说明银行对年末负债的担忧仍在。" },
    { id: "p4", text: "如果存单利率在元旦前重新上行，意味着降准资金更多用于弥补缺口，而不是让市场整体更宽松。" },
    { id: "p5", style: "heading", text: "观察二：票据利率透露信贷冷暖" },
    { id: "p6", text: "月末票据利率往往反映银行冲信贷规模的意愿。本月下旬三个月转贴利率小幅抬升，说明部分银行在主动压降票据、腾挪额度给对公贷款。" },
    { id: "p7", style: "quote", text: "资金面的宽松与否，最终要看银行愿不愿意把钱借出去，而不仅是央行投放了多少。" },
    { id: "p8", style: "heading", text: "观察三：政府债供给节奏" },
    { id: "p9", text: "明年一季度地方债提前批额度预计较早下达，供给前置会在一月份阶段性吸收流动性。降准在时间上恰好起到了对冲作用。" },
    { id: "p10", text: "综合来看，降准更像是为年末和年初的资金缺口提前铺路。对债市而言，短端的下行空间有限，长端仍需观察基本面数据。" },
  ],
};

// 我在第 2 版留下的划线：两处在第 3 版对上了新位置，一处找不到原位置（原段落已删除）。
export const seededHighlights = [
  { id: "h1", articleId: "a1", originalVersion: 2, paragraph: "p3", text: "说明银行对年末负债的担忧仍在", note: "和上周国股行存单数据对得上，元旦前重点盯 1.8% 这个位置。", status: "moved", createdAt: "12 月 12 日" },
  { id: "h2", articleId: "a1", originalVersion: 2, paragraph: "p7", text: "最终要看银行愿不愿意把钱借出去", note: "", status: "resolved", createdAt: "12 月 12 日" },
  { id: "h3", articleId: "a1", originalVersion: 2, paragraph: "p5@v2", text: "部分城商行已经暂停了大额存单的发行", note: "这段在新版里删掉了，可能是数据口径有问题。", status: "missing", createdAt: "12 月 12 日" },
];

export const otherHighlights = [
  { id: "h4", articleId: "a2", articleTitle: "港股科技板块回购潮能持续多久", source: "港股研究所", text: "回购金额占自由现金流的比例已经超过六成", note: "可以拿来对比去年同期，问问 Tang-Bot。", status: "resolved", createdAt: "12 月 13 日" },
  { id: "h5", articleId: "a4", articleTitle: "信用债利差收窄到历史低位意味着什么", source: "债市观察手记", text: "利差保护已经很薄，再下行需要基本面配合", note: "", status: "resolved", createdAt: "12 月 11 日" },
];

export const posts = [
  { id: "post1", author: "陈立", dept: "固收研究", time: "35 分钟前", type: "highlight",
    text: "存单利率这个信号很关键，我们组上周的测算也显示大行年末缺口还有三千亿左右，降准不太可能让短端一路下行。",
    quote: { text: "说明银行对年末负债的担忧仍在", article: "降准落地之后：银行间流动性的三个观察", articleId: "a1", source: "宏观札记", platform: "公众号", version: 3 },
    likes: 12, comments: 4, liked: false,
    thread: [
      { author: "王一凡", time: "28 分钟前", text: "三千亿这个数是含政府债缴款吗？" },
      { author: "陈立", time: "20 分钟前", text: "含的，按一月提前批 1.2 万亿的节奏估的。", reply: true },
      { author: "周敏", time: "12 分钟前", text: "可以把测算表也发到群组里，方便大家对照。" },
      { author: "陈立", time: "6 分钟前", text: "好，下午整理一下。", reply: true },
    ] },
  { id: "post2", author: "周敏", dept: "权益策略", time: "2 小时前", type: "article",
    text: "港股回购这篇值得一读，尤其是回购占自由现金流的测算，和我们的持仓逻辑相关。",
    quote: { article: "港股科技板块回购潮能持续多久", articleId: "a2", source: "港股研究所", platform: "公众号", version: 1, preview: "今年以来港股科技公司回购金额创新高，作者从现金流、估值和股东回报三方面判断回购能否持续……" },
    likes: 8, comments: 2, liked: true,
    thread: [{ author: "王一凡", time: "1 小时前", text: "第三部分关于估值分位的数据来源没写，有人知道吗？" }, { author: "周敏", time: "50 分钟前", text: "应该是 Wind 的一致预期，我回头核对。", reply: true }] },
  { id: "post3", author: "王一凡", dept: "宏观研究", time: "昨天 21:15", type: "highlight",
    text: "利差保护薄是共识了，但我更关心明年一季度的供给节奏，供给前置可能会先把利差推上去。",
    quote: { text: "利差保护已经很薄，再下行需要基本面配合", article: "信用债利差收窄到历史低位意味着什么", articleId: "a4", source: "债市观察手记", platform: "公众号", version: 2 },
    likes: 5, comments: 1, liked: false,
    thread: [{ author: "陈立", time: "昨天 22:02", text: "同意，一月份地方债的量会很集中。" }] },
];

export const botThreads = [
  { id: "t1", title: "抖音为什么全部失败", current: true },
  { id: "t2", title: "本周降准相关文章对比" },
  { id: "t3", title: "港股回购的数据来源" },
];
