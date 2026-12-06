import { Suspense, lazy } from "react";

// 与 App.tsx 一样走 lazy：CalendarPanel 只应留在它自己的 chunk 里，
// 否则主窗首屏会因为它被静态引用而多背一份日历代码。
const CalendarPanel = lazy(() => import("./CalendarPanel").then((m) => ({ default: m.CalendarPanel })));

/**
 * 独立日历窗口的根组件（`index.html#calendar`）。
 *
 * 只渲染日历面板本身，不挂 App、不连行情 WebSocket：
 * 数据全部来自 `/api/calendar/*`（Google 日历只读 iCal 订阅），
 * 所以这个窗口是个纯粹的「日程侧栏」，不占行情连接与渲染开销。
 */
export function CalendarWindow() {
  return (
    <Suspense fallback={<div className="calendar-empty">正在加载日历…</div>}>
      <CalendarPanel open onClose={() => {}} standalone />
    </Suspense>
  );
}
