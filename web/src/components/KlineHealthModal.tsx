import { useCallback, useEffect, useMemo, useState } from "react";
import { Activity, RefreshCw, Wrench, X } from "lucide-react";
import { checkKlineConsistency, fetchKlineHealthSummary, repairKlineSeries } from "../api";

type Row = {
  symbol: string;
  interval: string;
  bars: number;
  coverage: number;
  missing_bars: number;
  coverage_start: number;
  coverage_end: number;
  tail_delay_ms: number;
  stale: boolean;
  gapped: boolean;
  source: string;
  session_based: boolean;
  blocked?: string;
};

type Summary = {
  series: number;
  ok: number;
  gapped: number;
  stale: number;
  missing_bars: number;
};

const INTERVALS = ["1m", "5m", "15m", "1h", "4h", "1d"];

function fmtDelay(ms: number): string {
  const m = ms / 60000;
  if (m < 1) return "刚刚";
  if (m < 60) return `${Math.round(m)} 分`;
  if (m < 1440) return `${(m / 60).toFixed(1)} 小时`;
  return `${(m / 1440).toFixed(1)} 天`;
}

function fmtTime(ms: number): string {
  const d = new Date(ms);
  return `${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")} `
    + `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

/**
 * K 线数据健康中心。
 *
 * 只展示后端算出来的东西（coverage / missing_bars / tail_delay / 来源），
 * 不在前端二次推断"缺不缺"——口径只允许有一个。
 */
export function KlineHealthModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [rows, setRows] = useState<Row[]>([]);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [onlyProblems, setOnlyProblems] = useState(true);
  const [interval, setIntervalFilter] = useState("all");
  const [busy, setBusy] = useState("");
  const [note, setNote] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const body = await fetchKlineHealthSummary({
        intervals: interval === "all" ? INTERVALS.join(",") : interval,
        days: 7,
      });
      setRows(body.rows || []);
      setSummary(body.summary || null);
    } catch (exc) {
      setError(String((exc as Error)?.message || exc));
    } finally {
      setLoading(false);
    }
  }, [interval]);

  useEffect(() => {
    if (open) void load();
  }, [open, load]);

  const visible = useMemo(() => {
    const list = onlyProblems ? rows.filter((r) => r.gapped || r.stale) : rows;
    return list.slice(0, 200);
  }, [rows, onlyProblems]);

  const verify = async (row: Row) => {
    const key = `${row.symbol}|${row.interval}`;
    if (row.interval === "1m") {
      setNote("1m 是最小周期，没有更细的基础周期可比对");
      return;
    }
    setBusy(`v:${key}`);
    setNote("");
    try {
      const r = await checkKlineConsistency(row.symbol, row.interval, 2);
      const pct = r.consistency == null ? "无可比桶" : `${(r.consistency * 100).toFixed(1)}%`;
      setNote(`${row.symbol} ${row.interval}：可比 ${r.checked} 桶，一致 ${r.consistent}（${pct}）`
        + `，基础不全 ${r.base_incomplete}，不一致 ${r.mismatch}`);
    } catch (exc) {
      setNote(`${row.symbol} ${row.interval} 校验失败：${String((exc as Error)?.message || exc)}`);
    } finally {
      setBusy("");
    }
  };

  const repair = async (row: Row) => {
    const key = `${row.symbol}|${row.interval}`;
    setBusy(key);
    setNote("");
    try {
      const body = await repairKlineSeries({ symbol: row.symbol, interval: row.interval, days: 7 });
      setNote(`${row.symbol} ${row.interval}：${body.detail || "已入队"}`);
      window.setTimeout(() => void load(), 1500);
    } catch (exc) {
      setNote(`${row.symbol} ${row.interval} 修复失败：${String((exc as Error)?.message || exc)}`);
    } finally {
      setBusy("");
    }
  };

  if (!open) return null;

  return (
    <div className="modal" onClick={onClose}>
      <div className="modal-panel health" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <h3><Activity size={15} /> K 线数据健康</h3>
          <div className="health-head-actions">
            <button className="icon-btn" title="刷新" onClick={() => void load()}>
              <RefreshCw size={13} className={loading ? "spin" : ""} />
            </button>
            <button className="icon-btn" aria-label="关闭" title="关闭" onClick={onClose}>
              <X size={14} />
            </button>
          </div>
        </div>

        <div className="health-summary">
          {summary ? (
            <>
              <span>序列 <b>{summary.series}</b></span>
              <span className="ok">正常 <b>{summary.ok}</b></span>
              <span className="warn">有缺口 <b>{summary.gapped}</b></span>
              <span className="warn">滞后 <b>{summary.stale}</b></span>
              <span>缺根合计 <b>{summary.missing_bars}</b></span>
            </>
          ) : <span>{loading ? "统计中…" : "—"}</span>}
        </div>

        <div className="health-filters">
          <label className="tw-check">
            <input type="checkbox" checked={onlyProblems} onChange={(e) => setOnlyProblems(e.target.checked)} />
            只看有问题的
          </label>
          <select value={interval} onChange={(e) => setIntervalFilter(e.target.value)} aria-label="周期筛选">
            <option value="all">全部周期</option>
            {INTERVALS.map((iv) => <option key={iv} value={iv}>{iv}</option>)}
          </select>
          {note ? <span className="health-note">{note}</span> : null}
        </div>

        {error ? <div className="health-error">{error}</div> : null}

        <div className="health-table-wrap">
          <table className="health-table">
            <thead>
              <tr>
                <th>标的</th><th>周期</th><th>覆盖</th><th>缺根</th>
                <th>最新一根</th><th>状态</th><th>来源</th><th />
              </tr>
            </thead>
            <tbody>
              {visible.map((r) => {
                const key = `${r.symbol}|${r.interval}`;
                return (
                  <tr key={key}>
                    <td className="mono">{r.symbol}</td>
                    <td>{r.interval}</td>
                    <td className={r.coverage < 0.98 ? "warn" : ""}>{(r.coverage * 100).toFixed(1)}%</td>
                    <td className={r.gapped ? "warn" : ""}>{r.missing_bars}</td>
                    <td className="mono">{fmtTime(r.coverage_end)}</td>
                    <td>
                      {r.gapped && r.stale ? <span className="tag bad">缺口+滞后</span>
                        : r.gapped ? <span className="tag bad">缺口</span>
                        : r.stale ? <span className="tag warn">滞后 {fmtDelay(r.tail_delay_ms)}</span>
                        : <span className="tag ok">正常</span>}
                    </td>
                    <td className="dim">
                      {r.source || "—"}{r.session_based ? " · 时段" : ""}
                      {r.blocked ? <><br /><span className="health-blocked">{r.blocked}</span></> : null}
                    </td>
                    <td>
                      <button className="health-fix" disabled={busy === `v:${key}`}
                        title="用 1m 聚合结果与原生 K 线逐桶比对"
                        onClick={() => void verify(r)}>
                        <Activity size={11} /> {busy === `v:${key}` ? "校验中" : "校验"}
                      </button>
                      <button className="health-fix" disabled={busy === key}
                        title="把该序列的缺口交给修复队列（自动选 REST 或归档）"
                        onClick={() => void repair(r)}>
                        <Wrench size={11} /> {busy === key ? "入队中" : "修复"}
                      </button>
                    </td>
                  </tr>
                );
              })}
              {!visible.length && !loading ? (
                <tr><td colSpan={8} className="dim">没有符合条件的序列</td></tr>
              ) : null}
            </tbody>
          </table>
        </div>
        <p className="health-foot">
          覆盖 = 已有根数 ÷ 区间理论根数（24/7 市场严格成立；标记「时段」的 TradFi 标的按跨度估算）。
          滞后的序列由后台每 10 分钟自动补齐；当天数据要等币安日归档发布（北京时间约 08:00）或 REST 解封。
        </p>
      </div>
    </div>
  );
}
