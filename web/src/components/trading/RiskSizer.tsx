/**
 * 仓位计算器（按「最大可亏损金额」反算张数）。
 *
 * 交易书 §8 要求：可以输入入场/止损/止盈/最大亏损/杠杆，算出参考仓位、
 * 保证金、名义、盈亏比与费用，并能填入订单草稿 —— 但**不得自动提交**。
 *
 * 计算全部走 `calc.sizeByRisk`（纯函数，有单测），本组件只负责表单与展示。
 * 强平价不在这里估算：它依赖账户模式、保证金模式与交易所维持保证金档位，
 * 只能由交易所预览接口给出，前端猜一个数字会误导下单，所以按钮直接不可用。
 */
import { useMemo, useState } from "react";
import { Calculator, TriangleAlert } from "lucide-react";
import { fmtNum, fmtPrice, fmtSigned } from "./format";
import { parseNumber, sizeByRisk } from "./calc";

interface Props {
  side: "buy" | "sell";
  entryPrice: number | null;
  contractSize: number | null;
  leverage: number;
  available: number | null;
  /** 填入草稿：只改本地表单，不提交。 */
  onApply: (values: { entry: number; stop: number; takeProfit: number | null; margin: number }) => void;
}

export function RiskSizer({ side, entryPrice, contractSize, leverage, available, onApply }: Props) {
  const [entry, setEntry] = useState("");
  const [stop, setStop] = useState("");
  const [takeProfit, setTakeProfit] = useState("");
  const [maxLoss, setMaxLoss] = useState("");

  // 入场价留空时用当前盘口/委托价，止损止盈由用户填。
  const entryNum = parseNumber(entry) ?? entryPrice;
  const result = useMemo(() => sizeByRisk({
    entry: entryNum,
    stop: parseNumber(stop),
    takeProfit: parseNumber(takeProfit),
    maxLoss: parseNumber(maxLoss),
    leverage,
    contractSize,
    side,
    available,
  }), [entryNum, stop, takeProfit, maxLoss, leverage, contractSize, side, available]);

  const canApply = result.contracts > 0 && result.margin != null && entryNum != null;

  return (
    <details className="tw-fold tw-sizer">
      <summary>
        <Calculator size={11} />仓位计算器
        <span className="tw-fold-hint">
          {result.contracts > 0
            ? `${result.contracts} 张 · 风险 ${fmtNum(result.riskAmount)} U`
            : "按最大亏损反算"}
        </span>
      </summary>
      <div className="tw-fold-body tw-sizer-body">
        <div className="tw-sizer-grid">
          <label>
            <span>入场价</span>
            <input inputMode="decimal" value={entry}
              placeholder={entryPrice != null ? fmtPrice(entryPrice) : "—"}
              onChange={(e) => setEntry(e.target.value)} aria-label="计算器入场价" />
          </label>
          <label>
            <span>止损价<span className="req">*</span></span>
            <input inputMode="decimal" value={stop} placeholder="必填"
              onChange={(e) => setStop(e.target.value)} aria-label="计算器止损价" />
          </label>
          <label>
            <span>止盈价</span>
            <input inputMode="decimal" value={takeProfit} placeholder="选填"
              onChange={(e) => setTakeProfit(e.target.value)} aria-label="计算器止盈价" />
          </label>
          <label>
            <span>最大亏损<span className="req">*</span></span>
            <input inputMode="decimal" value={maxLoss} placeholder="USDT"
              onChange={(e) => setMaxLoss(e.target.value)} aria-label="最大可亏损金额" />
          </label>
        </div>

        {result.reason ? (
          <p className="tw-sizer-reason">{result.reason}</p>
        ) : (
          <div className="tw-sizer-out">
            <div><span>参考仓位</span><b>{result.contracts > 0 ? `${result.contracts} 张` : "0 张"}</b></div>
            <div><span>所需保证金</span><b>{fmtNum(result.margin)}</b><em>U</em></div>
            <div><span>名义价值</span><b>{fmtNum(result.notional)}</b><em>U</em></div>
            <div><span>实际风险</span><b className="down">{fmtNum(result.riskAmount)}</b><em>U</em></div>
            <div><span>预计盈利</span><b className="up">{fmtNum(result.rewardAmount)}</b><em>U</em></div>
            <div><span>盈亏比</span><b>{result.rr != null ? result.rr.toFixed(2) : "—"}</b></div>
            <div><span>双边手续费</span><b>{fmtNum(result.fees, 3)}</b><em>U</em></div>
            <div><span>保本价</span><b>{result.breakeven != null ? fmtPrice(result.breakeven) : "—"}</b></div>
            <div title="强平价取决于账户模式/维持保证金档位，须由交易所预览给出">
              <span>强平价</span><b className="muted">见交易所预览</b>
            </div>
          </div>
        )}

        {result.warnings.length > 0 && (
          <ul className="tw-sizer-warn">
            {result.warnings.map((text) => (
              <li key={text}><TriangleAlert size={10} />{text}</li>
            ))}
          </ul>
        )}

        <button className="tw-sizer-apply" disabled={!canApply}
          title={canApply ? "只填入表单，不会提交订单" : "填完必填项后才可填入"}
          onClick={() => {
            if (!canApply || entryNum == null || result.margin == null) return;
            onApply({
              entry: entryNum,
              stop: parseNumber(stop) as number,
              takeProfit: parseNumber(takeProfit),
              margin: Number(result.margin.toFixed(2)),
            });
          }}>
          填入草稿（{fmtSigned(canApply ? -(result.riskAmount ?? 0) : 0)} U 风险）
        </button>
      </div>
    </details>
  );
}
