const { spawnSync } = require("child_process");
const fs = require("fs");
const path = require("path");

const root = path.join(__dirname, "..");
const venv = path.join(root, ".venv");
const isWindows = process.platform === "win32";
const python = isWindows ? path.join(venv, "Scripts", "python.exe") : path.join(venv, "bin", "python");

function run(command, args, options = {}) {
  const result = spawnSync(command, args, { stdio: "inherit", ...options });
  if (result.status !== 0) process.exit(result.status ?? 1);
}

if (!fs.existsSync(python)) {
  console.log("Creating Python 3.12 environment…");
  const candidates = isWindows ? [["py", ["-3.12"]], ["python", []]] : [["python3.12", []], ["python3", []]];
  let created = false;
  for (const [exe, prefix] of candidates) {
    const result = spawnSync(exe, [...prefix, "-m", "venv", venv], { stdio: "inherit" });
    if (result.status === 0) {
      created = true;
      break;
    }
  }
  if (!created) {
    console.error("Python 3.12 was not found. Install it from https://www.python.org/downloads/ and run this again.");
    process.exit(1);
  }
}

console.log("Installing automation dependencies…");
run(python, ["-m", "pip", "install", "--upgrade", "pip"]);
run(python, ["-m", "pip", "install", "-r", path.join(root, "automation", "requirements.txt")]);
console.log("Python environment ready.");
