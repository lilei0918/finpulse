/** 一键多周期指标判读。只汇总方向，不替用户做交易决定。 */

import { useEffect, useState } from "react";
import { X } from "lucide-react";
import { fetchIndicatorJudge } from "../api";
import type { IndicatorJudge, JudgeFrame, JudgeSignal } from "../types";

function fmtValue(value: JudgeSignal["value"]): string {
  if (value == null || value === "") return "—";
  if (typeof value === "string") return value;
  if (!Number.isFinite(value)) return "—";
  const abs = Math.abs(value);
  if (abs >= 1e9) return `${(value / 1e9).toFixed(2)}B`;
  if (abs >= 1e6) return `${(value / 1e6).toFixed(2)}M`;
  if (abs >= 1e4) return `${(value / 1e3).toFixed(2)}K`;
  if (abs >= 100) return value.toLocaleString("en-US", { maximumFractionDigits: 2 });
  return value.toLocaleString("en-US", { maximumFractionDigits: 4 });
}

function biasText(bias: IndicatorJudge["bias"]): string {
  if (bias === "long") return "偏多观察";
  if (bias === "short") return "偏空观察";
  if (bias === "mixed") return "多空分歧";
  return "信号中性";
}

function SignalRow({ signal }: { signal: JudgeSignal }) {
  return (
    <li className={`judge-signal ${signal.direction}`}>
      <span className="judge-dot" />
      <b>{signal.label}</b>
      <span className="judge-value">{fmtValue(signal.value)}</span>
      <span className="judge-detail">{signal.detail}</span>
    </li>
  );
}

function FrameCard({ frame }: { frame: JudgeFrame }) {
  return (
    <section className={`judge-frame ${frame.bias}`}>
      <div className="judge-frame-head">
        <b>{frame.label}</b>
        <span>{frame.role}</span>
        <em>
          多 <strong className="long">{frame.long}</strong>
          {" · "}空 <strong className="short">{frame.short}</strong>
          {" · "}中性 <strong>{frame.neutral}</strong>
        </em>
      </div>
      {frame.error ? (
        <div className="judge-frame-error">{frame.error}</div>
      ) : (
        <ul className="judge-signals">
          {frame.signals.map((signal) => <SignalRow key={signal.id} signal={signal} />)}
          {frame.signals.length === 0 && <li className="judge-empty">暂无有效指标</li>}
        </ul>
      )}
    </section>
  );
}

export function IndicatorJudge({
  symbol,
  label,
  onClose,
}: {
  symbol: string;
  label?: string;
  onClose: () => void;
}) {
  const [data, setData] = useState<IndicatorJudge | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    setError("");
    setData(null);
    fetchIndicatorJudge(symbol)
      .then((result) => {
        if (alive) setData(result);
      })
      .catch((exc) => {
        if (alive) setError(exc instanceof Error ? exc.message : String(exc));
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => { alive = false; };
  }, [symbol]);

  return (
    <div className="modal judge-backdrop" onClick={onClose}>
      <div className="modal-panel judge-panel" onClick={(event) => event.stopPropagation()}>
        <div className="modal-head">
          <h3>多周期指标判读 · {label || symbol}</h3>
          <button className="icon-btn" onClick={onClose} aria-label="关闭"><X size={14} /></button>
        </div>
        <div className="judge-body">
          {loading && <div className="judge-loading">正在拉取 1D / 4H / 1H / 15m / 3m / 1m 数据…</div>}
          {error && <div className="judge-error">判读失败：{error}</div>}
          {data && (
            <>
              <div className="judge-summary">
                <span className={`judge-bias ${data.bias}`}>{biasText(data.bias)}</span>
                <span className="judge-total long">做多指标 {data.total.long}</span>
                <span className="judge-total short">做空指标 {data.total.short}</span>
                <span className="judge-total">中性 {data.total.neutral}</span>
                {data.price != null && <span className="judge-price">现价 {fmtValue(data.price)}</span>}
              </div>

              {data.quality === "partial" && (
                <div className="judge-quality-warn">
                  部分周期 K 线数据不完整，判读结果仅供参考；缺口补齐后会自动恢复。
                </div>
              )}

              <div className="judge-frames">
                {data.timeframes.map((frame) => <FrameCard key={frame.interval} frame={frame} />)}
              </div>

              {data.derivatives.available && (
                <section className="judge-derivatives">
                  <div className="judge-frame-head">
                    <b>资金面</b>
                    <span>OI / Funding / Liquidation</span>
                  </div>
                  <ul className="judge-signals">
                    {data.derivatives.signals.map((signal) => <SignalRow key={signal.id} signal={signal} />)}
                  </ul>
                </section>
              )}

              {!!data.errors?.length && (
                <div className="judge-warnings">
                  {data.errors.map((item) => <span key={item.interval}>{item.interval}: {item.detail}</span>)}
                </div>
              )}
              <p className="judge-disclaimer">{data.disclaimer}</p>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
