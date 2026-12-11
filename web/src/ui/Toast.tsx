import type { ReactNode } from "react";
import { Toast as Base } from "@base-ui/react/toast";
import { X } from "lucide-react";
import { TooltipProvider } from "./Tooltip";

export type ToastType = "info" | "success" | "warning" | "error";

/**
 * 模块级 manager：非 React 代码（store、WebSocket 回调）也能发通知。
 * 交易通知（TradeNotices）与价格提醒各有自己的去重/声音逻辑，暂不并入，见 DESIGN.md §5.8。
 */
const manager = Base.createToastManager();

export function toast(options: { title: string; description?: ReactNode; type?: ToastType; timeout?: number }): string {
  return manager.add({
    title: options.title,
    description: options.description,
    type: options.type ?? "info",
    timeout: options.timeout ?? 3000,
  });
}

export function dismissToast(id: string): void {
  manager.close(id);
}

function ToastList() {
  const { toasts } = Base.useToastManager();
  return toasts.map((item) => (
    <Base.Root key={item.id} toast={item} className="fp-toast" data-type={item.type}>
      <Base.Title className="fp-toast-title" />
      <Base.Close className="fp-btn fp-toast-close" data-variant="ghost" data-size="xs" data-icon-only="true" aria-label="关闭通知">
        <X size={12} />
      </Base.Close>
      <Base.Description className="fp-toast-desc" />
    </Base.Root>
  ));
}

/** 应用根部挂一次：Tooltip 延迟组 + Toast 视口。 */
export function UiProvider({ children }: { children: ReactNode }) {
  return (
    <TooltipProvider>
      <Base.Provider toastManager={manager} limit={4}>
        {children}
        <Base.Portal>
          <Base.Viewport className="fp-toast-viewport">
            <ToastList />
          </Base.Viewport>
        </Base.Portal>
      </Base.Provider>
    </TooltipProvider>
  );
}
