import type { LogicalRange } from "lightweight-charts";

export interface SyncPeer {
  id: string;
  crosshair: (time: any, price: number | null) => void;
  range: (range: LogicalRange) => void;
}

const groups = new Map<string, Set<SyncPeer>>();

export function registerChartSync(group: string, peer: SyncPeer): () => void {
  let peers = groups.get(group);
  if (!peers) {
    peers = new Set();
    groups.set(group, peers);
  }
  peers.add(peer);
  return () => {
    peers?.delete(peer);
    if (peers && peers.size === 0) groups.delete(group);
  };
}

export function emitCrosshair(group: string, sourceId: string, time: any, price: number | null) {
  for (const peer of groups.get(group) || []) {
    if (peer.id !== sourceId) peer.crosshair(time, price);
  }
}

export function emitRange(group: string, sourceId: string, range: LogicalRange) {
  for (const peer of groups.get(group) || []) {
    if (peer.id !== sourceId) peer.range(range);
  }
}
