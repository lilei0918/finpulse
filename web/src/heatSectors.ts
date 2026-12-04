/** 热力图的一级板块定义：固定顺序、等面积展示，图标/颜色只用于视觉区分。 */
export interface HeatSector {
  id: string;
  name: string;
  color: string;
  icon: string;
}

export const HEAT_SECTORS: HeatSector[] = [
  { id: "crypto", name: "加密", color: "#f7931a", icon: "bitcoin" },
  { id: "semiconductor", name: "半导体", color: "#8b5cf6", icon: "cpu" },
  { id: "cloud", name: "云计算", color: "#3b82f6", icon: "cloud" },
  { id: "ai-software", name: "AI软件", color: "#6366f1", icon: "brain" },
  { id: "ai-infra", name: "AI硬件", color: "#0ea5e9", icon: "server" },
  { id: "optical", name: "光通信", color: "#06b6d4", icon: "cable" },
  { id: "cybersecurity", name: "网络安全", color: "#14b8a6", icon: "shield" },
  { id: "web3", name: "Web3", color: "#f59e0b", icon: "blocks" },
  { id: "crypto-ai", name: "加密AI", color: "#d946ef", icon: "sparkles" },
  { id: "power", name: "电力储能", color: "#84cc16", icon: "zap" },
  { id: "nuclear", name: "核能", color: "#22c55e", icon: "atom" },
  { id: "oil", name: "油气", color: "#64748b", icon: "fuel" },
  { id: "resources", name: "资源", color: "#a16207", icon: "gem" },
  { id: "internet", name: "互联网", color: "#ec4899", icon: "globe" },
  { id: "media", name: "传媒", color: "#f43f5e", icon: "film" },
  { id: "consumer", name: "消费", color: "#fb7185", icon: "shopping" },
  { id: "auto", name: "汽车", color: "#0284c7", icon: "car" },
  { id: "banks", name: "银行券商", color: "#059669", icon: "bank" },
  { id: "payments", name: "支付", color: "#10b981", icon: "card" },
  { id: "crypto-finance", name: "加密金融", color: "#eab308", icon: "exchange" },
  { id: "stablecoin", name: "稳定币", color: "#65a30d", icon: "coins" },
  { id: "defense", name: "军工航天", color: "#475569", icon: "rocket" },
  { id: "robotics", name: "机器人", color: "#9333ea", icon: "bot" },
  { id: "quantum", name: "量子", color: "#7c3aed", icon: "orbit" },
  { id: "pharma", name: "医药", color: "#dc2626", icon: "pill" },
  { id: "healthcare", name: "医疗服务", color: "#ef4444", icon: "heart" },
  { id: "broad-etf", name: "宽基ETF", color: "#4338ca", icon: "pie" },
  { id: "sector-etf", name: "行业ETF", color: "#4f46e5", icon: "layers" },
  { id: "leveraged-etf", name: "杠杆ETF", color: "#7c3aed", icon: "trend" },
  { id: "precious-metal", name: "贵金属", color: "#d97706", icon: "gem" },
  { id: "commodity", name: "商品", color: "#b45309", icon: "package" },
  { id: "forex", name: "外汇", color: "#0891b2", icon: "currency" },
  { id: "other", name: "其他", color: "#64748b", icon: "grid" },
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
