import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { installCommand, loadPlaywright } from "./playwright.mjs";

function fake(root, name, marker) {
  const dir = path.join(root, "node_modules", name);
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(path.join(dir, "package.json"), JSON.stringify({ name, version: "0.0.0", main: "index.js" }));
  fs.writeFileSync(path.join(dir, "index.js"), `exports.chromium = { marker: ${JSON.stringify(marker)} };\n`);
}

const tmp = () => fs.mkdtempSync(path.join(os.tmpdir(), "pw-lib-"));
const PACKAGES = ["fakepw-a", "fakepw-b"];

test("対象のリポジトリにあれば対象から読む", () => {
  const repo = tmp();
  const own = tmp();
  fake(repo, "fakepw-a", "repo");
  fake(own, "fakepw-a", "own");
  const r = loadPlaywright(repo, { packages: PACKAGES, ownDir: own });
  assert.equal(r.chromium.marker, "repo");
  assert.equal(r.from, repo);
});

test("対象に無ければ自身の位置から読む", () => {
  const repo = tmp();
  const own = tmp();
  fake(own, "fakepw-b", "own");
  const r = loadPlaywright(repo, { packages: PACKAGES, ownDir: own });
  assert.equal(r.chromium.marker, "own");
  assert.equal(r.from, own);
});

test("どちらにも無ければ終了コード 3 で、探した先を並べる", () => {
  const repo = tmp();
  const own = tmp();
  assert.throws(
    () => loadPlaywright(repo, { packages: PACKAGES, ownDir: own }),
    (e) => e.code === 3 && e.message.includes(repo) && e.message.includes(own),
  );
});

test("導入のコマンドは cli.js で chromium-headless-shell を入れる1行", () => {
  const repo = tmp();
  fake(repo, "fakepw-a", "repo");
  const dir = path.join(repo, "node_modules", "playwright-core");
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(path.join(dir, "package.json"), JSON.stringify({ name: "playwright-core", version: "0.0.0" }));
  const r = loadPlaywright(repo, { packages: PACKAGES, ownDir: tmp() });
  assert.match(r.install, /^node .*playwright-core\/cli\.js install chromium-headless-shell$/);
  assert.ok(!r.install.includes("\n"));
  assert.match(installCommand({ name: "none", req: () => {} }), /^npx playwright install chromium-headless-shell$/);
});
