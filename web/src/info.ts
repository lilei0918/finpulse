// 标的简介 / 市值（来源：用户的 ai-watchlist.md，文档口径的近似值）。
// 用于：分组列表行「名称后面的一句简介」、K 线图头部的信息行。
// 硬件公司文档未提供市值，故只有简介；需要时在此补充 mcap 即可。

export interface InstrumentInfo {
  brief: string;
  mcap?: string;
}

const RAW: Record<string, InstrumentInfo> = {
  // A. AI 硬件
  NVDA: { brief: "GPU 龙头，AI 链主标的" },
  AVGO: { brief: "定制 ASIC + 网络芯片" },
  AMD: { brief: "GPU / CPU" },
  INTC: { brief: "CPU / 代工" },
  TSM: { brief: "晶圆代工" },
  MU: { brief: "HBM / 存储" },
  SKHYNIX: { brief: "HBM 龙头" },
  SKHY: { brief: "HBM 龙头（SK 海力士）" },
  SNDK: { brief: "NAND / 存储" },
  LITE: { brief: "光模块" },
  AAOI: { brief: "光模块" },
  ZHONGJI: { brief: "光模块（中际旭创）" },
  CXMT: { brief: "存储（长鑫存储）" },
  CRWV: { brief: "算力租赁 neocloud" },
  NBIS: { brief: "算力租赁 neocloud" },
  DELL: { brief: "AI 服务器" },
  ORCL: { brief: "OCI 云" },
  MSFT: { brief: "超大规模云厂商" },
  GOOGL: { brief: "超大规模云厂商" },
  AMZN: { brief: "超大规模云厂商" },
  META: { brief: "超大规模云厂商" },
  TSLA: { brief: "Dojo / 机器人 / 自动驾驶算力" },
  QQQ: { brief: "纳指 ETF" },
  TQQQ: { brief: "纳指 3x 做多" },
  SQQQ: { brief: "纳指 3x 做空" },
  SOXL: { brief: "半导体 3x 做多" },
  SOXS: { brief: "半导体 3x 做空" },
  MINIMAX: { brief: "多模态大模型（未上市映射）" },
  ZHIPU: { brief: "智谱 GLM 大模型，已上市" },
  OPENAI: { brief: "大模型（未上市映射）" },
  UNITREE: { brief: "宇树科技，人形与四足机器人，已上市" },
  ANT: { brief: "Anthropic，Claude 开发商" },

  // B1. 智能网络 / 模型层
  NEAR: { brief: "L1，「用户拥有的 AI」、智能体工具", mcap: "约 35–41 亿美元" },
  TAO: { brief: "去中心化机器学习网络，子网奖励", mcap: "约 18–22 亿美元" },
  ICP: { brief: "链上应用与 AI 推理", mcap: "约 11 亿美元" },
  VVV: { brief: "隐私 AI 聊天应用", mcap: "约 10–13 亿美元" },
  FET: { brief: "ASI 联盟（Fetch.ai + SingularityNET + Ocean）", mcap: "约 2.6–2.9 亿美元" },

  // B2. 算力 / DePIN
  RENDER: { brief: "GPU 渲染 + AI 推理", mcap: "约 7–7.6 亿美元" },
  AKT: { brief: "去中心化云算力租赁", mcap: "约 1.5 亿美元" },
  IO: { brief: "GPU 算力市场", mcap: "约 6–7 千万美元" },
  ATH: { brief: "GPU 云", mcap: "约 1.1 亿美元" },
  "0G": { brief: "AI 专用 L1", mcap: "约 1.4 亿美元" },

  // B3. AI 智能体
  VIRTUAL: { brief: "链上 AI 智能体发行与共治平台", mcap: "约 2.4 亿美元" },
  GOAT: { brief: "Truth Terminal 概念智能体币", mcap: "小市值" },
  AIXBT: { brief: "AI 分析智能体", mcap: "小市值" },
  ACT: { brief: "智能体", mcap: "小市值" },
  COOKIE: { brief: "智能体数据", mcap: "小市值" },
  ZEREBRO: { brief: "智能体", mcap: "小市值" },

  // B4. 数据层
  GRASS: { brief: "卖带宽 / 网页数据给 AI 训练", mcap: "约 4.4 亿美元" },
  GRT: { brief: "链上数据索引", mcap: "约 1.8 亿美元" },
  AR: { brief: "永久存储 + AO 计算", mcap: "约 1.5 亿美元" },
  FIL: { brief: "存储，AI 数据层" },
  VANA: { brief: "数据 DAO", mcap: "约 2800 万美元" },

  // B5. 其他
  WLD: { brief: "身份验证，AI 时代人格证明" },
  LINK: { brief: "预言机（常被列入 AI 分类，本质不是 AI）", mcap: "约 71–74 亿美元" },
  EIGEN: { brief: "再质押，向 AI 方向布局" },
  KAITO: { brief: "InfoFi / 注意力数据", mcap: "约 6800 万美元" },

  // 用户原有的非 AI 标的（简介便于 K 线信息行；避免与名称重复）
  BTC: { brief: "市值最大的加密资产" },
  ETH: { brief: "智能合约平台龙头" },
  SOL: { brief: "高性能 L1" },
  XRP: { brief: "跨境支付代币" },
  BNB: { brief: "币安生态代币" },
  HYPE: { brief: "衍生品 DEX" },
  AAPL: { brief: "消费电子" },
  MSTR: { brief: "比特币持仓公司" },
  TENCENT: { brief: "互联网 / 游戏" },
  SPX: { brief: "标普 500 指数" },
  XAU: { brief: "黄金" },
  XAG: { brief: "白银" },
  UVXY: { brief: "波动率 1.5x 做多 ETF" },
  MUU: { brief: "美光 2x 做多 ETF" },
  BRETT: { brief: "Base 链 Meme" },
  SPCX: { brief: "太空概念映射" },
};

function normalize(symbol: string): string {
  return String(symbol || "")
    .replace(/^US\./i, "")
    .replace(/\.US$/i, "")
    .replace(/USDT$/i, "")
    .toUpperCase();
}

export function infoFor(symbol: string): InstrumentInfo | undefined {
  return RAW[normalize(symbol)];
}

// 股票/金属等（非币安现货）标的的 TradingView logo slug（已实测可用的）。
export const TV_SLUG: Record<string, string> = {
  NVDA: "nvidia",
  AAPL: "apple",
  TSLA: "tesla",
  MSFT: "microsoft",
  GOOGL: "alphabet",
  AMZN: "amazon",
  META: "meta-platforms",
  AVGO: "broadcom",
  AMD: "advanced-micro-devices",
  INTC: "intel",
  TSM: "taiwan-semiconductor",
  MU: "micron-technology",
  DELL: "dell",
  ORCL: "oracle",
  MSTR: "microstrategy",
  CRWV: "coreweave",
  SNDK: "sandisk",
  AAOI: "applied-optoelectronics",
  ZHONGJI: "zhongji-innolight",
  TENCENT: "tencent",
  XAU: "gold",
  XAG: "silver",
};
