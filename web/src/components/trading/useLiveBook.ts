/**
 * OKX 公共行情：最优买卖价（bbo-tbt）+ 标记价（mark-price）。
 *
 * 为什么不用 books5：
 *   books5 是「5 档快照」，交易所固定 100ms 推一次；bbo-tbt 是逐笔最优买卖价，
 *   实测推送间隔约 20ms。下单面板只关心买一/卖一，因此用 bbo-tbt 才不会被
 *   100ms 的快照节拍量化。若 bbo-tbt 迟迟没有数据（极少数 instId 不支持），
 *   自动退回 books5，并在 channel 字段里标明当前用的是哪条通道。
 *
 * 关于「实时」：
 *   任何客户端都不可能和交易所撮合引擎完全同价——能看到的最新价永远等于
 *   「交易所撮合时刻 + 网络单程延迟(+ 快照节拍)」。所以这里额外记录
 *   recvAt（本机收到该帧的时刻）与 ts（交易所时间戳），用 age 判断数据是否
 *   新鲜、用 skew 判断本机时钟是否偏移。判定新鲜度必须用本机 recvAt，
 *   不能用交易所 ts 直接减 Date.now()（本机时钟不准时会误判）。
 *
 * 该 hook 只读，下单仍走后端 OMS 与风控。
 */
import { useEffect, useRef, useState } from "react";

export interface LiveBook {
  bid: number | null;
  ask: number | null;
  /** 交易所标记价（markPx），不是买卖价中点。 */
  mark: number | null;
  /** 交易所推送帧的时间戳（ms）。 */
  ts: number | null;
  /** 本机收到该帧的时刻（ms，Date.now 口径）。 */
  recvAt: number | null;
  channel: "bbo-tbt" | "books5" | null;
  connected: boolean;
  source: "okx-ws" | "rest";
}

const EMPTY: LiveBook = {
  bid: null, ask: null, mark: null, ts: null, recvAt: null,
  channel: null, connected: false, source: "rest",
};

/** 数据已静默多久（ms）。没有收到过任何帧时返回 Infinity。 */
export function bookAgeMs(book: LiveBook): number {
  return book.recvAt == null ? Infinity : Date.now() - book.recvAt;
}

/** 本机时钟与交易所的偏差（ms，正数=本机偏快）。用于提示时钟不准。 */
export function bookSkewMs(book: LiveBook): number | null {
  if (book.ts == null || book.recvAt == null) return null;
  return book.recvAt - book.ts;
}

function okxInstId(symbol: string): string | null {
  if (!symbol) return null;
  if (symbol.includes(":")) {
    const [pair] = symbol.split(":");
    const [base, quote] = pair.split("/");
    // OKX derivatives use BASE-QUOTE-SWAP, not the settlement currency.
    return base && quote ? `${base}-${quote}-SWAP` : null;
  }
  const [base, quote] = symbol.split("/");
  return base && quote ? `${base}-${quote}` : null;
}

/** 静默超过该时长就主动断开重连，避免「socket 活着但数据早停了」。 */
const SILENCE_RECONNECT_MS = 8_000;
/**
 * 超过该时长没有新帧即视为不新鲜：票面不再用它定价，下单直接拦住。
 * bbo-tbt 正常 20ms 一帧，静默 1 秒等于丢了约 50 帧，已经不是「实时」。
 */
export const BOOK_STALE_MS = 1_000;
/** bbo-tbt 迟迟不来时回退 books5 的等待时间。 */
const BBO_FALLBACK_MS = 2_500;

export function useLiveBook(
  exchange: string,
  symbol: string,
  /** 同步保存「最新一帧」，供点击下单时读取，避免用到上一帧渲染的价格。 */
  latestRef?: { current: LiveBook | null },
): LiveBook {
  const [book, setBook] = useState<LiveBook>(EMPTY);
  const pending = useRef<Partial<LiveBook> | null>(null);
  const raf = useRef<number | null>(null);

  useEffect(() => {
    if (exchange !== "okx") {
      if (latestRef) latestRef.current = null;
      setBook(EMPTY);
      return;
    }
    const instId = okxInstId(symbol);
    if (!instId) {
      if (latestRef) latestRef.current = null;
      setBook(EMPTY);
      return;
    }

    let stopped = false;
    let socket: WebSocket | null = null;
    let reconnect: number | undefined;
    let watchdog: number | undefined;
    let bboTimer: number | undefined;
    let gotBbo = false;
    let lastRecv = 0;

    /** 同一帧内合并多次推送，最多每个动画帧渲染一次。 */
    const schedule = () => {
      if (raf.current != null) return;
      raf.current = window.requestAnimationFrame(() => {
        raf.current = null;
        const next = pending.current;
        pending.current = null;
        if (!next || stopped) return;
        setBook((prev) => ({ ...prev, ...next }));
      });
    };

    const push = (patch: Partial<LiveBook>, recvAt: number) => {
      lastRecv = recvAt;
      pending.current = { ...(pending.current || {}), ...patch };
      // 关键：ref 在 rAF 之前同步更新。下单时读 ref 才是「此刻最新」的买一/卖一，
      // 而不是上一帧渲染时的那一帧。
      if (latestRef) latestRef.current = { ...(latestRef.current ?? EMPTY), ...patch };
      schedule();
    };

    const subscribe = (channel: string) => {
      socket?.send(JSON.stringify({ op: "subscribe", args: [{ channel, instId }] }));
    };

    const connect = () => {
      if (stopped) return;
      gotBbo = false;
      try {
        socket = new WebSocket("wss://ws.okx.com:8443/ws/v5/public");
      } catch {
        reconnect = window.setTimeout(connect, 2000);
        return;
      }
      socket.onopen = () => {
        subscribe("bbo-tbt");
        subscribe("mark-price");
        // bbo-tbt 个别 instId 不可用时退回 books5（100ms 快照）。
        bboTimer = window.setTimeout(() => {
          if (!gotBbo && !stopped) subscribe("books5");
        }, BBO_FALLBACK_MS);
      };
      socket.onmessage = (event) => {
        const raw = String(event.data);
        if (raw === "ping") { socket?.send("pong"); return; }
        if (raw === "pong") return;
        let msg: {
          event?: string;
          arg?: { channel?: string; instId?: string };
          data?: Array<{ bids?: string[][]; asks?: string[][]; ts?: string; markPx?: string }>;
        };
        try {
          msg = JSON.parse(raw);
        } catch { return; }
        if (msg.event) return; // subscribe / error 回执
        const channel = msg.arg?.channel;
        if (!channel || msg.arg?.instId !== instId) return;
        const row = msg.data?.[0];
        if (!row) return;
        const recvAt = Date.now();
        const ts = Number(row.ts) || null;

        if (channel === "mark-price") {
          const mark = Number(row.markPx);
          if (Number.isFinite(mark) && mark > 0) push({ mark, ts, recvAt }, recvAt);
          return;
        }
        if (channel !== "bbo-tbt" && channel !== "books5") return;
        if (channel === "bbo-tbt") gotBbo = true;
        const bid = Number(row.bids?.[0]?.[0]);
        const ask = Number(row.asks?.[0]?.[0]);
        if (!Number.isFinite(bid) || !Number.isFinite(ask) || bid <= 0 || ask <= 0) return;
        push({
          bid, ask, ts, recvAt,
          channel, connected: true, source: "okx-ws",
        }, recvAt);
      };
      socket.onerror = () => socket?.close();
      socket.onclose = () => {
        if (stopped) return;
        setBook((prev) => ({ ...prev, connected: false, source: "rest" }));
        window.clearTimeout(bboTimer);
        reconnect = window.setTimeout(connect, 2000);
      };
    };

    connect();

    // 看门狗：socket 还在但数据停了也要重连 —— 「连接存在」不等于「数据在动」。
    watchdog = window.setInterval(() => {
      if (stopped) return;
      const age = lastRecv === 0 ? Infinity : Date.now() - lastRecv;
      if (age > SILENCE_RECONNECT_MS) {
        try { socket?.close(); } catch { /* already closed */ }
        return;
      }
      setBook((prev) => {
        const stale = age > BOOK_STALE_MS;
        return stale === !prev.connected ? prev : { ...prev, connected: !stale };
      });
    }, 1000);

    return () => {
      stopped = true;
      if (latestRef) latestRef.current = null;
      window.clearTimeout(reconnect);
      window.clearTimeout(bboTimer);
      window.clearInterval(watchdog);
      if (raf.current != null) window.cancelAnimationFrame(raf.current);
      raf.current = null;
      pending.current = null;
      socket?.close();
    };
  }, [exchange, symbol, latestRef]);

  return book;
}
