import type { ReactNode } from "react";
import { Toolbar as Base } from "@base-ui/react/toolbar";

export interface PanelHeaderProps {
  title: ReactNode;
  icon?: ReactNode;
  /** 标题右侧的等宽小字：数量、时间、口径说明。 */
  meta?: ReactNode;
  /** 紧跟标题的内容：状态徽标、页签等。 */
  children?: ReactNode;
  /** 右侧操作区：折叠 / 最大化 / 关闭 / 菜单。 */
  actions?: ReactNode;
  className?: string;
}

/**
 * 面板头：所有面板（资讯、个股信息、自选、研究图表）统一 29px 高、标题在左、操作在右。
 */
export function PanelHeader({ title, icon, meta, children, actions, className }: PanelHeaderProps) {
  return (
    <header className={className ? `fp-panel-head ${className}` : "fp-panel-head"}>
      <h2 className="fp-panel-title">{icon}{title}</h2>
      {meta != null ? <span className="fp-panel-meta">{meta}</span> : null}
      {children}
      {actions ? <div className="fp-panel-actions">{actions}</div> : null}
    </header>
  );
}

/** 工具栏：左右方向键在控件间移动（roving tabindex），Tab 只停一次。 */
export function Toolbar({ children, className, ...rest }: { children: ReactNode; className?: string; "aria-label": string }) {
  return <Base.Root className={className ? `fp-toolbar ${className}` : "fp-toolbar"} aria-label={rest["aria-label"]}>{children}</Base.Root>;
}

export function ToolbarSeparator() {
  return <Base.Separator className="fp-toolbar-sep" />;
}

export function ToolbarSpacer() {
  return <span className="fp-toolbar-spacer" aria-hidden="true" />;
}
