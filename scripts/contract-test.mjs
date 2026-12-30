// Runs the dashboard's API client against the real backend app (fake data only).
// Needs `uv`. Usage: npm run test:contract
import { spawn, spawnSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { createRequire } from "node:module";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { delimiter, dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("..", import.meta.url));
const windows = process.platform === "win32";
const dashboard = join(root, "packages/dashboard");
// Run vitest with this Node, not through npx: Windows cannot spawn a .cmd file directly.
const vitest = join(
  dirname(createRequire(join(dashboard, "package.json")).resolve("vitest/package.json")),
  "vitest.mjs",
);
const port = await new Promise((resolve) => {
  const s = createServer().listen(0, "127.0.0.1", () => {
    const { port } = s.address();
    s.close(() => resolve(port));
  });
});
const url = `http://127.0.0.1:${port}`;
const cwd = mkdtempSync(join(tmpdir(), "teachonce-contract-"));
const deps = [
  "fastapi", "pymongo", "pydantic-settings", "python-multipart", "tzdata",
  "pydantic<2.14", "jsonschema", "mcp>=1.10,<1.11", "uvicorn", "mongomock",
  "authlib", "requests", "httpx",
];
const server = spawn(
  "uv",
  ["run", "-q", "--no-project", "--python", "3.12", ...deps.flatMap((d) => ["--with", d]),
    "python", join(root, "backend/scripts/contract_server.py"), String(port)],
  {
    cwd,
    stdio: "inherit",
    // Its own group, so the whole tree can be signalled. Windows has no groups.
    detached: !windows,
    // Only what uv needs: no setting from the caller's shell reaches the app.
    env: {
      ...Object.fromEntries(Object.entries(process.env).filter(([k]) =>
        /^(PATH|HOME|TMPDIR|TEMP|TMP|SYSTEMROOT|SYSTEMDRIVE|PATHEXT|COMSPEC|PROGRAMDATA|HOMEDRIVE|HOMEPATH|APPDATA|LOCALAPPDATA|USERPROFILE|UV_.*|XDG_.*)$/i.test(k))),
      PYTHONPATH: [join(root, "backend"), join(root, "ai/src")].join(delimiter),
    },
  },
);

// uv starts Python as a child: stop the tree this script started, and nothing else.
let stopped = false;
let tests;
function stop() {
  if (stopped) return;
  stopped = true;
  tests?.kill();
  if (server.pid) {
    if (!windows) {
      try {
        process.kill(-server.pid, "SIGTERM");
      } catch {
        /* Already gone. */
      }
    } else if (server.exitCode === null && server.signalCode === null) {
      // Only while uv is still running: after that its number may be someone else's.
      spawnSync("taskkill", ["/pid", String(server.pid), "/T", "/F"], { stdio: "ignore" });
    }
  }
  try {
    rmSync(cwd, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 });
  } catch {
    console.warn(`could not remove ${cwd}`);
  }
}
for (const signal of ["SIGINT", "SIGTERM", "SIGHUP"]) process.on(signal, () => { stop(); process.exit(1); });
server.on("error", (e) => console.error(`could not start uv: ${e.message}`));

let code = 1;
try {
  for (let i = 0; ; i++) {
    if (!server.pid || server.exitCode !== null || i > 600) throw new Error("the contract server did not start");
    if (await fetch(url).then((r) => r.ok, () => false)) break;
    await new Promise((r) => setTimeout(r, 200));
  }
  code = await new Promise((resolve) => {
    tests = spawn(process.execPath, [vitest, "run", "contract"], {
      cwd: dashboard,
      stdio: "inherit",
      env: { ...process.env, CONTRACT_API_URL: url, VITE_TEACHONCE_API_URL: url },
    });
    tests.on("error", (e) => {
      console.error(`could not start vitest: ${e.message}`);
      resolve(1);
    });
    tests.on("exit", (c) => resolve(c ?? 1));
  });
} finally {
  stop();
}
process.exit(code);
