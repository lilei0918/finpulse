import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { CalendarWindow } from "./components/CalendarWindow";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { UiProvider } from "./ui/Toast";

// 同一个前端产物支持两种窗口：
//  - 默认：完整终端
//  - #calendar：只渲染日历面板，供 scripts/open-calendar.sh 起独立小窗（桌面右侧 1/4）
const standalone = window.location.hash.replace("#", "") === "calendar";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <UiProvider>
      <ErrorBoundary scope={standalone ? "日历" : undefined}>
        {standalone ? <CalendarWindow /> : <App />}
      </ErrorBoundary>
    </UiProvider>
  </StrictMode>,
);
