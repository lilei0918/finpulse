/**
 * 行业分组：把 FP 现有的 36 个细分板块归并成 Fiapp 风格的行业。
 *
 * 参考站 https://fiapp.pro/zh/markets 的一级节点是**行业**（信息技术 / 宽基指数 ETF /
 * 可选消费 / 金融 / 医疗保健 / 杠杆与反向 ETF …），市场（美股/加密/A股）是页面顶部的
 * 切换条件而不是热力图分组。用户明确要求改成这个结构。
 *
 * 这里做两件事：
 * 1. 细分板块 → 行业 的映射（只做归并，不新增事实）
 * 2. 从标的名识别 ETF 类别（宽基 / 行业主题 / 杠杆反向）——ETF 不属于任何行业
 *
 * 保持纯函数：输入 (sectorId, label, market) 输出行业 id，便于单测锁定。
 */

export interface Industry {
  id: string;
  name: string;
}

/** 展示顺序参照参考站（信息技术在最前，杠杆反向靠后）。 */
export const INDUSTRIES: Industry[] = [
  { id: "tech", name: "信息技术" },
  { id: "broad-etf", name: "宽基指数 ETF" },
  { id: "consumer-disc", name: "可选消费" },
  { id: "sector-etf", name: "行业主题 ETF" },
  { id: "telecom", name: "通信服务" },
  { id: "industrial", name: "工业" },
  { id: "financial", name: "金融" },
  { id: "health", name: "医疗保健" },
  { id: "leveraged-etf", name: "杠杆与反向 ETF" },
  { id: "consumer-staple", name: "必需消费" },
  { id: "energy", name: "能源" },
  { id: "materials", name: "原材料" },
  { id: "utilities", name: "公用事业" },
  { id: "realestate", name: "房地产" },
  { id: "crypto", name: "加密货币" },
  { id: "other", name: "其他" },
];

const INDUSTRY_NAME = new Map(INDUSTRIES.map((i) => [i.id, i.name]));

/** FP 细分板块 → Fiapp 行业。未列出的落到 other。 */
const SECTOR_TO_INDUSTRY: Record<string, string> = {
  semiconductor: "tech",
  "ai-infra": "tech",
  optical: "tech",
  cybersecurity: "tech",
  cloud: "tech",
  "ai-software": "tech",
  quantum: "tech",
  robotics: "industrial",
  internet: "telecom",
  media: "telecom",
  crypto: "crypto",
  web3: "crypto",
  "crypto-ai": "crypto",
  stablecoin: "crypto",
  "crypto-finance": "crypto",
  consumer: "consumer-disc",
  auto: "consumer-disc",
  banks: "financial",
  payments: "financial",
  power: "utilities",
  nuclear: "utilities",
  oil: "energy",
  resources: "materials",
  "precious-metal": "materials",
  commodity: "materials",
  forex: "financial",
  industrials: "industrial",
  defense: "industrial",
  pharma: "health",
  healthcare: "health",
  "broad-etf": "broad-etf",
  "sector-etf": "sector-etf",
  "leveraged-etf": "leveraged-etf",
  other: "other",
};

/** ETF 关键词：做多/做空/倍数/ETF/指数。 */
const LEVERAGED = /(做多|做空|倍|bull|bear|[0-9]x\b)/i;
const BROAD = /(标普|纳斯达克|道琼斯|罗素|宽基|全市场|spy|qqq|voo|vti|iwm|dia|300ETF|500ETF)/i;

export interface ClassifyInput {
  /** FP 的细分板块 id（可能为空）。 */
  sectorId?: string | null;
  /** 展示名，用于 ETF 兜底识别。 */
  label?: string;
  market?: string;
}

/**
 * 归类到行业。
 *
 * 顺序很重要：先判 ETF 类别（杠杆 > 宽基 > 行业主题），再按细分板块归并。
 * 因为「半导体3倍做多ETF」这种既在半导体板块、又在杠杆 ETF 里，
 * 参考站把它放在「杠杆与反向 ETF」，所以 ETF 判定优先。
 */
export function industryOf(input: ClassifyInput): string {
  const label = String(input.label || "");
  const sectorId = String(input.sectorId || "");
  const isEtf = /ETF/i.test(label) || sectorId.endsWith("-etf");

  if (isEtf) {
    if (LEVERAGED.test(label) || sectorId === "leveraged-etf") return "leveraged-etf";
    if (BROAD.test(label) || sectorId === "broad-etf") return "broad-etf";
    return "sector-etf";
  }
  if (input.market === "crypto" || sectorId.startsWith("crypto") || sectorId === "web3") return "crypto";
  return SECTOR_TO_INDUSTRY[sectorId] || "other";
}

export function industryName(id: string): string {
  return INDUSTRY_NAME.get(id) || "其他";
}

/** 行业排序权重：未在 INDUSTRIES 里的排最后。 */
export function industryOrder(id: string): number {
  const index = INDUSTRIES.findIndex((i) => i.id === id);
  return index < 0 ? INDUSTRIES.length : index;
}
