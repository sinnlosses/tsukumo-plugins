export const meta = {
  name: "pstack-flow",
  description: "flow=pstack で着手したタスク1件を、pstack の poteto-agent で 設計 → 実装 → 検証 のフェーズで進める（マージは呼んだ側が tw finish で行う）",
  whenToUse: "着手の流れ（CLAIMED の flow=）が pstack で、tw claim が CLAIMED を返したタスク1件を進めるとき（計画の判定と書き直し、pstack の配置先の解決は呼ぶ側が済ませてから）",
  phases: [
    { title: "Architect", detail: "poteto-agent がプレイブックの筋を辿り、architect で形を2つ描いて1つ選び、tw relay <ID> 設計 に書く。フェーズの数と並びは変えない" },
    { title: "Implement", detail: "poteto-agent 1体が ## やること のフェーズを順に実装し、フェーズごとに tw step と phase_result を打つ" },
    { title: "Verify", detail: "書き手と別の poteto-agent が完了条件を実物の面で確かめ PASS・PASS+NOTES・FAIL を返す。FAIL なら新しい agent の直しと新しい検証役を2回まで回す" },
  ],
}

// args: { taskId, phaseIds, pstackRoot, kind?, from? }
//   taskId      着手したタスクの ID（GH-123 など）
//   phaseIds    tw plan-phases の JSON の phases（flow=pstack の並び: architect・impl-<n>・verify・ship）。phase() の題と agent() の phase は、この id からだけ作る
//   pstackRoot  pstack の配置先の絶対パス（メインが installed_plugins.json の installPath から解く）。無い・空なら agent を起こさずに止める
//   kind        tw show の種類（bug・feature・refactor・docs）。プレイブックを決める。省くと feature.md
//   from        呼び直すときに始めるフェーズ（architect・implement・verify。ほかの値なら先頭から）
// 戻り値: { stopped: false, playbook, architect?, implement?, verify, fixes } か { stopped: true, phase, reason, ... }
//   verify は { rounds, verdict, notes, reports }。notes は PASS+NOTES の注（直さずに写す）

const STEPS = ["architect", "implement", "verify"]
const FIX_LIMIT = 2
const VERDICTS = ["PASS", "PASS+NOTES", "FAIL"]
const OPUS = { model: "opus", effort: "xhigh" }
const FABLE = { model: "fable", effort: "high" }
const AGENT_TYPE = "pstack:poteto-agent"
const PLAYBOOK_BY_KIND = { bug: "bug-fix.md", feature: "feature.md", refactor: "refactoring.md", docs: "feature.md" }

const ARCHITECT = {
  type: "object",
  properties: {
    stopped: { type: "boolean" },
    reason: { type: "string" },
    summary: { type: "string" },
  },
  required: ["stopped", "summary"],
}

const IMPLEMENT = {
  type: "object",
  properties: {
    changedFiles: { type: "array", items: { type: "string" } },
    verifyCommand: { type: "string" },
    verifyResult: { type: "string" },
    verifyPassed: { type: "boolean" },
    stepLines: { type: "array", items: { type: "string" } },
    unverifiedCriteria: { type: "array", items: { type: "integer" } },
    images: { type: "array", items: { type: "string" } },
    stopped: { type: "boolean" },
    reason: { type: "string" },
  },
  required: ["changedFiles", "verifyCommand", "verifyResult", "verifyPassed", "stepLines", "unverifiedCriteria", "stopped"],
}

const VERIFY = {
  type: "object",
  properties: {
    verdict: { type: "string", enum: VERDICTS },
    reason: { type: "string" },
    notes: { type: "array", items: { type: "string" } },
    checked: { type: "array", items: { type: "string" } },
  },
  required: ["verdict", "reason", "notes", "checked"],
}

if (!args || typeof args.taskId !== "string") {
  throw new Error("args に taskId（文字列）が要る")
}
const taskId = args.taskId
const pstackRoot = typeof args.pstackRoot === "string" ? args.pstackRoot.trim().replace(/\/+$/, "") : ""
if (pstackRoot === "") {
  return {
    stopped: true,
    phase: "architect",
    reason:
      "args.pstackRoot が無い（pstack の配置先が解けていない）。agent は起動していない。" +
      "installed_plugins.json の pstack@cursor-plugins を確認して pstack を入れ直すか、tw config の flow を script に戻す",
  }
}

const phaseIds = (Array.isArray(args.phaseIds) ? args.phaseIds : [])
  .flat()
  .map((p) => (typeof p === "string" ? p : p?.id))
  .filter((id) => typeof id === "string" && id !== "")
const implIds = phaseIds.filter((id) => id.startsWith("impl-"))
const implCount = implIds.length
const startAt = STEPS.includes(args.from) ? STEPS.indexOf(args.from) : 0
const runs = (step) => STEPS.indexOf(step) >= startAt

const titleOf = (step, match) => {
  const id = phaseIds.find(match)
  if (id === undefined) {
    throw new Error(`args.phaseIds に ${step} のフェーズの id が無い（flow=pstack の tw plan-phases の phases をそのまま渡す）`)
  }
  return id
}
if (runs("implement") && implCount === 0) {
  throw new Error(
    "args.phaseIds に impl- のフェーズの id が無い（実装の範囲が未確定）。起動の前に、メインが tw plan-check で計画を確かめ、" +
      "古ければ書き直して、tw plan-phases の phases を渡す",
  )
}
const architectTitle = runs("architect") ? titleOf("architect", (id) => id === "architect") : ""
const implementTitle = runs("implement") ? implIds[0] : ""
const verifyTitle = titleOf("verify", (id) => id === "verify")

const kind = typeof args.kind === "string" ? args.kind : ""
const playbook = Object.hasOwn(PLAYBOOK_BY_KIND, kind) ? PLAYBOOK_BY_KIND[kind] : "feature.md"
const modeDir = `${pstackRoot}/skills/poteto-mode`

// 依頼文の頭。1行目は worker.md を読ませる行（pstack の Non-negotiables）
const kickoff = (role) =>
  [
    `Read ${modeDir}/worker.md before anything else.`,
    `続けて ${modeDir}/SKILL.md、プレイブック ${modeDir}/playbooks/${playbook}、Claude Code への読み替え ${pstackRoot}/docs/harness/claude-code.md を読む。`,
    kind === "docs" ? `文書のタスクなので ${pstackRoot}/skills/technical-writing/SKILL.md も読む。` : "",
    `タスク ${taskId} の${role}。タスクの目的は \`tw show ${taskId}\` の ## 目的・背景 にある。`,
  ]
    .filter((line) => line !== "")
    .join("\n")

// tsukumo の口。worker.md の「依頼文の基準が全て」に載せるため、基準として書く
const BAR_COMMON = [
  "## 基準",
  `- タスク ${taskId} は着手が登録されている。作業ツリーは今の cwd。ファイルの書き換えは Edit・Write で行い、シェルで書かない。コミットしない（マージはメインの tw finish がする）。`,
  "- Agent ツールで別の agent を起動しない（入れ子の agent は起動しない。調査も自分の Read・Grep・Bash で行う）。",
  "- tsukumo の phase_result がツール一覧に無いときは ToolSearch で select:mcp__tsukumo__phase_result を引いてから呼ぶ。返そうとして phase_result の関門に残りのフェーズの申告を求めて拒否されても、自分のフェーズの phase_result 以外は呼ばず、同じ返却を返し直す。",
  "- フェーズの区切りと長いコマンドの前に、SendMessage({ to: \"main\" }) で `状況 | 何をした・何が分かった` の1行を送信する。",
  "- `vendor/tsukumo-plugins` は読み込み元なので、`git submodule update`・`git checkout` などで動かさない。",
  `- 判断の記録は \`tw relay ${taskId} 判断\` の最後の版を読み、列 ts・phase・decision・why・evidence・result の TSV に行を追加して、全体を \`tw relay ${taskId} 判断 --body-file -\` の標準入力へ書き戻す。会話の文面は写さない。`,
  "- 完了したら StructuredOutput で schema の形を返す。",
]

const ARCHITECT_BAR = [
  "- プレイブックの「筋を辿る」と `architect` を行い、データの形を2つ描いて1つ選択する。" +
    `決定した形（データの形・候補2つと選択したわけ・Feature なら throughput checkpoint の4項目）を \`tw relay ${taskId} 設計 --body-file -\` の標準入力へ書く。`,
  `- \`## やること\` はフェーズの中身を詰めるために \`tw edit ${taskId} --section 'やること' --body-file -\` で修正してよいが、フェーズ（\`### <n>.\`）の数と並びは変更しない。`,
  "  変更しないと形が成立しないと判明したら、修正せずに stopped を true、reason にわけを入れて返す。",
  "- 作業ツリーのファイルは書き換えない。",
  '- 返す前に phase_result を { step: "architect", outcome: "finished", summary: <決定した形を1〜2文> } で1回呼ぶ（停止するなら outcome: "stopped" と reason）。',
]

const implementBar = () => [
  `- \`tw show ${taskId}\` の ## やること のフェーズ 1 から ${implCount} までを番号の順に1フェーズずつ実装する。先に \`tw relay ${taskId} 設計\` の形を読む。`,
  `- 最後のフェーズより前のフェーズを完了するたびに \`tw step ${taskId} <フェーズの番号>\` を実行し、\`STEPPED\` の行が出るまで次のフェーズへ進まない。出た行は stepLines に1フェーズ1行で入れる（行数は ${implCount - 1}）。`,
  `- フェーズの番号とフェーズの id の対応は ${implIds.map((id, i) => `フェーズ ${i + 1} は ${id}`).join("、")}。` +
    'フェーズごとに phase_result を { step: <フェーズの id>, outcome: "finished", summary: <1〜2文> } で呼ぶ（飛ばすなら outcome: "skipped"、停止するなら outcome: "stopped" と reason）。',
  `- コメントは ${pstackRoot}/skills/no-comments/SKILL.md に従う。`,
  kind === "bug"
    ? `- 修正の前に失敗する再現のテストを書いて失敗することを確認し、失敗した出力と修正のあとに成功した出力を \`tw relay ${taskId} 実装 --body-file -\` の標準入力へ写す（再現はコミットにしない）。`
    : "",
  "- 最後のフェーズのあと `tw verify` を実行し、実行したコマンド・結果の要点・成功したか（verifyPassed）を返す。",
  "- `## 完了条件` のうち、実行したコマンドの出力か撮影したスクリーンショットで確認していない行の番号を unverifiedCriteria に入れる。画面を撮影したら画像の絶対パスを images に入れる。",
  "- 判断が想定より要ると判明したら押し切らず、stopped を true、reason に理由を入れて返す。",
]

// 同じ依頼で opus が2回落ちた（null を返した）ときだけ fable で起こす
const callPoteto = async (prompt, opts) => {
  for (const tier of [OPUS, OPUS, FABLE]) {
    const out = await agent(prompt, { agentType: AGENT_TYPE, ...opts, ...tier })
    if (out !== null) {
      return out
    }
  }
  return null
}

const result = { stopped: false, playbook }

const runArchitect = async () => {
  phase(architectTitle)
  const out = await callPoteto([kickoff("設計のフェーズ"), ...BAR_COMMON, ...ARCHITECT_BAR].join("\n"), {
    schema: ARCHITECT,
    label: "設計",
    phase: architectTitle,
  })
  if (out === null) {
    return { stopped: true, phase: "architect", reason: "設計の agent が null を返した" }
  }
  result.architect = out
  if (out.stopped) {
    return { stopped: true, phase: "architect", reason: out.reason ?? "設計の agent が停止した", architect: out }
  }
  return null
}

const implementRequest = () =>
  [kickoff("実装のフェーズ"), ...BAR_COMMON, ...implementBar()].filter((line) => line !== "").join("\n")

const runImplement = async () => {
  phase(implementTitle)
  const out = await callPoteto(implementRequest(), { schema: IMPLEMENT, label: "実装", phase: implementTitle })
  if (out === null) {
    return { stopped: true, phase: "implement", reason: "実装の agent が null を返した" }
  }
  result.implement = out
  if (out.stopped) {
    return { stopped: true, phase: "implement", reason: out.reason ?? "実装の agent が停止した", implement: out }
  }
  if (!out.verifyPassed) {
    return { stopped: true, phase: "implement", reason: "tw verify が成功していない", implement: out }
  }
  const stepped = out.stepLines.filter((line) => line.startsWith("STEPPED")).length
  if (stepped < implCount - 1) {
    return {
      stopped: true,
      phase: "implement",
      reason: `tw step の STEPPED が ${stepped} 行しかない（${implCount - 1} 行が要る）。途中のフェーズの記録が欠けている`,
      implement: out,
    }
  }
  return null
}

const verifyRequest = (round) =>
  [
    kickoff(`検証のフェーズ（${round} 人目の検証役。実装も直しもしていない）`),
    ...BAR_COMMON,
    "- 書き手と別の検証役として、`## 完了条件` を基準に、変更したものを使用する人と同じ面で確認する（画面は tsukumo の capture-view で撮影する、CLI は対象の振る舞いを確かめる範囲で実行する、文書は本文を読む）。",
    "- 検証コマンド（check の全段）は打たない。検証済みかは `tw verify-check` の結果（`VERIFIED_SAME` なら実装役が検証済みの木のまま）で受け取り、`tw verify` で打ち直さない。",
    `- 判定の前に \`tw relay ${taskId} 判断\`・\`tw relay ${taskId} 設計\`・\`tw relay ${taskId} 実装\` を読む。作業ツリーのファイルは書き換えない。`,
    "- verdict は PASS・PASS+NOTES・FAIL のどれか。FAIL は完了条件を満たさない行か、使用する人が遭遇する不具合があるときだけ。reason に根拠、notes に注、checked に確認した行ごとの1行を入れる。",
    '- verdict が PASS か PASS+NOTES なら、返す前に phase_result を { step: "verify", outcome: "finished", summary: <判定と根拠を1〜2文> } で1回呼ぶ。FAIL なら phase_result を呼ばない。',
  ].join("\n")

const fixRequest = (fixNo, judged, previous) =>
  [
    kickoff(`検証の FAIL の直し（${fixNo} 回目。前の実装・直しとは別の新しい agent）`),
    ...BAR_COMMON,
    "- 下の「元の依頼」の目的を、検証役の理由が挙げた点を修正して満たす。理由が挙げていない点は広げない。",
    "- 修正したら `tw verify` を実行し、成功させてから返す。実行したコマンド・結果の要点・成功したか（verifyPassed）を返す。stepLines は空配列でよい。",
    "- phase_result も `tw step` も実行しない（検証のフェーズの申告は合格と判定した検証役がする）。元の依頼のうち phase_result・`tw step` の行はこの直しには当てない。",
    "",
    "## 検証役の理由",
    `verdict: ${judged.verdict}`,
    `reason: ${judged.reason}`,
    `notes: ${JSON.stringify(judged.notes)}`,
    `checked: ${JSON.stringify(judged.checked)}`,
    "",
    "## 前の報告",
    previous ? JSON.stringify(previous) : "（この呼び直しでは前の報告が無い。`tw relay " + taskId + " 実装` を読む）",
    "",
    "## 元の依頼",
    implementRequest(),
  ].join("\n")

const runVerify = async () => {
  phase(verifyTitle)
  const verdicts = []
  const fixes = []
  let round = 0
  while (true) {
    round += 1
    const judged = await callPoteto(verifyRequest(round), { schema: VERIFY, label: `検証 ${round}`, phase: verifyTitle })
    if (judged === null) {
      return { stopped: true, phase: "verify", reason: `検証役（${round} 人目）が null を返した` }
    }
    verdicts.push(judged)
    if (judged.verdict !== "FAIL") {
      result.verify = { rounds: round, verdict: judged.verdict, notes: judged.notes, reports: verdicts }
      result.fixes = fixes
      return null
    }
    if (fixes.length >= FIX_LIMIT) {
      return {
        stopped: true,
        phase: "verify",
        reason: `検証役の FAIL が ${round} 回目（直しは上限 ${FIX_LIMIT} 回）: ${judged.reason}`,
        verify: verdicts,
        fixes,
      }
    }
    // 直しは毎回新しい agent。2回目の直しは、同じ依頼で opus（実装と1回目の直し）が2回落ちたあとなので fable
    const fixNo = fixes.length + 1
    const tier = fixNo >= FIX_LIMIT ? FABLE : OPUS
    const previous = fixes[fixes.length - 1] ?? result.implement
    const fix = await agent(fixRequest(fixNo, judged, previous), {
      agentType: AGENT_TYPE,
      schema: IMPLEMENT,
      label: `直し ${fixNo}`,
      phase: verifyTitle,
      ...tier,
    })
    if (fix === null) {
      return { stopped: true, phase: "verify", reason: `直しの agent（${fixNo} 回目）が null を返した`, verify: verdicts, fixes }
    }
    fixes.push(fix)
    if (fix.stopped || !fix.verifyPassed) {
      return {
        stopped: true,
        phase: "verify",
        reason: fix.reason ?? `直し（${fixNo} 回目）のあとの tw verify が成功していない`,
        verify: verdicts,
        fixes,
      }
    }
  }
}

const RUNNERS = { architect: runArchitect, implement: runImplement, verify: runVerify }
for (const step of STEPS.filter(runs)) {
  const stop = await RUNNERS[step]()
  if (stop !== null) {
    return stop
  }
}

return result
