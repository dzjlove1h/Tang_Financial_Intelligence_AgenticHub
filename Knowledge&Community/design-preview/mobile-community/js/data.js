// 示例数据：人物、群组、文章与观点均为虚构，仅用于设计评审。时间按「现在往前推」生成，任何时候打开都读得通。
const now = Date.now();
export const ago = (minutes) => now - minutes * 60e3;

export const people = {
  u1: { id: "u1", name: "陈予安", login: "reader.chen", role: "member", status: "active", tone: 0, bio: "宏观与利率，关注货币政策传导。" },
  u2: { id: "u2", name: "林珂", login: "reader.lin", role: "member", status: "active", tone: 1, bio: "" },
  u3: { id: "u3", name: "江岚", login: "demo.admin", role: "admin", status: "active", tone: 2, bio: "固收研究负责人。" },
  u4: { id: "u4", name: "何川", login: "he.chuan", role: "member", status: "active", tone: 3 },
  u5: { id: "u5", name: "苏遥", login: "su.yao", role: "member", status: "active", tone: 4 },
  u6: { id: "u6", name: "顾一鸣", login: "gu.yiming", role: "member", status: "active", tone: 1 },
  u7: { id: "u7", name: "沈霁", login: "shen.ji", role: "member", status: "active", tone: 3 },
  u8: { id: "u8", name: "周然", login: "former.zhou", role: "member", status: "disabled", tone: 0 },
  u9: { id: "u9", name: "许知行", login: "xu.zhixing", role: "member", status: "invited", tone: 2 },
};

// 当前身份：评审台切换「普通成员 / 企业管理员 / 未登录」。
export const session = { role: "member", get me() { return this.role === "admin" ? people.u3 : people.u1; }, org: "lingkuan" };

export const groups = [
  { id: "g1", name: "宏观策略组", members: ["u1", "u2", "u3", "u5"], revision: 7, archived_at: null },
  { id: "g2", name: "信用研究组", members: ["u1", "u3", "u4"], revision: 4, archived_at: null },
  { id: "g3", name: "港股科技小组", members: ["u6", "u7"], revision: 3, archived_at: null },
  { id: "g4", name: "新能源产业链", members: ["u3", "u7"], revision: 9, archived_at: ago(60 * 24 * 20) },
];
export const groupById = (id) => groups.find((group) => group.id === id);
export const joined = (group, me = session.me) => group.members.includes(me.id);
// 普通成员只看到自己加入的群组；管理员看到全部（用于管理），但未加入的群组看不到组内内容。
export function myGroups() {
  const me = session.me;
  return groups.filter((group) => me.role === "admin" || joined(group, me));
}

export const sources = [
  { id: "s1", name: "华创宏观", platform: "wechat", allow: true, max: 1200, basis: "已签署转载授权" },
  { id: "s2", name: "国泰君安宏观", platform: "wechat", allow: true, max: 300, basis: "公开研报摘录" },
  { id: "s3", name: "中金固收", platform: "wechat", allow: true, max: 800, basis: "公开研报摘录" },
  { id: "s4", name: "招商宏观", platform: "wechat", allow: false, max: 0, basis: "来源方未授权转载" },
  { id: "s5", name: "车圈观察员", platform: "xiaohongshu", allow: false, max: 0, basis: "个人创作者，未授权" },
  { id: "s6", name: "@rates_desk", platform: "x", allow: true, max: 280, basis: "公开帖子" },
  { id: "s7", name: "产业财经说", platform: "douyin", allow: false, max: 0, basis: "未申请" },
  { id: "s8", name: "某券商固收（机构订阅）", platform: "wechat", allow: true, max: 200, basis: "机构订阅，摘录不超过 200 字" },
];
export const sourceById = (id) => sources.find((source) => source.id === id);

const pmi = [
  ["p1", "国家统计局公布，11月制造业PMI回升至50.3%，较上月提高0.5个百分点，重回扩张区间。其中新订单指数回升至50.6%，连续两个月改善。"],
  ["p2", "价格端仍偏弱。出厂价格指数为47.8%，原材料购进价格指数为49.6%，两者均处于收缩区间，量升价降的组合说明企业仍在以价换量。"],
  ["p3", "我们认为，需求端的边际改善已经出现，但价格企稳需要更长时间，工业企业利润的修复可能滞后于PMI读数一个季度左右。"],
];
const rrr = [
  ["p1", "12月12日晚，央行宣布于12月16日下调金融机构存款准备金率0.5个百分点（不含已执行5%存款准备金率的金融机构），本次降准共计释放长期流动性约1万亿元。"],
  ["h2", "一、时点早于预期，意在稳定年末资金面"],
  ["p2", "从时点看，此次降准比市场普遍预期的年初提前了两到三周。年末是银行体系流动性季节性收紧的窗口，财政支出节奏、缴准与跨年资金需求叠加，往往推高短端利率。提前释放长期资金，可以平滑跨年阶段的流动性波动，也为一季度信贷投放预留空间。"],
  ["p3", "本次降准后，金融机构加权平均存款准备金率约为6.2%。与上一轮宽松周期相比，这一水平已经处在历史较低区间，后续总量工具的空间正在收窄。"],
  ["p4", "这意味着，未来稳增长更可能依靠结构性工具和财政配合，而不是连续的全面降准。"],
  ["h2", "二、对银行负债成本的影响"],
  ["p5", "按照约1万亿元的释放规模、法定准备金与超额准备金之间约1.1个百分点的利差测算，此次降准每年可降低银行负债成本约110亿元。对息差已经处于低位的银行而言，这部分让利的边际意义大于规模本身。"],
  ["p6", "我们预计，降准落地后DR007将回到政策利率下方运行，同业存单利率有望下行10至15个基点。"],
  ["h2", "三、资产配置含义"],
  ["p7", "对债券市场，降准释放的是中长期流动性，有利于压低短端收益率，曲线可能小幅陡峭化。10年期国债收益率的下行空间仍取决于基本面修复的斜率，我们维持区间震荡的判断。"],
  ["p8", "对权益市场，降准更多是确认政策方向而非新增变量。金融、地产链相关板块可能获得阶段性估值修复，但持续性需要观察信贷数据的验证。"],
  ["p9", "风险提示：经济修复不及预期；海外利率波动超预期；政策力度不及预期。"],
];
const credit = [
  ["p1", "年内信用利差持续压缩，3年期AA+城投债与同期限国开债的利差已降至30个基点以内，处在2015年以来的低位。"],
  ["p2", "城投与产业债的利差保护已经明显分化，票息挖掘需要回到个券层面。我们建议在公用事业、交运等现金流稳定的产业债中寻找机会。"],
  ["p3", "久期方面，配置盘可以适度拉长至3年附近，但需要接受二级市场流动性折价。"],
];

export const articles = {
  a1: { id: "a1", platform: "wechat", source: "s1", title: "11月PMI点评：需求端边际改善，价格仍待企稳", preview: "制造业PMI回升至50.3%，新订单指数连续两个月改善，但出厂价格指数仍在收缩区间。", publishedAt: ago(75), version: 2, cover: "img/cover-pmi.svg", minutes: 4, body: pmi },
  a2: { id: "a2", platform: "wechat", source: "s2", title: "降准50bp点评：释放长期流动性约1万亿元", preview: "时点早于预期，意在稳定年末资金面；准备金率降至6.2%，总量工具空间收窄。", publishedAt: ago(100), version: 2, minutes: 6, body: rrr },
  a3: { id: "a3", platform: "wechat", source: "s3", title: "信用债策略：利差压缩之后，票息还能从哪里来", preview: "城投与产业债的利差保护已经明显分化，票息挖掘需要回到个券层面。", publishedAt: ago(60 * 17 + 20), version: 1, minutes: 5, body: credit },
  a4: { id: "a4", platform: "xiaohongshu", source: "s5", title: "价格战第三轮：经销商库存系数回到 1.6 以上", preview: "走访了 6 家 4S 店，主流合资品牌终端优惠普遍在 2 万元以上，库存压力比上半年更大。", publishedAt: ago(170), version: 1, cover: "img/cover-ev.svg", minutes: 2, body: [["p1", "走访了 6 家 4S 店，主流合资品牌终端优惠普遍在 2 万元以上，库存系数回到 1.6 以上，比上半年更高。"]] },
  a5: { id: "a5", platform: "x", source: "s6", title: "", preview: "10Y UST back above 4.3% as supply concerns resurface; curve bear-steepens into the refunding.", publishedAt: ago(128), version: 1, minutes: 1, body: [["p1", "10Y UST back above 4.3% as supply concerns resurface; curve bear-steepens into the refunding."]] },
  a6: { id: "a6", platform: "douyin", source: "s7", title: "光伏产能出清进行到哪一步了？", preview: "组件价格跌破 0.7 元/W，二三线厂商开工率不足五成。", publishedAt: ago(60 * 14 + 10), version: 1, cover: "img/cover-pv.svg", video: true, minutes: 3, body: [["p1", "组件价格跌破 0.7 元/W，二三线厂商开工率不足五成，一体化龙头的现金流决定出清节奏。"]] },
  a7: { id: "a7", platform: "wechat", source: "s4", title: "出口数据点评：集装箱运价反弹的另一面", preview: "运价反弹更多来自运力扰动，前瞻订单指标尚未改善。", publishedAt: ago(60 * 19), version: 1, minutes: 4, body: [["p1", "SCFI 近两周上涨，主要来自船司停航与绕行带来的运力扰动；韩国、越南 12 月前 10 天出口尚未改善。"]] },
  // 示例：引用许可已开通、但当前成员没有阅读权限的文章（阅读权限与引用权限分开管理）。
  a8: { id: "a8", platform: "wechat", source: "s8", title: "地方债发行节奏前置：一季度供给测算", preview: "一季度地方债发行或达 2.6 万亿元，新增专项债前置幅度高于往年。", publishedAt: ago(60 * 6), version: 1, minutes: 6, canRead: false, body: [] },
};
export const articleSource = (article) => sourceById(article.source);

// 观点。kind 与接口一致：original 原创观点 / quote_article 转发文章 / quote_highlight 分享划线 / quote_post 引用观点。
// 选中文字的公开见解是文章评论（selection_comment），挂在文章讨论下，不进企业广场。
export const posts = [
  { id: "p1", author: "u1", group: "g1", kind: "quote_highlight", at: ago(52), article: "a2", version: 2, quote: "本次降准后，金融机构加权平均存款准备金率约为6.2%。",
    body: "降准落地后，银行间资金宽松还能维持多久？我的判断是到一季度末。6.2% 已经接近这轮周期的下沿，后面要靠结构性工具补，别把它当成连续宽松的起点。", likes: 14, comments: 18, score: 41 },
  { id: "p4", author: "u2", group: null, kind: "quote_article", at: ago(38), article: "a1", version: 2,
    body: "新订单分项回到 50 上方，但出厂价格还在下行，量价背离说明这轮补库主要靠让价，利润端的修复要比 PMI 读数慢一个季度。#PMI", likes: 6, comments: 4, score: 10 },
  { id: "p13", author: "u2", group: "g1", kind: "quote_post", at: ago(70), quotes: "p1",
    body: "接着予安的判断：结构性工具里，PSL 和科技再贷款的额度会比总量降准更有信号意义。", likes: 2, comments: 0, score: 2 },
  { id: "p5", author: "u4", group: "g2", kind: "original", at: ago(82),
    body: "城投非标展期这周又多了两家，区域集中在中部。组里先把这两家的担保链画出来，周三例会对一下敞口。", likes: 3, comments: 7, score: 9 },
  { id: "p6", author: "u5", group: null, kind: "quote_post", at: ago(120), quotes: "p2",
    body: "同意岚姐的判断。补充一点：产业债里优先看有息负债率在下降的公用事业，利差保护比同评级城投厚 15bp 左右。#信用债", likes: 5, comments: 2, score: 7 },
  { id: "p15", author: "u5", group: null, kind: "quote_article", at: ago(135), article: "a2", version: 2,
    body: "降准时点比预期早，说明央行对年末资金面比市场更谨慎。", likes: 3, comments: 2, score: 4 },
  { id: "p18", author: "u4", group: null, kind: "quote_highlight", at: ago(60 * 5 + 10), article: "a8", version: 1, quote: "一季度新增专项债发行规模或达 1.2 万亿元，占提前批额度接近四成。",
    body: "专项债前置到这个程度，一季度利率债供给会集中在 2 月，配置盘可以等发行高峰过后再加仓。#地方债", likes: 3, comments: 0, score: 3 },
  { id: "p8", author: "u7", group: null, kind: "original", at: ago(60 * 14 - 20), image: "img/post-pv.svg",
    body: "光伏组件报价这周又跌了 2 分/W，二线厂已经报到 0.68 元。龙头开工率还在 55% 附近，出清还没到尾声，至少要看到一体化产能的实质退出。#光伏产能", likes: 8, comments: 3, score: 9 },
  { id: "p2", author: "u3", group: null, kind: "original", at: ago(60 * 18 + 15),
    body: "信用债利差压到 30bp 以内，配置盘还该不该追？我的看法是 3 年以内的城投已经没有太多可挖的，剩下的机会在产业债的个券挖掘，但要接受流动性折价。#信用债", likes: 9, comments: 12, score: 27 },
  { id: "p9", author: "u3", group: null, kind: "quote_highlight", at: ago(60 * 18 + 40), article: "a3", version: 1, quote: "城投与产业债的利差保护已经明显分化，票息挖掘需要回到个券层面。",
    body: "配置盘可以把久期拉到 3 年附近，但城投和产业债要分开看，后者的利差保护更薄。", likes: 4, comments: 1, score: 5 },
  { id: "p7", author: "u6", group: "g3", kind: "original", at: ago(60 * 17 + 44),
    body: "恒生科技这周的反弹主要是空头回补，南向资金净流入并没有放大，先别急着把它当成趋势反转。", likes: 11, comments: 5, score: 16 },
  { id: "p3", author: "u2", group: null, kind: "original", at: ago(60 * 42),
    body: "集装箱运价反弹，不等于出口订单已经回暖。SCFI 这两周的上涨主要来自船司停航和绕行带来的运力扰动，新订单端看韩国、越南 12 月前 10 天出口，还没有明显改善。#出口数据", likes: 7, comments: 9, score: 19 },
  { id: "p11", author: "u5", group: null, kind: "original", at: ago(60 * 46),
    body: "美债 10 年期重新站上 4.3%，这次的驱动和 10 月不太一样。10 月主要是实际利率上行，增长预期在修正；这一轮更多是期限溢价在抬升，背后是供给担忧：下周的再融资规模如果超预期，长端还会承压。\n\n对我们的影响有两点：第一，中美利差倒挂难以收窄，人民币汇率对国内货币政策的约束还在，降准之后再降息的窗口不宽；第二，港股科技这类对美债利率敏感的资产，短期反弹的持续性存疑，仓位上不建议追。\n\n接下来重点看三件事：再融资公告的期限结构、日本央行年末的政策表态、以及 12 月 FOMC 点阵图对明年降息次数的指引。三件事里只要有两件偏鹰，10 年期就有机会去测试 4.5%。#美债收益率", likes: 11, comments: 5, score: 13 },
  { id: "p12", author: "u4", group: null, kind: "quote_article", at: ago(60 * 70), article: null, unavailable: true,
    body: "这篇关于地产销售的点评数据口径有问题，周度和月度混在一起了，引用前务必自己再核一遍。#地产销售", likes: 2, comments: 1, score: 2 },
  { id: "p10", author: "u1", group: null, kind: "original", at: ago(60 * 96), status: "withdrawn", body: "", likes: 0, comments: 0, score: 0 },
  { id: "p14", author: "u1", group: null, kind: "original", at: ago(60 * 120), status: "hidden", body: "", likes: 0, comments: 0, score: 0 },
  { id: "p16", author: "u3", group: "g2", kind: "original", at: ago(60 * 26),
    body: "下周信用组例会议题：1）中部两家城投的非标展期；2）产业债个券池更新；3）年末估值调整。材料周二前发到组里。", likes: 1, comments: 2, score: 3 },
];
export const postById = (id) => posts.find((post) => post.id === id);

// 可见性：群组观点只有群组成员可见（管理员也须是成员）；撤回、下架的只在作者自己的「我的互动」里出现状态。
export function canSee(post, me = session.me) {
  if (!post) return false;
  if (post.group) { const group = groupById(post.group); if (!group || !joined(group, me)) return false; }
  return true;
}
export const live = (post) => !post.status;

export const comments = [
  { id: "c1", post: "p1", author: "u5", at: ago(50), body: "落地时点比市场预期早了两周，资金面这周就会体现，DR007 大概率回到政策利率下方。", likes: 4 },
  { id: "c2", post: "p1", author: "u2", parent: "c1", at: ago(40), body: "DR007 这周已经到 1.65% 了，跨年前大概率还会再下一个台阶。", likes: 2 },
  { id: "c3", post: "p1", author: "u3", at: ago(35), body: "结构性工具这块，我们下周例会单独讨论一下，予安先准备一页材料。", likes: 3 },
  { id: "c4", post: "p1", author: "u1", parent: "c3", at: ago(30), body: "好，我把 PSL 和再贷款额度的季度数据整理出来。", likes: 1 },
  { id: "c5", post: "p1", author: "u4", at: ago(20), body: "从信用这边看，资金宽松能不能传导到弱资质城投，才是更关键的问题。", likes: 2 },
  { id: "c6", post: "p1", author: "u5", parent: "c5", at: ago(15), body: "传导要看银行风险偏好，这次降准对这个帮助有限。", likes: 0 },
  { id: "c7", post: "p1", author: "u2", parent: "c6", at: ago(10), body: "同意，而且年末银行的考核也压着风险偏好。", likes: 0 },
  { id: "c8", post: "p1", author: "u3", parent: "c5", at: ago(5), body: "这个话题可以放到信用组里继续。", likes: 1 },
  { id: "c9", post: "p2", author: "u5", at: ago(60 * 17), body: "同意，但 3 年以内的城投确实没什么利差可挖了，产业债的流动性折价要算进去。", likes: 2 },
  { id: "c10", post: "p2", author: "u4", at: ago(60 * 16), body: "产业债里公用事业和交运的现金流更稳，我这边有个券池可以分享。", likes: 3 },
  { id: "c11", post: "p4", author: "u5", at: ago(30), body: "量价背离这个点很关键，出厂价格指数还在 48 以下。", likes: 1 },
];
// 文章评论与观点讨论是两套：文章评论挂在文章下，不出现在企业广场。
export const articleComments = [
  { id: "ac1", article: "a2", author: "u4", at: ago(80), body: "第二部分对银行负债成本的测算假设了全部超储利差，偏乐观。", likes: 2 },
  { id: "ac2", article: "a2", author: "u5", parent: "ac1", at: ago(66), body: "测算口径他们在附注里写了，按 1.1 个百分点算的。", likes: 1 },
  { id: "ac3", article: "a2", author: "u7", at: ago(44), body: "风险提示写得太泛了，没有量化海外利率的影响。", likes: 0 },
  // 选句见解：文章评论里带原文片段（selection_comment），只给能阅读本文的同事看。
  { id: "ac4", article: "a2", author: "u2", at: ago(30), kind: "selection", quote: "后续总量工具的空间正在收窄", body: "这句是全文的落点：降准之后总量工具接近下沿，接下来看结构性工具和财政怎么配合。", likes: 3 },
];

// ── 个人知识：只属于当前用户，管理员也看不到 ──
export const colors = { yellow: "黄", green: "绿", blue: "蓝", pink: "粉" };
export const highlights = [
  { id: "h1", article: "a2", color: "yellow", at: ago(58), ranges: [["p3", "本次降准后，金融机构加权平均存款准备金率约为6.2%"]], status: "resolved" },
  { id: "h2", article: "a2", color: "blue", at: ago(56), ranges: [["p3", "后续总量工具的空间正在收窄。"], ["p4", "这意味着，未来稳增长更可能依靠结构性工具和财政配合"]], status: "resolved" },
  { id: "h3", article: "a2", color: "green", at: ago(54), ranges: [["p6", "DR007将回到政策利率下方运行"]], status: "resolved" },
  { id: "h4", article: "a2", color: "pink", at: ago(60 * 30), ranges: [["p6", "同业存单利率有望下行15至20个基点"]], status: "missing", version: 1 },
  { id: "h5", article: "a1", color: "green", at: ago(60 * 20), ranges: [["p1", "新订单指数回升至50.6%，连续两个月改善"]], status: "resolved" },
  { id: "h6", article: "a3", color: "yellow", at: ago(60 * 40), ranges: [["p2", "城投与产业债的利差保护已经明显分化，票息挖掘需要回到个券层面。"]], status: "resolved" },
];
export const quoteOf = (highlight) => highlight.ranges.map(([, text]) => text).join("");
export const notes = [
  { id: "n1", highlight: "h1", article: "a2", at: ago(57), body: "和 2019 年那轮对比：当时降到 9.4% 之后还降了三次。现在 6.2% 的空间明显更小，写周报时要提醒这一点。" },
  { id: "n2", highlight: "h6", article: "a3", at: ago(60 * 40 - 5), body: "产业债里优先看有息负债率下降的公用事业。和何川的个券池对一下。" },
  { id: "n3", highlight: "h5", article: "a1", at: ago(60 * 20 - 3), body: "新订单改善但价格弱，利润修复滞后，下周 PPI 出来再验证。" },
];
export const folders = [
  { id: "f1", name: "宏观周报", sort: 1 },
  { id: "f2", name: "信用", sort: 2 },
  { id: "f3", name: "港股", sort: 3 },
];
export const bookmarks = [
  { article: "a2", folder: null, at: ago(55) },
  { article: "a1", folder: "f1", at: ago(60 * 20) },
  { article: "a3", folder: "f2", at: ago(60 * 41) },
];
export const saves = [
  { target: "post", id: "p2", at: ago(60 * 16) },
  { target: "post", id: "p9", at: ago(60 * 17) },
  { target: "post", id: "p7", at: ago(60 * 30) },
  { target: "comment", id: "c3", at: ago(32) },
];
// 示例：当前成员赞过的观点。
for (const id of ["p4", "p2", "p8"]) if (postById(id)) postById(id).liked = true;
// 观点上的收藏状态与「我的 · 收藏」同源。
for (const s of saves) if (s.target === "post" && postById(s.id)) postById(s.id).saved = true;
export const history = [
  { article: "a2", at: ago(12), progress: 62, version: 2, opened: 2 },
  { article: "a1", at: ago(60 * 3), progress: 100, version: 2, opened: 1 },
  { article: "a4", at: ago(60 * 5), progress: 100, version: 1, opened: 1 },
  { article: "a3", at: ago(60 * 26), progress: 35, version: 1, opened: 1 },
  { article: "a6", at: ago(60 * 50), progress: 20, version: 1, opened: 1 },
  { article: "a7", at: ago(60 * 52), progress: 80, version: 1, opened: 1 },
];

// ── 消息：后端只支持评论、回复、引用、点赞四类 ──
export const inbox = {
  member: [
    { seq: 9, kind: "reply", actor: "u2", post: "p1", comment: "c2", at: ago(40), excerpt: "DR007 这周已经到 1.65% 了，跨年前大概率还会再下一个台阶。", read: false },
    { seq: 8, kind: "comment", actor: "u5", post: "p1", comment: "c1", at: ago(50), excerpt: "落地时点比市场预期早了两周，资金面这周就会体现。", read: false },
    { seq: 7, kind: "quote", actor: "u2", post: "p13", at: ago(70), excerpt: "接着予安的判断：结构性工具里，PSL 和科技再贷款的额度会比总量降准更有信号意义。", read: false },
    { seq: 6, kind: "like", actor: "u4", post: "p1", at: ago(120), excerpt: "降准落地后，银行间资金宽松还能维持多久？", read: true },
    { seq: 5, kind: "like", actor: "u3", post: "p1", comment: "c4", at: ago(60 * 20), excerpt: "好，我把 PSL 和再贷款额度的季度数据整理出来。", read: true, onComment: true },
    { seq: 4, kind: "comment", actor: "u5", post: "p10", at: ago(60 * 90), excerpt: "这个观点已被作者撤回", read: true, gone: true },
  ],
  admin: [
    { seq: 9, kind: "comment", actor: "u5", post: "p2", comment: "c9", at: ago(60 * 17), excerpt: "同意，但 3 年以内的城投确实没什么利差可挖了。", read: false },
    { seq: 8, kind: "quote", actor: "u5", post: "p6", at: ago(120), excerpt: "同意岚姐的判断。补充一点：产业债里优先看有息负债率在下降的公用事业。", read: false },
    { seq: 7, kind: "like", actor: "u1", post: "p9", at: ago(60 * 17), excerpt: "配置盘可以把久期拉到 3 年附近。", read: true },
  ],
};
export const labels = { comment: "评论了你的观点", reply: "回复了你的评论", quote: "引用了你的观点", like: "赞了你的观点" };

// ── 账号与安全 ──
export const sessions = [
  { id: "s-a", device: "手机浏览器", current: true, created: ago(60 * 48), seen: ago(0.2), expires: now + 5 * 864e5 },
  { id: "s-b", device: "桌面浏览器", current: false, created: ago(60 * 70), seen: ago(60 * 17 + 0), expires: now + 4 * 864e5 },
  { id: "s-c", device: "手机浏览器", current: false, created: ago(60 * 140), seen: ago(60 * 72), expires: now + 1 * 864e5 },
];

// ── 管理 ──
export const reports = [
  { id: "r1", status: "pending", target: "comment", author: "u7", excerpt: "这篇报告的作者明显在带节奏，别信。", where: "观点「降准时点比预期早……」下的评论", reason: "不友善或人身攻击：针对外部研究员的人身评价", reporter: "u2", at: ago(40) },
  { id: "r2", status: "pending", target: "post", author: "u4", excerpt: "听说某城投下周要发展期公告，内部消息先别外传。", where: "企业内部公开", reason: "涉及未公开信息", reporter: "u5", at: ago(95) },
  { id: "r3", status: "dismissed", target: "post", author: "u2", excerpt: "集装箱运价反弹，不等于出口订单已经回暖。", where: "企业内部公开", reason: "内容不实或误导", reporter: "u7", at: ago(60 * 30), reviewer: "u3", decided: ago(60 * 28), note: "属于正常的观点分歧，已附数据来源" },
  { id: "r4", status: "hidden", target: "post", author: "u1", excerpt: "（原文已下架）", where: "企业内部公开", reason: "涉及未公开信息", reporter: "u4", at: ago(60 * 122), reviewer: "u3", decided: ago(60 * 121), note: "包含未经证实的传闻" },
];
export const audit = [
  { id: "e1", actor: "u3", action: "邀请成员", target: "许知行（xu.zhixing）", at: ago(110) },
  { id: "e2", actor: "u3", action: "为成员生成重置码", target: "林珂（reader.lin）", at: ago(60 * 20) },
  { id: "e3", actor: "u3", action: "关闭来源引用", target: "招商宏观", reason: "来源方未授权转载", at: ago(60 * 70) },
  { id: "e4", actor: "u3", action: "停用成员", target: "周然（former.zhou）", reason: "已离职", at: ago(60 * 120) },
  { id: "e5", actor: "u3", action: "将成员加入群组", target: "何川 → 信用研究组", at: ago(60 * 150) },
];
export const groupLog = {
  g1: [
    { actor: "u3", what: "将 苏遥 加入群组", at: ago(60 * 30) },
    { actor: "u3", what: "将群组名称由「宏观组」改为「宏观策略组」", at: ago(60 * 200) },
    { actor: "u3", what: "创建群组，加入 陈予安、林珂", at: ago(60 * 400) },
  ],
  g2: [
    { actor: "u3", what: "将 何川 加入群组", at: ago(60 * 150) },
    { actor: "u8", what: "退出群组", at: ago(60 * 160) },
    { actor: "u3", what: "创建群组，加入 陈予安", at: ago(60 * 420) },
  ],
  g3: [{ actor: "u3", what: "创建群组，加入 顾一鸣、沈霁", at: ago(60 * 380) }],
  g4: [{ actor: "u3", what: "归档群组", at: ago(60 * 24 * 20) }],
};

// ── 信息广场与财经电报（只用于还原正式页面与导航） ──
export const feed = ["a1", "a2", "a5", "a4", "a6", "a3", "a7"];
export const flashes = [
  { at: ago(3), src: "财联社", text: "央行今日开展 3000 亿元 7 天期逆回购操作，中标利率 1.40%，与此前持平。", level: "high" },
  { at: ago(9), src: "金十数据", text: "日本 10 年期国债收益率升至 1.32%，创 2008 年以来新高。" },
  { at: ago(17), src: "财联社", text: "11 月社会消费品零售总额同比增长 3.2%，前值 3.0%。" },
  { at: ago(26), src: "金十数据", text: "美元指数短线走高，日内涨 0.3%，现报 104.6。" },
  { at: ago(41), src: "财联社", text: "多家光伏组件企业宣布 12 月减产，一线厂商开工率降至 55% 左右。" },
];

export const myInbox = () => inbox[session.role === "admin" ? "admin" : "member"];
export const unread = () => myInbox().filter((item) => !item.read).length;
