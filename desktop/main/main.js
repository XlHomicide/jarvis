// JARVIS desktop shell: native window, tray, global shortcuts, notifications, mic permission.
// The UI and all logic live in the JARVIS core (systemd service); this app only connects to it.
const { app, BrowserWindow, Tray, Menu, globalShortcut, ipcMain, Notification, shell, session, nativeImage } = require("electron");
const { spawn, execFileSync } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");
const http = require("http");

const PORT = process.env.JARVIS_PORT || "8777";
const ORIGIN = `http://127.0.0.1:${PORT}`;
const CONFIG_DIR = process.env.JARVIS_CONFIG_DIR || path.join(os.homedir(), ".config", "jarvis-core");
const ROOT = path.resolve(__dirname, "..", "..");
const ICON = path.join(__dirname, "..", "assets", "icon.png");
let win = null, tray = null, quitting = false;

// Many Kali installs (VMs, live USB) cannot launch Chromium's separate GPU process (error 1002), which
// leaves the window blank. Software rendering inside the browser process is reliable; JARVIS_GPU=1 opts out.
if (process.env.JARVIS_GPU !== "1") {
  app.disableHardwareAcceleration();
  app.commandLine.appendSwitch("in-process-gpu");
}

if (!app.requestSingleInstanceLock()) { app.quit(); process.exit(0); }
app.on("second-instance", () => show());

function health() {
  return new Promise((resolve) => {
    const req = http.get(`${ORIGIN}/api/health`, { timeout: 1500 }, (res) => { res.resume(); resolve(res.statusCode === 200); });
    req.on("error", () => resolve(false)); req.on("timeout", () => { req.destroy(); resolve(false); });
  });
}

// Prefer the systemd user service; fall back to starting the core directly. Fire-and-forget: the
// offline() splash's own poll loop (below) is what notices the moment the core answers, so the
// window appears immediately instead of staying blank for however long this takes.
function startCoreService() {
  try { execFileSync("systemctl", ["--user", "start", "jarvis-core.service"], { stdio: "ignore", timeout: 15000 }); }
  catch {
    const py = path.join(ROOT, ".venv", "bin", "python");
    if (fs.existsSync(py)) spawn(py, ["-m", "backend.main"], { cwd: ROOT, detached: true, stdio: "ignore" }).unref();
  }
}

function desktopToken() {
  try { return fs.readFileSync(path.join(CONFIG_DIR, "desktop.token"), "utf8").trim(); } catch { return ""; }
}

function send(cmd) { show(); win?.webContents.send("jarvis:command", cmd); }
function show() { if (!win) return createWindow(); if (win.isMinimized()) win.restore(); win.show(); win.focus(); }

function createWindow() {
  win = new BrowserWindow({
    width: 1360, height: 880, minWidth: 900, minHeight: 600, backgroundColor: "#020915", title: "JARVIS", icon: ICON,
    autoHideMenuBar: true, show: false,
    webPreferences: { preload: path.join(__dirname, "preload.js"), contextIsolation: true, nodeIntegration: false, sandbox: true },
  });
  win.once("ready-to-show", () => win.show());
  win.webContents.setWindowOpenHandler(({ url }) => { if (!url.startsWith(ORIGIN)) shell.openExternal(url); return { action: "deny" }; });
  win.webContents.on("will-navigate", (e, url) => { if (!url.startsWith(ORIGIN)) { e.preventDefault(); shell.openExternal(url); } });
  win.on("close", (e) => { if (!quitting) { e.preventDefault(); win.hide(); } });   // close to tray; core keeps running
  win.loadURL(ORIGIN);
}

function offline() {
  win = new BrowserWindow({ width: 640, height: 360, backgroundColor: "#020915", title: "JARVIS", icon: ICON, autoHideMenuBar: true });
  win.loadURL("data:text/html," + encodeURIComponent(
    `<body style="background:#05080f;color:#cfefff;font:15px system-ui;padding:40px"><h2>Waiting for the JARVIS core…</h2>
     <p>It is not answering yet (normal for a minute or two after login on this machine). This window switches to
     JARVIS by itself as soon as the core is up.</p>
     <p>If it never does: <code>systemctl --user status jarvis-core</code> or <code>~/Desktop/JARVIS/scripts/diagnostics.sh</code></p></body>`));
  // keep checking: at login the core may still be starting; open the real window the moment it answers
  const poll = setInterval(async () => {
    if (!(await health())) return;
    clearInterval(poll);
    const waiting = win; win = null;
    createWindow();
    waiting?.destroy();
  }, 3000);
}

ipcMain.on("jarvis:token", (e) => {
  // only hand the desktop token to our own core's pages
  e.returnValue = e.senderFrame && e.senderFrame.url.startsWith(ORIGIN) ? desktopToken() : "";
});
ipcMain.on("jarvis:notify", (e, title, body) => {
  if (e.senderFrame?.url.startsWith(ORIGIN) && Notification.isSupported())
    new Notification({ title: String(title).slice(0, 120), body: String(body || "").slice(0, 400), icon: ICON }).show();
});

app.whenReady().then(async () => {
  session.defaultSession.setPermissionRequestHandler((wc, permission, cb, details) => {
    const own = (details.requestingUrl || wc.getURL()).startsWith(ORIGIN);
    cb(own && ["media", "notifications", "clipboard-sanitized-write"].includes(permission));
  });
  session.defaultSession.setPermissionCheckHandler((wc, permission, origin) => origin.startsWith(ORIGIN) && ["media", "notifications"].includes(permission));

  tray = new Tray(nativeImage.createFromPath(path.join(__dirname, "..", "assets", "tray.png")));
  tray.setToolTip("JARVIS");
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: "Open JARVIS", click: show },
    { label: "Talk to JARVIS  (Ctrl+Alt+J)", click: () => send("voice") },
    { label: "Approvals", click: () => send("approvals") },
    { label: "Evolution Centre", click: () => send("evolution") },
    { label: "System", click: () => send("system") },
    { type: "separator" },
    { label: "Quit window (core keeps running)", click: () => { quitting = true; app.quit(); } },
  ]));
  tray.on("click", show);
  globalShortcut.register("Control+Alt+J", () => send("voice"));
  globalShortcut.register("Control+Alt+Shift+J", show);

  // The common case – the core is already running as the systemd service – answers in a few ms, so this
  // stays effectively instant. Only a genuine cold start (service not up yet) falls through to the splash,
  // which now appears right away instead of after up to 30s of a blank window.
  if (await health()) createWindow();
  else { offline(); startCoreService(); }
});
app.on("before-quit", () => { quitting = true; });
app.on("will-quit", () => globalShortcut.unregisterAll());
app.on("window-all-closed", (e) => e.preventDefault());   // stay in tray
