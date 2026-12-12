/**
 * Squarified Treemap 布局（Bruls/Huizing/van Wijk）。
 *
 * 为什么自己写而不调库：ECharts 的 treemap 不支持"逐块字色"和"分组标题条右对齐"，
 * 而这两点恰恰是参考图最关键的可读性设计。布局算法本身只有 ~100 行，做成纯函数
 * 还能被数量化测试盯住（面积比例、不重叠、不越界）。
 */

export interface TreemapInput {
  key: string;
  /** 面积权重，必须 >= 0。0 会被抬到极小值，保证仍可见。 */
  value: number;
}

export interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}

/** 行内最差长宽比；越小越接近正方形。 */
function worstRatio(areas: number[], rowArea: number, side: number): number {
  if (rowArea <= 0 || side <= 0) return Number.POSITIVE_INFINITY;
  const thickness = rowArea / side;
  if (thickness <= 0) return Number.POSITIVE_INFINITY;
  let worst = 0;
  for (const area of areas) {
    const length = area / thickness;
    if (length <= 0) return Number.POSITIVE_INFINITY;
    const ratio = Math.max(length / thickness, thickness / length);
    if (ratio > worst) worst = ratio;
  }
  return worst;
}

/**
 * 按上限分配份额（water-filling）。
 *
 * 先把份额按比例缩放到剩余额度，超过上限的固定在上限并退出，循环直到无人超限。
 * 直接"把超出部分平均还给其他项"会破坏比例（2 项时 4:1 会被压成 2.3:1）。
 */
function allocateCapped(shares: number[], cap: number): number[] {
  const result = new Array(shares.length).fill(0);
  const active = shares.map((_, i) => i);
  let remaining = 1;
  while (active.length) {
    const sum = active.reduce((acc, i) => acc + shares[i], 0);
    let over = false;
    for (const i of active) {
      const scaled = sum > 0 ? remaining * (shares[i] / sum) : remaining / active.length;
      if (scaled > cap) {
        result[i] = cap;
        remaining -= cap;
        over = true;
      }
    }
    if (!over) {
      for (const i of active) result[i] = sum > 0 ? remaining * (shares[i] / sum) : remaining / active.length;
      break;
    }
    for (let k = active.length - 1; k >= 0; k -= 1) {
      if (result[active[k]] === cap) active.splice(k, 1);
    }
    if (remaining <= 0) break;
  }
  return result;
}

/**
 * 把若干带权重的项铺满 rect，返回每项的矩形。
 *
 * 调用方按 key 取结果；未出现在输入里的 key 不会有矩形。
 */
export function squarify(items: TreemapInput[], rect: Rect): Map<string, Rect> {
  const result = new Map<string, Rect>();
  if (!items.length || rect.w <= 0 || rect.h <= 0) return result;

  // 权重映射到面积：总面积 = rect 面积
  const totalValue = items.reduce((sum, item) => sum + Math.max(item.value, 0), 0);
  const capacity = rect.w * rect.h;
  // 单块面积上限：真实数据里头部标的能比尾部大上千倍，按原始比例分配会让最大块
  // 吃掉整块容器，剩余项被挤成 0 厚度（实测踩到）。
  // 上限随样本数递减——只有两项时不该封顶，否则 4:1 会被压成 2.3:1。
  const cap = Math.max(0.3, 2 / items.length);
  const shares = items.map((item) => (totalValue > 0 ? Math.max(item.value, 0) / totalValue : 1 / items.length));
  const capped = allocateCapped(shares, cap);

  const usable = items.map((item, i) => ({
    key: item.key,
    area: Math.max(capped[i] * capacity, 1),
  }));
  usable.sort((a, b) => b.area - a.area);

  let x = rect.x;
  let y = rect.y;
  let w = rect.w;
  let h = rect.h;
  let index = 0;

  while (index < usable.length) {
    const side = Math.min(w, h);
    const rowAreas: number[] = [];
    const rowKeys: string[] = [];
    let rowArea = 0;
    let bestRatio = Number.POSITIVE_INFINITY;

    // 贪心往当前行加，直到长宽比开始变差
    while (index < usable.length) {
      const candidate = usable[index];
      const nextAreas = [...rowAreas, candidate.area];
      const nextArea = rowArea + candidate.area;
      const ratio = worstRatio(nextAreas, nextArea, side);
      if (rowAreas.length > 0 && ratio > bestRatio) break;
      rowAreas.push(candidate.area);
      rowKeys.push(candidate.key);
      rowArea = nextArea;
      bestRatio = ratio;
      index += 1;
    }

    const thickness = rowArea / side;
    if (!Number.isFinite(thickness) || thickness <= 0) break;

    // 沿较短边铺行：宽 >= 高时竖着切一列，否则横着切一行
    let offset = 0;
    for (let i = 0; i < rowKeys.length; i += 1) {
      const length = rowAreas[i] / thickness;
      if (w >= h) {
        result.set(rowKeys[i], { x, y: y + offset, w: thickness, h: length });
      } else {
        result.set(rowKeys[i], { x: x + offset, y, w: length, h: thickness });
      }
      offset += length;
    }

    if (w >= h) {
      x += thickness;
      w -= thickness;
    } else {
      y += thickness;
      h -= thickness;
    }
    if (w <= 0.5 || h <= 0.5) break;
  }

  return result;
}
