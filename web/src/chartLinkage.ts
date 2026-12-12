/**
 * 自选列表 ↔ 图卡的联动决策（纯函数，便于单测）。
 *
 * 规则来自两次真实 bug：
 * 1. 点击列表里"已经在某张可见图里"的标的时，如果直接把焦点图替换掉，
 *    四图会出现两个一样的标的（实测：点 NVDAUSDT 后槽 0 和槽 2 都是它）。
 *    → 已有可见槽位时，应该**聚焦那张**，不动标的。
 * 2. 布局变窄（四图→双图）时焦点若停在隐藏槽位，用户看到"两张图都不是激活态"。
 *    → 焦点必须收敛到可见槽位。
 */

/**
 * 标的身份：去掉"命名空间后缀"。
 *
 * 同一个标的在系统里可能有两份 key：
 * - 图卡来自 TradFi 目录 → `XAUUSDT.PERP`
 * - 自选列表来自后端元数据 → `XAUUSDT.WATCH`
 * 两者是**同一个标的**。以前直接用字符串比较，导致：
 * - 点列表项匹配不到图卡 → 重复占两张图
 * - 点图卡匹配不到列表行 → 列表不高亮
 *
 * 只裁 `.PERP` / `.WATCH` 这类命名空间，**不碰** `.HK` / `.SS` 这类交易所后缀
 * （0700.HK 与 0700.SS 是不同标的）。
 */
export function instrumentId(key: string): string {
  return String(key || "").replace(/\.(PERP|WATCH)$/i, "");
}

/** 两个 key 是否指向同一个标的。 */
export function sameInstrument(a: string | null | undefined, b: string | null | undefined): boolean {
  if (!a || !b) return false;
  return instrumentId(a) === instrumentId(b);
}

export interface CardTargetInput {
  /** 当前四张图的标的 key。 */
  chartKeys: string[];
  /** 当前焦点槽位。 */
  activeIndex: number;
  /** 被点击的标的 key。 */
  key: string;
  /** 当前布局实际可见的槽位数（1/2/3/4）。 */
  slotCount: number;
  /** 单图模式：只有焦点槽位可见。 */
  singleLayout: boolean;
}

export type CardTarget =
  | { kind: "focus"; index: number }
  | { kind: "replace"; index: number };

/** 决定点击某个标的时应该"聚焦已有图"还是"替换焦点图"。 */
export function resolveCardTarget(input: CardTargetInput): CardTarget {
  const { chartKeys, activeIndex, key, slotCount, singleLayout } = input;
  // 按"标的身份"找，而不是按 key 字符串：同一个标的可能有 .PERP / .WATCH 两份。
  const existing = chartKeys.findIndex((k) => sameInstrument(k, key));

  if (existing < 0) return { kind: "replace", index: activeIndex };

  // 单图模式：只有焦点槽位可见；若点击的正是它，聚焦即可，否则替换。
  if (singleLayout) {
    return existing === activeIndex
      ? { kind: "focus", index: existing }
      : { kind: "replace", index: activeIndex };
  }

  // 多图：槽位可见才聚焦（隐藏槽位聚焦了也看不见）。
  return existing < slotCount
    ? { kind: "focus", index: existing }
    : { kind: "replace", index: activeIndex };
}

/** 布局变窄后，焦点应收敛到哪个槽位。返回 null 表示不用动。 */
export function clampActiveIndex(
  activeIndex: number,
  slotCount: number,
  singleLayout: boolean,
): number | null {
  // 单图模式下"可见的那张"就是焦点自己，不需要收敛。
  if (singleLayout) return null;
  return activeIndex >= slotCount ? 0 : null;
}

export interface SlotVisibilityInput {
  /** 槽位下标 0..3 */
  index: number;
  activeIndex: number;
  /** 当前布局允许的槽位数（1/2/3/4）。 */
  slotCount: number;
  /** 单图语境（分析模式或用户选了单图）。 */
  singleLayout: boolean;
  /** 交易工作区：只保留第一张。 */
  omsActive: boolean;
}

/**
 * 这一格要不要隐藏。
 *
 * 规则曾写错并造成"整片空白"：布局=1 时 `slotCount` 也是 1，
 * 若激活格是第 2 格（activeIndex=1），`index >= slotCount` 成立 →
 * 激活格同时带 active 与 is-hidden → 四格全 display:none。
 *
 * 正确语义：单图语境下**可见的就是激活格**，与 slotCount 无关。
 */
export function isSlotHidden(input: SlotVisibilityInput): boolean {
  const { index, activeIndex, slotCount, singleLayout, omsActive } = input;
  if (omsActive) return index > 0;
  if (singleLayout || slotCount === 1) return index !== activeIndex;
  return index >= slotCount;
}
