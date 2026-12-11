import type { ReactElement, ReactNode } from "react";
import { Tooltip as Base } from "@base-ui/react/tooltip";

/**
 * 全局只放一个 Provider（在 UiProvider 里），相邻按钮之间移动时不重复等待延迟。
 */
export function TooltipProvider({ children }: { children: ReactNode }) {
  return <Base.Provider delay={350} closeDelay={0}>{children}</Base.Provider>;
}

export interface TooltipProps {
  content: ReactNode;
  shortcut?: string;
  side?: "top" | "bottom" | "left" | "right";
  /** 触发元素：必须是能接收 ref 与事件的单个元素。 */
  children: ReactElement<Record<string, unknown>>;
}

/**
 * 走 Portal 的 tooltip。存量的 `[data-tip]` 伪元素方案在 `overflow: hidden` 的面板里会被裁掉，
 * 也无法避开视口边缘；新代码一律用这个。
 */
export function Tooltip({ content, shortcut, side = "bottom", children }: TooltipProps) {
  if (content == null || content === "") return children;
  return (
    <Base.Root>
      <Base.Trigger render={children} />
      <Base.Portal>
        <Base.Positioner className="fp-positioner" side={side} sideOffset={6} collisionPadding={8}>
          <Base.Popup className="fp-tooltip">
            {content}
            {shortcut ? <kbd className="fp-kbd">{shortcut}</kbd> : null}
          </Base.Popup>
        </Base.Positioner>
      </Base.Portal>
    </Base.Root>
  );
}
