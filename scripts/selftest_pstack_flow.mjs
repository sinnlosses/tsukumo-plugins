// workflows/pstack-flow.js の自己テスト。agent()・phase() を偽物に替えて本体を走らせ、フェーズの並び・プレイブック・検証の輪・止まり方を確かめる。
// 使い方: node scripts/selftest_pstack_flow.mjs
import { readFileSync } from "node:fs"
import { dirname, join } from "node:path"
import { fileURLToPath } from "node:url"

const here = dirname(fileURLToPath(import.meta.url))
const source = readFileSync(join(here, "..", "workflows", "pstack-flow.js"), "utf8").replace(
  /^export const meta =/m,
  "const meta =",
)
const AsyncFunction = Object.getPrototypeOf(async () => {}).constructor
const body = new AsyncFunction("args", "agent", "phase", "log", source)

const PHASES = [
  { id: "architect", name: "設計" },
  { id: "impl-1", name: "フェーズ1" },
  { id: "impl-2", name: "フェーズ2" },
  { id: "verify", name: "検証" },
  { id: "ship", name: "マージ" },
]
const ROOT = "/opt/pstack"
const ARCH_OK = { stopped: false, summary: "形を決めた" }
const IMPL_OK = {
  changedFiles: ["a"],
  verifyCommand: "tw verify",
  verifyResult: "VERIFIED",
  verifyPassed: true,
  stepLines: ["STEPPED\tT-1\t1/2\tabc"],
  unverifiedCriteria: [],
  stopped: false,
}
const verdict = (v, notes = []) => ({ verdict: v, reason: `${v} のわけ`, notes, checked: ["1: 確かめた"] })

// answer(label, call) が返す値を agent() の戻り値にする。呼びは calls に登録する
const run = async (args, answer) => {
  const calls = []
  const phases = []
  const agent = async (prompt, opts) => {
    calls.push({ prompt, ...opts })
    return answer(opts.label, calls.length)
  }
  const out = await body(args, agent, (title) => phases.push(title), () => {})
  return { out, calls, phases }
}

const base = (extra = {}) => ({ taskId: "T-1", phaseIds: PHASES, pstackRoot: ROOT, ...extra })
const byLabel = (table) => (label) => {
  const queue = table[label.replace(/ \d+$/, "")]
  if (!Array.isArray(queue)) {
    throw new Error(`想定外の label: ${label}`)
  }
  return queue.length > 1 ? queue.shift() : queue[0]
}

let failed = 0
const check = (name, ok, detail = "") => {
  if (ok) {
    console.log(`ok   ${name}`)
  } else {
    failed += 1
    console.log(`FAIL ${name} ${detail}`)
  }
}
const eq = (a, b) => JSON.stringify(a) === JSON.stringify(b)

{
  const { out, calls, phases } = await run(base(), byLabel({ 設計: [ARCH_OK], 実装: [IMPL_OK], 検証: [verdict("PASS")] }))
  check("フェーズの並びは 設計 → 実装 → 検証", eq(calls.map((c) => c.label), ["設計", "実装", "検証 1"]), JSON.stringify(calls.map((c) => c.label)))
  check("phase() の題は phaseIds の id", eq(phases, ["architect", "impl-1", "verify"]), JSON.stringify(phases))
  check(
    "agent はすべて poteto-agent の opus xhigh",
    calls.every((c) => c.agentType === "pstack:poteto-agent" && c.model === "opus" && c.effort === "xhigh"),
  )
  check(
    "依頼文の1行目は worker.md を読ませる行",
    calls.every((c) => c.prompt.split("\n")[0] === `Read ${ROOT}/skills/poteto-mode/worker.md before anything else.`),
  )
  check("依頼文の基準で入れ子の agent を禁じる", calls.every((c) => c.prompt.includes("Agent ツールで別の agent を起動しない")))
  check("通れば stopped: false と PASS", out.stopped === false && out.verify.verdict === "PASS" && out.verify.rounds === 1)
}

for (const [kind, want] of [
  ["bug", "bug-fix.md"],
  ["feature", "feature.md"],
  ["refactor", "refactoring.md"],
  ["docs", "feature.md"],
  [undefined, "feature.md"],
  ["unknown", "feature.md"],
]) {
  const { out, calls } = await run(base({ kind }), byLabel({ 設計: [ARCH_OK], 実装: [IMPL_OK], 検証: [verdict("PASS")] }))
  check(
    `種類 ${kind} のプレイブックは ${want}`,
    out.playbook === want && calls.every((c) => c.prompt.includes(`${ROOT}/skills/poteto-mode/playbooks/${want}`)),
  )
}
{
  const { calls } = await run(base({ kind: "docs" }), byLabel({ 設計: [ARCH_OK], 実装: [IMPL_OK], 検証: [verdict("PASS")] }))
  check("docs は technical-writing を読ませる", calls.every((c) => c.prompt.includes("skills/technical-writing/SKILL.md")))
}

{
  const { out, calls } = await run(
    base(),
    byLabel({ 設計: [ARCH_OK], 実装: [IMPL_OK], 検証: [verdict("FAIL")], 直し: [IMPL_OK] }),
  )
  check(
    "FAIL の輪: 検証 → 直し → 検証 → 直し → 検証 で止まる",
    eq(calls.map((c) => c.label), ["設計", "実装", "検証 1", "直し 1", "検証 2", "直し 2", "検証 3"]),
    JSON.stringify(calls.map((c) => c.label)),
  )
  const fixes = calls.filter((c) => c.label.startsWith("直し"))
  check("1回目の直しは opus xhigh", fixes[0].model === "opus" && fixes[0].effort === "xhigh")
  check("2回目の直しは fable high", fixes[1].model === "fable" && fixes[1].effort === "high")
  check(
    "直しに元の依頼・検証役の理由・前の報告を渡す",
    fixes.every((c) => c.prompt.includes("## 元の依頼") && c.prompt.includes("FAIL のわけ") && c.prompt.includes("## 前の報告")),
  )
  check("3回目の FAIL で stopped: true, phase: verify", out.stopped === true && out.phase === "verify" && typeof out.reason === "string")
}

{
  const { out, calls } = await run(
    base(),
    byLabel({ 設計: [ARCH_OK], 実装: [IMPL_OK], 検証: [verdict("FAIL"), verdict("PASS+NOTES", ["補足事項1"])], 直し: [IMPL_OK] }),
  )
  check("FAIL のあと直しが通れば新しい検証役", eq(calls.map((c) => c.label), ["設計", "実装", "検証 1", "直し 1", "検証 2"]))
  check("PASS+NOTES の補足事項を戻り値に写す", out.stopped === false && out.verify.verdict === "PASS+NOTES" && eq(out.verify.notes, ["補足事項1"]))
}

for (const pstackRoot of [undefined, "", "  "]) {
  const { out, calls } = await run(base({ pstackRoot }), () => {
    throw new Error("agent を起こした")
  })
  check(
    `pstackRoot が ${JSON.stringify(pstackRoot)} なら agent を起こさず architect で止まる`,
    calls.length === 0 && out.stopped === true && out.phase === "architect" && typeof out.reason === "string",
  )
}

{
  const { out, calls } = await run(base({ from: "verify" }), byLabel({ 検証: [verdict("PASS")] }))
  check("from: verify は検証から再開", eq(calls.map((c) => c.label), ["検証 1"]) && out.stopped === false)
  const again = await run(base({ from: "implement" }), byLabel({ 実装: [IMPL_OK], 検証: [verdict("PASS")] }))
  check("from: implement は実装から再開", eq(again.calls.map((c) => c.label), ["実装", "検証 1"]))
}

{
  const { calls } = await run(
    base(),
    byLabel({ 設計: [null, null, ARCH_OK], 実装: [IMPL_OK], 検証: [verdict("PASS")] }),
  )
  const arch = calls.filter((c) => c.label === "設計")
  check(
    "opus が2回 null なら fable で起こし直す",
    eq(arch.map((c) => c.model), ["opus", "opus", "fable"]) && arch[2].effort === "high",
  )
}

{
  const { out } = await run(base(), byLabel({ 設計: [{ stopped: true, reason: "フェーズの数が合わない", summary: "" }] }))
  check("設計が止めたら phase: architect", out.stopped === true && out.phase === "architect")
  const short = await run(base(), byLabel({ 設計: [ARCH_OK], 実装: [{ ...IMPL_OK, stepLines: [] }] }))
  check("STEPPED が足りなければ phase: implement", short.out.stopped === true && short.out.phase === "implement")
}

if (failed > 0) {
  console.log(`${failed} 件が落ちた`)
  process.exit(1)
}
console.log("pstack-flow の自己テスト: すべて通った")
