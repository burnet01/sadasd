const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("lunaWindow", {
  minimize: () => ipcRenderer.send("window:minimize"),
  maximize: () => ipcRenderer.send("window:maximize"),
  close: () => ipcRenderer.send("window:close"),
  setAlwaysOnTop: (value) => ipcRenderer.send("window:set-always-on-top", value),
  setGlassOpacity: (value) => ipcRenderer.send("window:set-glass-opacity", value),
  setFrostedGlass: (value) => ipcRenderer.send("window:set-frosted-glass", value),
  selectTextFile: () => ipcRenderer.invoke("dialog:select-text-file"),
  selectEmailFile: () => ipcRenderer.invoke("dialog:select-email-file"),
  selectOutputFile: () => ipcRenderer.invoke("dialog:select-output-file"),
  selectFolder: () => ipcRenderer.invoke("dialog:select-folder"),
});

contextBridge.exposeInMainWorld("lunaAuth", {
  authenticateLicense: (key) => ipcRenderer.invoke("auth:license", key),
  activateLicense: (key) => ipcRenderer.invoke("auth:activate-license", key),
  login: (username, password) => ipcRenderer.invoke("auth:account-login", username, password),
  changeUsername: (username) => ipcRenderer.invoke("auth:change-username", username),
  logout: () => ipcRenderer.invoke("auth:logout"),
  getStartupStatus: () => ipcRenderer.invoke("auth:get-startup-status"),
  getRememberedLogin: () => ipcRenderer.invoke("auth:get-remembered-login"),
  setRememberedLogin: (value) => ipcRenderer.invoke("auth:set-remembered-login", value),
  clearRememberedLogin: () => ipcRenderer.invoke("auth:clear-remembered-login"),
});

contextBridge.exposeInMainWorld("lunaApp", {
  getPlatform: () => process.platform,
  getBuildVersion: () => ipcRenderer.invoke("app:get-build-version"),
  checkForUpdate: () => ipcRenderer.invoke("app:check-update"),
  runForcedUpdate: (link) => ipcRenderer.invoke("app:run-forced-update", link),
  onUpdateProgress: (callback) => {
    const listener = (_event, payload) => callback(payload);
    ipcRenderer.on("update:progress", listener);
    return () => ipcRenderer.removeListener("update:progress", listener);
  },
});

contextBridge.exposeInMainWorld("lunaSecurityLogs", {
  reportUserLoggedIn: (payload) => ipcRenderer.invoke("security-logs:report-user-logged-in", payload),
  reportSessionFinished: (payload) => ipcRenderer.invoke("security-logs:report-session-finished", payload),
  reportError: (payload) => ipcRenderer.invoke("security-logs:report-error", payload),
  submitUserReport: (payload) => ipcRenderer.invoke("security-logs:submit-user-report", payload),
});

contextBridge.exposeInMainWorld("lunaAutomation", {
  getCamoufoxStatus: (browser) => ipcRenderer.invoke("camoufox:status", browser),
  fetchCamoufox: (browser) => ipcRenderer.invoke("camoufox:fetch", browser),
  startGeneration: (config) => ipcRenderer.invoke("camoufox:start-generation", config),
  stopGeneration: () => ipcRenderer.invoke("camoufox:stop-generation"),
  testProxyTrust: (config) => ipcRenderer.invoke("camoufox:test-proxy-trust", config),
  startTokenResolver: (config) => ipcRenderer.invoke("camoufox:start-token-resolver", config),
  loginWithToken: (config) => ipcRenderer.invoke("token-login", config),
  stopTokenViewer: () => ipcRenderer.invoke("token-viewer:stop"),
  onRuntimeEvent: (callback) => {
    const listener = (_event, payload) => callback(payload);
    ipcRenderer.on("luna:runtime-event", listener);
    return () => ipcRenderer.removeListener("luna:runtime-event", listener);
  },
});
