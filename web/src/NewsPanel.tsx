import { useEffect, useRef, useState } from "react";
import { RefreshCw } from "lucide-react";
import { fetchNews } from "./api";
import { displaySymbol } from "./store";
import type { MetaItem, NewsItem } from "./types";

function newsTicker(item: MetaItem | undefined): string | null {
  if (!item) return null;
  if (item.source === "futu" && item.market === "us" && /^US\.[A-Z0-9]{1,6}$/.test(item.symbol)) {
    return item.symbol.replace(/^US\./i, "").toUpperCase();
  }
  if (item.market === "us_perp" || item.market === "us") {
    const s = item.symbol.replace(/USDT$/i, "").toUpperCase();
    return s || null;
  }
  return null;
}

function ago(ts: number): string {
  const diff = Date.now() / 1000 - ts;
  if (diff < 60) return "刚刚";
  if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`;
  if (diff < 7 * 86400) return `${Math.floor(diff / 86400)} 天前`;
  return new Date(ts * 1000).toLocaleDateString("zh-CN");
}

export function NewsPanel({ item }: { item?: MetaItem }) {
  const [items, setItems] = useState<NewsItem[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [activeDays, setActiveDays] = useState(0);
  const [spanDays, setSpanDays] = useState(0);
  const seq = useRef(0);

  const ticker = newsTicker(item);

  const load = async (reset = true) => {
    if (!ticker) {
      setItems([]);
      setTotal(0);
      setError("该标的暂无个股资讯");
      return;
    }
    const id = ++seq.current;
    setLoading(true);
    setError(null);
    try {
      const data = await fetchNews(ticker, 200, 80, reset ? 0 : offset);
      if (id !== seq.current) return;
      setItems((old) => {
        if (reset) return data.items;
        const seen = new Set(old.map((x) => x.id));
        return [...old, ...data.items.filter((x) => !seen.has(x.id))];
      });
      setTotal(data.total);
      setActiveDays(data.active_days || 0);
      setSpanDays(data.span_days || 0);
      setOffset((reset ? 0 : offset) + (data.items?.length || 0));
    } catch (e) {
      if (id === seq.current) setError(String((e as Error).message || e));
    } finally {
      if (id === seq.current) setLoading(false);
    }
  };

  useEffect(() => {
    setOffset(0);
    void load(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ticker]);

  return (
    <aside className="news">
      <div className="news-head">
        <div>
          <h3>近 200 天资讯</h3>
          <div className="news-meta">
            {item ? `${displaySymbol(item)} · ${ticker || "非个股"}` : "点击左侧卡片查看资讯"}
            {ticker && total > 0 ? ` · ${total} 条 · ${activeDays} 天有记录` : ""}
          </div>
        </div>
        <button className="icon-btn" title="刷新资讯" onClick={() => void load(true)} disabled={!ticker || loading}>
          <RefreshCw size={13} className={loading ? "spin" : ""} />
        </button>
      </div>
      <div className="news-list">
        {!items.length && !loading && (
          <div className="news-empty">
            {ticker ? (error || "暂无该股资讯；资讯库会持续累积。") : "点击左侧卡片查看该股近 200 天资讯。"}
          </div>
        )}
        {items.map((n) => (
          <a className={`news-item tier-${n.tier}`} key={n.id} href={n.url || "#"} target="_blank" rel="noopener noreferrer">
            <div className="news-source"><span>{n.source || "资讯"}</span><span>{ago(n.published_at)}</span></div>
            <div className="news-title">{n.title}</div>
            {n.summary && n.summary !== n.title ? <div className="news-summary">{n.summary}</div> : null}
          </a>
        ))}
      </div>
      <div className="news-foot">
        <span>{ticker && total > 0 ? `已显示 ${items.length}/${total} 条 · 跨度 ${spanDays} 天` : "—"}</span>
        {items.length < total && <button className="mini" onClick={() => void load(false)} disabled={loading}>加载更多</button>}
      </div>
    </aside>
  );
}
