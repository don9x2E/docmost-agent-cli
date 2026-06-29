#!/usr/bin/env node
import { spawnSync } from "node:child_process";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const script = join(root, "poc", "Docmost-Agent.ps1");
const candidates = process.platform === "win32" ? ["pwsh.exe", "powershell.exe"] : ["pwsh"];

let result;
for (const exe of candidates) {
  result = spawnSync(exe, ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script, ...process.argv.slice(2)], {
    stdio: "inherit"
  });
  if (result.error?.code === "ENOENT") continue;
  break;
}

if (!result || result.error?.code === "ENOENT") {
  console.error("PowerShell 7+ or Windows PowerShell is required to run docmost-agent.");
  process.exit(1);
}

if (result.error) {
  console.error(result.error.message);
  process.exit(1);
}

process.exit(result.status ?? 1);
