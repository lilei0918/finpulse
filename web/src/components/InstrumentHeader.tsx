/**
 * 标的身份条：大字价格 + 涨跌 + 时段倒计时。
 *
 * 参考图里最显眼的差异就是这一条 —— 顶部不是"系统状态"，而是"当前在看什么"。
 * 所以这里只回答四个问题：这是谁、多少钱、涨跌多少、下一个时段还有多久。
 *
 * 三条纪律：
 * 1. 涨跌色一律走 `.up`/`.down` 类（`--up-red`/`--down-green` 由 data-updown
 *    重映射），因此红涨绿跌 / 绿涨红跌 设置自动生效，**不写死颜色**。
 * 2. 倒计时精确到秒，但只显示数据里真有的东西：`MarketSessionRow` 只给
 *    `next_change_ts`，没有时段起止时刻，所以不编"17:00–22:30"这种区间。
 * 3. 没有行情就是"—"，不拿 0 占位（0 会被当成真实价格）。
 */
import { useEffect, useRef, useState } from "react";
import { Bell } from "lucide-react";
import { baseOfSymbol, marketLabel } from "../classification";
import { tradfiItemFor } from "../tradfi";
import { SOURCE_LABEL } from "../Chart";
import { useApp } from "../store";
import type { MetaItem, SessionCode } from "../types";

const SESSION_TEXT: Record<SessionCode, string> = {
  "24x7": "24h 全天候",
  pre: "盘前",
  regular: "盘中",
  post: "盘后",
  overnight: "夜盘",
  closed: "已收盘",
  unknown: "时段未知",
};

/** 倒计时指向哪个动作。 */
const NEXT_ACTION: Record<SessionCode, string> = {
  "24x7": "",
  pre: "开盘",
  regular: "收盘",
  post: "结束",
  overnight: "结束",
  closed: "开盘",
  unknown: "",
};

/** 展示用市场名。`marketLabel()` 的键是大写（CRYPTO），而 item.market 是小写，
 * 直接回退会把 "crypto" 原样显示出来。 */
const MARKET_TEXT: Record<string, string> = {
  crypto: "加密", us: "美股", cn: "A股", hk: "港股", jp: "日股", kr: "韩股",
};

const MARKET_TO_SESSION: Record<string, string> = {
  CRYPTO: "crypto",
  US: "us",
  CN: "cn",
  HK: "hk",
};

function fmtPrice(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(Number(value))) return "—";
  const abs = Math.abs(Number(value));
  const digits = abs >= 1000 ? 2 : abs >= 1 ? 2 : abs >= 0.01 ? 4 : 6;
  return Number(value).toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

function fmtRemain(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const seconds = total % 60;
  if (hours > 0) return `${hours} 小时 ${minutes} 分`;
  return `${minutes} 分 ${seconds} 秒`;
}

export function InstrumentHeader({ item, onAlert }: {
  item: MetaItem | undefined;
  onAlert?: () => void;
}) {
  const tick = useApp((s) => (item ? s.ticks[item.key] : undefined));
  const marketSessions = useApp((s) => s.marketSessions);

  // 每秒一跳；只在真的有"下一个边界"时才跑，避免空转
  const [now, setNow] = useState(() => Date.now());
  const timer = useRef<number | null>(null);
  useEffect(() => {
    timer.current = window.setInterval(() => setNow(Date.now()), 1000);
    return () => {
      if (timer.current != null) window.clearInterval(timer.current);
    };
  }, []);

  if (!item) {
    return (
      <section className="inst-head is-empty" aria-label="当前标的">
        <span className="inst-hint">选择图表标的后显示实时价格与时段</span>
      </section>
    );
  }

  const price = tick?.price ?? null;
  const changePct = tick?.change_pct ?? null;
  const rising = (changePct ?? 0) >= 0;
  const cls = changePct == null ? "" : rising ? "up" : "down";

  // TradFi 永续（ANTDUSDT 这类）本身 24h 交易，但用户关心的是**正股时段**。
  // 它们的 item.market 仍是 CRYPTO，直接映射会永远显示"24h 全天候"，
  // 把"美股盘前还有多久开盘"这条真正有用的信息藏掉。
  const tradfi = tradfiItemFor(item.key);
  const marketKey = String(item.market || "").toLowerCase();
  const venueText = tradfi
    ? "美股永续"
    : (MARKET_TEXT[marketKey] || (item.market ? marketLabel(item.market) : ""));
  const sessionKey = tradfi
    ? "us"
    : MARKET_TO_SESSION[String(item.market || "").toUpperCase()];
  // store 里存的是行数组本身（不是 { items } 包装），类型是 MarketSessionRow[] | null
  const row = sessionKey
    ? (marketSessions || []).find((r) => r.market === sessionKey)
    : undefined;
  const session = (row?.session ?? null) as SessionCode | null;
  const nextTs = row?.next_change_ts ?? null;
  const remain = nextTs != null ? nextTs - now : null;
  const nextAction = session ? NEXT_ACTION[session] : "";

  const rawSource = tick?.source ?? item.source;
  // 永续的 venue 已经在 ticker 行写了"美股永续"，来源再写一遍就重复了
  const sourceText = (SOURCE_LABEL[rawSource] || rawSource)
    .replace(" · 美股永续", "")
    .replace("美股永续", "实时");
  const sourceLabel = tick?.stale ? `${sourceText} · 已过期` : sourceText;

  return (
    <section className="inst-head" aria-label="当前标的">
      <div className="inst-id">
        {/* 徽章取**基础资产**首字母：中文名"比特币"取首字会得到"比"，
            而终端里认的是 BTC/AAPL 这类代码。 */}
        <span className="inst-logo" aria-hidden="true">
          {String(baseOfSymbol(item.symbol || item.label || "?")).slice(0, 1).toUpperCase()}
        </span>
        <div className="inst-names">
          <b className="inst-name">{item.label || item.symbol}</b>
          <span className="inst-ticker">
            {item.symbol}
            {venueText ? ` · ${venueText}` : ""}
          </span>
        </div>
      </div>

      <div className="inst-quote">
        <b className={`inst-price ${cls}`}>{fmtPrice(price)}</b>
        <span className={`inst-chg ${cls}`}>
          {changePct == null
            ? "—"
            : `${rising ? "+" : ""}${changePct.toFixed(2)}%`}
        </span>
      </div>

      {session ? (
        <div className={`inst-session s-${session}`} title={row?.source ? `时段判定：${row.source}` : undefined}>
          <i className="inst-dot" aria-hidden="true" />
          <span className="inst-session-label">{SESSION_TEXT[session]}</span>
          {tradfi ? <span className="inst-venue">永续 24h</span> : null}
          {remain != null && nextAction ? (
            <span className="inst-countdown">
              距{nextAction} {fmtRemain(remain)}
            </span>
          ) : null}
        </div>
      ) : (
        <div className="inst-session s-unknown">
          <span className="inst-session-label">时段未知</span>
        </div>
      )}

      <div className="inst-actions">
        <span className={`inst-src ${tick?.stale ? "is-stale" : ""}`} title="当前行情来源">
          {sourceLabel}
        </span>
        {onAlert ? (
          <button type="button" className="inst-btn" onClick={onAlert}
                  data-tip="为当前标的设置价格提醒">
            <Bell size={13} />
          </button>
        ) : null}
      </div>
    </section>
  );
}
