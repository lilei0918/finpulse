/** 顶部现货基准胶囊。唯一事实源：config/sources.yaml 中的 *.SPOT key。 */
import btcIcon from "./assets/tokens/btc.png";
import ethIcon from "./assets/tokens/eth.png";
import usdcIcon from "./assets/tokens/usdc.png";

export type SpotAsset = {
  id: string;
  label: string;
  key: string;
  icon: string;
  color: string;
  /** 显式标记允许与其它条目共用同一个行情 key（默认禁止）。 */
  allowDuplicateKey?: boolean;
  /** 仅在有真实报价且需要倒数展示时使用；没有现货源时不要配置。 */
  invert?: boolean;
  digits?: number;
};

/**
 * 顶部现货条只保留 3 个基准：BTC / ETH / USDC（USDT 没有真实现货源，已从胶囊中移除）。
 * 其余位置由股指期货胶囊（IndexFuturesPills）补齐。
 * web/scripts/test-spot-assets.cjs 静态校验 key 与 config/sources.yaml 一致。
 */
export const SPOT_ASSETS: SpotAsset[] = [
  { id: "BTC", label: "Bitcoin", key: "BTCUSDT.SPOT", icon: btcIcon, color: "#f7931a", digits: 2 },
  { id: "ETH", label: "Ethereum", key: "ETHUSDT.SPOT", icon: ethIcon, color: "#627eea", digits: 2 },
  { id: "USDC", label: "USD Coin", key: "USDCUSDT.SPOT", icon: usdcIcon, color: "#2775ca", digits: 4 },
];
