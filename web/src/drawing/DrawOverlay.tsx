/**
 * 图表绘图覆盖层（SVG）。
 *
 * 为什么不用图表库的 Primitive：Lightweight Charts 的 PriceLine 只能画水平线，
 * 趋势线/矩形/斐波那契要么写自定义 Primitive（要自己管 pane 与坐标变换），
 * 要么在 DOM 上叠一层 SVG。选 SVG 的理由：
 * - 坐标只依赖 timeScale/series 的三个投影函数，库升级风险最小；
 * - 命中测试、拖动、文字标注都是普通 DOM 事件，不需要侵入绘制管线；
 * - 不遮挡图表：只有在「正在画」或「已选中」时才接管指针事件。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Drawing, DrawKind, DrawPoint } from "./model";
import { distanceToSegment, fibLevels, insideRect, measureStats, newId,
  needsTwoPoints, rayPoint } from "./model";

export interface Viewport {
  width: number;
  height: number;
  /** 时间 → x。超出可视区返回 null。 */
  timeToX: (t: number) => number | null;
  /** x → 时间。用于拖动时把像素换算回时间。 */
  xToTime: (x: number) => number | null;
  priceToY: (p: number) => number | null;
  yToPrice: (y: number) => number | null;
}

interface Props {
  items: Drawing[];
  tool: DrawKind | null;
  color: string;
  viewport: Viewport;
  selectedId: string | null;
  onCommit: (items: Drawing[]) => void;
  onSelect: (id: string | null) => void;
  onToolDone: () => void;
  formatPrice: (value: number) => string;
  /** 周期毫秒，用来把时间跨度换算成 K 线根数。 */
  stepMs: number;
}

const HIT_TOLERANCE = 6;

export function DrawOverlay({ items, tool, color, viewport, selectedId,
  onCommit, onSelect, onToolDone, formatPrice, stepMs }: Props) {
  const [draft, setDraft] = useState<DrawPoint[]>([]);
  const [hover, setHover] = useState<DrawPoint | null>(null);
  const dragRef = useRef<{ id: string; start: DrawPoint; origin: DrawPoint[] } | null>(null);
  const svgRef = useRef<SVGSVGElement | null>(null);

  // 换工具/换标的时放弃未完成的草图，避免把 A 图的锚点带到 B 图。
  useEffect(() => { setDraft([]); setHover(null); dragRef.current = null; },
    [tool, viewport.width, viewport.height]);

  const visible = useMemo(() => items.filter((item) => !item.hidden), [items]);

  const toPixel = useCallback((point: DrawPoint) => {
    const x = viewport.timeToX(point.t);
    const y = viewport.priceToY(point.p);
    if (x == null || y == null) return null;
    return { x, y };
  }, [viewport]);

  const pixelToPoint = useCallback((event: React.PointerEvent | PointerEvent) => {
    const rect = svgRef.current?.getBoundingClientRect();
    if (!rect) return null;
    const x = event.clientX - rect.left;
    const y = event.clientY - rect.top;
    const t = viewport.xToTime(x);
    const p = viewport.yToPrice(y);
    if (t == null || p == null) return null;
    return { t, p };
  }, [viewport]);

  /** 命中测试：线类按点到线段距离，矩形按外框。返回最上层命中的 id。 */
  const hitTest = useCallback((x: number, y: number): string | null => {
    for (let i = visible.length - 1; i >= 0; i -= 1) {
      const item = visible[i];
      if (item.kind === "hline") {
        const py = viewport.priceToY(item.points[0].p);
        if (py != null && Math.abs(py - y) <= HIT_TOLERANCE) return item.id;
        continue;
      }
      const a = toPixel(item.points[0]);
      const b = toPixel(item.points[1]);
      if (!a || !b) continue;
      if (item.kind === "rect") {
        if (insideRect(x, y, a.x, a.y, b.x, b.y)) return item.id;
      } else if (distanceToSegment(x, y, a.x, a.y, b.x, b.y) <= HIT_TOLERANCE) {
        return item.id;
      }
    }
    return null;
  }, [visible, toPixel, viewport]);

  const onPointerDown = (event: React.PointerEvent<SVGSVGElement>) => {
    if (event.button !== 0) return;
    const rect = svgRef.current?.getBoundingClientRect();
    if (!rect) return;
    const x = event.clientX - rect.left;
    const y = event.clientY - rect.top;

    if (!tool) {
      // 选择/拖动模式：命中就选中并可拖，空白处取消选中。
      const hit = hitTest(x, y);
      onSelect(hit);
      const target = visible.find((item) => item.id === hit);
      if (target && !target.locked) {
        const point = pixelToPoint(event);
        if (point) {
          dragRef.current = { id: target.id, start: point, origin: target.points.map((p) => ({ ...p })) };
          event.currentTarget.setPointerCapture(event.pointerId);
        }
      }
      return;
    }

    const point = pixelToPoint(event);
    if (!point) return;
    if (!needsTwoPoints(tool)) {
      onCommit([...items, { id: newId(), kind: tool, points: [point], color, locked: false, hidden: false }]);
      onToolDone();
      return;
    }
    if (draft.length === 0) {
      setDraft([point]);
      return;
    }
    onCommit([...items, { id: newId(), kind: tool, points: [draft[0], point], color, locked: false, hidden: false }]);
    setDraft([]);
    onToolDone();
  };

  const onPointerMove = (event: React.PointerEvent<SVGSVGElement>) => {
    const point = pixelToPoint(event);
    if (tool && draft.length === 1) setHover(point);
    const drag = dragRef.current;
    if (!drag || !point) return;
    // 拖动只改本地数据，松手才写回（避免每帧写 localStorage）。
    const dt = point.t - drag.start.t;
    const dp = point.p - drag.start.p;
    const moved = items.map((item) => item.id === drag.id
      ? { ...item, points: drag.origin.map((p) => ({ t: p.t + dt, p: p.p + dp })) }
      : item);
    onCommit(moved);
  };

  const endDrag = () => { dragRef.current = null; };

  // Delete/Backspace 删除选中对象；输入框聚焦时不抢键。
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if (!selectedId || (event.key !== "Delete" && event.key !== "Backspace")) return;
      const tag = (event.target as HTMLElement | null)?.tagName;
      if (tag && ["INPUT", "TEXTAREA", "SELECT"].includes(tag)) return;
      const target = items.find((item) => item.id === selectedId);
      if (!target || target.locked) return;
      event.preventDefault();
      onCommit(items.filter((item) => item.id !== selectedId));
      onSelect(null);
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [selectedId, items, onCommit, onSelect]);

  const cursor = tool ? "crosshair" : selectedId ? "move" : "default";
  const rect = svgRef.current?.getBoundingClientRect();

  return (
    <svg
      ref={svgRef}
      className={`chart-draw ${tool ? "drawing" : ""}`}
      width="100%"
      height="100%"
      style={{ pointerEvents: tool ? "auto" : selectedId ? "auto" : "none", cursor }}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={endDrag}
      onPointerLeave={() => { setHover(null); endDrag(); }}
    >
      {visible.map((item) => renderItem(item, item.id === selectedId))}
      {tool && draft.length === 1 && hover && renderDraft(tool, draft[0], hover)}
    </svg>
  );

  function renderItem(item: Drawing, selected: boolean) {
    const stroke = selected ? "#ffffff" : item.color;
    const width = selected ? 2 : 1.4;
    if (item.kind === "hline") {
      const y = viewport.priceToY(item.points[0].p);
      if (y == null) return null;
      return (
        <g key={item.id} className="draw-obj">
          <line x1={0} y1={y} x2="100%" y2={y} stroke={stroke} strokeWidth={width} />
          <text x={6} y={y - 3} fill={stroke} className="draw-label">
            {formatPrice(item.points[0].p)}{item.locked ? " 🔒" : ""}
          </text>
        </g>
      );
    }
    const a = toPixel(item.points[0]);
    const b = toPixel(item.points[1]);
    if (!a || !b) return null;
    if (item.kind === "trend") {
      return <line key={item.id} x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke={stroke} strokeWidth={width} />;
    }
    if (item.kind === "ray") {
      const end = rayPoint(item.points[0], item.points[1], (p) => toPixel(p) ?? a, rect?.width ?? 0);
      return <line key={item.id} x1={a.x} y1={a.y} x2={end.x} y2={end.y} stroke={stroke} strokeWidth={width} />;
    }
    if (item.kind === "rect") {
      return (
        <rect key={item.id} x={Math.min(a.x, b.x)} y={Math.min(a.y, b.y)}
          width={Math.abs(b.x - a.x)} height={Math.abs(b.y - a.y)}
          fill={`${stroke}18`} stroke={stroke} strokeWidth={width} />
      );
    }
    if (item.kind === "fib") {
      return (
        <g key={item.id}>
          {fibLevels(item.points).map(({ ratio, price }) => {
            const y = viewport.priceToY(price);
            if (y == null) return null;
            return (
              <g key={ratio}>
                <line x1={Math.min(a.x, b.x)} y1={y} x2={Math.max(a.x, b.x)} y2={y}
                  stroke={stroke} strokeWidth={ratio === 0 || ratio === 1 ? width : 1}
                  strokeDasharray={ratio === 0 || ratio === 1 ? undefined : "4 3"} opacity={0.9} />
                <text x={Math.max(a.x, b.x) + 4} y={y - 2} fill={stroke} className="draw-label">
                  {(ratio * 100).toFixed(1)}% {formatPrice(price)}
                </text>
              </g>
            );
          })}
        </g>
      );
    }
    // measure
    const stats = measureStats(item.points);
    if (!stats) return null;
    const bars = stepMs > 0 ? Math.round(stats.spanT / (stepMs / 1000)) : 0;
    const up = stats.delta >= 0;
    const mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
    return (
      <g key={item.id}>
        <rect x={Math.min(a.x, b.x)} y={Math.min(a.y, b.y)}
          width={Math.abs(b.x - a.x)} height={Math.abs(b.y - a.y)}
          fill={up ? "rgba(38,166,154,0.14)" : "rgba(239,83,80,0.14)"}
          stroke={stroke} strokeDasharray="3 3" />
        <text x={mid.x} y={mid.y - 4} fill={up ? "var(--up)" : "var(--down)"} className="draw-label center">
          {`${up ? "+" : ""}${stats.pct.toFixed(2)}% · ${formatPrice(stats.delta)} · ${bars} 根`}
        </text>
      </g>
    );
  }

  function renderDraft(kind: DrawKind, from: DrawPoint, to: DrawPoint) {
    const a = toPixel(from);
    const b = toPixel(to);
    if (!a || !b) return null;
    if (kind === "rect" || kind === "measure" || kind === "fib") {
      return <rect x={Math.min(a.x, b.x)} y={Math.min(a.y, b.y)}
        width={Math.abs(b.x - a.x)} height={Math.abs(b.y - a.y)}
        fill="rgba(77,163,255,0.10)" stroke="#4da3ff" strokeDasharray="4 3" />;
    }
    return <line x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke="#4da3ff" strokeDasharray="4 3" />;
  }
}
