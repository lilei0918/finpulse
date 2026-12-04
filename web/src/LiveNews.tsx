import { useEffect, useMemo, useRef, useState } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import { List, Radio, TrendingDown, TrendingUp } from "lucide-react";
import { useApp } from "./store";
import { useRenderCount } from "./perf";
import type { LiveNewsItem } from "./types";

type Filter = "all" | "up" | "down";

const SENTIMENT: Record<string, string> = {
  up: "利多",
  down: "利空",
  neutral: "中性",
};

function itemTime(ts: number, time: string): string {
  if (ts > 0) {
    return new Date(ts).toLocaleTimeString("zh-CN", { hour12: false, hour: "2-digit", minute: "2-digit" });
  }
  const m = String(time || "").match(/(\d{1,2}:\d{2})/);
  return m ? m[1] : "";
}

export function LiveNews() {
  useRenderCount("LiveNews");
  const one = useApp((s) => s.news1ms);
  const eqn = useApp((s) => s.newsEqn);
  const oneConnected = useApp((s) => s.news1msConnected);
  const eqnConnected = useApp((s) => s.newsEqnConnected);
  const oneError = useApp((s) => s.news1msError);
  const eqnError = useApp((s) => s.newsEqnError);
  const [filter, setFilter] = useState<Filter>("all");
  const [latest, setLatest] = useState<LiveNewsItem[]>([]);
  const listRef = useRef<HTMLDivElement | null>(null);

  // 1ms / EQN 推送不可用时，用后端本地 RSS/SQLite 最新资讯兜底。
  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const r = await fetch("/api/news/latest?limit=50");
        if (!r.ok) return;
        const data = await r.json();
        if (alive && Array.isArray(data.items)) setLatest(data.items);
      } catch {
        /* backend unavailable */
      }
    };
    load();
    const timer = window.setInterval(load, 15_000);
    return () => { alive = false; window.clearInterval(timer); };
  }, []);

  const items = useMemo(() => {
    const seen = new Set<string>();
    const merged: LiveNewsItem[] = [];
    for (const item of [...one, ...eqn, ...latest]) {
      const id = String(item.id ?? "");
      if (id && seen.has(id)) continue;
      if (id) seen.add(id);
      merged.push(item);
    }
    return merged.sort((a, b) => (b.ts || 0) - (a.ts || 0)).slice(0, 200);
  }, [one, eqn, latest]);
  const shown = useMemo(() => {
    if (filter === "all") return items;
    return items.filter((x) => x.sentiment === filter);
  }, [items, filter]);
  const connected = oneConnected || eqnConnected;
  const error = [oneError, eqnError].filter(Boolean).join(" · ");
  const latestTime = shown[0]?.ts ? new Date(shown[0].ts).toLocaleTimeString("zh-CN", {
    hour12: false, hour: "2-digit", minute: "2-digit",
  }) : "";
  const virtualizer = useVirtualizer({
    count: shown.length,
    getScrollElement: () => listRef.current,
    estimateSize: () => 86,
    overscan: 8,
    getItemKey: (index) => {
      const item = shown[index];
      return item ? `${item.provider || "news"}:${item.id}` : index;
    },
  });

  return (
    <aside className="live-news">
      <div className="live-news-head">
        <div className="live-news-title"><Radio size={11} /> 实时资讯 <span>{items.length}</span>{latestTime && <em className="news-updated">更新 {latestTime}</em>}</div>
        <div className="live-news-sources">
          <span className={`ln-src ${oneConnected ? "on" : "off"}`} title={`1ms.news ${oneConnected ? "已连接" : oneError || "未连接"}`}>1ms</span>
          <span className={`ln-src ${eqnConnected ? "on" : "off"}`} title={`EquationNews ${eqnConnected ? "已连接" : eqnError || "未连接"}`}>EQN</span>
        </div>
      </div>
      <div className="live-news-filter">
        {([["all", "全部"], ["up", "利多"], ["down", "利空"]] as [Filter, string][]).map(([v, label]) => (
          <button key={v} aria-pressed={filter === v} className={filter === v ? "on" : ""} onClick={() => setFilter(v)}>{v === "all" ? <List size={13} /> : v === "up" ? <TrendingUp size={13} /> : <TrendingDown size={13} />}{label}</button>
        ))}
      </div>
      <div className="live-news-list" ref={listRef}>
        {shown.length === 0 && (
          <div className="live-news-empty">
            {connected ? "等待新消息…" : "实时消息未连接"}
            {error && <em>{error}</em>}
          </div>
        )}
        {shown.length > 0 && (
          <div style={{ height: virtualizer.getTotalSize(), position: "relative" }}>
            {virtualizer.getVirtualItems().map((virtual) => {
              const n = shown[virtual.index];
              if (!n) return null;
              return (
                <div
                  key={virtual.key}
                  data-index={virtual.index}
                  ref={virtualizer.measureElement}
                  className="virtual-news-row"
                  style={{ transform: `translateY(${virtual.start}px)` }}
                >
                  <a
                    className={`live-news-item ${n.sentiment}`}
                    href={n.url || "#"}
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    <div className="ln-meta">
                      <span className="ln-time">{itemTime(n.ts, n.time)}</span>
                      <span className={`ln-provider ${n.provider || "1ms"}`}>{n.provider === "eqn" ? "EQN" : n.provider === "rss" ? "RSS" : "1MS"}</span>
                      <span className={`ln-sentiment ${n.sentiment}`}>{SENTIMENT[n.sentiment] || "中性"}</span>
                      {n.importance != null && n.importance >= 2 && <span className="ln-important">重要</span>}
                      <span className="ln-source" title={n.source?.name || undefined}>{n.source?.name || ""}</span>
                    </div>
                    <div className="ln-title">{n.title}</div>
                    {n.summary && <div className="ln-summary">{n.summary}</div>}
                    {!!n.symbols?.length && (
                      <div className="ln-symbols">
                        {n.symbols.slice(0, 4).map((s) => <span key={s}>{s.replace(/USDT$/, "")}</span>)}
                      </div>
                    )}
                  </a>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </aside>
  );
}
