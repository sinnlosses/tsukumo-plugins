import assert from "node:assert/strict";
import { createRequire } from "node:module";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { findPlaywright, OWN_DIR } from "../../../lib/playwright.mjs";
import { main } from "./screen_capture.mjs";

function tmp(prefix) {
  return fs.mkdtempSync(path.join(os.tmpdir(), prefix));
}

async function quiet(argv, log = () => {}) {
  const origErr = console.error;
  console.error = () => {};
  try {
    return await main(argv, log);
  } finally {
    console.error = origErr;
  }
}

function writeSteps(steps) {
  const file = path.join(tmp("scr-steps-"), "steps.json");
  fs.writeFileSync(file, JSON.stringify(steps));
  return file;
}

test("引数の誤りは終了コード 2", async () => {
  assert.equal(await quiet(["nope"]), 2);
  assert.equal(await quiet(["shoot", "--url", "x"]), 2);
  assert.equal(await quiet(["shoot", "--url", "x", "--out", "y", "--bogus", "z"]), 2);
});

test("知らない action と要素の指し方の無い click は終了コード 2", async () => {
  const dir = tmp("scr-html-");
  fs.writeFileSync(path.join(dir, "index.html"), "<p>x</p>");
  const out = path.join(dir, "o");
  assert.equal(await quiet(["shoot", "--url", dir, "--out", out, "--steps", writeSteps([{ action: "drag" }])]), 2);
  assert.equal(await quiet(["shoot", "--url", dir, "--out", out, "--steps", writeSteps([{ action: "click" }])]), 2);
  assert.equal(await quiet(["shoot", "--url", dir, "--out", out, "--steps", writeSteps([{ action: "shot" }])]), 2);
  assert.equal(await quiet(["shoot", "--url", dir, "--out", out, "--steps", writeSteps({ action: "shot" })]), 2);
});

const ownReadable = findPlaywright({ roots: [OWN_DIR] }) !== null;

test("playwright が無ければ shoot は終了コード 3 で止まる", { skip: ownReadable && "lib/playwright.mjs の位置から playwright が読める" }, async () => {
  const bare = tmp("scr-bare-");
  assert.equal(await quiet(["shoot", "--url", bare, "--out", path.join(bare, "o"), "--repo", bare]), 3);
});

const searchFrom = process.env.SCREEN_CAPTURE_PLAYWRIGHT_REPO ?? process.cwd();
let playwrightReadable = false;
for (const name of ["playwright", "@playwright/test", "playwright-core"]) {
  try {
    createRequire(path.join(searchFrom, "noop.js")).resolve(name);
    playwrightReadable = true;
    break;
  } catch {
    // 次の名前を試す
  }
}

const PAGE = `<!doctype html><body><h1 id="h">前</h1>
<button onclick="document.getElementById('h').textContent='後'">変更</button>
<button onclick="throw new Error('boom')">壊す</button></body>`;

test("ボタンで見出しが変わり、例外が ERROR になる", { skip: !playwrightReadable && "playwright が読めない" }, async () => {
  const dir = tmp("scr-run-");
  const html = path.join(dir, "page.html");
  fs.writeFileSync(html, PAGE);
  const out = path.join(dir, "out");
  const steps = writeSteps([
    { action: "shot", name: "one" },
    { action: "click", role: "button", name: "変更" },
    { action: "shot", name: "two" },
    { action: "click", role: "button", name: "壊す" },
  ]);
  const lines = [];
  const code = await quiet(["shoot", "--url", html, "--out", out, "--steps", steps, "--repo", searchFrom], (l) => lines.push(l));
  assert.equal(code, 1);
  assert.equal(lines.filter((l) => l.startsWith("SHOT\t")).length, 2);
  assert.equal(lines.filter((l) => l.startsWith("ERROR\tpageerror\t")).length, 1);
  assert.ok(lines.includes("SUMMARY\tshots=2\terrors=1"));
  const png = fs.readFileSync(path.join(out, "two.png"));
  assert.equal(png.subarray(1, 4).toString(), "PNG");
  assert.match(fs.readFileSync(path.join(out, "two.aria.yml"), "utf8"), /後/);
  assert.doesNotMatch(fs.readFileSync(path.join(out, "one.aria.yml"), "utf8"), /後/);
});

test("無い要素の click は終了コード 4 で、それまでの SHOT と SUMMARY は出る", { skip: !playwrightReadable && "playwright が読めない" }, async () => {
  const dir = tmp("scr-miss-");
  fs.writeFileSync(path.join(dir, "index.html"), PAGE);
  const steps = writeSteps([
    { action: "shot", name: "a" },
    { action: "click", testid: "nothing" },
  ]);
  const lines = [];
  const code = await quiet(["shoot", "--url", dir, "--out", path.join(dir, "o"), "--steps", steps, "--timeout", "500", "--repo", searchFrom], (l) => lines.push(l));
  assert.equal(code, 4);
  assert.equal(lines.filter((l) => l.startsWith("SHOT\t")).length, 1);
  assert.ok(lines.includes("SUMMARY\tshots=1\terrors=0"));
});
