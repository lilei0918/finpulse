/**
 * 金融数字格式化的唯一来源。
 *
 * 约定：缺失值（null / undefined / NaN / Infinity）一律返回「—」，绝不格式化成 0 ——
 * 0 是一个真实读数，和「没有数据」不是一回事。
 * 纯函数、不依赖 React 与 store，可在 node 测试里直接跑。
 */

export function fmtPrice(x: number | null | undefined): string {
  if (x == null || !Number.isFinite(Number(x))) return "—";
  const n = Number(x);
  const abs = Math.abs(n);
  const dec = abs >= 100 ? 2 : abs >= 1 ? 3 : abs >= 0.01 ? 5 : 8;
  return n.toLocaleString("en-US", { minimumFractionDigits: dec, maximumFractionDigits: dec });
}

export function fmtPct(x: number | null | undefined): string {
  if (x == null || !Number.isFinite(Number(x))) return "—";
  const n = Number(x);
  return `${n > 0 ? "+" : ""}${n.toFixed(2)}%`;
}

export function fmtQty(n: number | null | undefined): string {
  if (n == null || !Number.isFinite(Number(n))) return "—";
  return Math.abs(Number(n)).toLocaleString("en-US", { maximumFractionDigits: 6 });
}

export function fmtCompact(x: number | null | undefined): string {
  if (x == null || !Number.isFinite(Number(x))) return "—";
  const n = Number(x);
  const a = Math.abs(n);
  if (a >= 1e12) return `${(n / 1e12).toFixed(2)}T`;
  if (a >= 1e9) return `${(n / 1e9).toFixed(2)}B`;
  if (a >= 1e6) return `${(n / 1e6).toFixed(2)}M`;
  if (a >= 1e3) return `${(n / 1e3).toFixed(1)}K`;
  return n.toFixed(0);
}
