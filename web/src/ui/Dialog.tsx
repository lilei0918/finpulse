import type { ReactNode } from "react";
import { Dialog as Base } from "@base-ui/react/dialog";
import { X } from "lucide-react";

export interface DialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: ReactNode;
  /** 可选说明；给了会作为 `aria-describedby`。 */
  description?: ReactNode;
  size?: "sm" | "md" | "lg" | "xl";
  /** 标题右侧的附加操作（在关闭按钮左边）。 */
  headerActions?: ReactNode;
  footer?: ReactNode;
  /** 追加到弹层的类名，用于个别弹窗的内容布局。 */
  className?: string;
  /** 默认 true：点遮罩关闭。破坏性确认框应传 false。 */
  dismissible?: boolean;
  children: ReactNode;
}

/**
 * 统一模态弹窗：焦点陷阱、Esc、点遮罩关闭、关闭后焦点归还触发元素都由 Base UI 负责，
 * 不再每个弹窗各写一遍 `useFocusTrap` + keydown。
 */
export function Dialog({ open, onOpenChange, title, description, size = "md", headerActions, footer, className, dismissible = true, children }: DialogProps) {
  return (
    <Base.Root open={open} onOpenChange={onOpenChange} disablePointerDismissal={!dismissible}>
      <Base.Portal>
        <Base.Backdrop className="fp-backdrop" />
        <Base.Popup className={className ? `fp-dialog ${className}` : "fp-dialog"} data-size={size}>
          <header className="fp-dialog-head">
            <Base.Title className="fp-dialog-title">{title}</Base.Title>
            <div className="fp-panel-actions">
              {headerActions}
              <Base.Close className="fp-btn" data-variant="ghost" data-size="sm" data-icon-only="true" aria-label="关闭">
                <X size={14} />
              </Base.Close>
            </div>
          </header>
          {description ? <Base.Description className="fp-dialog-desc">{description}</Base.Description> : null}
          <div className="fp-dialog-body">{children}</div>
          {footer ? <footer className="fp-dialog-foot">{footer}</footer> : null}
        </Base.Popup>
      </Base.Portal>
    </Base.Root>
  );
}

export interface SheetProps extends Omit<DialogProps, "size"> {
  side?: "right" | "left";
  /** 宽度（px）；默认 420。 */
  width?: number;
}

/** 侧边抽屉：详情、设置这类「不该挡住图表中心」的内容用它而不是居中弹窗。 */
export function Sheet({ open, onOpenChange, title, description, side = "right", width, headerActions, footer, className, dismissible = true, children }: SheetProps) {
  return (
    <Base.Root open={open} onOpenChange={onOpenChange} disablePointerDismissal={!dismissible}>
      <Base.Portal>
        <Base.Backdrop className="fp-backdrop" />
        <Base.Popup
          className={className ? `fp-sheet ${className}` : "fp-sheet"}
          data-side={side}
          style={width ? ({ "--sheet-width": `${width}px` } as React.CSSProperties) : undefined}
        >
          <header className="fp-dialog-head">
            <Base.Title className="fp-dialog-title">{title}</Base.Title>
            <div className="fp-panel-actions">
              {headerActions}
              <Base.Close className="fp-btn" data-variant="ghost" data-size="sm" data-icon-only="true" aria-label="关闭">
                <X size={14} />
              </Base.Close>
            </div>
          </header>
          {description ? <Base.Description className="fp-dialog-desc">{description}</Base.Description> : null}
          <div className="fp-dialog-body">{children}</div>
          {footer ? <footer className="fp-dialog-foot">{footer}</footer> : null}
        </Base.Popup>
      </Base.Portal>
    </Base.Root>
  );
}
