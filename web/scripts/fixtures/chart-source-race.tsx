import React from "react";
import { createRoot } from "react-dom/client";
import { ChartPanel } from "../../src/Chart";
import { useApp } from "../../src/store";
import { fetchKlinesCached } from "../../src/klineCache";

const root = createRoot(document.querySelector("#root")!);
const item = { source: "binance_futures", market: "crypto", key: "BTCUSDT.PERP", symbol: "BTCUSDT", label: "BTC" };
const minute = Math.floor(Date.now() / 60000) * 60000;
const bar = (offset: number, close: number) => {
  const time = minute + offset * 60000;
  return [time, 100, 130, 90, close, 9, time + 59999, 1000, 77, 4, 400, 33];
};

let source = "binance-contract";
let release: (() => void) | undefined;
let fullRequests = 0;
let okxPolls = 0;
let tailRequests = 0;
const delayTail = location.search === "?delay-tail";
window.fetch = async (input) => {
  const url = new URL(String(input), location.href);
  if (url.pathname !== "/api/klines") return new Response("{}");
  const limit = Number(url.searchParams.get("limit"));
  const requestedSource = source;
  const bars = [bar(-1, 99), bar(0, source === "okx-swap" ? 105 : 100)];
  if (limit === 24 && ++tailRequests === 1 && delayTail) {
    await new Promise<void>(resolve => { release = resolve; });
  }
  if (limit === 20000) {
    bars.unshift(bar(-2, 98));
    if (++fullRequests === 1 && !delayTail) await new Promise<void>(resolve => { release = resolve; });
  }
  if (limit === 24 && requestedSource === "okx-swap") {
    okxPolls++;
    useApp.getState().applyKline(item.symbol, "1m", bar(0, 120), false, Date.now(), 0, 0, "binance-contract");
  }
  return new Response(JSON.stringify(bars), { headers: { "X-Tboard-Kline-Source": requestedSource } });
};

Object.assign(window, { scenario: {
  switchWhenPending() {
    if (!release) throw new Error("expected request has not started");
    source = "okx-swap";
  },
  tailRequests: () => tailRequests,
  okxPolls: () => okxPolls,
  pending: () => Boolean(release),
  release: () => release!(),
  history: (limit: number) => fetchKlinesCached(item, "1m", limit),
} });
root.render(<ChartPanel item={item} slot={0} alerts={[]} mode="monitor" interval="1m" height={320} onZoom={() => {}} />);
