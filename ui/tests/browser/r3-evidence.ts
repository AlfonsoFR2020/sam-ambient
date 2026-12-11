/** Test-only synthetic receipts, never imported by the product. */
export async function writeR3(name: string, value: unknown) {
  if (!/^[a-z0-9/-]+\.json$/.test(name) || name.includes("..")) throw new Error("Evidence path");
  const path = await evidencePath(name);
  const modulePath = "node:fs";
  const fs = (await import(modulePath)) as {
    mkdirSync(path: string, options: { recursive: boolean }): void;
    writeFileSync(path: string, data: string): void;
  };
  fs.writeFileSync(path, `${JSON.stringify(value, null, 2)}\n`);
}
export async function evidencePath(name: string) {
  if (!/^[a-z0-9/-]+\.(json|png)$/.test(name) || name.includes(".."))
    throw new Error("Evidence path");
  const env = (globalThis as unknown as { process: { env: Record<string, string> } }).process.env;
  const root = env.SAM_R3_EVIDENCE_DIR ?? "../docs/evidence/r3",
    path = `${root}/${name}`;
  const module = "node:fs",
    fs = (await import(module)) as {
      mkdirSync(path: string, options: { recursive: boolean }): void;
    };
  fs.mkdirSync(path.slice(0, path.lastIndexOf("/")), { recursive: true });
  return path;
}
