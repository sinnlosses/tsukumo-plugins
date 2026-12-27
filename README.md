# tsukumo-plugins

タスクをフェーズに分けて委譲し、レビューしてマージするワークフローの Claude Code プラグイン `tsukumo-workflow` と、
それを配るマーケットプレイス `tsukumo-plugins`。

タスクは Beads（`bd`）に置き、`/plan-tasks` で指示をタスクにし、`/next-task` で
1件ずつ difficulty に応じたモデルのサブエージェントへ委譲して、レビューしてから主ブランチへ送る。手順はコマンド `tw`
が持ち、スキルは「どのサブコマンドをいつ打つか」だけを書く（正典は `skills/task-model/WORKFLOW.md`、サブコマンドの表は `skills/task-model/tw-reference.md`）。

tsukumo のワークフローの契約に型の合う1つの例だが、tsukumo がいなくても素の Claude Code で動く。

## マーケットプレイスから入れる（主な入れ方）

```
/plugin marketplace add sinnlosses/tsukumo-plugins
/plugin install tsukumo-workflow@tsukumo-plugins
```

スキルは `tsukumo-workflow:<name>`、エージェント定義は `tsukumo-workflow:implementer`・
`tsukumo-workflow:acceptor`・`tsukumo-workflow:retrospector`・`tsukumo-workflow:step-runner` の名前で入る。`bin/tw` はプラグインが有効なあいだ Bash の PATH に入る。
hook は `hooks/hooks.json` だけが掛け、エージェント定義の frontmatter に `hooks` は置かない。
hook の掛かり方は `skills/task-model/tw-reference.md`「hook の関門」節。

入れ方はこの1つだけにする。スキルを `~/.claude/skills/` へ、エージェント定義を `~/.claude/agents/` へリンクで置くと、
同じスキルが二重に見え、`hooks/hooks.json` が読まれないぶん `ask-guard`・`lap-hook`・`added-line-hook`・主のセッションの `bd` 書き込みの拒否・レビュー役の拒否が掛からない。

### このリポジトリの作業ツリーで直しながら使う

公開リポジトリではなく、手元の作業ツリーのパスでマーケットプレイスを足す。

```
/plugin marketplace add /絶対パス/tsukumo-plugins
/plugin install tsukumo-workflow@tsukumo-plugins
```

ローカルパスで足したマーケットプレイスの plugin は、キャッシュへコピーされず作業ツリーから直に読まれる。
直したものは次のセッションの開始か `/reload-plugins` で効き、版を上げる必要は無い（自動更新の設定とも関係しない）。
公開リポジトリから入れたときは、第三者のマーケットプレイスの自動更新は既定でオフなので、
`/plugin` の Marketplaces タブで自動更新を有効にするか `claude plugin update tsukumo-workflow@tsukumo-plugins` を打つ。

### 端末で `tw` を打つ

`bin/tw` が PATH に入るのは Claude Code の Bash ツールの中だけで、人が端末で打つ `tw` には届かない。
端末でも打つなら、`bin/tw` を呼ぶ 2 行を `~/.local/bin/tw` に置いて実行権を付ける。
`bin/tw` は自分の場所から根を引くので、シンボリックリンクでは動かない。

```sh
#!/bin/sh
exec /絶対パス/tsukumo-plugins/bin/tw "$@"
```

### リンクで入れていた環境の切り替え

人がやる（グローバルな設定の書き換えにあたる）。

1. `~/.claude/skills/` と `~/.claude/agents/` の、このリポジトリを指すリンクを外す（`ls -l` で指す先を見て、`tsukumo-plugins` を指すものだけ）
2. `~/.local/bin/tw` の、このリポジトリを指すリンクを外し、上の 2 行に置き換える
3. 上の 2 コマンドで plugin を入れ、`claude plugin list` に `tsukumo-workflow` が出ることと、`/reload-plugins` のあとにスキルが `tsukumo-workflow:<name>` で並ぶことを確かめる

Claude Code 以外の環境（Codex など）へスキルを置く入口は、このリポジトリでは持たない。

開発中は `claude --plugin-dir .` でも読ませられ（その 1 セッションだけ）、`claude plugin validate .` で検査する。

## 並行のレーンの hook（`tw lane-hook`）

`tw claim --lane` で作ったタスクごとの作業ツリー（レーン）へ、ワークフロースクリプトの実行の agent を結び付ける hook。隔離（`isolation: 'worktree'`）の作成を引き受けるので、plugin の `hooks/hooks.json` には入れず、並行を有効にするプロジェクトの `.claude/settings.json` に登録する。

```json
{
  "hooks": {
    "WorktreeCreate": [{ "hooks": [{ "type": "command", "command": "/path/to/tsukumo-plugins/bin/tw-hook lane-hook" }] }],
    "SubagentStop": [{ "hooks": [{ "type": "command", "command": "/path/to/tsukumo-plugins/bin/tw-hook lane-hook" }] }]
  }
}
```

結び付けに失敗すると agent の起動が失敗する。結び付かない隔離は `<リポジトリ>/.claude/worktrees/<name>` に作られるので、そのプロジェクトの `.gitignore` に `.claude/worktrees/` を足す（無いと起点の作業ツリーが dirty に見える）。

## ワークフロースクリプト `workflows/task-flow.js`

着手が登録されたタスク1件を、実装 → レビューのフェーズ（`steps` に `retrospect` があれば振り返りも）で進める Claude Code の dynamic workflows のワークフロースクリプト。
マージ（`tw finish`）はワークフロースクリプトのフェーズにせず、完了の通知を受けた呼び出し側が打つ。
`agent()` の `agentType` は、実装・直しが `tsukumo-workflow:implementer`、レビューが `tsukumo-workflow:acceptor`、
振り返りが `tsukumo-workflow:retrospector`、並びの独自のフェーズ（`workflow-step` の印のあるスキル）がフェーズごとに1体の `tsukumo-workflow:step-runner`（model はメインと同じ）。`tw lap-hook` が agent の起動・停止から `delegate`・`review`・`retro` の `lap` を書く（`retro` は起動で `start`、`retrospector` の停止で `end`）。
レビューの準備（`tw accept`・`tw brief acceptor`）と締め（`tw accept --after-review`）は agent を起こさず、`acceptor` の起動・停止で `tw accept-hook` が打つ。

- 呼ぶ側: `/next-task` は着手のあとにこのワークフロースクリプトを呼び、完了の通知を受けてマージする（手順は `skills/next-task/script-flow.md`、マージは `skills/next-task/ship.md`）。
  切り戻しは git の revert で行う
- 依頼文の型と決まり: `tw brief` は `workflow-briefs/<役>-request.md` から依頼文を出し、実装・レビューの agent が `workflow-briefs/` の決まりを読む
- 呼び方（`Workflow` はメインのセッションから呼ぶ。委譲先には道具が無い）: 名前 `tsukumo-workflow:task-flow` か、`scriptPath` にこのファイルの絶対パスを渡す。
  名前での呼び出しは接頭辞つきの `tsukumo-workflow:task-flow` で通ることを確かめた。`task-flow` だけでは読めない（not found）。
  plugin を入れ直したあとの読み込みは次のセッションの開始か `/reload-plugins` で効く
- `args`: `taskId`（着手したタスクの ID）・`phaseIds`（`tw plan-phases` の JSON の `phases`。`phase()` の題と `agent()` の `phase` はこの id からだけ作り、直書きは `scripts/check_repo.py` が禁じる）が要る。
  任意で `steps`（走らせるフェーズの並びで、この順に走らせる。既定は `["implement", "accept"]`。ほかの値は独自のフェーズのスキルの全名で、`phaseIds` に同じ id が要る。独自のフェーズが `stopped` を返すと並びを止める）・`model`（実装と直しの model）・`from`（呼び直すときに始めるフェーズ。`steps` の値）・`isolated`（`true` のとき全部の `agent()` に `isolation: 'worktree'` を渡す。省略・`true` 以外は渡さない）
- 計画の準備はワークフロースクリプトの外: 呼ぶ側（メイン）が起こす前に `tw plan-check` を打ち、`PLAN_STALE`・`PLAN_NOT_FIRST`（計画が古い）か `PLAN_UNCOVERED`（完了条件に覆われない行がある）なら
  `tw brief implementer <ID> --rewrite` の決まりで書き直させ、`tw plan-phases <ID> --through 計画` の JSON を `work_plan` に渡して範囲の数とフェーズの名前を確定させる（`skills/next-task/script-flow.md` の手順1a）。
  ワークフロースクリプトは計画を確かめず、`phaseIds` に `impl-` の id が無く `impl` だけ（範囲が未確定）なら起動を拒む
- 実装の確認: 実装の agent は、最後のフェーズより前のフェーズごとに `tw step` が `STEPPED` を出すまで次へ進まず、出た行を `stepLines` に返す。
  ワークフロースクリプトは `STEPPED` の行が「実装のフェーズの数（`phaseIds` の `impl-` の id の数）− 1」行あるかを確かめ、足りなければ `stopped`（`phase: "implement"`）で返す
- 戻り値: 通れば `{ stopped: false, implement, accept }`（並びに `retrospect` があれば `retrospect` も付く）。止まれば `{ stopped: true, phase, reason }`（`phase` は止まったフェーズ）。
  止まったら呼び出し側が戻り値を `tw flow-result <ID> --json-file -` に渡し（`再開` にフェーズを書いて release まで `tw` が行う）、次の着手で `from` にそのフェーズを渡して呼び直す
- レビューの道: レビュー役の起動で hook が `tw accept` を打ち、判定の行と依頼文を `additionalContext` で渡す。レビュー役は判定の行の最初の語を `acceptKind` に写して返す。
  `REVIEW` ならレビュー役は差分を読み、判定 `accept` で止まると hook が `tw accept --after-review` を打つ（`VERIFIED` でなければレビュー役を `reject` で返し直させる）。
  `SKIP`・`NOTHING`・`NO_RANGE` なら `tw accept` が `accept` を閉じているので締めは打たず、レビュー役は目視と材料だけを見る。`STOP` なら `stopped` で返す。差し戻しの上限は2回。
  実装と直しの agent は、返す前に引き継ぎ `実装`・`直し` へ friction（`steps` に `retrospect` がある並びだけ）・ドラフト・規約の行と `- 画像: <パス>` の行を書く（`tw brief acceptor` が画像の欄に写す）
- 範囲のフェーズの `phase_result`: レビューの分は、レビューより後ろで最初に走る agent（独自のフェーズか振り返り）が `step: "accept"` で
  `finished`（`acceptKind` が `SKIP`・`NOTHING`・`NO_RANGE` なら `skipped`）を1回呼ぶ。振り返りは振り返りの agent が位置の欄なしで `finished` を1回呼ぶ（tsukumo が agent のフェーズから補う）。
  実装役はフェーズごとに `impl-<n>` の `step` で呼ぶ。
  呼ばれない道がある。`steps` に振り返りが無い並び（既定の `["implement", "accept"]` など）では、レビューの `phase_result` を呼ぶ振り返りの agent が起きない。
  レビューのフェーズが `stopped` で返る道（差し戻しの上限、`tw accept` の STOP、直しのあとの verify の失敗など）でも、振り返りまで届かないのでレビューの `phase_result` は呼ばれない。どの道も帯は、メインが完了の通知のあとに渡す `work_plan`（`skills/next-task/script-flow.md` の手順4）で追いつく。
  レビュー役は呼ばない。依頼文には「返却の関門に拒否されたら、文の次の一手を打って返し直す。できなければ stopped で返す」と足す（`tw handback-guard` の拒否）
- 2周目以降: hook は台帳の出来事 `accept_round`（`REVIEW` の周ごとの `round`・`tree`）で周回を読み、開いていれば `tw lap review start` と `tw brief acceptor --round <n+1> --since <前の木>` を打つ（`tw accept` は打たない）。
  ワークフロースクリプトは前回の指摘の原文（`findings`）と材料の値（`friction`・`human`）をレビュー役の依頼文に足す。周回は締めの `VERIFIED`・`tw flow-result`・`tw claim` で閉じる
- `tw lap <ID> <フェーズ> start` は、そのフェーズが開いているあいだは書かない（`delegate` を除く）。`tw accept` を重ねて打っても `accept`・`review` の start は重ならない
- hook は、`delegate` の start・`review` の end（`review` の start は `tw accept` と `tw lap review start` が書く）・`retro` の start と end の `lap` を書く。hook は入力の `cwd` の作業ツリーの着手の記録が1件のときだけ書くので、
  `Workflow` は着手した作業ツリーを cwd にしたセッションから呼ぶ（別のディレクトリ、たとえば vendor の plugin の中から呼ぶと、`lap` が欠けて `review` が開いたまま残る）。`isolated: true` のときは、agent の cwd が hook の返したレーンの作業ツリーになる（ワークフローを起動したセッションの cwd は着手した作業ツリーのまま）
- ワークフロースクリプトの中で `Date.now()`・`Math.random()`・引数なしの `new Date()` は使えない。`isolation: 'worktree'` は `isolated: true` を渡したときだけ使い、作業ツリーは tw の `WorktreeCreate` hook が決める（上の hook の節）。hook を登録していないプロジェクトでは渡さない（渡すと Claude Code の既定の隔離になり、agent ごとに別の作業ツリーで origin の主ブランチから分岐するので、段の間で変更が引き継がれない）

## ワークフロースクリプト `workflows/pstack-flow.js`

着手の流れ（`CLAIMED` の `flow=`）が `pstack` のとき、着手が登録されたタスク1件を 設計（`architect`）→ 実装（`impl-<n>`）→ 検証（`verify`）のフェーズで進めるワークフロースクリプト。
`task-flow.js` とは別のファイルで、`flow` を `script` に戻せば今の流れに戻る。マージ（`tw finish`）はフェーズにせず呼んだ側が打ち、PR は作らない。レビュー役と1件ごとの振り返りは走らせない。
`agent()` はすべて `agentType: "pstack:poteto-agent"` で起こし、`model: "opus"`・`effort: "high"` を毎回渡す。`model: "fable"`（`effort` は同じ `high`）で起こすのは2つの場合だけで、同じ依頼で opus が2回 `null` を返したときの起こし直しと、検証の2回目の直し（実装と1回目の直しが opus で `FAIL` になったあと。`null` を待たずに fable で起こす）。
依頼文の1行目は `Read <pstackRoot>/skills/poteto-mode/worker.md before anything else.` で、続けて `poteto-mode` の `SKILL.md`・プレイブック・`docs/harness/claude-code.md` の絶対パスを書き、tsukumo の口（`phase_result` の `step`・`tw step`・`tw verify`・`tw relay`・`SendMessage({ to: "main" })`・`StructuredOutput`）と「Agent で別の agent を起こさない」を依頼文の「基準」に書く。

- 呼び方（メインのセッションから）: 名前 `tsukumo-workflow:pstack-flow` か、`scriptPath` にこのファイルの絶対パスを渡す
- `args`: `taskId`・`phaseIds`（`flow=pstack` の `tw plan-phases` の `phases`。題はこの id からだけ作る）・`pstackRoot`（pstack の配置先の絶対パス。メインが `~/.claude/plugins/installed_plugins.json` の `pstack@cursor-plugins` の `installPath` から解く。版つきのパスをスクリプトに書かない）が要る。
  任意で `kind`（`tw show` の種類）と `from`（呼び直すときに始めるフェーズ。`architect`・`implement`・`verify`）
- プレイブック: `kind` が `bug` → `bug-fix.md`、`feature` → `feature.md`、`refactor` → `refactoring.md`、`docs` → `feature.md`（`technical-writing` も読ませる）、無し → `feature.md`
- 設計: 設計の agent が筋を辿り `architect` で形を2つ描いて1つ選び、`tw relay <ID> 設計` に書く。`## やること` は中身を詰めてよいがフェーズの数と並びは変えない
- 実装: 1体がフェーズを順に進め、最後より前のフェーズごとに `tw step` の `STEPPED` を `stepLines` に返す。足りない・`tw verify` が通っていないなら `stopped`（`phase: "implement"`）。`bug` は落ちた・通った出力を `tw relay <ID> 実装` に写し、判断の記録は引き継ぎの鍵 `判断` に TSV で登録する
- 検証: 書き手と別の新しい agent が `## 完了条件` を実物の面で確かめ、`verdict` に `PASS`・`PASS+NOTES`・`FAIL` を返す。`FAIL` なら新しい agent に元の依頼・検証役の理由・前の報告を渡して直させ（`tw verify` を通して返す）、また新しい検証役を起こす。
  直しは2回までで、2回目の直しは `fable`（`effort: "high"`）。3回目の `FAIL` で `{ stopped: true, phase: "verify", reason }` を返す
- 戻り値: 通れば `{ stopped: false, playbook, architect?, implement?, verify: { rounds, verdict, notes, reports }, fixes }`。`notes` は `PASS+NOTES` の補足事項（直さなくてもマージしてよい確認点）で、直さずに写す。
  止まれば `{ stopped: true, phase, reason, ... }`（`phase` は `architect`・`implement`・`verify`）。`pstackRoot` が無い・空なら agent を1つも起こさず `{ stopped: true, phase: "architect", reason }` を返す
- 自己テスト: `scripts/selftest_pstack_flow.mjs`（`agent()`・`phase()` を偽物に替えて走らせる。`check.sh` のリポジトリの整合の段が流す）

## もう1つのプラグイン `tsukumo-figure`

タスク運用とは関係なく、図を載せるためのプラグイン（`plugins/tsukumo-figure/`）。同じマーケットプレイスから入れる。

```
/plugin install tsukumo-figure@tsukumo-plugins
```

スキルは `tsukumo-figure:figure-capture` で、図の構造（JSON）を検査して配色と配置を決め、HTML にして図の部分を PNG に撮る。
いまの型はサンキーで、型は `scripts/figure/` に足せる（手順はスキルの `SKILL.md`）。標準ライブラリの Python だけで動き、
撮る段だけ playwright と chromium が要る（無ければ HTML までで止まる）。タスク運用の `tw`・Beads・hook には触らない。
`tsukumo-workflow` とは別の名前空間で、`vendor/tsukumo-plugins` として tsukumo に取り込まれ、`tsukumo-workflow` と並んで tsukumo の会話に `tsukumo-figure` も載る（ただし利用者が `figure-capture` を `~/.claude/skills` に入れているときは載らない）。

もう1つのスキル `tsukumo-figure:story-capture` は、ほかのリポジトリで tsukumo を開いてフロントを直したときに、最終レポートへ前後の画を載せるためのもの。
Storybook の `index.json` と `git diff` で変えた部品に当たる story だけを選び、`iframe.html?id=<story-id>` の `#storybook-root` を Playwright で撮る
（着手時に `before`、直したあとに `after`。撮り忘れには主ブランチを一時の worktree で build する `base-worktree`）。
Playwright は対象のリポジトリの `node_modules` → `lib/playwright.mjs` の位置から上へたどる解決の順で読み、どちらにも無ければ終了コード 3 で止まる。外部サービスは使わない。

3つ目のスキル `tsukumo-figure:screen-capture` は、tsukumo 以外のリポジトリの Web 画面（開発サーバー・静的 HTML）を実際に開いて撮影・操作し、結果を最終レポートの `Shots`・`Picture` に載せるためのもの。
`--steps` の JSON（`goto`・`click`・`fill`・`press`・`wait`・`shot`。要素は役割と名前・ラベル・テキスト・`data-testid` で指し、座標は使わない）を順に実行し、
`shot` ごとに PNG と aria スナップショットを書いて `SHOT` の行を出す。ページの例外・`console.error`・失敗したリクエスト・5xx は `ERROR` の行になる。
Playwright の解決は story-capture と同じ `lib/playwright.mjs`で、撮った画と作業ファイルは `/tmp` に置く。

## 3つ目のプラグイン `tsukumo-architecture-map`

リポジトリのアーキテクチャの地図（大・中・小のモジュールとエッジ、地図と実装のずれ）を `.architecture-map.json` に書く作り手（`plugins/tsukumo-architecture-map/`）。同じマーケットプレイスから入れる。

```
/plugin install tsukumo-architecture-map@tsukumo-plugins
```

スキルは `tsukumo-architecture-map:architecture-map`。地図の定義（TOML）と dependency-cruiser の JSON（Scala では同じ形の JSON を同梱の抽出器 `scala_dependencies.py` が書く）から、小のモジュール・実際のエッジ・ずれを抽出と照合で作り、定義が無いリポジトリでは大・中のモジュールを下書きする手順を持つ。
**地図を作れるのは、dependency-cruiser で依存を抽出できる JS・TS のリポジトリと、同梱の抽出器で依存を抽出する Scala のリポジトリ**で、Python 3.13 以降が要る。契約は版 1（正典は tsukumo の `docs/architecture/architecture-map.md`）。
tsukumo がいなくても動き、タスク運用の `tw`・Beads・hook には触らない。自己テストは `./check.sh` の段（`plugins/tsukumo-architecture-map/` に当たるとき）が流す。

## `.git` が読み取り専用の sandbox で打つとき

Codex のように、書けるのが作業ツリーと一時ディレクトリだけの環境:
`status`・`show`・`find`・`edit`・`done`・`plan-check`・`verify`（取り込みが要らないとき）・`verify-check`・`pause`・`step`・`metrics` と、
追い付きも枝の切り出しも要らない `claim`（`branch = "切らない"` で、主ブランチが `HEAD` の祖先）は通る。作業ツリーごとの記録は
作業ツリーの根の `.tw/local/` に、中身の鍵の object は一時ディレクトリに書くので、`.git` には書かない。git に書くコマンドは
`GIT_READ_ONLY`（終了コード11）で止まるので、sandbox の外で同じコマンドを打ち直す。Claude Code なら `settings.json` に
`"sandbox": {"excludedCommands": ["tw"]}` を足すと `tw` が sandbox の外で動く。Codex なら sandbox の外での実行を承認して打ち直す。
共有の台帳（共有の git dir の下の台帳ディレクトリ）も書けないので、`flow/` の記録を残すなら `TW_STATE_DIR` を書ける場所（Codex の writable roots、
Claude Code の `sandbox.filesystem.allowWrite`）に向ける（向けなくても記録が落ちるだけで、サブコマンドは止まらない。
`tw metrics` と横断の振り返りが同じ記録を読むよう、同じリポジトリを使うセッションは `TW_STATE_DIR` をそろえる）。
`.beads`（本体の根）も書ける場所に足す
（`bd` 1.3.1 は `.git` が読み取り専用でも動くが、`.beads` が読み取り専用だと読むだけの `bd list` も錠が取れずに落ち、`tw` は終了コード1になる）。

## 要るもの

| 前提 | 必須・任意 | 最低版 | 用途・無いとき |
| --- | --- | --- | --- |
| `python3` | 必須 | 3.9 | `tw` とスキルのスクリプト（標準ライブラリだけ）。`bin/tw` が足りなければ案内して終了コード78で止まる |
| `git` | 必須 | - | 作業ツリーと主ブランチの取り込み |
| `bd`（Beads） | 必須 | 1.3.0 | タスクの保存先。無いと `tw` は動かない |
| `dolt` | 必須 | - | `bd` の保存先の実体とバックアップ |
| `gh` | トラッカーが `github` のときだけ必須 | - | Issue と Project の同期（`skills/task-model/TRACKER.md`「トラッカー」） |
| `tw`（PATH 上） | 任意 | - | スキルや hook がサブエージェントの中から `tw` と打つとき |

`tw config-doctor` が前提ごとに `OK`・`MISSING`・`OPTIONAL` を出す（必須が欠ければ終了コード1）。

使うプロジェクトの側は、検証コマンドを書いた `.tw/config.toml` を置く。用意するのは `/setup-tasks`。

## あれば使う外のスキル

次のスキルはこのリポジトリに無い。スキルの一覧にあれば使い、無ければ本文の代わりの手順で進む
（`scripts/check_repo.py` の `OPTIONAL_SKILLS`）。

| 外のスキル | 使う場所 | 無いとき |
| --- | --- | --- |
| verifying-before-completion | ワークフロースクリプト `task-flow` のレビューの関門 | 主張ごとに差分とコマンドの出力で確かめる |
| writing-for-agents | retro の物差し、retrospect の「空振り」の試金石 | retro の「ファイルの使い分け」を物差しにする |
| code-review | retro が読むレビューの観点 | 読まない |
| resolving-merge-conflicts | `/next-task` のマージの `CONFLICT` の案内 | 人に委譲する |
| token-usage-diet | retrospect の「道具の経済」の根拠 | 使用量の数を根拠にしない |

## 由来

全8スキル。`skills/` にあるものが全てで、この一覧がその索引。

- 自作（7件）: `task-model`（タスクの規則の正典と `tw` の実装・参照専用）、`setup-tasks` `plan-tasks` `list-tasks`、
  `next-task`（タスクを1件に決めて着手を登録し、ワークフロースクリプト task-flow で進めてマージする入口）、
  `retrospect`（`steps` に `retrospect` があればワークフロースクリプト task-flow の中で1件ごと・`next-task` の頭で7日おきに振り返り、改善候補をドラフトの課題〔`tw new --draft`〕として登録する。正典・参照専用）、
  `comment-audit`（コメントの種類を判定して消す・縮める・正典へ移す。ワークフロースクリプト task-flow のレビュー役に渡す）
- [mattpocock/skills](https://github.com/mattpocock/skills) を日本語化したもの（1件）: `retro`
  （改善の7観点の一覧を `retrospect` へ移してそこを指し、選ばれた改善案をドラフトの課題として登録する）

どれも `sinnlosses/claude-skills` で育ったもので、そこから切り出した（下の「決めたこと」の2）。

## 決めたこと

切り出し（2026-10-08）で決めたこと。根拠の文書は Claude Code の公式文書（code.claude.com/docs）。

1. **リポジトリをまたぐ依存は、頼る箇所を外して「一覧にあれば使う」形にする。** 写しも、プラグイン間の
   依存（`plugin.json` の `dependencies`）も作らない。
   - 写しは中身がずれる
   - 依存先にしうる `sinnlos-skills`（`sinnlosses/claude-skills`）は、張り替えが済むまでこのリポジトリと同じ
     スキルを持っているので、依存にすると同じスキルが二重に入る。別のマーケットプレイスのプラグインへの
     依存は既定では入らず、根のマーケットプレイスの `allowCrossMarketplaceDependenciesOn` が要る
     （「Plugin dependencies」）
   - マーケットプレイスから入れたプラグインはキャッシュへ別々に写され、プラグインの根より上（`../`）は
     届かない（「Plugin loading reference」）。`${CLAUDE_SKILL_DIR}/../<外のスキル>` は在るときだけ使う
   - claude-skills に残る `maintenance-docs` は旧いタスク運用のスキル（このリポジトリでは `task-model` に改名した）の `scripts/layout.py` を import している。
     claude-skills から旧いスキルを消すときに、`tw` コマンド越しに読み、無ければその検査を飛ばす形に直す
2. **歴史は持ち込まず、新しい歴史で始める。** 最初のコミットに写し元（claude-skills の main の SHA）を書いた。
   それまでの歴史は claude-skills に残る。`git filter-repo` は使える外部コマンドに無く、持ち込むコミットの題は
   claude-skills のタスク番号を指す
3. **tsukumo の `token-usage-diet` は移さず tsukumo に残す。** 読むのは tsukumo の記録（`$TSUKUMO_HOME`）で、
   tsukumo の外では入力が無い。ワークフローの契約の外の機能で、このリポジトリからは「あれば使う」とだけ指す
4. **マーケットプレイスは `tsukumo-plugins`（リポジトリ名と同じ）、プラグインは `tsukumo-workflow`。**
   `sinnlos-skills` とも、tsukumo が同梱するプラグイン `tsukumo` とも重ならない。部品はプラグインの名前で
   名前空間に入り、`tsukumo-workflow:<名前>` になる（「Plugin manifest reference」の `name`）。
   `plugin.json` に `version` は置かず、コミットの SHA で更新を追う（「Plugin loading reference」の
   Versions and updates）

## 検証

```sh
./check.sh          # 変えたファイルに当たる段だけ
./check.sh --full   # 全段
./check.sh --plan   # 段を流さず、流す段と飛ばす段、task コマンドの節では絞りの先（`-- 絞り:` の行）だけを出す
```

1. `task-model` のスクリプトの自己テスト（`scripts/tests/` の `selftest.py`・`selftest_review_needed.py`・`selftest_review_snapshot.py`・`selftest_task.py`・`selftest_beads.py`。
   後ろの2つは入口で、テストの本体は `selftest_t_*.py`・`selftest_b_*.py` にある。
   `bd` が無ければ非0で終わる）
2. リポジトリの整合（`scripts/check_repo.py`。frontmatter、この README の由来一覧と `skills/` の一致、
   参照先の実在、スキル間の依存のエッジと `task-model` が役の名で書かれていること、
   プラグインの名前と `bin/tw`・`hooks/hooks.json`、エージェント定義）

由来の一覧が索引なので、スキルを足したり消したりしたらここも直す（直し忘れは `./check.sh` が落とす）。

## 制約

- ユーザー単位スキルはプロジェクト単位の同名スキルより優先される。プロジェクト差分は
  `.tw/config.toml` で表す
- SKILL.md 内の `` !`コマンド` `` はスキル読み込み時に実行され、非0で終わるとスキル全体が失敗する。
  終了コードを潰していない埋め込みは `./check.sh` の `check_repo.py` が落とす。
  `/next-task`・`/plan-tasks` は設定を `` !`tw config 2>&1 || true` `` で読む（設定が無い・git の外でも非0で終わらない）
