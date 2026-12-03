/**
 * 市场桶（胶囊口径）：把展示项归到「加密 / 美股 / A股 / 港股 / 其他」五类。
 *
 * 这个模块**不 import store.ts**——胶囊、侧栏过滤、命令面板、异动条都要用它，
 * 一旦把 zustand 拖进纯逻辑路径，`tsc -p tsconfig.search-tests.json` 之类的
 * 纯逻辑测试就没法编译了。它只依赖 `classification.ts`（纯数据表）。
 *
 * 归属优先级（与侧栏「全部 → 市场」视图同源）：
 *   1. 分类表 `marketOf()`：CRYPTO / US / CN / HK 直接命中；
 *   2. 展示项 `tag` 兜底（分类表漏收的项，如 `000300.SS` 沪深300 的 tag 是「A股」）；
 *   3. 展示项 `market` 字段兜底（tag 缺失时）；
 *   4. 都判不出来 → `other`（`other` 永不出现在胶囊里，只用于过滤兜底）。
 *
 * 已知差异（接受，见 docs/UX_P0_IMPLEMENTATION.md §7.4）：分类表未收录的标的
 * （如 `000300.SS`）在胶囊口径下按 tag 归入 A股，在「全部 → 市场」视图里落在
 * 「欧洲及其他」。两处口径不追求完全一致，避免重新生成 classification.generated.json。
 */
import { marketOf } from "./classification";
import type { MetaItem } from "./types";

/** 市场桶。`other` 只用于过滤兜底，不渲染胶囊。 */
export type MarketBucket = "crypto" | "us" | "cn" | "hk" | "other";

/** 胶囊可选中的市场（`other` 被排除）。 */
export type RibbonMarket = Exclude<MarketBucket, "other">;

/** 市场过滤焦点。`solo` 为 true 时写盘持久化（Alt+点击）。 */
export interface MarketFocus {
  market: RibbonMarket;
  solo: boolean;
}

/** 顶栏 4 个胶囊的静态配置（顺序即渲染顺序）。 */
export const RIBBON_MARKETS: { id: RibbonMarket; label: string; short: string }[] = [
  { id: "crypto", label: "加密", short: "加密" },
  { id: "us", label: "美股", short: "美股" },
  { id: "cn", label: "A股", short: "A股" },
  { id: "hk", label: "港股", short: "港股" },
];

/** 分类表的 underlying_market → 市场桶。表外的值走 tag 兜底。 */
const CLASSIFICATION_BUCKETS: Record<string, MarketBucket> = {
  CRYPTO: "crypto",
  US: "us",
  CN: "cn",
  HK: "hk",
};

/** 展示项 tag → 市场桶。`商品` / `韩国` / `盘前` / `宏观` 都属于「其他」。 */
const TAG_BUCKETS: Record<string, MarketBucket> = {
  加密: "crypto",
  美股: "us",
  A股: "cn",
  港股: "hk",
  商品: "other",
  韩国: "other",
  盘前: "other",
  宏观: "other",
  自选: "other",
};

/** 展示项 market 字段 → 市场桶。 */
const MARKET_BUCKETS: Record<string, MarketBucket> = {
  crypto: "crypto",
  us: "us",
  us_perp: "us",
  cn: "cn",
  hk: "hk",
};

/**
 * 把行情代码还原成分类表里的键。
 *
 * 分类表的键是「标的代码」：`BTC` / `NVDA` / `0700` / `600519`；
 * 而展示项 symbol 带市场后缀：`BTCUSDT` / `NVDAUSDT` / `0700.HK` / `600519.SS`。
 * 这里统一裁掉后缀，让 `marketOf()` 能命中。
 */
export function classificationSymbol(symbol: string): string {
  const upper = String(symbol || "").toUpperCase();
  // `.PERP` / `.WATCH` 这类合约后缀先裁掉，再裁交易所后缀（`.HK` / `.SS` / `.SZ` …）。
  const withoutMarketSuffix = upper.split(".")[0] || "";
  const withoutQuote = withoutMarketSuffix.endsWith("USDT")
    ? withoutMarketSuffix.slice(0, -4)
    : withoutMarketSuffix;
  // 港股行情用 5 位数字（00700），分类表用 4 位（0700）。
  if (/^\d{5}$/.test(withoutQuote)) return withoutQuote.slice(1);
  return withoutQuote;
}

/** 判定一个展示项属于哪个市场桶。 */
export function bucketOf(item: MetaItem): MarketBucket {
  const classified = CLASSIFICATION_BUCKETS[marketOf(classificationSymbol(item.symbol || item.key))];
  if (classified) return classified;
  const byTag = TAG_BUCKETS[String(item.tag || "").trim()];
  if (byTag) return byTag;
  const byMarket = MARKET_BUCKETS[String(item.market || "").trim()];
  if (byMarket) return byMarket;
  return "other";
}

/** 市场桶的中文名（胶囊标签、过滤 chip 共用）。 */
export function bucketLabel(bucket: MarketBucket): string {
  switch (bucket) {
    case "crypto":
      return "加密";
    case "us":
      return "美股";
    case "cn":
      return "A股";
    case "hk":
      return "港股";
    default:
      return "其他市场";
  }
}
