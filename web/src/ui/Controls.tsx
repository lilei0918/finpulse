import { forwardRef, type InputHTMLAttributes, type ReactElement, type ReactNode } from "react";
import { Switch as BaseSwitch } from "@base-ui/react/switch";
import { Popover as BasePopover } from "@base-ui/react/popover";

export interface SwitchProps {
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
  /** 必填：开关本身没有文字。 */
  "aria-label": string;
  disabled?: boolean;
  id?: string;
}

export function Switch({ checked, onCheckedChange, disabled, id, ...rest }: SwitchProps) {
  return (
    <BaseSwitch.Root id={id} className="fp-switch" checked={checked} disabled={disabled}
      onCheckedChange={(next) => onCheckedChange(next)} aria-label={rest["aria-label"]}>
      <BaseSwitch.Thumb className="fp-switch-thumb" />
    </BaseSwitch.Root>
  );
}

/** 「文字 + 开关」一行；文字即开关的可访问名称。 */
export function SwitchRow({ label, hint, checked, onCheckedChange, disabled }: {
  label: string; hint?: ReactNode; checked: boolean; onCheckedChange: (checked: boolean) => void; disabled?: boolean;
}) {
  return (
    <div className="fp-switch-row">
      <span>{label}{hint ? <span className="fp-num-unit">{hint}</span> : null}</span>
      <Switch checked={checked} onCheckedChange={onCheckedChange} disabled={disabled} aria-label={label} />
    </div>
  );
}

export interface InputProps extends InputHTMLAttributes<HTMLInputElement> {
  /** 数字输入：等宽、右对齐、tabular-nums。 */
  numeric?: boolean;
  invalid?: boolean;
}

export const Input = forwardRef<HTMLInputElement, InputProps>(function Input({ numeric, invalid, className, ...rest }, ref) {
  return (
    <input ref={ref} className={className ? `fp-input ${className}` : "fp-input"}
      data-numeric={numeric ? "true" : undefined} aria-invalid={invalid || undefined} {...rest} />
  );
});

export function Field({ label, error, children }: { label: string; error?: string | null; children: ReactNode }) {
  return (
    <label className="fp-field">
      <span className="fp-field-label">{label}</span>
      {children}
      {error ? <span className="fp-field-error" role="alert">{error}</span> : null}
    </label>
  );
}

export interface PopoverProps {
  trigger: ReactElement<Record<string, unknown>>;
  title?: ReactNode;
  side?: "top" | "bottom" | "left" | "right";
  align?: "start" | "center" | "end";
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  className?: string;
  children: ReactNode;
}

/** 非模态浮层：距触发元素 5px，Esc 与外点关闭，自动避开视口边缘。 */
export function Popover({ trigger, title, side = "bottom", align = "start", open, onOpenChange, className, children }: PopoverProps) {
  return (
    <BasePopover.Root open={open} onOpenChange={onOpenChange}>
      <BasePopover.Trigger render={trigger} />
      <BasePopover.Portal>
        <BasePopover.Positioner className="fp-positioner" side={side} align={align} sideOffset={5} collisionPadding={8}>
          <BasePopover.Popup className={className ? `fp-popup fp-popover ${className}` : "fp-popup fp-popover"}>
            {title ? <BasePopover.Title className="fp-popover-title">{title}</BasePopover.Title> : null}
            {children}
          </BasePopover.Popup>
        </BasePopover.Positioner>
      </BasePopover.Portal>
    </BasePopover.Root>
  );
}
