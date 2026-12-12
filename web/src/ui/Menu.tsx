import type { ReactElement, ReactNode } from "react";
import { Menu as Base } from "@base-ui/react/menu";
import { ContextMenu as BaseContext } from "@base-ui/react/context-menu";
import { Check } from "lucide-react";

/** 菜单项描述：下拉菜单与右键菜单共用同一份数据。 */
export type MenuEntry =
  | { type?: "item"; id: string; label: ReactNode; icon?: ReactNode; shortcut?: string; disabled?: boolean; danger?: boolean; onSelect: () => void }
  | { type: "check"; id: string; label: ReactNode; checked: boolean; shortcut?: string; disabled?: boolean; onChange: (checked: boolean) => void }
  | { type: "separator"; id: string }
  | { type: "label"; id: string; label: ReactNode };

function renderEntries(entries: readonly MenuEntry[], Parts: typeof Base | typeof BaseContext) {
  return entries.map((entry) => {
    if (entry.type === "separator") return <Parts.Separator key={entry.id} className="fp-menu-sep" />;
    if (entry.type === "label") return <div key={entry.id} className="fp-menu-label" role="presentation">{entry.label}</div>;
    if (entry.type === "check") {
      return (
        <Parts.CheckboxItem key={entry.id} className="fp-menu-item" checked={entry.checked} disabled={entry.disabled}
          onCheckedChange={(checked) => entry.onChange(checked)}>
          <span className="fp-menu-check"><Parts.CheckboxItemIndicator><Check size={12} /></Parts.CheckboxItemIndicator></span>
          {entry.label}
          {entry.shortcut ? <span className="fp-menu-shortcut">{entry.shortcut}</span> : null}
        </Parts.CheckboxItem>
      );
    }
    return (
      <Parts.Item key={entry.id} className="fp-menu-item" disabled={entry.disabled}
        data-variant={entry.danger ? "danger" : undefined} onClick={entry.onSelect}>
        {entry.icon}
        {entry.label}
        {entry.shortcut ? <span className="fp-menu-shortcut">{entry.shortcut}</span> : null}
      </Parts.Item>
    );
  });
}

export interface MenuProps {
  /** 触发元素（通常是 Button / IconButton）。 */
  trigger: ReactElement<Record<string, unknown>>;
  entries: readonly MenuEntry[];
  align?: "start" | "center" | "end";
  side?: "top" | "bottom" | "left" | "right";
  /** 可选受控开合：用于右键菜单 / 定位到坐标的菜单。 */
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
}

/** 下拉菜单：方向键移动、首字母定位、Esc 与外点关闭。 */
export function Menu({ trigger, entries, align = "start", side = "bottom", open, onOpenChange }: MenuProps) {
  return (
    <Base.Root open={open} onOpenChange={onOpenChange}>
      <Base.Trigger render={trigger} />
      <Base.Portal>
        <Base.Positioner className="fp-positioner" side={side} align={align} sideOffset={5} collisionPadding={8}>
          <Base.Popup className="fp-popup fp-menu">{renderEntries(entries, Base)}</Base.Popup>
        </Base.Positioner>
      </Base.Portal>
    </Base.Root>
  );
}

export interface ContextMenuProps {
  entries: readonly MenuEntry[];
  /** 右键区域；会被包一层 `display: contents` 的触发容器，不影响布局。 */
  children: ReactNode;
  className?: string;
}

/** 右键菜单：与下拉菜单同一套条目与样式。 */
export function ContextMenu({ entries, children, className }: ContextMenuProps) {
  return (
    <BaseContext.Root>
      <BaseContext.Trigger className={className} style={className ? undefined : { display: "contents" }}>{children}</BaseContext.Trigger>
      <BaseContext.Portal>
        <BaseContext.Positioner className="fp-positioner" collisionPadding={8}>
          <BaseContext.Popup className="fp-popup fp-menu">{renderEntries(entries, BaseContext)}</BaseContext.Popup>
        </BaseContext.Positioner>
      </BaseContext.Portal>
    </BaseContext.Root>
  );
}
