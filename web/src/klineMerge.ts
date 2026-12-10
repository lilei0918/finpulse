/**
 * 增量 K 线的缺口判定（纯函数，便于测试）。
 *
 * 背景：图表的增量刷新只处理"旧根晚到"是不够的——服务器回来的这一帧如果
 * 与本地末根之间存在空档（休眠、断线、REST 少给几根），缺口会被静默画上去，
 * 看起来只是少了几根柱子，没人知道它本来该有。
 *
 * Freqtrade 的 `refresh_latest_ohlcv` 用 "Time jump detected. Evicting cache"
 * 处理同一件事：一旦发现跳空就丢掉缓存重新拉，而不是拼着用。
 */

/** 判断新到的一帧数据在 [prevTime] 之后是否存在跳空。 */
export function hasForwardGap(
  prevTime: number,
  incomingTimes: number[],
  stepSec: number,
): boolean {
  const step = Math.max(1, Math.round(stepSec));
  let expected = prevTime + step;
  for (const time of incomingTimes) {
    if (!Number.isFinite(time) || time <= prevTime) continue;   // 旧根/脏值不管
    if (time > expected) return true;                            // 中间缺根
    expected = time + step;
  }
  return false;
}

/**
 * 把新帧合并进已有序列：返回需要追加/替换的项，以及是否触发整段重载。
 *
 * 与图表里的行为保持一致：与末根同 time 的替换末根，其余追加。
 */
export function mergeIncoming(
  prevTime: number | null,
  incoming: { time: number }[],
  stepSec: number,
): { append: { time: number }[]; replaceLast: boolean; needsReload: boolean } {
  if (prevTime == null) {
    return { append: [...incoming], replaceLast: false, needsReload: true };
  }
  const append = incoming.filter((d) => d.time > prevTime);
  const replaceLast = incoming.some((d) => d.time === prevTime);
  return {
    append,
    replaceLast,
    needsReload: hasForwardGap(prevTime, incoming.map((d) => d.time), stepSec),
  };
}
