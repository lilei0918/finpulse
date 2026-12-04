import { buildSparkGeometry, lastSparkSegment, sparkChange } from "../sparkline";
import { usePinnedSparkline } from "../sparklineStore";

function timeLabel(ms: number): string {
  return new Date(ms).toLocaleTimeString("zh-CN", { hour12: false });
}

export function PinnedSparkline({ symbolKey }: { symbolKey: string }) {
  const samples = usePinnedSparkline(symbolKey);
  const geometry = buildSparkGeometry(samples);
  if (samples.length < 2 || geometry.segments.length === 0) {
    return (
      <span
        className="wl-spark wl-spark-empty"
        title="本次会话近 5 分钟样本不足"
        aria-label="近五分钟走势样本不足"
      >—</span>
    );
  }
  const change = sparkChange(samples);
  const segment = lastSparkSegment(samples);
  if (change == null || segment.length < 2) {
    return <span className="wl-spark wl-spark-empty" title="连续走势样本不足" aria-label="连续走势样本不足">—</span>;
  }
  const last = segment[segment.length - 1];
  const first = segment[0];
  const title = `近 5 分钟 ${timeLabel(first.ts)} → ${timeLabel(last.ts)}，${change >= 0 ? "+" : ""}${change.toFixed(2)}%`;
  return (
    <span className={`wl-spark ${change >= 0 ? "up" : "down"}`} title={title} aria-label={title} tabIndex={0}>
      <svg viewBox={`0 0 ${geometry.width} ${geometry.height}`} width={geometry.width} height={geometry.height} role="img" aria-hidden="true">
        {geometry.segments.map((segment, index) => (
          <polyline
            key={index}
            points={segment.map((point) => `${point.x.toFixed(1)},${point.y.toFixed(1)}`).join(" ")}
            fill="none"
            stroke="currentColor"
            strokeWidth="1.2"
            strokeLinejoin="round"
            strokeLinecap="round"
          />
        ))}
      </svg>
      <small>{change >= 0 ? "+" : ""}{change.toFixed(2)}%</small>
    </span>
  );
}
