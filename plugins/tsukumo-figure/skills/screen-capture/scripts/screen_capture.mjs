#!/usr/bin/env node
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { ExitError, loadPlaywright } from "../../../lib/playwright.mjs";
import { serveStatic } from "../../../lib/static_server.mjs";

export { ExitError };

const ACTIONS = ["goto", "click", "fill", "press", "wait", "shot"];
const TARGET_KEYS = ["role", "label", "text", "testid"];
const SETTLE_MS = 100;

function parseArgs(argv, spec) {
  const out = {};
  for (let i = 0; i < argv.length; i += 2) {
    const key = argv[i];
    if (!key.startsWith("--") || !spec.includes(key.slice(2)) || argv[i + 1] === undefined) {
      throw new ExitError(2, `引数の誤り: ${key}`);
    }
    out[key.slice(2)] = argv[i + 1];
  }
  return out;
}

function need(args, names) {
  for (const n of names) if (!args[n]) throw new ExitError(2, `--${n} が要る`);
}

const oneLine = (s) => String(s).replace(/\s+/g, " ").trim();

function targetOf(step) {
  return TARGET_KEYS.filter((k) => step[k] !== undefined);
}

export function validateSteps(steps) {
  if (!Array.isArray(steps)) throw new ExitError(2, "--steps は配列の JSON");
  steps.forEach((step, i) => {
    const at = `steps[${i}]`;
    if (step === null || typeof step !== "object" || Array.isArray(step)) throw new ExitError(2, `${at} はオブジェクト`);
    if (!ACTIONS.includes(step.action)) throw new ExitError(2, `${at}: 知らない action: ${step.action}（${ACTIONS.join("・")}）`);
    const targets = targetOf(step);
    if (targets.length > 1) throw new ExitError(2, `${at}: 要素の指し方は1つだけ（${targets.join("・")}）`);
    switch (step.action) {
      case "goto":
        if (typeof step.url !== "string" || !step.url) throw new ExitError(2, `${at}: goto に url が要る`);
        break;
      case "click":
      case "fill":
        if (targets.length === 0) throw new ExitError(2, `${at}: ${step.action} に role・label・text・testid のどれかが要る`);
        if (step.action === "fill" && typeof step.value !== "string") throw new ExitError(2, `${at}: fill に value が要る`);
        break;
      case "press":
        if (typeof step.key !== "string" || !step.key) throw new ExitError(2, `${at}: press に key が要る`);
        break;
      case "wait":
        if (typeof step.text !== "string" && typeof step.url !== "string") throw new ExitError(2, `${at}: wait に text か url が要る`);
        break;
      case "shot":
        if (typeof step.name !== "string" || !/^[\w.-]+$/.test(step.name)) throw new ExitError(2, `${at}: shot に name が要る（英数字・_・.・-）`);
        break;
    }
  });
  return steps;
}

function locate(page, step) {
  if (step.role !== undefined) return page.getByRole(step.role, step.name === undefined ? {} : { name: step.name });
  if (step.label !== undefined) return page.getByLabel(step.label);
  if (step.text !== undefined) return page.getByText(step.text);
  if (step.testid !== undefined) return page.getByTestId(step.testid);
  return null;
}

function parseViewport(s) {
  const m = /^(\d+)x(\d+)$/.exec(s);
  if (!m) throw new ExitError(2, "--viewport は <幅>x<高さ>");
  return { width: Number(m[1]), height: Number(m[2]) };
}

async function resolveTarget(url) {
  if (/^https?:\/\//.test(url)) return { open: url, server: null };
  const p = path.resolve(url);
  const stat = fs.statSync(p, { throwIfNoEntry: false });
  if (!stat) throw new ExitError(2, `開く先が無い: ${p}`);
  if (stat.isDirectory()) {
    const server = await serveStatic(p);
    return { open: `${server.url}/`, server };
  }
  const server = await serveStatic(path.dirname(p));
  return { open: `${server.url}/${encodeURIComponent(path.basename(p))}`, server };
}

export async function shoot({ url, out, viewport = "1280x720", steps, repo = process.cwd(), timeout = 10000 }, log, logErr = console.error) {
  const size = parseViewport(viewport);
  const plan = steps ? validateSteps(steps) : [{ action: "shot", name: "initial" }];
  const { chromium, install } = loadPlaywright(path.resolve(repo));
  const target = await resolveTarget(url);
  const errors = [];
  let shots = 0;
  let code = 0;
  let browser;
  try {
    try {
      browser = await chromium.launch();
    } catch (e) {
      throw new ExitError(3, `chromium を起こせない: ${String(e.message).split("\n")[0]}。導入は人がやる: ${install}`);
    }
    const context = await browser.newContext({ viewport: size, reducedMotion: "reduce" });
    context.setDefaultTimeout(timeout);
    const page = await context.newPage();
    page.on("pageerror", (e) => errors.push(["pageerror", oneLine(e?.message ?? e)]));
    page.on("console", (m) => {
      if (m.type() === "error") errors.push(["console", oneLine(m.text())]);
    });
    page.on("requestfailed", (r) => errors.push(["requestfailed", oneLine(`${r.method()} ${r.url()} ${r.failure()?.errorText ?? ""}`)]));
    page.on("response", (r) => {
      if (r.status() >= 500) errors.push(["http5xx", oneLine(`${r.status()} ${r.url()}`)]);
    });
    fs.mkdirSync(out, { recursive: true });
    try {
      await page.goto(target.open, { waitUntil: "load" });
    } catch (e) {
      throw new ExitError(3, `URL に届かない: ${target.open}（${String(e.message).split("\n")[0]}）。起動は人か呼ぶ側がやる`);
    }
    for (const [i, step] of plan.entries()) {
      try {
        const loc = locate(page, step);
        switch (step.action) {
          case "goto":
            await page.goto(new URL(step.url, page.url()).href, { waitUntil: "load" });
            break;
          case "click":
            await loc.click();
            break;
          case "fill":
            await loc.fill(step.value);
            break;
          case "press":
            await (loc ?? page.locator("body")).press(step.key);
            break;
          case "wait":
            if (typeof step.url === "string") await page.waitForURL(step.url);
            else await page.getByText(step.text).first().waitFor();
            break;
          case "shot": {
            await page.evaluate(() => document.fonts.ready);
            await page.waitForTimeout(SETTLE_MS);
            const png = path.join(out, `${step.name}.png`);
            const aria = path.join(out, `${step.name}.aria.yml`);
            await page.screenshot({ path: png, fullPage: true, animations: "disabled" });
            fs.writeFileSync(aria, `${await page.locator("body").ariaSnapshot()}\n`);
            shots += 1;
            log(`SHOT\t${step.name}\t${png}\t${aria}`);
            break;
          }
        }
      } catch (e) {
        logErr(`steps[${i}] (${step.action}) で止まった: ${String(e.message).split("\n")[0]}`);
        code = 4;
        break;
      }
    }
    await page.waitForTimeout(SETTLE_MS);
    await context.close();
  } finally {
    await browser?.close();
    target.server?.close();
  }
  for (const [kind, text] of errors) log(`ERROR\t${kind}\t${text}`);
  log(`SUMMARY\tshots=${shots}\terrors=${errors.length}`);
  if (code === 0 && errors.length > 0) code = 1;
  return code;
}

async function cmdShoot(argv, log) {
  const args = parseArgs(argv, ["url", "out", "viewport", "steps", "repo", "timeout"]);
  need(args, ["url", "out"]);
  let steps;
  if (args.steps) {
    let raw;
    try {
      raw = fs.readFileSync(args.steps, "utf8");
    } catch {
      throw new ExitError(2, `--steps を読めない: ${args.steps}`);
    }
    try {
      steps = JSON.parse(raw);
    } catch {
      throw new ExitError(2, `--steps が JSON でない: ${args.steps}`);
    }
    validateSteps(steps);
  }
  const timeout = args.timeout === undefined ? 10000 : Number(args.timeout);
  if (!Number.isFinite(timeout) || timeout <= 0) throw new ExitError(2, "--timeout は正の数（ミリ秒）");
  return shoot({ url: args.url, out: path.resolve(args.out), viewport: args.viewport, steps, repo: args.repo, timeout }, log);
}

export async function main(argv, log = console.log) {
  const [cmd, ...rest] = argv;
  try {
    if (cmd === "shoot") return await cmdShoot(rest, log);
    throw new ExitError(2, "使い方: screen_capture.mjs shoot --url <URL|HTML|ディレクトリ> --out <ディレクトリ> [--viewport WxH] [--steps JSON] [--repo 根] [--timeout ms]");
  } catch (e) {
    if (e instanceof ExitError) {
      console.error(e.message);
      return e.code;
    }
    throw e;
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(fs.realpathSync(process.argv[1])).href) {
  process.exitCode = await main(process.argv.slice(2));
}
