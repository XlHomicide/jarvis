// Exposes a minimal, read-mostly bridge to the JARVIS web UI. No Node APIs reach the page.
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("jarvisDesktop", {
  token: ipcRenderer.sendSync("jarvis:token"),          // main only returns it to the local JARVIS origin
  notify: (title, body) => ipcRenderer.send("jarvis:notify", title, body),
  onCommand: (fn) => ipcRenderer.on("jarvis:command", (_e, cmd) => fn(cmd)),
  platform: process.platform,
});
