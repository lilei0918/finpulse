import type { SourceStatus, Tick } from "./types";

export type TickQuality = {
  source?: string;
  ts_exchange?: number | null;
  ts_recv: number | null;
  age_ms?: number | null;
  stale_secs?: number;
  stale: boolean;
  data_status?: Tick["data_status"];
  session?: string | null;
  quality?: string | null;
};

export function qualityOf(tick: Tick): TickQuality {
  return {
    source: tick.source,
    ts_exchange: tick.ts_exchange,
    ts_recv: tick.ts_recv,
    age_ms: tick.age_ms,
    stale_secs: tick.stale_secs,
    stale: tick.stale,
    data_status: tick.data_status,
    session: tick.session,
    quality: tick.quality,
  };
}

export function sameQuality(a: TickQuality | undefined, b: TickQuality): boolean {
  if (!a) return false;
  return a.source === b.source
    && a.ts_exchange === b.ts_exchange
    && a.ts_recv === b.ts_recv
    && a.age_ms === b.age_ms
    && a.stale_secs === b.stale_secs
    && a.stale === b.stale
    && a.data_status === b.data_status
    && a.session === b.session
    && a.quality === b.quality;
}

function sameExtra(a: Record<string, any> = {}, b: Record<string, any> = {}): boolean {
  const ak = Object.keys(a), bk = Object.keys(b);
  if (ak.length !== bk.length) return false;
  for (const key of ak) {
    if (!(key in b)) return false;
    if (!Object.is(a[key], b[key])) return false;
  }
  return true;
}

/**
 * 行情实体比较：时间字段由独立的 TickQuality 保存，不参与实体引用判断。
 * 这样价格/状态/extra 未变时可以复用对象，同时质量字段仍能每轮更新。
 */
export function sameQuote(a: Tick | undefined, b: Tick): boolean {
  if (!a) return false;
  return a.key === b.key
    && a.source === b.source
    && a.symbol === b.symbol
    && a.market === b.market
    && a.price === b.price
    && a.change_pct === b.change_pct
    && a.session === b.session
    && a.quality === b.quality
    && a.stale === b.stale
    && a.data_status === b.data_status
    && sameExtra(a.extra, b.extra);
}

export function mergeTicks(
  currentTicks: Record<string, Tick>,
  currentQuality: Record<string, TickQuality>,
  incoming: Record<string, Tick>,
): { ticks: Record<string, Tick>; quality: Record<string, TickQuality>; changed: number } {
  let ticks = currentTicks;
  let quality = currentQuality;
  let changed = 0;
  for (const [key, tick] of Object.entries(incoming)) {
    if (!sameQuote(ticks[key], tick)) {
      if (ticks === currentTicks) ticks = { ...ticks };
      ticks[key] = tick;
      changed += 1;
    }
    const nextQuality = qualityOf(tick);
    if (!sameQuality(quality[key], nextQuality)) {
      if (quality === currentQuality) quality = { ...quality };
      quality[key] = nextQuality;
    }
  }
  for (const key of Object.keys(ticks)) {
    if (key in incoming) continue;
    if (ticks === currentTicks) ticks = { ...ticks };
    delete ticks[key];
    changed += 1;
    if (key in quality) {
      if (quality === currentQuality) quality = { ...quality };
      delete quality[key];
    }
  }
  return { ticks, quality, changed };
}

export function mergeSources(
  current: Record<string, SourceStatus>,
  incoming: Record<string, SourceStatus>,
): Record<string, SourceStatus> {
  let sources = current;
  for (const [name, status] of Object.entries(incoming)) {
    const old = sources[name];
    if (old && old.name === status.name && old.connected === status.connected && old.detail === status.detail) {
      continue;
    }
    if (sources === current) sources = { ...sources };
    sources[name] = status;
  }
  return sources;
}

/** 增量帧只能合并到当前连接的完整帧；pending 优先于已提交的 last。 */
export function deltaBase<T>(pending: T | null, last: T | null): T | null {
  return pending ?? last;
}
