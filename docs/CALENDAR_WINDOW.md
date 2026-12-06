# 桌面右侧 1/4 的日历窗口

开机后：左边 FINPULSE 占 3/4，右边日历占 1/4，并排在同一列布局里。

## 它是什么

不是再去开一个 Google Calendar 网页，而是**复用 FINPULSE 自己的只读日历面板**：

- 数据来源不变，仍是 `~/.config/finpulse/calendar.json` 里那条 Google 日历 iCal 订阅（后端 `/api/calendar/*`）。
- 不登录第二份 Google 账号、不额外占用一个浏览器 profile。
- 这个窗口只渲染日历面板，**不建立行情 WebSocket**，开销比主窗小得多。

代价：只读。要新建/修改日程，还是去 Google 日历网页版。

## 组成

| 文件 | 作用 |
|---|---|
| `web/src/main.tsx` | 按 `location.hash === "calendar"` 切到日历窗口 |
| `web/src/components/CalendarWindow.tsx` | 独立窗口根组件（lazy 加载面板） |
| `web/src/components/CalendarPanel.tsx` | `standalone` 模式：不画遮罩、无关闭按钮、撑满窗口 |
| `web/electron/calendar.cjs` | Electron 入口：独立 userData、固定标题、单实例 |
| `scripts/open-calendar.sh` | 启动器：等后端 → 等主窗 → 起窗 → 用 niri IPC 钉 25% |
| `desktop/finpulse-calendar.service` | systemd user 单元，随图形会话自启 |

## 起停

```bash
# 开（幂等，已在跑就什么都不做）
bash scripts/open-calendar.sh

# 用 systemd
systemctl --user start finpulse-calendar.service
systemctl --user status finpulse-calendar.service
systemctl --user stop finpulse-calendar.service

# 安装/更新单元（改过 desktop/*.service 之后）
cp desktop/finpulse-calendar.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable finpulse-calendar.service
```

## 布局怎么保证

一是把宽度钉住，二是让两个窗口待在同一列：

1. `open-calendar.sh` 等主窗标题出现后再起日历窗，新窗口自然落在主窗右侧。
2. 起窗后调 niri IPC：`focus-window` → `move-column-to-monitor` → `move-column-to-workspace`
   → `set-column-width 25%` → `move-column-to-last`，把日历列固定成 25% 并挪到最右。
3. 主窗宽度本来就是 niri 的 `default-column-width { proportion 0.75 }`。

实测（外接 2.5K，逻辑宽 2048）：主窗 `1516.8px` + 日历 `503.2px` = 3:1。

## 两个坑（改之前先看）

**Electron 在 Wayland 下不接受 `--class`。** 主窗和日历窗的 app-id 都是 `Electron`，
所以 niri 的窗口规则**只能按标题匹配**。日历窗标题由 `calendar.cjs` 固定为 `FINPULSE · 日历`
（并拦掉页面 `<title>` 覆盖），改标题会同时打断规则与 `open-calendar.sh` 的定位。

**niri 的窗口规则在 Home Manager 里**（`/home/lilei/nixos-DMS/home/niri/conf/windowrules.kdl`），
改完要 `home-manager switch` 才生效。因此宽度默认由脚本用 IPC 钉，规则只是让下次 rebuild 之后
连启动瞬间的宽度跳变都没有。

## 换回真正的 Google Calendar 网页版

若你要的是可编辑的完整网页版（月视图、新建日程），把 `calendar.cjs` 的 `loadURL`
改成 `https://calendar.google.com/calendar/u/0/r`，并给它一个独立 `--user-data-dir`。
注意 Google 对嵌入式浏览器的登录限制，可能要配 Chrome 的 User-Agent；不想折腾就用现在这套只读方案。
