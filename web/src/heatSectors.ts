/** 热力图的一级板块定义：固定顺序、等面积展示，图标/颜色只用于视觉区分。 */
export interface HeatSector {
  id: string;
  name: string;
  color: string;
  icon: string;
}

export const HEAT_SECTORS: HeatSector[] = [
  { id: "crypto", name: "加密", color: "var(--amber)", icon: "bitcoin" },
  { id: "semiconductor", name: "半导体", color: "var(--violet)", icon: "cpu" },
  { id: "cloud", name: "云计算", color: "var(--blue)", icon: "cloud" },
  { id: "ai-software", name: "AI软件", color: "color-mix(in srgb, var(--violet) 62%, var(--blue))", icon: "brain" },
  { id: "ai-infra", name: "AI硬件", color: "color-mix(in srgb, var(--blue) 64%, var(--accent))", icon: "server" },
  { id: "optical", name: "光通信", color: "var(--accent)", icon: "cable" },
  { id: "cybersecurity", name: "网络安全", color: "var(--down-green)", icon: "shield" },
  { id: "web3", name: "Web3", color: "color-mix(in srgb, var(--amber) 68%, var(--tangerine))", icon: "blocks" },
  { id: "crypto-ai", name: "加密AI", color: "color-mix(in srgb, var(--violet) 55%, var(--amber))", icon: "sparkles" },
  { id: "power", name: "电力储能", color: "color-mix(in srgb, var(--accent) 55%, var(--amber))", icon: "zap" },
  { id: "nuclear", name: "核能", color: "var(--down-green)", icon: "atom" },
  { id: "oil", name: "油气", color: "var(--muted)", icon: "fuel" },
  { id: "resources", name: "资源", color: "var(--tangerine)", icon: "gem" },
  { id: "industrials", name: "工业制造", color: "color-mix(in srgb, var(--muted) 60%, var(--tangerine))", icon: "factory" },
  { id: "internet", name: "互联网", color: "var(--up-red)", icon: "globe" },
  { id: "media", name: "传媒", color: "color-mix(in srgb, var(--up-red) 55%, var(--tangerine))", icon: "film" },
  { id: "consumer", name: "消费", color: "var(--tangerine)", icon: "shopping" },
  { id: "auto", name: "汽车", color: "color-mix(in srgb, var(--blue) 55%, var(--accent))", icon: "car" },
  { id: "banks", name: "银行券商", color: "var(--down-green)", icon: "bank" },
  { id: "payments", name: "支付", color: "color-mix(in srgb, var(--accent) 55%, var(--down-green))", icon: "card" },
  { id: "crypto-finance", name: "加密金融", color: "color-mix(in srgb, var(--amber) 60%, var(--tangerine))", icon: "exchange" },
  { id: "stablecoin", name: "稳定币", color: "color-mix(in srgb, var(--down-green) 55%, var(--amber))", icon: "coins" },
  { id: "defense", name: "军工航天", color: "var(--muted)", icon: "rocket" },
  { id: "robotics", name: "机器人", color: "var(--violet)", icon: "bot" },
  { id: "quantum", name: "量子", color: "color-mix(in srgb, var(--violet) 55%, var(--blue))", icon: "orbit" },
  { id: "pharma", name: "医药", color: "var(--up-red)", icon: "pill" },
  { id: "healthcare", name: "医疗服务", color: "color-mix(in srgb, var(--up-red) 55%, var(--tangerine))", icon: "heart" },
  { id: "broad-etf", name: "宽基ETF", color: "var(--blue)", icon: "pie" },
  { id: "sector-etf", name: "行业ETF", color: "color-mix(in srgb, var(--blue) 55%, var(--violet))", icon: "layers" },
  { id: "leveraged-etf", name: "杠杆ETF", color: "var(--violet)", icon: "trend" },
  { id: "precious-metal", name: "贵金属", color: "var(--amber)", icon: "gem" },
  { id: "commodity", name: "商品", color: "var(--tangerine)", icon: "package" },
  { id: "forex", name: "外汇", color: "color-mix(in srgb, var(--accent) 55%, var(--blue))", icon: "currency" },
  { id: "other", name: "其他", color: "var(--muted)", icon: "grid" },
];

const BY_ID = new Map(HEAT_SECTORS.map((sector) => [sector.id, sector]));

export function sectorById(id: string): HeatSector {
  return BY_ID.get(id) || BY_ID.get("other")!;
}

/**
 * 把分类表的 primary/sub_category 映射到热力图板块。
 * 只做展示分组，不改变原始分类；未知分类统一落到「其他」。
 */
export function sectorFor(primary: string, sub: string): HeatSector {
  const p = String(primary || "");
  const s = String(sub || "");
  if (p === "AI芯片与半导体") return BY_ID.get("semiconductor")!;
  if (p === "AI硬件与数据中心") {
    return BY_ID.get(s === "光通信与CPO" || s === "高速互连与网络设备" ? "optical" : "ai-infra")!;
  }
  if (p === "AI算力云、模型与软件") {
    if (s === "大型云计算与AI平台" || s === "独立GPU算力云（NeoCloud）") return BY_ID.get("cloud")!;
    if (s === "网络安全与边缘计算") return BY_ID.get("cybersecurity")!;
    return BY_ID.get("ai-software")!;
  }
  if (p === "加密货币与Web3") {
    if (s === "核心加密资产") return BY_ID.get("crypto")!;
    if (s.startsWith("AI")) return BY_ID.get("crypto-ai")!;
    return BY_ID.get("web3")!;
  }
  if (p === "电力、能源与关键矿产") {
    if (s === "核能与小型核反应堆") return BY_ID.get("nuclear")!;
    if (s === "石油天然气企业") return BY_ID.get("oil")!;
    if (s === "发电与电力设备" || s === "储能与电网") return BY_ID.get("power")!;
    if (s === "工业制造与工程机械") return BY_ID.get("industrials")!;
    return BY_ID.get("resources")!;
  }
  if (p === "互联网与消费") {
    if (s === "游戏、传媒与娱乐" || s === "社交媒体与广告") return BY_ID.get("media")!;
    if (s === "汽车与新能源汽车") return BY_ID.get("auto")!;
    if (s === "中国互联网与电商" || s === "海外互联网与服务平台") return BY_ID.get("internet")!;
    return BY_ID.get("consumer")!;
  }
  if (p === "金融与加密金融") {
    if (s === "银行、投行与资管") return BY_ID.get("banks")!;
    if (s === "支付与金融科技") return BY_ID.get("payments")!;
    if (s === "稳定币与RWA") return BY_ID.get("stablecoin")!;
    if (s === "加密交易所与券商" || s === "数字资产财库与相关证券" || s === "比特币矿业与算力转型") {
      return BY_ID.get("crypto-finance")!;
    }
    return BY_ID.get("other")!;
  }
  if (p === "航天、国防与前沿科技") {
    if (s === "人形机器人与具身智能") return BY_ID.get("robotics")!;
    if (s === "量子计算") return BY_ID.get("quantum")!;
    return BY_ID.get("defense")!;
  }
  if (p === "医疗健康") {
    if (s === "GLP-1与减重药" || s === "制药与生物科技") return BY_ID.get("pharma")!;
    return BY_ID.get("healthcare")!;
  }
  if (p === "指数、ETF与杠杆产品") {
    if (s === "美国宽基ETF" || s === "亚洲市场ETF" || s === "其他区域ETF") return BY_ID.get("broad-etf")!;
    if (s.includes("杠杆") || s.includes("反向") || s === "波动率产品" || s === "国债杠杆ETF") return BY_ID.get("leveraged-etf")!;
    return BY_ID.get("sector-etf")!;
  }
  if (p === "大宗商品与外汇") {
    if (s === "贵金属") return BY_ID.get("precious-metal")!;
    if (s === "外汇") return BY_ID.get("forex")!;
    return BY_ID.get("commodity")!;
  }
  return BY_ID.get("other")!;
}
