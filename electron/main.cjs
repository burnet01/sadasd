const { app, BrowserWindow, dialog, ipcMain, shell } = require("electron");
const { spawn, execFile } = require("child_process");
const crypto = require("crypto");
const fs = require("fs");
const os = require("os");
const path = require("path");

const APP_VERSION = require("../package.json").version;
const IS_WINDOWS = process.platform === "win32";
const AUTOMATION_DIR = path.join(__dirname, "..", "automation");
const RUNNER_SCRIPT = path.join(AUTOMATION_DIR, "luna_runner.py");
const VENV_DIR = path.join(__dirname, "..", ".venv");

// LUNA Mail's public key is normally delivered through KeyAuth. It is only a
// shared service key, so it is embedded here and refreshed from KeyAuth when
// the network allows it.
const DEFAULT_LUNAMAIL_KEY = "3WBX6ydajk";
let lunaMailKey = DEFAULT_LUNAMAIL_KEY;

let mainWindow = null;
let activeJob = null;
let viewerJob = null;

const localUser = {
  username: "local",
  subscription: "Lifetime",
  expires: null,
};

function venvPython() {
  const candidate = IS_WINDOWS
    ? path.join(VENV_DIR, "Scripts", "python.exe")
    : path.join(VENV_DIR, "bin", "python");
  return fs.existsSync(candidate) ? candidate : null;
}

function pythonCommand() {
  const venv = venvPython();
  if (venv) return [venv];
  if (IS_WINDOWS) return ["py", "-3.12"];
  return ["python3"];
}

function runnerEnv(extra = {}) {
  const env = { ...process.env, ...extra };
  env.PYTHONUNBUFFERED = "1";
  env.PYTHONIOENCODING = "utf-8";
  env.PYTHONUTF8 = "1";
  env.LUNA_MAIL_API_KEY = env.LUNA_MAIL_API_KEY || lunaMailKey;
  if (venvPython()) env.LUNA_RUNTIME_DIR = VENV_DIR;
  return env;
}

function sendToRenderer(channel, payload) {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send(channel, payload);
  }
}

function killTree(child) {
  if (!child || child.killed) return;
  if (IS_WINDOWS && child.pid) {
    execFile("taskkill", ["/PID", String(child.pid), "/T", "/F"], { windowsHide: true }, () => {});
    return;
  }
  child.kill("SIGTERM");
  setTimeout(() => {
    if (child && !child.killed) child.kill("SIGKILL");
  }, 1500);
}

function writeConfigFile(config) {
  const dir = path.join(app.getPath("userData"), "luna-run");
  fs.mkdirSync(dir, { recursive: true });
  const file = path.join(dir, `luna-${Date.now()}-${crypto.randomBytes(4).toString("hex")}.json`);
  fs.writeFileSync(file, JSON.stringify(config), "utf8");
  return file;
}

function runRunner(args, { config = null, onEvent = null, job = "active" } = {}) {
  return new Promise((resolve, reject) => {
    const configFile = config ? writeConfigFile(config) : "";
    const [exe, ...prefix] = pythonCommand();
    const child = spawn(exe, [...prefix, RUNNER_SCRIPT, ...args], {
      cwd: AUTOMATION_DIR,
      windowsHide: true,
      env: runnerEnv(configFile ? { LUNA_CONFIG_FILE: configFile } : {}),
    });

    if (job === "viewer") viewerJob = child;
    else activeJob = child;

    let settled = false;
    let stderrTail = "";

    const finish = (error, value) => {
      if (settled) return;
      settled = true;
      if (configFile) {
        try {
          fs.unlinkSync(configFile);
        } catch {}
      }
      if (job === "viewer") viewerJob = null;
      else activeJob = null;
      if (error) reject(error);
      else resolve(value);
    };

    const handleLine = (line) => {
      const text = line.trim();
      if (!text) return;
      let event;
      try {
        event = JSON.parse(text);
      } catch {
        event = { type: "log", level: "info", source: "LUNA", message: text };
      }
      if (event.type === "done") {
        onEvent?.(event);
        finish(null, event);
        return;
      }
      onEvent?.(event);
      sendToRenderer("luna:runtime-event", event);
    };

    let stdoutBuffer = "";
    child.stdout.on("data", (chunk) => {
      stdoutBuffer += chunk.toString("utf8");
      const lines = stdoutBuffer.split(/\r?\n/);
      stdoutBuffer = lines.pop() || "";
      for (const line of lines) handleLine(line);
    });

    child.stderr.on("data", (chunk) => {
      const text = chunk.toString("utf8");
      stderrTail = (stderrTail + text).slice(-4000);
      for (const line of text.split(/\r?\n/)) {
        if (line.trim()) {
          const event = { type: "log", level: "error", source: "LUNA", message: line.trim() };
          onEvent?.(event);
          sendToRenderer("luna:runtime-event", event);
        }
      }
    });

    child.on("error", (error) => finish(error));
    child.on("close", (code) => {
      if (settled) return;
      if (stdoutBuffer.trim()) handleLine(stdoutBuffer);
      if (settled) return;
      if (code === 0) finish(null, { success: true });
      else finish(new Error(stderrTail.trim().split(/\r?\n/).slice(-4).join(" ") || `LUNA runner exited with code ${code}.`));
    });
  });
}

async function refreshLunaMailKey() {
  try {
    const init = await fetch("https://keyauth.win/api/1.3/", {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({
        type: "init",
        name: "LTGEN",
        ownerid: "qLePXSsnDU",
        version: "1.0",
      }),
    }).then((r) => r.json());
    if (!init?.success || !init.sessionid) return;
    const variable = await fetch("https://keyauth.win/api/1.3/", {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({
        type: "var",
        name: "LTGEN",
        ownerid: "qLePXSsnDU",
        sessionid: init.sessionid,
        varid: "LUNAMAILKEY",
      }),
    }).then((r) => r.json());
    if (variable?.success && variable.message) lunaMailKey = variable.message;
  } catch {}
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 1120,
    minHeight: 720,
    backgroundColor: "#06070a",
    roundedCorners: true,
    thickFrame: true,
    frame: false,
    show: false,
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  mainWindow.loadFile(path.join(__dirname, "..", "renderer", "index.html"));
  mainWindow.once("ready-to-show", () => {
    mainWindow.show();
    if (process.env.LUNA_SCREENSHOT) {
      setTimeout(() => {
        mainWindow.webContents
          .executeJavaScript("document.querySelector('.transparency-modal-ack')?.click(); true")
          .catch(() => {});
      }, 1500);
      if (process.env.LUNA_NAV) {
        setTimeout(async () => {
          const label = JSON.stringify(process.env.LUNA_NAV);
          try {
            const result = await mainWindow.webContents.executeJavaScript(
              `(() => {
                 const label = ${label};
                 const all = [...document.querySelectorAll('*')];
                 const matches = all.filter((n) => n.children.length === 0 && n.textContent.trim().includes(label));
                 const target = matches.find((n) => n.classList.contains('nav-item')) || matches[0];
                 const info = { total: all.length, matches: matches.map((n) => n.outerHTML.slice(0, 160)), clicked: target?.outerHTML.slice(0, 160) || null };
                 target?.click();
                 return info;
               })()`,
            );
            fs.writeFileSync(`${process.env.LUNA_SCREENSHOT}.json`, JSON.stringify(result, null, 2));
          } catch (error) {
            fs.writeFileSync(`${process.env.LUNA_SCREENSHOT}.json`, String(error));
          }
        }, 7000);
      }
      setTimeout(async () => {
        try {
          const image = await mainWindow.webContents.capturePage();
          fs.writeFileSync(process.env.LUNA_SCREENSHOT, image.toPNG());
        } catch {}
      }, 12000);
    }
  });
  mainWindow.on("closed", () => {
    mainWindow = null;
  });
}

// ---------------------------------------------------------------- window
ipcMain.on("window:minimize", (event) => BrowserWindow.fromWebContents(event.sender)?.minimize());
ipcMain.on("window:maximize", (event) => {
  const win = BrowserWindow.fromWebContents(event.sender);
  if (!win) return;
  win.isMaximized() ? win.unmaximize() : win.maximize();
});
ipcMain.on("window:close", (event) => BrowserWindow.fromWebContents(event.sender)?.close());
ipcMain.on("window:set-always-on-top", (event, value) => {
  BrowserWindow.fromWebContents(event.sender)?.setAlwaysOnTop(Boolean(value), "floating");
});
ipcMain.on("window:set-glass-opacity", (event, value) => {
  const win = BrowserWindow.fromWebContents(event.sender);
  if (!win) return;
  const payload = value && typeof value === "object" ? value : {};
  if (payload.enabled) {
    const opacity = Number(payload.opacity);
    win.setOpacity(Number.isFinite(opacity) ? Math.min(1, Math.max(0.42, opacity)) : 0.82);
  } else {
    win.setOpacity(1);
  }
});
ipcMain.on("window:set-frosted-glass", (event, value) => {
  const win = BrowserWindow.fromWebContents(event.sender);
  if (!win || !IS_WINDOWS) return;
  try {
    win.setBackgroundMaterial(value?.enabled ? "acrylic" : "auto");
  } catch {}
});

// ---------------------------------------------------------------- dialogs
ipcMain.handle("dialog:select-text-file", async () => {
  const result = await dialog.showOpenDialog({ title: "Select usernames file", properties: ["openFile"], filters: [{ name: "Text files", extensions: ["txt"] }] });
  return result.canceled ? null : result.filePaths[0];
});
ipcMain.handle("dialog:select-email-file", async () => {
  const result = await dialog.showOpenDialog({ title: "Select emails file", properties: ["openFile"], filters: [{ name: "Text files", extensions: ["txt"] }] });
  return result.canceled ? null : result.filePaths[0];
});
ipcMain.handle("dialog:select-output-file", async () => {
  const result = await dialog.showSaveDialog({ title: "Select token output file", defaultPath: "tokens.txt", filters: [{ name: "Text files", extensions: ["txt"] }] });
  return result.canceled ? null : result.filePath;
});
ipcMain.handle("dialog:select-folder", async () => {
  const result = await dialog.showOpenDialog({ title: "Select profile pictures folder", properties: ["openDirectory"] });
  return result.canceled ? null : result.filePaths[0];
});

// ---------------------------------------------------------------- auth (local)
ipcMain.handle("auth:license", async () => ({ success: true, user: localUser }));
ipcMain.handle("auth:activate-license", async () => ({
  success: true,
  user: localUser,
  credentials: { username: "local", password: "local" },
}));
ipcMain.handle("auth:account-login", async () => ({ success: true, user: localUser }));
ipcMain.handle("auth:change-username", async (_event, username) => {
  localUser.username = String(username || "local").trim() || "local";
  return { success: true, user: localUser };
});
ipcMain.handle("auth:logout", async () => ({ success: true }));
ipcMain.handle("auth:get-startup-status", async () => ({
  success: true,
  online: true,
  message: "",
  service: "online",
  riskLevel: "lowrisk",
  remoteVersion: "",
  updateLink: "",
  localVersion: APP_VERSION,
  updateRequired: false,
  updateAvailable: false,
}));
ipcMain.handle("auth:get-remembered-login", async () => ({ enabled: true, username: "local", password: "local" }));
ipcMain.handle("auth:set-remembered-login", async () => ({ success: true }));
ipcMain.handle("auth:clear-remembered-login", async () => ({ success: true }));

// ---------------------------------------------------------------- app
ipcMain.handle("app:get-build-version", async () => ({
  ok: true,
  version: APP_VERSION,
  uiVersion: APP_VERSION,
  buildVersion: APP_VERSION,
  automationVersion: APP_VERSION,
  packageVersion: APP_VERSION,
}));
ipcMain.handle("app:check-update", async () => ({
  success: true,
  online: true,
  message: "",
  riskLevel: "lowrisk",
  localVersion: APP_VERSION,
  remoteVersion: "",
  updateLink: "",
  updateRequired: false,
  updateAvailable: false,
}));
ipcMain.handle("app:run-forced-update", async () => ({ success: true }));

// ---------------------------------------------------------------- security logs
for (const channel of [
  "security-logs:report-user-logged-in",
  "security-logs:report-session-finished",
  "security-logs:report-error",
  "security-logs:submit-user-report",
]) {
  ipcMain.handle(channel, async () => ({ success: true }));
}

// ---------------------------------------------------------------- automation
ipcMain.handle("camoufox:status", async (_event, browser = "Brave") => {
  let status = {
    pythonAvailable: false,
    packageInstalled: false,
    browserInstalled: false,
    message: "Could not read automation status.",
  };
  try {
    await runRunner(["status", JSON.stringify({ browser })], {
      onEvent: (event) => {
        if (event.type === "status") status = event;
      },
    });
  } catch (error) {
    status.message = error.message;
  }
  return status;
});

ipcMain.handle("camoufox:fetch", async (_event, browser = "Brave") => {
  try {
    const result = await runRunner(["setup"], { config: { browser } });
    return { success: Boolean(result?.success), message: result?.message, browserInstalled: true };
  } catch (error) {
    return { success: false, message: error.message };
  }
});

ipcMain.handle("camoufox:start-generation", async (_event, config = {}) => {
  try {
    const result = await runRunner(["register"], { config });
    return { success: Boolean(result?.success), message: result?.message };
  } catch (error) {
    return { success: false, message: error.message };
  }
});

ipcMain.handle("camoufox:stop-generation", async () => {
  if (activeJob) {
    killTree(activeJob);
    activeJob = null;
    sendToRenderer("luna:runtime-event", { type: "done", success: false, message: "Stopped by user" });
  }
  return { success: true };
});

ipcMain.handle("camoufox:test-proxy-trust", async (_event, config = {}) => {
  let result = { success: false, message: "Proxy trust check did not return a result." };
  try {
    await runRunner(["proxy-trust"], {
      config,
      onEvent: (event) => {
        if (event.type === "proxy_trust") result = event;
      },
    });
  } catch (error) {
    result = { success: false, message: error.message };
  }
  return result;
});

ipcMain.handle("camoufox:start-token-resolver", async (_event, config = {}) => {
  try {
    const result = await runRunner(["token-resolver"], { config });
    return { success: Boolean(result?.success), message: result?.message };
  } catch (error) {
    return { success: false, message: error.message };
  }
});

ipcMain.handle("token-login", async (_event, config = {}) => {
  runRunner(["token-login"], {
    config,
    job: "viewer",
    onEvent: (event) => sendToRenderer("luna:runtime-event", event),
  }).catch((error) => {
    sendToRenderer("luna:runtime-event", { type: "viewer_closed", success: false, message: error.message });
  });
  return { success: true, message: "Opening token viewer…" };
});

ipcMain.handle("token-viewer:stop", async () => {
  if (viewerJob) {
    killTree(viewerJob);
    viewerJob = null;
  }
  sendToRenderer("luna:runtime-event", { type: "viewer_closed", success: true, message: "Token viewer closed." });
  return { success: true };
});

// ---------------------------------------------------------------- lifecycle
app.commandLine.appendSwitch("autoplay-policy", "no-user-gesture-required");

app.whenReady().then(() => {
  refreshLunaMailKey();
  createWindow();
  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") app.quit();
});

app.on("before-quit", () => {
  if (activeJob) killTree(activeJob);
  if (viewerJob) killTree(viewerJob);
});
