import type { ReactNode } from "react";
import { Tabs as Base } from "@base-ui/react/tabs";
import { ToggleGroup } from "@base-ui/react/toggle-group";
import { Toggle } from "@base-ui/react/toggle";
import type { ControlSize } from "./Button";

export interface TabItem<T extends string> {
  value: T;
  label: ReactNode;
  /** 数量角标；`null` 表示未知，不显示（不拿 0 冒充）。 */
  count?: number | null;
  disabled?: boolean;
  title?: string;
}

export interface TabsProps<T extends string> {
  value: T;
  onValueChange: (value: T) => void;
  items: readonly TabItem<T>[];
  "aria-label": string;
  className?: string;
  /** 面板内容；省略时只渲染 Tab 条（内容由调用方按 value 自己切）。 */
  children?: ReactNode;
}

/** 页签：方向键在页签间移动，Home/End 跳首尾（Base UI 提供）。 */
export function Tabs<T extends string>({ value, onValueChange, items, className, children, ...rest }: TabsProps<T>) {
  return (
    <Base.Root value={value} onValueChange={(next) => onValueChange(next as T)} className={className}>
      <Base.List className="fp-tabs-list" aria-label={rest["aria-label"]}>
        {items.map((item) => (
          <Base.Tab key={item.value} value={item.value} disabled={item.disabled} className="fp-tab" title={item.title}>
            {item.label}
            {item.count != null && <span className="fp-tab-count">{item.count}</span>}
          </Base.Tab>
        ))}
      </Base.List>
      {children}
    </Base.Root>
  );
}

export function TabPanel({ value, children, className }: { value: string; children: ReactNode; className?: string }) {
  return <Base.Panel value={value} className={className ? `fp-tab-panel ${className}` : "fp-tab-panel"}>{children}</Base.Panel>;
}

export interface SegmentedItem<T extends string> {
  value: T;
  label: ReactNode;
  /** 纯图标或缩写项必须给：读屏与悬停提示用。 */
  title?: string;
  disabled?: boolean;
}

export interface SegmentedProps<T extends string> {
  value: T | null;
  onValueChange: (value: T) => void;
  items: readonly SegmentedItem<T>[];
  "aria-label": string;
  size?: Exclude<ControlSize, "md">;
  className?: string;
}

/**
 * 分段单选（周期、布局预设、视图切换）。再点一次已选项不会取消选中 ——
 * 这类控件表达的是「当前是哪一个」，没有「都不选」的状态。
 */
export function Segmented<T extends string>({ value, onValueChange, items, size = "sm", className, ...rest }: SegmentedProps<T>) {
  return (
    <ToggleGroup
      className={className ? `fp-seg ${className}` : "fp-seg"}
      data-size={size}
      aria-label={rest["aria-label"]}
      value={value == null ? [] : [value]}
      onValueChange={(next) => {
        const picked = next[next.length - 1] as T | undefined;
        if (picked != null && picked !== value) onValueChange(picked);
      }}
    >
      {items.map((item) => (
        <Toggle key={item.value} value={item.value} disabled={item.disabled} className="fp-seg-item"
          title={item.title} aria-label={typeof item.label === "string" ? undefined : item.title}>
          {item.label}
        </Toggle>
      ))}
    </ToggleGroup>
  );
}
