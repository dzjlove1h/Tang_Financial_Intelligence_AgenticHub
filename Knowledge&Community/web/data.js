const catalog = [
  {
    id: "inventory",
    author: "产业观察编辑部",
    publishDate: "2026-12-08",
    title: "制造业库存周期观察",
    headline: "从库存周期读懂制造业",
    desk: "产业观察",
    source: "公众号",
    time: "09:30",
    enterprise: true,
    summary: "从订单、库存和产能利用率三个角度，观察企业补库的节奏。",
    body: [
      "判断制造业进入哪一段库存周期，首先要分清订单和库存各自的方向。订单回暖、产成品仍在下降，意味着已有存货正在消化，生产端未必已经扩张。",
      "沿着采购、排产、交付三个环节跟踪同一批样本，可以看出库存回升来自主动备货，还是终端需求不足。只看单月库存水平，容易把两种情况混在一起。",
      "本组演示样本中，设备企业先调整零部件采购，随后才延长生产班次。下一次更新时，可把新订单、开工时长与成品出库放在同一时间轴上核对。",
    ],
  },
  {
    id: "freight",
    author: "航运观察组",
    publishDate: "2026-12-08",
    title: "航运价格周度跟踪",
    desk: "物流研究",
    source: "X",
    time: "09:17",
    followed: true,
    summary: "拆开即期运价、舱位供给与港口周转，辨别运价变化的来源。",
    body: [
      "本周观察从主干航线的舱位安排入手。相同的运价上涨，既可能来自订舱需求增加，也可能来自短期停航。",
      "对照港口周转时间与班轮计划，可识别局部拥堵带来的价格扰动。",
    ],
  },
  {
    id: "cash",
    author: "财务观察编辑部",
    publishDate: "2026-12-08",
    title: "读懂企业现金流",
    headline: "拆解企业现金流",
    desk: "财务观察",
    source: "小红书",
    time: "08:42",
    followed: true,
    summary: "以应收账款和存货为切口，理解利润与经营现金流之间的差异。",
    body: [
      "利润表记录业务的发生，现金流量表记录资金的进出。把两个口径并列，才能看出收入增长是否转化为回款。",
      "应收账款增加会占用营运资金。研究时应同时记录账期、客户结构与存货周转。",
    ],
  },
  {
    id: "orders",
    author: "外贸观察组",
    publishDate: "2026-12-08",
    title: "出口订单观察笔记",
    desk: "外贸观察",
    source: "抖音",
    time: "08:15",
    enterprise: true,
    body: [
      "把新签订单、排产订单和已发货订单分开统计，可以避免把交货节奏误读为需求变化。",
      "本期样本关注交付周期的变化，后续结合港口装载与企业回款继续观察。",
    ],
  },
  {
    id: "central-bank",
    title: "如何读一份央行报告",
    desk: "宏观笔记",
    source: "公众号",
    time: "10:20",
    enterprise: true,
    summary: "先看统计口径，再读政策表述，最后对照历期措辞。",
    body: [
      "先标出报告中的观察期与统计范围。对照上期材料时，保持指标口径一致。",
      "把定量指标和政策判断分开摘录，更便于在后续研究中追踪变化。",
    ],
  },
  {
    id: "supply",
    title: "供应链观察笔记",
    desk: "产业研究",
    source: "公众号",
    time: "14:30",
    enterprise: true,
    summary: "结合交期与周转，追踪供需两端的变化。",
    body: [
      "原材料抵达时间与成品出库速度分别反映供应和需求。持续记录比孤立的单次访谈更有参考价值。",
    ],
  },
];
export const mediaSources = [
  { name: "公众号", icon: "wechat" },
  { name: "X", icon: "x" },
  { name: "小红书", icon: "xiaohongshu" },
  { name: "抖音", icon: "douyin" },
];
export const articles = Object.fromEntries(
  catalog.map((a) => [
    a.id,
    {
      ...a,
      version: "v1",
      paragraphs: a.body.map((text, i) => ({ id: "p" + (i + 1), text })),
    },
  ]),
);
// A self-contained source edition keeps the demo readable offline.
articles.inventory.url = "#/source/inventory";
export const employees = { tang: "汤宁", lin: "林安" };
export const groups = [
  {
    id: "macro",
    name: "宏观研究组",
    members: ["tang", "lin"],
    topic: "跟踪宏观数据与制造业周期",
    author: "林安",
    article: "inventory",
  },
  {
    id: "shipping",
    name: "航运观察组",
    members: ["lin"],
    topic: "分享运价、舱位与港口观察",
    author: "林安",
    article: "freight",
  },
];
export const canRead = (id, who) =>
  Object.hasOwn(articles, id) && !(who === "lin" && id === "inventory");
export function snapshot(id, paragraph = "p1", text) {
  const a = articles[id];
  return {
    article: id,
    version: a.version,
    paragraph,
    text: text ?? a.paragraphs.find((p) => p.id === paragraph).text,
    title: a.title,
    source: a.source,
  };
}
export const seedPosts = [
  {
    id: "cycle",
    author: "lin",
    time: "今天 10:12",
    opinion: "看库存之前，可以先把订单和交付放在同一条时间线上。",
    quote: snapshot("inventory"),
    comments: [],
    likes: [],
  },
  {
    id: "archive",
    author: "tang",
    time: "昨天 16:40",
    opinion: "保留上期的运价观察，方便比较样本口径。",
    quote: {
      article: "retired",
      version: "v1",
      paragraph: "p1",
      text: "订舱窗口缩短时，周度波动可能先于月度指标出现。",
      title: "上期航运观察",
      source: "X",
    },
    comments: [],
    likes: [],
  },
];
export const services = {
  sources: ["信息源", "查看企业信息源和个人关注的渠道。", "来源同步"],
  tasks: ["采集任务", "查看各渠道的采集与入库状态。", "重试采集"],
  search: ["知识检索", "检索有权访问的文章、划线与企业观点。", "跨库检索"],
  reports: [
    "研究报告",
    "汇总所选材料、观点与引用，形成研究报告。",
    "生成研究报告",
  ],
  briefing: ["自动简报", "按关注来源汇总情报，生成定期简报。", "生成简报"],
  governance: ["平台治理", "查看组织权限、审计记录及配置。", "提交治理变更"],
};
export const filters = ["全部", "企业信息源", "我的关注"];
export function inFilter(a, filter) {
  return filter === "企业信息源"
    ? a.enterprise
    : filter === "我的关注"
      ? a.followed
      : true;
}
