import { useEffect, useState } from "react";
import { fetchIndexFutures, type IndexFuture } from "../api";

/**
 * 顶部现货条里的道指/纳指/标普500 期货胶囊（跟随 BTC/ETH/USDC 现货胶囊）。
 *
 * 口径是「期货」而非指数现货/ETF：后端取新浪 `hf_YM/NQ/ES`，
 * 涨跌幅 = (最新价 / 昨结算价 - 1) * 100。
 *
 * 性能约束：不订阅 `useApp` 的任何行情表，只自己 15 秒轮询一次；
 * 请求失败保留上一帧，三条中任一缺失则整组不渲染（不显示 0 或占位）。
 */

const POLL_MS = 15_000;
const ORDER = ["NQ", "ES", "YM"] as const;

function fmtPct(value: number): string {
  const sign = value > 0 ? "+" : "";
  return `${sign}${value.toFixed(2)}%`;
}

function tipOf(item: IndexFuture): string {
  const name = item.name || item.label;
  return `${name} · 较昨结算 · ${item.quote_time || "—"} · 期货涨跌幅`;
}

export function IndexFuturesPills() {
  const [items, setItems] = useState<IndexFuture[] | null>(null);

  useEffect(() => {
    let alive = true;
    let controller: AbortController | null = null;

    const load = async () => {
      controller?.abort();
      controller = new AbortController();
      try {
        const data = await fetchIndexFutures(controller.signal);
        if (!alive) return;
        if (Array.isArray(data.items) && data.items.length > 0) setItems(data.items);
      } catch {
        // 失败保留上一帧，不把空数据当成 0 展示。
      }
    };

    void load();
    const timer = window.setInterval(() => { void load(); }, POLL_MS);
    return () => {
      alive = false;
      window.clearInterval(timer);
      controller?.abort();
    };
  }, []);

  if (!items) return null;
  const ordered = ORDER.map((id) => items.find((item) => item.id === id));
  if (ordered.some((item) => item === undefined)) return null;

  return (
    <>
      {ordered.map((item) => {
        const future = item as IndexFuture;
        const tone = future.change_pct >= 0 ? "up" : "down";
        return (
          <span className="spot-pill idx-pill" key={future.id} title={tipOf(future)}>
            <b>{future.id}</b>
            <span className={`spot-pct ${tone}`}>{fmtPct(future.change_pct)}</span>
          </span>
        );
      })}
    </>
  );
}
