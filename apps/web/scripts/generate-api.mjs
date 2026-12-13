import { execFileSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const scriptDir = dirname(fileURLToPath(import.meta.url));
const webDir = resolve(scriptDir, "..");
const repoRoot = resolve(webDir, "../..");
const outputPath = join(webDir, "src", "api", "schema.d.ts");
const openapiTsCli = join(webDir, "node_modules", "openapi-typescript", "bin", "cli.js");

const tempDir = mkdtempSync(join(tmpdir(), "uniloom-openapi-"));
const tempSchemaPath = join(tempDir, "openapi.json");

try {
  execFileSync("uv", ["run", "python", "-m", "uniloom_server.openapi", "--output", tempSchemaPath], {
    cwd: repoRoot,
    stdio: "inherit",
  });
  execFileSync(process.execPath, [openapiTsCli, tempSchemaPath, "-o", outputPath], {
    cwd: webDir,
    stdio: "inherit",
  });
} finally {
  rmSync(tempDir, { recursive: true, force: true });
}
