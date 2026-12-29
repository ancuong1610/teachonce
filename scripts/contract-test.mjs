// Runs the dashboard's API client against the real backend app (fake data only).
// Needs `uv`. Usage: npm run test:contract
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { delimiter, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("..", import.meta.url));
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
    detached: true,
    env: { ...process.env, PYTHONPATH: [join(root, "backend"), join(root, "ai/src")].join(delimiter) },
  },
);

let code = 1;
try {
  for (let i = 0; ; i++) {
    if (server.exitCode !== null || i > 600) throw new Error("the contract server did not start");
    if (await fetch(url).then((r) => r.ok, () => false)) break;
    await new Promise((r) => setTimeout(r, 200));
  }
  code = await new Promise((resolve) => {
    spawn("npx", ["vitest", "run", "contract"], {
      cwd: join(root, "packages/dashboard"),
      stdio: "inherit",
      env: { ...process.env, CONTRACT_API_URL: url, VITE_TEACHONCE_API_URL: url },
    }).on("exit", (c) => resolve(c ?? 1));
  });
} finally {
  // uv starts Python as a child: stop the whole group we created.
  if (server.exitCode === null) process.kill(-server.pid, "SIGTERM");
  rmSync(cwd, { recursive: true, force: true });
}
process.exit(code);
