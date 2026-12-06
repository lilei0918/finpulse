/**
 * 图表指标渲染层。
 *
 * 设计约束：
 * - 不重建 chart 实例，只用 series.update()/setData()。
 * - 主图覆盖线共用右侧价格轴；副图各自独立 priceScale + scaleMargins 分区
 *   （lightweight-charts 4.x 无原生 Pane，方案 A）。
 * - 一个 ChartPanel 只算一次 K 线，所有指标共用同一份 candles。
 * - 增量更新只推进指标状态，不重算全历史。
 * - 视觉配置（颜色/可见性）只改 series options，不进入计算路径：
 *   只有新增指标或 name/period/mode/output/basis/market/flatMode 变化才重建
 *   该指标实例并 warmup。
 * - 未收盘末根按 provisional 派生（不推进状态机）；收起事件（closed=true）
 *   才提交状态，收盘后数值与批量计算一致。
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

/** 增量更新的状态机反馈：出现跳根/乱序时由调用方触发一次整段重载。 */
export interface LayerUpdateResult {
  needsBackfill: boolean;
}

interface PaneLayout {
  price: { top: number; bottom: number };
  volume: { top: number; bottom: number };
  panes: { top: number; bottom: number }[];
}

const LAYOUTS: PaneLayout[] = [
  // 副图高度 = 原值的一半，价格区相应增高；调整时保持 price/volume/panes 互不重叠。
  { price: { top: 0.08, bottom: 0.28 }, volume: { top: 0.76, bottom: 0.02 }, panes: [] },
  {
    price: { top: 0.04, bottom: 0.32 },
    volume: { top: 0.68, bottom: 0.20 },
    panes: [{ top: 0.80, bottom: 0.02 }],
  },
  {
    price: { top: 0.04, bottom: 0.31 },
    volume: { top: 0.69, bottom: 0.19 },
    panes: [{ top: 0.81, bottom: 0.12 }, { top: 0.88, bottom: 0.05 }],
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
  /** 计算参数签名：仅用于判断是否需要重建实例，视觉配置不参与。 */
  private signatures = new Map<string, string>();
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
    // 质量只影响可见性（partial 隐藏指标线），不触发任何 warmup。
    this.applyVisibility();
  }

  applyConfig(config: ChartIndicatorConfig): void {
    this.config = config;
    const compute = new Set<string>();
    this.syncOverlays(compute);
    this.syncPanes(compute);
    this.applyLayout();
    // 颜色/可见性改动到这里就结束了：compute 只在新增指标或计算参数变化时非空，
    // 此时才重建该指标实例并 warmup 它自己（不是全部指标）。
    for (const id of compute) this.refreshSeries(id);
  }

  setData(candles: ChartCandle[]): void {
    this.candles = candles;

    for (const overlay of this.config.overlays) {
      const series = this.overlaySeries.get(overlay.id);
      if (!series) continue;
      series.setData(this.pointsFor(overlay.id));
    }
    for (const pane of this.config.panes) {
      const series = this.paneSeries.get(pane.id);
      if (!series) continue;
      series.setData(this.panePoints(pane));
    }
  }

  /**
   * 增量更新一根 K 线。
   * `closed=false` 时指标只派生 provisional 值，不推进入已确认状态；收盘事件传 true。
   * 返回 needsBackfill：跳根/乱序（无法用增量补）时调用方应做一次整段重载。
   */
  update(candle: ChartCandle, closed = true): LayerUpdateResult {
    const last = this.candles[this.candles.length - 1];
    if (!last) return { needsBackfill: false };
    // 晚到的旧根：增量无法回退状态机，交给调用方整段重载。
    if (candle.time < last.time) return { needsBackfill: true };

    let needsBackfill = false;
    if (this.intervalMs && candle.time * 1000 > last.time * 1000 + this.intervalMs) {
      needsBackfill = true;
    }

    const replacing = candle.time === last.time;
    if (replacing) this.candles[this.candles.length - 1] = candle;
    else this.candles.push(candle);

    const time = toTime(candle.time);

    for (const overlay of this.config.overlays) {
      const series = this.overlaySeries.get(overlay.id);
      const instance = this.instances.get(overlay.id);
      if (!series || !instance) continue;
      const result = instance.update(asIndicatorCandle(candle), closed);
      if (result.needsBackfill) needsBackfill = true;
      if (result.value !== null) series.update({ time, value: result.value });
    }

    for (const pane of this.config.panes) {
      const series = this.paneSeries.get(pane.id);
      if (!series) continue;
      if (pane.name === "oi") continue;
      const instance = this.instances.get(pane.id);
      if (!instance) continue;
      const result = instance.update(asIndicatorCandle(candle), closed);
      if (result.needsBackfill) needsBackfill = true;
      if (result.value !== null) series.update({ time, value: result.value });
    }

    return { needsBackfill };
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
    this.signatures.clear();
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

  /** 视觉变更（颜色/可见性/质量隐藏）只更新 series options。 */
  private applyVisibility(): void {
    for (const overlay of this.config.overlays) {
      this.overlaySeries.get(overlay.id)?.applyOptions({
        visible: overlay.visible && this.quality !== "partial",
      });
    }
    for (const pane of this.config.panes) {
      this.paneSeries.get(pane.id)?.applyOptions({
        visible: pane.visible && this.quality !== "partial",
      });
    }
  }

  private syncOverlays(compute: Set<string>): void {
    const wanted = new Map(this.config.overlays.map((o) => [o.id, o]));
    for (const [id, series] of Array.from(this.overlaySeries.entries())) {
      if (!wanted.has(id)) {
        try { this.chart.removeSeries(series); } catch { /* ignore */ }
        this.overlaySeries.delete(id);
        this.instances.delete(id);
        this.signatures.delete(id);
        compute.delete(id);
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
        compute.add(overlay.id);
      }
      // 颜色/可见性属于视觉配置，只 applyOptions。
      this.overlaySeries.get(overlay.id)?.applyOptions({
        color: overlay.color,
        visible: overlay.visible && this.quality !== "partial",
      });
      if (this.ensureInstance(
        overlay.id, overlay.name, overlay.period, overlay.mode,
        overlay.output, overlay.market, undefined, overlay.flatMode,
      )) {
        compute.add(overlay.id);
      }
    }
  }

  private syncPanes(compute: Set<string>): void {
    const wanted = new Map(this.config.panes.map((p) => [p.id, p]));
    for (const [id, series] of Array.from(this.paneSeries.entries())) {
      if (!wanted.has(id)) {
        try { this.chart.removeSeries(series); } catch { /* ignore */ }
        this.paneSeries.delete(id);
        this.instances.delete(id);
        this.signatures.delete(id);
        compute.delete(id);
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
        compute.add(pane.id);
      }
      this.paneSeries.get(pane.id)?.applyOptions({
        color: pane.color,
        visible: pane.visible && this.quality !== "partial",
      });
      if (pane.name !== "oi") {
        if (this.ensureInstance(
          pane.id, pane.name, pane.period, pane.mode,
          pane.output, pane.market, pane.basis, pane.flatMode,
        )) {
          compute.add(pane.id);
        }
      }
      this.chart.priceScale(scaleId).applyOptions({
        autoScale: true,
        visible: false,
        scaleMargins: { top: 0.1, bottom: 0.1 },
      });
    });
  }

  /**
   * 只在计算参数签名变化时重建实例；返回是否重建（重建后调用方负责 warmup）。
   * 视觉配置（颜色/可见性）不参与签名，因此改颜色不会触发 warmup。
   */
  private ensureInstance(
    id: string,
    name: string,
    period?: number,
    mode?: string,
    output?: string,
    market?: string,
    basis?: string,
    flatMode?: string,
  ): boolean {
    const entry = REGISTRY[name];
    if (!entry) {
      this.instances.delete(id);
      this.signatures.delete(id);
      return false;
    }
    const signature = `${name}:${period ?? ""}:${mode ?? ""}:${output ?? ""}:${market ?? ""}:${basis ?? ""}:${flatMode ?? ""}:${this.intervalMs ?? ""}`;
    if (this.instances.has(id) && this.signatures.get(id) === signature) return false;
    const params: Record<string, unknown> = {};
    if (period !== undefined) params.period = period;
    if (mode !== undefined) params.mode = mode;
    if (output !== undefined) params.output = output;
    if (market !== undefined) params.market = market;
    if (basis !== undefined) params.basis = basis;
    if (flatMode !== undefined) params.flatMode = flatMode;
    this.instances.set(id, entry.build(params, this.intervalMs));
    this.signatures.set(id, signature);
    return true;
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

  /**
   * 全历史 warmup + 末根 provisional 派生。
   * 末根永远按未收盘派生（不推进状态机）；随后收盘事件 update(..., true) 才提交，
   * 保证「未收盘 → 收盘」与一次性批量计算的末值一致。
   */
  private computeValues(instance: Indicator): (number | null)[] {
    const length = this.candles.length;
    if (!length) return [];
    const values = instance.warmup(this.candles.slice(0, -1).map(asIndicatorCandle));
    const result = instance.update(asIndicatorCandle(this.candles[length - 1]), false);
    values.push(result.value);
    return values;
  }

  private pointsFromValues(values: (number | null)[]): { time: UTCTimestamp; value: number }[] {
    const out: { time: UTCTimestamp; value: number }[] = [];
    this.candles.forEach((candle, index) => {
      const value = values[index];
      if (value === null || value === undefined) return;
      out.push({ time: toTime(candle.time), value });
    });
    return out;
  }

  private pointsFor(id: string): { time: UTCTimestamp; value: number }[] {
    const instance = this.instances.get(id);
    if (!instance) return [];
    return this.pointsFromValues(this.computeValues(instance));
  }

  /** 计算参数变化后只重算该指标，不波及其它线。 */
  private refreshSeries(id: string): void {
    const overlay = this.overlaySeries.get(id);
    if (overlay) {
      overlay.setData(this.pointsFor(id));
      return;
    }
    const paneIndex = this.config.panes.findIndex((pane) => pane.id === id);
    const series = this.paneSeries.get(id);
    if (paneIndex < 0 || !series) return;
    series.setData(this.panePoints(this.config.panes[paneIndex]));
  }

  private panePoints(pane: PaneConfig): { time: UTCTimestamp; value: number }[] {
    if (pane.name !== "oi") {
      const instance = this.instances.get(pane.id);
      if (!instance) return [];
      return this.pointsFromValues(this.computeValues(instance));
    }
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
}

export { overlayLabel, paneLabel };
