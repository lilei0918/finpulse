/** 顶部现货基准胶囊。唯一事实源：config/sources.yaml 中的 *.SPOT key。 */
import btcIcon from "./assets/tokens/btc.png";
import ethIcon from "./assets/tokens/eth.png";
import bnbIcon from "./assets/tokens/bnb.png";
import usdcIcon from "./assets/tokens/usdc.png";
import solIcon from "./assets/tokens/sol.png";
import hypeIcon from "./assets/tokens/hype.png";

export type SpotAsset = {
  id: string;
  label: string;
  key: string;
  /** 币安合约交易对，用于价格直达。 */
  contractSymbol: string;
  icon: string;
  color: string;
  /** 显式标记允许与其它条目共用同一个行情 key（默认禁止）。 */
  allowDuplicateKey?: boolean;
  /** 仅在有真实报价且需要倒数展示时使用；没有现货源时不要配置。 */
  invert?: boolean;
  digits?: number;
};

/**
 * 6 个现货基准（USDT 没有真实现货源，已从胶囊中移除）。
 * web/scripts/test-spot-assets.cjs 静态校验 key 与 config/sources.yaml 一致。
 */
export const SPOT_ASSETS: SpotAsset[] = [
  { id: "BTC", label: "Bitcoin", key: "BTCUSDT.SPOT", contractSymbol: "BTCUSDT", icon: btcIcon, color: "#f7931a", digits: 2 },
  { id: "ETH", label: "Ethereum", key: "ETHUSDT.SPOT", contractSymbol: "ETHUSDT", icon: ethIcon, color: "#627eea", digits: 2 },
  { id: "BNB", label: "BNB Chain", key: "BNBUSDT.SPOT", contractSymbol: "BNBUSDT", icon: bnbIcon, color: "#f3ba2f", digits: 2 },
  { id: "USDC", label: "USD Coin", key: "USDCUSDT.SPOT", contractSymbol: "USDCUSDT", icon: usdcIcon, color: "#2775ca", digits: 4 },
  { id: "SOL", label: "Solana", key: "SOLUSDT.SPOT", contractSymbol: "SOLUSDT", icon: solIcon, color: "#9945ff", digits: 2 },
  { id: "HYPE", label: "Hyperliquid", key: "HYPEUSDT.SPOT", contractSymbol: "HYPEUSDT", icon: hypeIcon, color: "#50d2c1", digits: 2 },
];
