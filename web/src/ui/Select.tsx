import type { ReactNode } from "react";
import { Select as Base } from "@base-ui/react/select";
import { Check, ChevronDown } from "lucide-react";

export interface SelectOption<T extends string> {
  value: T;
  label: ReactNode;
  disabled?: boolean;
}

export interface SelectProps<T extends string> {
  value: T;
  onValueChange: (value: T) => void;
  options: readonly SelectOption<T>[];
  "aria-label": string;
  size?: "xs" | "sm";
  disabled?: boolean;
  className?: string;
}

/**
 * 下拉选择。替代原生 `<select>`：原生控件的弹出列表不吃主题（Linux 上是系统白底），
 * 九套主题里有八套会跳出一块白色。
 */
export function Select<T extends string>({ value, onValueChange, options, size = "sm", disabled, className, ...rest }: SelectProps<T>) {
  const items = options.map((option) => ({ value: option.value, label: option.label }));
  return (
    <Base.Root items={items} value={value} disabled={disabled}
      onValueChange={(next) => { if (next != null) onValueChange(next as T); }}>
      <Base.Trigger className={className ? `fp-select-trigger ${className}` : "fp-select-trigger"} data-size={size} aria-label={rest["aria-label"]}>
        <Base.Value />
        <Base.Icon><ChevronDown size={12} /></Base.Icon>
      </Base.Trigger>
      <Base.Portal>
        <Base.Positioner className="fp-positioner" sideOffset={5} alignItemWithTrigger={false} collisionPadding={8}>
          <Base.Popup className="fp-popup fp-menu">
            {options.map((option) => (
              <Base.Item key={option.value} value={option.value} disabled={option.disabled} className="fp-menu-item">
                <span className="fp-menu-check"><Base.ItemIndicator><Check size={12} /></Base.ItemIndicator></span>
                <Base.ItemText>{option.label}</Base.ItemText>
              </Base.Item>
            ))}
          </Base.Popup>
        </Base.Positioner>
      </Base.Portal>
    </Base.Root>
  );
}
