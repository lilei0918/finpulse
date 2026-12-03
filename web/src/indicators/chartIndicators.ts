/**
 * 图表指标渲染层。
 *
 * 设计约束：
 * - 不重建 chart 实例，只用 series.update()/setData()。
 * - 主图覆盖线共用右侧价格轴；副图各自独立 priceScale + scaleMargins 分区
 *   （lightweight-charts 4.x 无原生 Pane，方案 A）。
 * - 一个 ChartPanel 只算一次 K 线，所有指标共用同一份 candles。
 * - 增量更新只推进指标状态，不重算全历史。
 */

import type { IChartApi, ISeriesApi, UTCTimestamp } from "lightweight-charts";
import { REGISTRY } from "./registry";
import type { Indicator } from "./base";

import type { ChartIndicatorConfig, OverlayConfig, PaneConfig } from "./config";
import { paneLabel, overlayLabel } from "./config";

export interface ChartCandle {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  quoteVolume?: number | null;
  takerBuyBase?: number | null;
  takerBuyQuote?: number | null;
}

export interface OiPoint {
  ts: number;
  oi: number;
}

interface PaneLayout {
  price: { top: number; bottom: number };
  volume: { top: number; bottom: number };
  panes: { top: number; bottom: number }[];
}

const LAYOUTS: PaneLayout[] = [
  { price: { top: 0.08, bottom: 0.28 }, volume: { top: 0.76, bottom: 0.02 }, panes: [] },
  {
    price: { top: 0.04, bottom: 0.54 },
    volume: { top: 0.48, bottom: 0.40 },
    panes: [{ top: 0.62, bottom: 0.02 }],
  },
  {
    price: { top: 0.04, bottom: 0.48 },
    volume: { top: 0.54, bottom: 0.34 },
    panes: [{ top: 0.68, bottom: 0.17 }, { top: 0.85, bottom: 0.02 }],
  },
];

function toTime(tsSeconds: number): UTCTimestamp {
  // ChartCandle.time 已是 Unix 秒级时间戳，与 lightweight-charts 的 UTCTimestamp 一致。
  return Math.floor(tsSeconds) as UTCTimestamp;
}

function asIndicatorCandle(candle: ChartCandle) {
  return {
    ts: candle.time * 1000,
    open: candle.open,
    high: candle.high,
    low: candle.low,
    close: candle.close,
    volume: candle.volume,
    quoteVolume: candle.quoteVolume,
    takerBuyBase: candle.takerBuyBase,
    takerBuyQuote: candle.takerBuyQuote,
  };
}

export class ChartIndicatorLayer {
  private chart: IChartApi;
  private config: ChartIndicatorConfig = { overlays: [], panes: [] };
  private candles: ChartCandle[] = [];
  private overlaySeries = new Map<string, ISeriesApi<"Line">>();
  private paneSeries = new Map<string, ISeriesApi<"Line">>();
  private instances = new Map<string, Indicator>();
  private oiPoints: OiPoint[] = [];
  private intervalMs?: number;
  private quality: "ok" | "partial" | "unknown" = "unknown";

  constructor(chart: IChartApi, intervalMs?: number) {
    this.chart = chart;
    this.intervalMs = intervalMs;
  }

  setIntervalMs(intervalMs?: number): void {
    this.intervalMs = intervalMs;
  }

  setQuality(quality: "ok" | "partial" | "unknown"): void {
    if (this.quality === quality) return;
    this.quality = quality;
    this.syncOverlays();
    this.syncPanes();
    if (this.candles.length) this.setData(this.candles);
  }

  applyConfig(config: ChartIndicatorConfig): void {
    this.config = config;
    this.syncOverlays();
    this.syncPanes();
    this.applyLayout();
    if (this.candles.length) this.setData(this.candles);
  }

  setData(candles: ChartCandle[]): void {
    this.candles = candles;

    for (const overlay of this.config.overlays) {
      const series = this.overlaySeries.get(overlay.id);
      if (!series) continue;
      series.setData(this.overlayPoints(overlay));
    }
    for (const pane of this.config.panes) {
      const series = this.paneSeries.get(pane.id);
      if (!series) continue;
      series.setData(this.panePoints(pane));
    }
  }

  update(candle: ChartCandle): void {
    const last = this.candles[this.candles.length - 1];
    if (!last || candle.time < last.time) return;
    const replacing = candle.time === last.time;
    if (replacing) this.candles[this.candles.length - 1] = candle;
    else this.candles.push(candle);

    const time = toTime(candle.time);

    for (const overlay of this.config.overlays) {
      const series = this.overlaySeries.get(overlay.id);
      const instance = this.instances.get(overlay.id);
      if (!series || !instance) continue;
      const result = instance.update(asIndicatorCandle(candle), true);
      if (result.value !== null) series.update({ time, value: result.value });
    }

    for (const pane of this.config.panes) {
      const series = this.paneSeries.get(pane.id);
      if (!series) continue;
      if (pane.name === "oi") continue;
      const instance = this.instances.get(pane.id);
      if (!instance) continue;
      const result = instance.update(asIndicatorCandle(candle), true);
      if (result.value !== null) series.update({ time, value: result.value });
    }
  }

  setOiPoints(points: OiPoint[]): void {
    this.oiPoints = points;
    for (const pane of this.config.panes) {
      if (pane.name !== "oi") continue;
      const series = this.paneSeries.get(pane.id);
      if (series) series.setData(this.panePoints(pane));
    }
  }

  latest(): Record<string, number | null> {
    const out: Record<string, number | null> = {};
    for (const overlay of this.config.overlays) {
      out[overlay.id] = this.instances.get(overlay.id)?.getLatest() ?? null;
    }
    for (const pane of this.config.panes) {
      out[pane.id] = this.instances.get(pane.id)?.getLatest() ?? null;
    }
    return out;
  }

  destroy(): void {
    for (const series of this.overlaySeries.values()) {
      try { this.chart.removeSeries(series); } catch { /* 图表已销毁 */ }
    }
    for (const series of this.paneSeries.values()) {
      try { this.chart.removeSeries(series); } catch { /* 图表已销毁 */ }
    }
    this.overlaySeries.clear();
    this.paneSeries.clear();
    this.instances.clear();
  }

  // ---------------------------------------------------------------- 内部

  private cumulative(deltas: (number | null)[]): (number | null)[] {
    let total = 0;
    return deltas.map((delta) => {
      if (delta === null) return null;
      total += delta;
      return total;
    });
  }

  private syncOverlays(): void {
    const wanted = new Map(this.config.overlays.map((o) => [o.id, o]));
    for (const [id, series] of Array.from(this.overlaySeries.entries())) {
      if (!wanted.has(id)) {
        try { this.chart.removeSeries(series); } catch { /* ignore */ }
        this.overlaySeries.delete(id);
        this.instances.delete(id);
      }
    }
    for (const overlay of this.config.overlays) {
      if (!this.overlaySeries.has(overlay.id)) {
        const series = this.chart.addLineSeries({
          color: overlay.color,
          lineWidth: 1,
          priceLineVisible: false,
          lastValueVisible: false,
          crosshairMarkerVisible: false,
          priceScaleId: "right",
          visible: overlay.visible && this.quality !== "partial",
        });
        this.overlaySeries.set(overlay.id, series);
      }
      this.overlaySeries.get(overlay.id)?.applyOptions({
        color: overlay.color,
        visible: overlay.visible && this.quality !== "partial",
      });
      this.ensureInstance(overlay.id, overlay.name, overlay.period, overlay.mode, overlay.output, overlay.market, undefined, overlay.flatMode);
    }
  }

  private syncPanes(): void {
    const wanted = new Map(this.config.panes.map((p) => [p.id, p]));
    for (const [id, series] of Array.from(this.paneSeries.entries())) {
      if (!wanted.has(id)) {
        try { this.chart.removeSeries(series); } catch { /* ignore */ }
        this.paneSeries.delete(id);
        this.instances.delete(id);
      }
    }
    this.config.panes.forEach((pane, index) => {
      const scaleId = `ind-${index}`;
      if (!this.paneSeries.has(pane.id)) {
        const series = this.chart.addLineSeries({
          color: pane.color,
          lineWidth: 1,
          priceLineVisible: false,
          lastValueVisible: false,
          crosshairMarkerVisible: false,
          priceScaleId: scaleId,
          visible: pane.visible && this.quality !== "partial",
        });
        this.paneSeries.set(pane.id, series);
      }
      this.paneSeries.get(pane.id)?.applyOptions({
        color: pane.color,
        visible: pane.visible && this.quality !== "partial",
      });
      if (pane.name !== "oi") {
        this.ensureInstance(pane.id, pane.name, pane.period, pane.mode, pane.output, pane.market, pane.basis, pane.flatMode);
      }
      this.chart.priceScale(scaleId).applyOptions({
        autoScale: true,
        visible: false,
        scaleMargins: { top: 0.1, bottom: 0.1 },
      });
    });
  }

  private ensureInstance(
    id: string,
    name: string,
    period?: number,
    mode?: string,
    output?: string,
    market?: string,
    basis?: string,
    flatMode?: string,
  ): void {
    const entry = REGISTRY[name];
    if (!entry) {
      this.instances.delete(id);
      return;
    }
    const existing = this.instances.get(id);
    const signature = `${name}:${period ?? ""}:${mode ?? ""}:${output ?? ""}:${market ?? ""}:${basis ?? ""}:${flatMode ?? ""}`;
    if (existing && (existing as unknown as { __sig?: string }).__sig === signature) return;
    const params: Record<string, unknown> = {};
    if (period !== undefined) params.period = period;
    if (mode !== undefined) params.mode = mode;
    if (output !== undefined) params.output = output;
    if (market !== undefined) params.market = market;
    if (basis !== undefined) params.basis = basis;
    if (flatMode !== undefined) params.flatMode = flatMode;
    const indicator = entry.build(params, this.intervalMs);
    (indicator as unknown as { __sig?: string }).__sig = signature;
    this.instances.set(id, indicator);
  }

  private applyLayout(): void {
    const count = Math.min(this.config.panes.length, 2);
    const layout = LAYOUTS[count];
    this.chart.priceScale("right").applyOptions({
      autoScale: true,
      scaleMargins: { ...layout.price },
    });
    this.chart.priceScale("vol").applyOptions({
      autoScale: true,
      scaleMargins: { ...layout.volume },
    });
    this.config.panes.forEach((_pane, index) => {
      const margins = layout.panes[index];
      if (!margins) return;
      this.chart.priceScale(`ind-${index}`).applyOptions({
        autoScale: true,
        visible: false,
        scaleMargins: { ...margins },
      });
    });
  }

  private overlayPoints(overlay: OverlayConfig): { time: UTCTimestamp; value: number }[] {
    const instance = this.instances.get(overlay.id);
    if (!instance) return [];
    const values = instance.warmup(this.candles.map(asIndicatorCandle));
    const out: { time: UTCTimestamp; value: number }[] = [];
    this.candles.forEach((candle, i) => {
      const value = values[i];
      if (value === null || value === undefined) return;
      out.push({ time: toTime(candle.time), value });
    });
    return out;
  }

  private panePoints(pane: PaneConfig): { time: UTCTimestamp; value: number }[] {
    if (pane.name === "oi") {
      if (!this.oiPoints.length) return [];
      const out: { time: UTCTimestamp; value: number }[] = [];
      let cursor = 0;
      let lastValue: number | null = null;
      for (const candle of this.candles) {
        while (cursor < this.oiPoints.length && this.oiPoints[cursor].ts <= candle.time * 1000) {
          lastValue = this.oiPoints[cursor].oi;
          cursor += 1;
        }
        if (lastValue !== null) out.push({ time: toTime(candle.time), value: lastValue });
      }
      return out;
    }
    const instance = this.instances.get(pane.id);
    if (!instance) return [];
    const values = instance.warmup(this.candles.map(asIndicatorCandle));
    const out: { time: UTCTimestamp; value: number }[] = [];
    this.candles.forEach((candle, i) => {
      const value = values[i];
      if (value === null || value === undefined) return;
      out.push({ time: toTime(candle.time), value });
    });
    return out;
  }
}

export { overlayLabel, paneLabel };
