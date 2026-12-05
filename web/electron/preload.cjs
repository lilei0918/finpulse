const { contextBridge, ipcRenderer } = require("electron");

// 只暴露“打开外部链接”一个能力；域名校验仍在主进程执行。
contextBridge.exposeInMainWorld("finpulseDesktop", {
  openExternal: (url) => ipcRenderer.invoke("finpulse:open-external", String(url)),
});
