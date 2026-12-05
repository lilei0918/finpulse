/** 外部链接统一出口：Electron 走 preload IPC/shell.openExternal，浏览器走新标签页。 */
interface FinPulseDesktopBridge {
  openExternal: (url: string) => Promise<boolean>;
}

declare global {
  interface Window {
    finpulseDesktop?: FinPulseDesktopBridge;
  }
}

function browserOpen(url: string): void {
  const popup = window.open(url, "_blank", "noopener,noreferrer");
  if (popup) return;
  // 弹窗拦截时退化为隐藏链接触发一次真实用户导航。
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.target = "_blank";
  anchor.rel = "noopener noreferrer";
  anchor.click();
}

export function openExternal(rawUrl: string): void {
  const url = String(rawUrl || "").trim();
  if (!/^https?:\/\//i.test(url)) return;
  const bridge = window.finpulseDesktop;
  if (bridge?.openExternal) {
    void bridge.openExternal(url).then((ok) => {
      if (!ok) browserOpen(url);
    }).catch(() => browserOpen(url));
    return;
  }
  browserOpen(url);
}
