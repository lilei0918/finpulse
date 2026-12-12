/**
 * Markets 市场页：按 Fiapp「板块热力图」的结构复刻（2026-12-12）。
 *
 * 结构（实测 https://fiapp.pro/zh/markets 得出）：
 *   市场切换 → 行业板块（标题栏）→ 个股色块
 *
 * 关键实测参数（写进代码常量，不靠肉眼估）：
 * - 热力图容器宽高比 ≈ 2.19:1，外圆角 12px
 * - 行业卡背景 #0A0A0A、圆角 8px；标题栏 22px，字号 12px，名称左 / 涨跌右
 * - 色块圆角 6px，块间缝 2px，行业间缝 4px
 * - 色块文字：代码 14px + 涨跌 12px，居中；颜色 #FAFAFA
 * - 色阶：oklab 插值，±3% 截断（见 marketsHeat.ts）
 *
 * 数据约束：只用 store 里的 ticks / meta / turnover，不新增任何行情请求。
 */
import { useEffect, useMemo, useRef, useState } from "react";
import { primaryOf, subOf } from "../classification";
import { sectorFor } from "../heatSectors";
import { fiaapColor } from "../marketsHeat";
import { INDUSTRIES, industryName, industryOf, industryOrder } from "../marketsIndustry";
import { squarify, type Rect } from "../marketsTreemap";
import { useApp } from "../store";
import type { MetaItem, Tick } from "../types";

/** 实测几何。 */
const HEAD_H = 22;
const GROUP_GAP = 4;
const TILE_GAP = 2;
const TILE_RADIUS = 6;

interface Base {
  key: string;
  label: string;
  symbol: string;
  /** 色块上显示的文字：有字母用代码，纯数字用中文名（688825 没人认得）。 */
  display: string;
  market: string;
  /** 热力图一级分组：自选模式=行业 id，全市场模式=行业名。 */
  group: string;
  groupLabel: string;
  turnover: number;
  /** 全市场模式由接口直接给出；自选模式从 store 的 tick 补。 */
  change?: number;
  source: string | null;
}

interface GroupLayout {
  id: string;
  name: string;
  rect: Rect;
  headH: number;
  avg: number;
  tiles: Array<{ key: string; rect: Rect }>;
}

/** 「全部」模式下的分组名。 */
const MARKET_GROUP_NAME: Record<string, string> = {
  "mkt-us": "美股",
  "mkt-crypto": "加密货币",
  "mkt-cn": "A 股",
  "mkt-hk": "港股",
};

/** 市场切换：只影响筛选，不参与分组。 */
const MARKETS: Array<[string, string]> = [
  ["all", "全部"],
  ["us", "美股"],
  ["crypto", "加密"],
  ["cn", "A 股"],
  ["hk", "港股"],
];

/** A 股板块：只看代码段（交易所规则，不是猜的）。 */
function cnBoard(symbol: string): string {
  if (/^(688|689)/.test(symbol)) return "科创板";
  if (/^(300|301)/.test(symbol)) return "创业板";
  if (/^(8|4|920)/.test(symbol)) return "北交所";
  if (/^6/.test(symbol)) return "沪市主板";
  return "深市主板";
}

/**
 * 一级分组（自选与全市场两条来源必须得到**同一个组名**，否则会被拆成两个同名板块）。
 * A股/港股按板块分；美股按行业分；加密单组。
 */
function groupForMarket(market: string, symbol: string, label: string): string {
  if (market === "cn") return cnBoard(symbol);
  if (market === "hk") return "港股";
  if (market === "crypto") return "加密货币";
  if (market === "us" || market === "us_perp") {
    return industryName(industryOf({
      sectorId: sectorFor(primaryOf(symbol), subOf(symbol)).id,
      label,
      market,
    }));
  }
  return "其他";
}

/** 去重键：剥掉计价/合约后缀，BTCUSDT、BTC-USD、BTC.PERP 视为同一品种。 */
function baseCode(symbol: string): string {
  return symbol
    .toUpperCase()
    .replace(/\.?PERP$/, "")
    .replace(/(USDT|USDC|USD)$/, "");
}

function fmtPct(v: number): string {
  return `${v > 0 ? "+" : ""}${v.toFixed(2)}%`;
}

function fmtMoney(v: number): string {
  if (!Number.isFinite(v) || v <= 0) return "—";
  if (v >= 1e9) return `${(v / 1e9).toFixed(2)}B`;
  if (v >= 1e6) return `${(v / 1e6).toFixed(2)}M`;
  if (v >= 1e3) return `${(v / 1e3).toFixed(1)}K`;
  return String(Math.round(v));
}

/** 文字宽度测量：按实际字体测，而不是按字符数拍脑袋截断。 */
let measureCtx: CanvasRenderingContext2D | null = null;
function textWidth(text: string, font: string): number {
  if (typeof document === "undefined") return text.length * 7;
  if (!measureCtx) {
    measureCtx = document.createElement("canvas").getContext("2d");
  }
  if (!measureCtx) return text.length * 7;
  measureCtx.font = font;
  return measureCtx.measureText(text).width;
}

export function MarketsPage({ onPick }: { onPick: (key: string) => void }) {
  const meta = useApp((s) => s.meta);
  const ticks = useApp((s) => s.ticks);
  const turnover = useApp((s) => s.turnover);
  const redUp = useApp((s) => s.updown === "red-up");

  const box = useRef<HTMLDivElement | null>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  const [market, setMarket] = useState<string>("us");
  const [universe, setUniverse] = useState<Record<string, { rows: Base[]; delayed: boolean; source: string; unavailable?: string }>>({});
  /** Fiapp 配色默认绿涨红跌；切到"跟随全局"时用 FP 的红涨绿跌。 */
  const [fiaapScale, setFiaapScale] = useState(true);
  const [hover, setHover] = useState<{ key: string; x: number; y: number } | null>(null);

  // 成交额快照：布局只认它，价格跳动不重排
  const turnoverRef = useRef<Map<string, number>>(new Map());
  const base = useMemo(() => {
    const items = Object.values(meta?.items || {}) as MetaItem[];
    const out: Base[] = [];
    for (const item of items) {
      const live = Number(turnover?.[item.key] ?? 0);
      if (live > 0) turnoverRef.current.set(item.key, live);
      const symbol = item.symbol || item.label;
      out.push({
        key: item.key,
        label: item.label || item.symbol,
        symbol,
        display: /[A-Za-z]/.test(symbol) ? symbol : (item.label || symbol).replace(/·.*$/, ""),
        market: item.market || "other",
        group: groupForMarket(item.market || "other", symbol, item.label || symbol),
        groupLabel: "",
        turnover: turnoverRef.current.get(item.key) ?? 0,
        source: item.source ?? null,
      });
    }
    return out;
  }, [meta, turnover]);

  const quotes = useMemo(() => {
    const map = new Map<string, { change: number; price: number | null }>();
    for (const [key, tick] of Object.entries(ticks) as Array<[string, Tick]>) {
      const change = Number(tick.change_pct);
      if (!Number.isFinite(change) || tick.price == null) continue;
      map.set(key, { change, price: tick.price });
    }
    return map;
  }, [ticks]);

  const rows = useMemo(() => {
    // 用户定的口径：**我的自选 ∪ 全市场头部 20**。
    // 自选给"我在盯的"，头部 20 给"市场今天在交易什么"，两者合并才是可用的热力图。
    const inMarket = (m: string) => {
      if (market === "all") return true;
      if (market === "us") return m === "us" || m === "us_perp";
      return m === market;
    };
    const watch = base
      .filter((item) => quotes.has(item.key) && inMarket(item.market))
      .map((item) => ({ ...item, change: quotes.get(item.key)!.change }));

    // 同一标的可能有现货/永续/多来源，先按"基础代码 + 市场家族"归并
    const best = new Map<string, (typeof watch)[number]>();
    for (const row of watch) {
      const family = row.market === "us_perp" || row.market === "us" ? "us" : row.market;
      const id = `${family}:${baseCode(row.symbol)}`;
      const seen = best.get(id);
      if (!seen || row.turnover > seen.turnover) best.set(id, row);
    }
    const out = [...best.values()];

    // 再并入全市场头部（已在自选里的跳过，避免重复色块）
    const taken = new Set(out.map((r) => `${r.market === "us_perp" ? "us" : r.market}:${baseCode(r.symbol)}`));
    for (const [m, pack] of Object.entries(universe)) {
      for (const row of pack.rows) {
        const id = `${m === "us_perp" ? "us" : m}:${baseCode(row.symbol)}`;
        if (taken.has(id)) continue;
        taken.add(id);
        out.push({ ...row, change: Number(row.change ?? 0) });
      }
    }
    return out;
  }, [base, quotes, market, universe]);

  // 全市场快照：一次请求拿整个市场，后端有 TTL 缓存（不逐标的发请求）
  useEffect(() => {
    let cancelled = false;
    const markets = market === "all" ? ["us", "crypto", "cn", "hk"] : [market === "us" ? "us" : market];
    void Promise.all(markets.map(async (m) => {
      try {
        // 只要头部 20：热力图不是全量列表，上千个色块没有可读性
        const r = await fetch(`/api/markets/heatmap?market=${m}&limit=20`, { cache: "no-store" });
        const data = await r.json();
        if (!data.available) {
          return [m, { rows: [], delayed: true, source: "-", unavailable: data.reason }] as const;
        }
        const rows: Base[] = data.rows.map((row: {
          symbol: string; name: string; sector: string; price: number | null;
          changePct: number; weight: number;
        }) => {
          const sector = row.sector || "其他";
          return {
            key: `${m}:${row.symbol}`,
            label: row.name,
            symbol: row.symbol,
            display: /[A-Za-z]/.test(row.symbol) ? row.symbol : row.name,
            market: m,
            group: sector,
            groupLabel: sector,
            turnover: row.weight,
            change: row.changePct,
            source: data.source,
          };
        });
        return [m, { rows, delayed: Boolean(data.delayed), source: String(data.source || "-") }] as const;
      } catch {
        return [m, { rows: [], delayed: true, source: "-", unavailable: "fetch_failed" }] as const;
      }
    })).then((pairs) => {
      if (cancelled) return;
      setUniverse(Object.fromEntries(pairs));
    });
    return () => { cancelled = true; };
  }, [market]);

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setSize({ w: el.clientWidth, h: el.clientHeight }));
    ro.observe(el);
    setSize({ w: el.clientWidth, h: el.clientHeight });
    return () => ro.disconnect();
  }, []);

  /**
   * 两级布局：行业铺满 → 行业内部再铺个股。
   *
   * 依赖只有 rows 的 key/turnover 与容器尺寸；行情更新只改颜色，
   * 不会触发重排（这是"实时不抖动"的关键）。
   */
  const groups = useMemo<GroupLayout[]>(() => {
    if (size.w < 80 || size.h < 80 || !rows.length) return [];
    // 「全部」按**市场**分块（美股/加密/A股/港股），单市场则按**行业**分块。
    // 这是用户明确要求的信息层级：先看哪个市场在动，再看是哪个行业。
    const groupOf = (row: (typeof rows)[number]) => {
      if (market !== "all") return row.group;
      if (row.market === "us" || row.market === "us_perp") return "mkt-us";
      return `mkt-${row.market}`;
    };
    const buckets = new Map<string, typeof rows>();
    for (const row of rows) {
      const id = groupOf(row);
      const list = buckets.get(id) ?? [];
      list.push(row);
      buckets.set(id, list);
    }
    const ids = [...buckets.keys()].sort((a, b) => {
      if (market !== "all") return industryOrder(a) - industryOrder(b);
      const rank = { "mkt-us": 0, "mkt-crypto": 1, "mkt-cn": 2, "mkt-hk": 3 } as Record<string, number>;
      return (rank[a] ?? 9) - (rank[b] ?? 9);
    });
    const groupName = (id: string) => (market === "all" ? MARKET_GROUP_NAME[id] || id : id);
    const groupItems = ids.map((id) => {
      const children = buckets.get(id)!;
      return {
        key: id,
        // 行业面积 = 成员 sqrt(成交额) 之和：与个股面积口径一致，
        // 避免单一巨无霸标的把整个行业撑爆
        value: children.reduce((sum, r) => sum + Math.sqrt(Math.max(r.turnover, 1)), 0),
      };
    }).filter((g) => g.value > 0);

    const outer = squarify(groupItems, { x: 0, y: 0, w: size.w, h: size.h });
    const out: GroupLayout[] = [];
    for (const group of groupItems) {
      const rect = outer.get(group.key);
      if (!rect || rect.w < 40 || rect.h < 40) continue;
      // 单组最多 18 个色块：再多就只是噪声，行业整体涨跌看标题栏即可
      // 每组上限按组数自适应：总目标约 230 个色块。
      // 固定 18 会让「全部」（只有 4 个市场组）只剩 57 个块，反而比单市场还空。
      const perGroup = Math.max(10, Math.round(230 / Math.max(1, groupItems.length)));
      const children = (buckets.get(group.key) || []).slice().sort((a, b) => (
        b.turnover - a.turnover
      )).slice(0, perGroup);
      const inner: Rect = {
        x: rect.x + GROUP_GAP / 2,
        y: rect.y + HEAD_H,
        w: Math.max(0, rect.w - GROUP_GAP),
        h: Math.max(0, rect.h - HEAD_H - GROUP_GAP / 2),
      };
      const innerLayout = squarify(
        children.map((c, i) => ({ key: `${i}`, value: Math.sqrt(Math.max(c.turnover, 1)) })),
        inner,
      );
      const tiles = children.map((child, i) => {
        const t = innerLayout.get(`${i}`) ?? { x: inner.x, y: inner.y, w: 0, h: 0 };
        return {
          key: child.key,
          // 转成**相对分组容器**的坐标：.mk-group 已定位在 rect.x/rect.y，
          // .mk-group-body 又从头部下方开始，这里不做换算会让色块二次偏移（实测整组飞走）。
          rect: {
            x: t.x - rect.x + TILE_GAP / 2,
            y: t.y - rect.y - HEAD_H + TILE_GAP / 2,
            w: Math.max(0, t.w - TILE_GAP),
            h: Math.max(0, t.h - TILE_GAP),
          },
        };
      });
      const weight = children.reduce((sum, r) => sum + Math.max(r.turnover, 1), 0);
      const avg = children.reduce((sum, r) => sum + r.change * (Math.max(r.turnover, 1) / weight), 0);
      out.push({ id: group.key, name: groupName(group.key), rect, headH: HEAD_H, avg, tiles });
    }
    return out;
  }, [rows, size, market]);

  const byKey = useMemo(() => new Map(rows.map((r) => [r.key, r])), [rows]);
  const hovered = hover ? byKey.get(hover.key) : null;
  // 默认绿涨红跌（Fiapp 国际市场口径）；切开关后跟随 FP 全局设置
  const greenUp = fiaapScale ? true : !redUp;

  return (
    <div className="markets-page">
      <div className="markets-head">
        <div className="markets-switch" role="tablist" aria-label="市场">
          {MARKETS.map(([id, label]) => (
            <button key={id} role="tab" aria-selected={market === id}
              className={market === id ? "on" : ""} onClick={() => setMarket(id)}>{label}</button>
          ))}
        </div>
        <span className="markets-note">
          自选 + 全市场头部 20 · 显示 {groups.reduce((n, g) => n + g.tiles.length, 0)} 个
          {Object.values(universe).some((pack) => pack.delayed) ? " · 含延迟数据" : ""}
        </span>
        <button
          className={`markets-scale ${fiaapScale ? "on" : ""}`}
          onClick={() => setFiaapScale((v) => !v)}
          title="Fiapp 配色为绿涨红跌；关闭则跟随 FP 全局的红涨绿跌设置"
        >{fiaapScale ? "绿涨红跌" : "红涨绿跌"}</button>
      </div>

      <div className="markets-body">
        <div className="markets-map" ref={box}>
          {groups.map((group) => (
            <div key={group.id} className="mk-group"
              style={{ left: group.rect.x, top: group.rect.y, width: group.rect.w, height: group.rect.h }}>
              <div className="mk-group-head" style={{ height: group.headH }}>
                <span className="mk-group-name">{group.name}</span>
                <span className="mk-group-pct">{fmtPct(group.avg)}</span>
              </div>
              <div className="mk-group-body" style={{ top: group.headH, height: Math.max(0, group.rect.h - group.headH) }}>
                {group.tiles.map((tile) => {
                  const row = byKey.get(tile.key);
                  if (!row) return null;
                  const fill = fiaapColor(row.change, { greenUp });
                  const w = tile.rect.w;
                  const h = tile.rect.h;
                  // 文字按实际测量决定是否展示（参考站就是这样做的）
                  const nameW = textWidth(row.display, "600 14px Inter, system-ui, sans-serif");
                  const pctText = fmtPct(row.change);
                  const pctW = textWidth(pctText, "400 12px Inter, system-ui, sans-serif");
                  const showName = w >= nameW + 8 && h >= 20;
                  const showPct = w >= pctW + 8 && h >= 38;
                  return (
                    <button key={tile.key} className="mk-tile"
                      style={{ left: tile.rect.x, top: tile.rect.y, width: w, height: h, background: fill, borderRadius: Math.min(TILE_RADIUS, w / 4, h / 4) }}
                      onMouseEnter={(e) => {
                        const rect = (e.currentTarget as HTMLElement).getBoundingClientRect();
                        setHover({ key: tile.key, x: rect.right + 8, y: rect.top });
                      }}
                      onMouseLeave={() => setHover(null)}
                      onClick={() => onPick(tile.key)}
                    >
                      {showName && <b className="mk-tile-name">{row.display}</b>}
                      {showPct && <span className="mk-tile-pct">{pctText}</span>}
                    </button>
                  );
                })}
              </div>
            </div>
          ))}

          {hovered && hover && (
            <div className="mk-tip" style={{ left: hover.x, top: hover.y }}>
              <div className="mk-tip-head">
                <b>{hovered.symbol}</b>
                <span>{hovered.label}</span>
              </div>
              <dl>
                <dt>行业</dt><dd>{hovered.groupLabel || industryName(hovered.group)}</dd>
                <dt>最新价</dt><dd>{quotes.get(hovered.key)?.price ?? "—"}</dd>
                <dt>涨跌</dt><dd className={hovered.change >= 0 ? "up" : "down"}>{fmtPct(hovered.change)}</dd>
                <dt>成交额</dt><dd>{fmtMoney(hovered.turnover)}</dd>
                <dt>来源</dt><dd>{hovered.source || "—"}</dd>
              </dl>
            </div>
          )}
        </div>

      </div>

    </div>
  );
}
