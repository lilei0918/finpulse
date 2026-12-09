/**
 * 跨图十字光标联动。
 *
 * 用模块级总线而不是 React context：图表实例由 lightweight-charts 持有，
 * 光标移动是每秒几十次的高频事件，走 context/store 会把整页拖进重渲染。
 *
 * 规则：
 * - 只有用户主动打开联动时，各图才订阅/发布；
 * - 发布方不会收到自己的消息（按 slot 过滤），避免自激循环；
 * - 目标图用 `setCrosshairPosition` 对齐到「同一时间 + 同一价格」，
 *   时间不在该图数据里的（不同市场休市、不同周期）直接不动，不伪造。
 */
export interface CrosshairEvent {
  /** 发布方槽位，用于过滤掉自己。 */
  slot: number;
  /** K 线时间（秒，与图表 time 轴一致）。 */
  time: number;
  price: number;
}

type Listener = (event: CrosshairEvent) => void;

const listeners = new Set<Listener>();

export function publishCrosshair(event: CrosshairEvent): void {
  for (const listener of listeners) listener(event);
}

export function subscribeCrosshair(listener: Listener): () => void {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

/** 供测试用：清空订阅，避免用例之间互相污染。 */
export function resetCrosshairBus(): void {
  listeners.clear();
}

export function listenerCount(): number {
  return listeners.size;
}
