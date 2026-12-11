import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from "react";
import { Tooltip } from "./Tooltip";

export type ButtonVariant = "secondary" | "primary" | "ghost" | "danger";
export type ControlSize = "xs" | "sm" | "md";

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ControlSize;
  /** 开关型按钮的选中态；同时写 `aria-pressed`。 */
  active?: boolean;
  icon?: ReactNode;
}

/**
 * 统一按钮。收敛此前的 `.mini` / `.icon-btn` / `.status-mode-btn` / `.health-fix` 等八种写法。
 * 默认 `type="button"`：表单里的工具按钮不应误触发提交。
 */
export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = "secondary", size = "sm", active, icon, className, children, type = "button", ...rest },
  ref,
) {
  return (
    <button
      ref={ref}
      type={type}
      className={className ? `fp-btn ${className}` : "fp-btn"}
      data-variant={variant}
      data-size={size}
      aria-pressed={active === undefined ? undefined : active}
      {...rest}
    >
      {icon}
      {children}
    </button>
  );
});

export interface IconButtonProps extends Omit<ButtonProps, "children" | "icon" | "aria-label"> {
  /** 必填：纯图标按钮没有可见文字，读屏与 tooltip 都靠它。 */
  label: string;
  /** tooltip 里追加的快捷键提示，如 `F`。 */
  shortcut?: string;
  /** 设为 false 时不包 tooltip（例如按钮本身已在另一个浮层触发器里）。 */
  tooltip?: boolean;
  children: ReactNode;
}

export const IconButton = forwardRef<HTMLButtonElement, IconButtonProps>(function IconButton(
  { label, shortcut, tooltip = true, variant = "ghost", size = "sm", active, className, children, type = "button", ...rest },
  ref,
) {
  const button = (
    <button
      ref={ref}
      type={type}
      className={className ? `fp-btn ${className}` : "fp-btn"}
      data-variant={variant}
      data-size={size}
      data-icon-only="true"
      aria-label={label}
      aria-pressed={active === undefined ? undefined : active}
      {...rest}
    >
      {children}
    </button>
  );
  return tooltip ? <Tooltip content={label} shortcut={shortcut}>{button}</Tooltip> : button;
});
