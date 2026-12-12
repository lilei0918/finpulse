/**
 * Fiapp 热力图配色（2026-12-12 实测复刻）。
 *
 * 参数来源：实测 https://fiapp.pro/zh/markets 的色块 computed style（oklab），
 * 反解出「oklab 线性插值 + ±3% 截断」模型，验证误差 ≤4/255：
 *
 *   上涨：oklab(#152618) → oklab(#269B4C)
 *   下跌：oklab(#2E1B1A) → oklab(#C25B5A)
 *   t = clamp(|涨跌幅| / 3, 0, 1)       ← 超过 3% 一律取端点色
 *
 * 注意：这是**Fiapp 的国际市场配色（绿涨红跌）**，与 FP 全局的「红涨绿跌」相互独立，
 * 页面提供开关；本模块只负责算色，不决定方向。
 */

export interface Rgb {
  r: number;
  g: number;
  b: number;
}

export function parseColor(color: string): Rgb {
  const value = color.trim();
  const rgb = value.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)/);
  if (rgb) return { r: Number(rgb[1]), g: Number(rgb[2]), b: Number(rgb[3]) };
  const hex = value.replace("#", "");
  const full = hex.length === 3 ? hex.split("").map((c) => c + c).join("") : hex;
  const n = Number.parseInt(full.slice(0, 6) || "000000", 16);
  return { r: (n >> 16) & 255, g: (n >> 8) & 255, b: n & 255 };
}

function toHex(rgb: Rgb): string {
  const hex = (v: number) => Math.max(0, Math.min(255, Math.round(v))).toString(16).padStart(2, "0").toUpperCase();
  return `#${hex(rgb.r)}${hex(rgb.g)}${hex(rgb.b)}`;
}

/** sRGB → Oklab。 */
export function toOklab(color: string): [number, number, number] {
  const { r, g, b } = parseColor(color);
  const lin = (c: number) => {
    const v = c / 255;
    return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  };
  const [R, G, B] = [lin(r), lin(g), lin(b)];
  const l = 0.4122214708 * R + 0.5363325363 * G + 0.0514459929 * B;
  const m = 0.2119034982 * R + 0.6806995451 * G + 0.1073969566 * B;
  const s = 0.0883024619 * R + 0.2817188376 * G + 0.6299787005 * B;
  const [l_, m_, s_] = [Math.cbrt(l), Math.cbrt(m), Math.cbrt(s)];
  return [
    0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_,
    1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_,
    0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_,
  ];
}

/** Oklab → sRGB。 */
export function fromOklab(L: number, a: number, b: number): Rgb {
  const l_ = L + 0.3963377774 * a + 0.2158037573 * b;
  const m_ = L - 0.1055613458 * a - 0.0638541728 * b;
  const s_ = L - 0.0894841775 * a - 1.2914855480 * b;
  const [l, m, s] = [l_ ** 3, m_ ** 3, s_ ** 3];
  const r = 4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s;
  const g = -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s;
  const bb = -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s;
  const enc = (c: number) => {
    const v = Math.max(0, Math.min(1, c));
    return v <= 0.0031308 ? v * 12.92 : 1.055 * v ** (1 / 2.4) - 0.055;
  };
  return { r: enc(r) * 255, g: enc(g) * 255, b: enc(bb) * 255 };
}

/** 实测端点色。 */
export const FIAAP_UP = { from: "#152618", to: "#269B4C" };
export const FIAAP_DOWN = { from: "#2E1B1A", to: "#C25B5A" };
/** 色阶饱和点：±3% 之后不再变化（实测 -3.00% 与 -24.96% 同色）。 */
export const FIAAP_CLAMP = 3;

export interface FiaapScale {
  /** true = 绿涨红跌（Fiapp 国际市场默认）；false = 红涨绿跌。 */
  greenUp: boolean;
}

/**
 * 涨跌幅 → 色块颜色。
 *
 * 用 oklab 插值而不是 sRGB 插值：sRGB 线性混合在中段会发灰，
 * 与实测值差 20+ 个色阶（实测反解证明参考站走的是 oklab）。
 */
export function fiaapColor(change: number, scale: FiaapScale = { greenUp: true }): string {
  if (!Number.isFinite(change)) return "#141414";
  const t = Math.max(0, Math.min(1, Math.abs(change) / FIAAP_CLAMP));
  const rising = change >= 0;
  const upSide = scale.greenUp ? rising : !rising;
  const ends = upSide ? FIAAP_UP : FIAAP_DOWN;
  const from = toOklab(ends.from);
  const to = toOklab(ends.to);
  const mixLab = (i: number) => from[i] + (to[i] - from[i]) * t;
  return toHex(fromOklab(mixLab(0), mixLab(1), mixLab(2)));
}

/** 相对亮度，用于判断是否需要换字色（Fiapp 色块都够深，实测统一用浅字）。 */
export function luminance(color: string): number {
  const { r, g, b } = parseColor(color);
  const f = (c: number) => {
    const v = c / 255;
    return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
}

export function contrastRatio(a: string, b: string): number {
  const la = luminance(a);
  const lb = luminance(b);
  const hi = Math.max(la, lb);
  const lo = Math.min(la, lb);
  return (hi + 0.05) / (lo + 0.05);
}
