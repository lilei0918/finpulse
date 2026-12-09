/**
 * OKX public books5 WebSocket.
 *
 * The DOM order ticket must not price from a 2s REST poll while the user is
 * clicking.  This hook talks directly to OKX's public market-data WebSocket so
 * best bid/ask are the same stream OKX web uses.  It is read-only; orders still
 * go through the backend OMS and risk engine.
 */
import { useEffect, useRef, useState } from "react";

export interface LiveBook {
  bid: number | null;
  ask: number | null;
  ts: number | null;
  connected: boolean;
  source: "okx-ws" | "rest";
}

const EMPTY: LiveBook = { bid: null, ask: null, ts: null, connected: false, source: "rest" };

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

export function useLiveBook(exchange: string, symbol: string): LiveBook {
  const [book, setBook] = useState<LiveBook>(EMPTY);
  const lastPush = useRef(0);
  const pending = useRef<LiveBook | null>(null);
  const timer = useRef<number | undefined>(undefined);

  useEffect(() => {
    if (exchange !== "okx") {
      setBook(EMPTY);
      return;
    }
    const instId = okxInstId(symbol);
    if (!instId) { setBook(EMPTY); return; }
    let stopped = false;
    let socket: WebSocket | null = null;
    let reconnect: number | undefined;
    let poll: number | undefined;

    const flush = () => {
      if (pending.current) {
        setBook(pending.current);
        pending.current = null;
      }
      lastPush.current = Date.now();
    };

    const connect = () => {
      if (stopped) return;
      try {
        socket = new WebSocket("wss://ws.okx.com:8443/ws/v5/public");
      } catch {
        reconnect = window.setTimeout(connect, 2500);
        return;
      }
      socket.onopen = () => {
        socket?.send(JSON.stringify({
          op: "subscribe",
          args: [{ channel: "books5", instId }],
        }));
      };
      socket.onmessage = (event) => {
        const raw = String(event.data);
        if (raw === "ping") { socket?.send("pong"); return; }
        try {
          const msg = JSON.parse(raw) as {
            arg?: { channel?: string; instId?: string };
            data?: Array<{ bids?: string[][]; asks?: string[][]; ts?: string }>;
          };
          if (msg.arg?.channel !== "books5" || msg.arg.instId !== instId) return;
          const row = msg.data?.[0];
          if (!row) return;
          const bid = Number(row.bids?.[0]?.[0]);
          const ask = Number(row.asks?.[0]?.[0]);
          if (!Number.isFinite(bid) || !Number.isFinite(ask) || bid <= 0 || ask <= 0) return;
          pending.current = {
            bid, ask, ts: Number(row.ts) || Date.now(),
            connected: true, source: "okx-ws",
          };
          // books5 pushes ~100ms; keep DOM updates close to the stream.
          if (Date.now() - lastPush.current >= 50) flush();
          else if (timer.current == null) {
            timer.current = window.setTimeout(() => { timer.current = undefined; flush(); }, 50);
          }
        } catch { /* ignore non-JSON */ }
      };
      socket.onerror = () => socket?.close();
      socket.onclose = () => {
        if (stopped) return;
        setBook((prev) => ({ ...prev, connected: false, source: "rest" }));
        reconnect = window.setTimeout(connect, 2500);
      };
    };

    connect();
    // If no WS payload arrives, fall back to the REST depth state already in
    // the ticket; expose it as stale rather than pretending it is live.
    poll = window.setInterval(() => {
      setBook((prev) => {
        const age = prev.ts == null ? Infinity : Date.now() - prev.ts;
        return age > 3000 && prev.connected ? { ...prev, connected: false } : prev;
      });
    }, 1000);
    return () => {
      stopped = true;
      window.clearTimeout(reconnect);
      window.clearTimeout(timer.current);
      window.clearInterval(poll);
      timer.current = undefined;
      socket?.close();
    };
  }, [exchange, symbol]);

  return book;
}
