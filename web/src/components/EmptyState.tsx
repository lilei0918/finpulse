import type { ReactNode } from "react";

interface Props {
  icon?: ReactNode;
  title: string;
  hint?: string;
  action?: { label: string; onClick: () => void };
  compact?: boolean;
}

/**
 * 统一空状态。
 *
 * 之前空自选、搜索无结果、资讯断流都是一片空白，用户分不清「加载中」和「真的没有」。
 */
export function EmptyState({ icon, title, hint, action, compact }: Props) {
  return (
    <div className={`empty-state${compact ? " compact" : ""}`} role="status">
      {icon && <span className="empty-icon">{icon}</span>}
      <span className="empty-title">{title}</span>
      {hint && <span className="empty-hint">{hint}</span>}
      {action && (
        <button className="empty-action" onClick={action.onClick}>{action.label}</button>
      )}
    </div>
  );
}
