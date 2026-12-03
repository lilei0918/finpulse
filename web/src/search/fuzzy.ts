/**
 * 命令面板的匹配与排序：纯函数，不碰 React、不碰 store。
 *
 * 数据源只有内存里的 `meta.items`（约 296 项），不发任何网络请求——
 * `/api/search` 走币安远程 exchangeInfo，逐字请求会打网络且离线不可用，
 * 命令面板要的是「在全部里找」，本地目录足够且结果稳定可排序。
 *
 * 评分梯度（从高到低，命中一档即返回，不再往下降）：
 *
 * | 分数 | 命中方式 |
 * |---|---|
 * | 1000 | 代码全等 |
 * | 800  | 代码前缀 |
 * | 700  | 中文名全等 |
 * | 600  | 代码子串 |
 * | 500  | 中文名前缀 |
 * | 450  | 拼音首字母前缀 |
 * | 400  | 中文名子串 |
 * | 100  | 代码/名称子序列模糊（按跳跃距离扣分） |
 *
 * 全不中返回 `null`（不是 0）——0 会被误当成「命中但排最后」。
 */

/** 一行可搜索目标。`initials` 由 `pinyinInitials(label)` 预计算。 */
export interface SearchTarget {
  key: string;
  symbol: string;
  label: string;
  initials: string;
}

export const SCORE_CODE_EXACT = 1000;
export const SCORE_CODE_PREFIX = 800;
export const SCORE_LABEL_EXACT = 700;
export const SCORE_CODE_CONTAINS = 600;
export const SCORE_LABEL_PREFIX = 500;
export const SCORE_INITIALS_PREFIX = 450;
export const SCORE_LABEL_CONTAINS = 400;
export const SCORE_FUZZY = 100;

function normalize(value: string): string {
  return String(value || "").trim().toLowerCase();
}

/**
 * 子序列模糊匹配：`q` 的每个字符按顺序出现在 `text` 里即命中。
 *
 * 得分 = 100 − 跳过的字符数（最少 1 分），跳跃越多说明越不相关。
 */
function subsequenceScore(query: string, text: string): number | null {
  if (!query || !text) return null;
  let cursor = 0;
  let skipped = 0;
  for (let i = 0; i < query.length; i += 1) {
    const found = text.indexOf(query[i], cursor);
    if (found < 0) return null;
    skipped += found - cursor;
    cursor = found + 1;
  }
  return Math.max(1, SCORE_FUZZY - skipped);
}

/**
 * 给一个目标打分；全不中返回 `null`。
 *
 * `query` 为空白时返回 `null`（调用方应自己处理空输入，而不是把全部结果当成命中）。
 */
export function scoreMatch(query: string, target: SearchTarget): number | null {
  const q = normalize(query);
  if (!q) return null;
  const code = normalize(target.symbol) || normalize(target.key);
  const label = normalize(target.label);
  const initials = normalize(target.initials);

  if (code && code === q) return SCORE_CODE_EXACT;
  if (code && code.startsWith(q)) return SCORE_CODE_PREFIX;
  if (label && label === q) return SCORE_LABEL_EXACT;
  if (code && code.includes(q)) return SCORE_CODE_CONTAINS;
  if (label && label.startsWith(q)) return SCORE_LABEL_PREFIX;
  if (initials && initials.startsWith(q)) return SCORE_INITIALS_PREFIX;
  if (label && label.includes(q)) return SCORE_LABEL_CONTAINS;

  const byCode = subsequenceScore(q, code);
  const byLabel = subsequenceScore(q, label);
  const byInitials = subsequenceScore(q, initials);
  const fuzzy = Math.max(byCode ?? 0, byLabel ?? 0, byInitials ?? 0);
  return fuzzy > 0 ? fuzzy : null;
}

/**
 * 打分 + 稳定排序 + 截断。
 *
 * 同分时保留传入顺序（`index` 作为次键），因此同一份 `rows` 与 `query`
 * 永远得到同一份结果——面板不会因为重渲染而抖动。
 */
export function rankRows<T extends SearchTarget>(rows: T[], query: string, limit: number): T[] {
  const capped = Math.max(0, Math.floor(limit));
  if (!rows.length || capped === 0) return [];
  const scored: { row: T; index: number; score: number }[] = [];
  rows.forEach((row, index) => {
    const score = scoreMatch(query, row);
    if (score != null) scored.push({ row, index, score });
  });
  scored.sort((a, b) => (b.score - a.score) || (a.index - b.index));
  return scored.slice(0, capped).map((entry) => entry.row);
}
