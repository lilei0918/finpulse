import type { CSSProperties, ReactNode } from "react";
import { AlertTriangle } from "lucide-react";
import { Button } from "./Button";

export function Kbd({ children }: { children: ReactNode }) {
  return <kbd className="fp-kbd">{children}</kbd>;
}

/** 占位骨架：只用于「正在加载、马上会有」的内容。没有数据时用 EmptyState，不要一直闪骨架。 */
export function Skeleton({ width, height = 12, style }: { width?: number | string; height?: number | string; style?: CSSProperties }) {
  return <span className="fp-skeleton" aria-hidden="true" style={{ width: width ?? "100%", height, ...style }} />;
}

interface StateAction { label: string; onClick: () => void }

export interface EmptyStateProps {
  icon?: ReactNode;
  title: string;
  hint?: ReactNode;
  action?: StateAction;
  compact?: boolean;
}

/** 空状态：区分「加载中」与「真的没有」。 */
export function EmptyState({ icon, title, hint, action, compact }: EmptyStateProps) {
  return (
    <div className="fp-state" data-kind="empty" data-compact={compact ? "true" : undefined} role="status">
      {icon ? <span className="fp-state-icon">{icon}</span> : null}
      <span className="fp-state-title">{title}</span>
      {hint ? <span className="fp-state-hint">{hint}</span> : null}
      {action ? <Button size="sm" onClick={action.onClick}>{action.label}</Button> : null}
    </div>
  );
}

export interface ErrorStateProps {
  title: string;
  /** 给人看的原因与下一步。 */
  hint?: ReactNode;
  /** 原始错误文本（状态码、交易所原话），等宽小字原样展示，便于排查。 */
  detail?: string | null;
  onRetry?: () => void;
  retryLabel?: string;
  compact?: boolean;
}

/** 错误状态：就地显示 + 重试按钮，不弹全屏报错。 */
export function ErrorState({ title, hint, detail, onRetry, retryLabel = "重试", compact }: ErrorStateProps) {
  return (
    <div className="fp-state" data-kind="error" data-compact={compact ? "true" : undefined} role="alert">
      <span className="fp-state-icon"><AlertTriangle size={compact ? 16 : 22} /></span>
      <span className="fp-state-title">{title}</span>
      {hint ? <span className="fp-state-hint">{hint}</span> : null}
      {detail ? <code className="fp-state-detail">{detail}</code> : null}
      {onRetry ? <Button size="sm" onClick={onRetry}>{retryLabel}</Button> : null}
    </div>
  );
}
