// 渲染页只能用这几个函数，碰不到 Node 和 token
const { contextBridge, ipcRenderer } = require("electron");
contextBridge.exposeInMainWorld("monika", {
  on: (f) => ipcRenderer.on("ev", (_e, ev) => f(ev)),
  send: (msg) => ipcRenderer.send("out", msg),
  quit: () => ipcRenderer.send("quit"),          // 只关这个窗口
  quitAll: () => ipcRenderer.send("quit-all"),   // 连后台服务一起停（monika.sh stop）
  portrait: () => ipcRenderer.invoke("portrait"),
  layout: (m) => ipcRenderer.send("layout", m),
  drag: (on) => ipcRenderer.send("drag", !!on),   // 拖小球：按住时窗口跟着鼠标走  // full / compact / mini：窗口换大小
});
