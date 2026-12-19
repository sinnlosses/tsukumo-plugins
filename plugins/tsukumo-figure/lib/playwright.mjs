import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";

export class ExitError extends Error {
  constructor(code, message) {
    super(message);
    this.code = code;
  }
}

export const PLAYWRIGHT_PACKAGES = ["playwright", "@playwright/test", "playwright-core"];

export const OWN_DIR = path.dirname(fileURLToPath(import.meta.url));

export function findPlaywright({ packages = PLAYWRIGHT_PACKAGES, roots }) {
  for (const root of roots) {
    const req = createRequire(path.join(root, "noop.js"));
    for (const name of packages) {
      try {
        const mod = req(name);
        if (mod?.chromium) return { mod, name, root, req };
      } catch {
        // 次の名前・次の探す先を試す
      }
    }
  }
  return null;
}

export function loadPlaywright(repo, { packages = PLAYWRIGHT_PACKAGES, ownDir = OWN_DIR } = {}) {
  const roots = [path.resolve(repo), ownDir];
  const found = findPlaywright({ packages, roots });
  if (found) return { chromium: found.mod.chromium, from: found.root, install: installCommand(found) };
  throw new ExitError(
    3,
    `${packages.join("・")} のどれも読めない。探した先: ${roots.map((r) => `${r} の node_modules`).join(" → ")}。導入は人がやる（このスクリプトは取得しない）`,
  );
}

export function installCommand(found) {
  const base = "install chromium-headless-shell";
  try {
    const entry = found.req.resolve(found.name);
    const core = createRequire(entry).resolve("playwright-core/package.json");
    return `node ${path.join(path.dirname(core), "cli.js")} ${base}`;
  } catch {
    return `npx playwright ${base}`;
  }
}
