// Optional Electron shell: a frameless-feel window around the local JARVIS HUD.
// Security: no Node integration, context isolation on, external links open in the system browser,
// navigation restricted to the local JARVIS origin.
const { app, BrowserWindow, shell } = require("electron");

const target = process.argv.find((a) => a.startsWith("http://127.0.0.1") || a.startsWith("http://localhost")) || "http://127.0.0.1:8770/";
const origin = new URL(target).origin;

function createWindow() {
  const win = new BrowserWindow({
    width: 1600, height: 960, minWidth: 900, minHeight: 600, backgroundColor: "#02060a", title: "JARVIS",
    autoHideMenuBar: true,
    webPreferences: { nodeIntegration: false, contextIsolation: true, sandbox: true },
  });
  win.webContents.setWindowOpenHandler(({ url }) => { shell.openExternal(url); return { action: "deny" }; });
  win.webContents.on("will-navigate", (e, url) => { if (new URL(url).origin !== origin) { e.preventDefault(); shell.openExternal(url); } });
  win.loadURL(target);
}

app.whenReady().then(createWindow);
app.on("window-all-closed", () => app.quit());
