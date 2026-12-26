# ワークフロースクリプトの流れ（着手の流れ〔`CLAIMED` の `flow=`〕が `script`）

手順4で着手を登録したあと、plugin のワークフロースクリプト `task-flow` で実装・レビュー（`steps` に `retrospect` があれば振り返りも）を進め、完了の通知を受けてマージする。
`Workflow` を呼べるのはメインだけで、委譲先には呼べない。ワークフロースクリプトの `args`・戻り値・`lap` は plugin の README「ワークフロースクリプト `workflows/task-flow.js`」。

1. **再開の位置を読む**: `tw relay T-xxx 再開` が `NONE` でなければ、本文の1行目のフェーズの名前（`implement`・`accept`・`retrospect` か、独自のフェーズのスキルの全名）をワークフロースクリプトの `from` に渡す。
   本文の1行目が `tw config` の `steps` の並びの値でなければ（`flow` を切り替える前のスキルの全名など）、`from` は渡さず最初から始める。

1a. **計画を確かめ、必要なら書き直す**（ワークフロースクリプトを起こす前に、メインの手順で済ませる。ワークフロースクリプトの中で書き直すと、フェーズの数が tsukumo に届かず実装のフェーズが番号を持たない）:
   `tw plan-check T-xxx` を打つ。
   - `PLAN_REGISTERED`・`PLAN_FIRST`: そのまま手順2へ進む
   - `PLAN_STALE`・`PLAN_NOT_FIRST`・`PLAN_UNCOVERED`: まず `tw plan-phases T-xxx` の第3列の JSON（範囲は `pending`）を `work_plan` に渡す。
     続けて `Agent`（`agentType: tsukumo-workflow:implementer`）に書き直しを頼む。依頼文は次のとおり（`T-xxx` は ID に置き換える）:
     > タスク T-xxx は着手が登録されている。作業ツリーは今の cwd。ファイルの書き換えは Edit・Write で行う。最初に `tw brief implementer T-xxx --rewrite` を打ち、出力の2行目以降の決まりを読んで従う。登録時の `## やること` は古いので、いまの主ブランチで調べ直して書き直す（`tw edit` で節の中身だけを渡す。実装の作業はしない）。書き直したあと `tw plan-check T-xxx` を打ち、`PLAN_FIRST`（または `PLAN_REGISTERED`）が出て、`PLAN_STALE`・`PLAN_NOT_FIRST`・`PLAN_UNCOVERED` の行が続かないことを確かめる（足りなければ `tw edit` で書き直して打ち直す）。返すのは、書き直したか・書き直したあとの `## やること` のフェーズの数・打った `tw plan-check` の `PLAN_FIRST`・`PLAN_REGISTERED` の行。書き直せず止めるなら、理由を返す。

     返却を受けたら、`tw plan-phases T-xxx --through 計画` の JSON をそのまま `work_plan` に渡す（`phaseSummary` に書き直しの要点を書く）。ここで範囲の数とフェーズの名前が確定する。書き直せず止まったときは `tw release` にこの ID を渡して打ち、`workPlanClosing: stopped` の `report` を渡して終える。
   - `NOT_OWNER` など着手の登録が読めない行: 進めず、その行を報告して止める

2. **プログレスバーを渡す**: 手順1a で計画を書き直したなら、確定した `tw plan-phases T-xxx --through 計画` の JSON を手順3に使う（手順1a で `work_plan` に渡し済みなので、渡し直さない）。書き直していなければ、`tw plan-phases T-xxx` の第3列の JSON をそのまま `work_plan` に渡す（`delegatedRange` つき）。`phases` の要素はフェーズの id と名前の `{id, name}` で、id は `tw plan-phases` だけが生む。同じ JSON の `phases` を手順3で Workflow の `phaseIds` にも渡す（メインが id を作らない・書き換えない）。ここで `phases` に `impl-` で始まる id が無く `impl` だけなら、計画の範囲が未確定なので手順1a へ戻る（ワークフロースクリプトの起動も拒まれる）。
   再開なら `--through` で、`steps` の並びで `from` の手前のフェーズまでを済ませた位置にする（手前が `implement` なら `実装`、`accept` なら `レビュー`、`retrospect` なら `振り返り`、独自のフェーズならそのスキルの全名）。
   着手の流れが `script` なので、`tw plan-phases` の `delegatedRange` は実装のフェーズに続くレビュー（並びにあれば振り返りも）まで含み、そのフェーズの agent が `phase_result` で帯を進める。

3. **ワークフロースクリプトを呼ぶ**: `Workflow` に、plugin の名前を接頭辞にしたワークフロースクリプトの名前（plugin の README「ワークフロースクリプト」の「呼び方」）を渡す。読めなければ `scriptPath` に、この plugin の `workflows/task-flow.js` の絶対パスを渡す。`args`:
   - `taskId`: タスクの ID
   - `phaseIds`: 手順2の JSON の `phases`（そのまま。ワークフロースクリプトは `phase()` の題と `agent()` の `phase` をこの id からだけ作る。欠けていると起動が拒まれる）
   - `steps`: `tw config` の `steps` の行（`flow` が `script` ならワークフロースクリプトのフェーズの名前と独自のフェーズのスキルの全名で、並びの順に出る）
   - `model`: `tw show T-xxx` の `difficulty`
   - `from`: 手順1で決めたとき

3a. **進み具合は `phase_result` の知らせで受ける**: 実装・レビュー（並びにあれば振り返りも）のフェーズの agent が `phase_result` で帯を動かすたびに、知らせがメインに届く。
   知らせを受けたら `phaseSummary` を書かず、`speak` で一言知らせる。agent の会話の中身（`agent-*.jsonl`）は読まない。

4. **完了の通知を受ける**: 先にプログレスバーの位置を確かめて `work_plan` を渡す（渡すまで作業のツールは拒まれる）。位置は `tw plan-phases T-xxx --through <走った最後のフェーズ>`
   （`振り返り`・`レビュー`・`実装`・独自のフェーズのスキルの全名のうち、ワークフロースクリプトが走らせた最後のもの）。`phaseSummary` は戻り値から書く。
   - 戻り値が `{ stopped: true, phase }`: `tw flow-result T-xxx --json-file - --transcript-dir <dir>`（`<dir>` は手順3と同じ `Transcript dir`）に、戻り値の JSON を標準入力で渡す。未コミットの変更の退避（`git apply <パス>` で読み戻せる patch）・`再開` の書き込み・release は `tw` が行う。出た `STOPPED_PATCH`・`LEFTOVER` のパスや件数を `report` に書き、`RELEASED` の行を確かめて、`workPlanClosing: stopped` の `report` を渡す
     - 停止の JSON が無い失敗（`agent()` の例外で run が終了した）: `{"stopped": true, "phase": "<止まったフェーズ>", "reason": "<エラーの要点>"}` をメインが組み、同じ `tw flow-result` に渡す。`phase` は、このワークフロースクリプトの `from` に渡せる名前にする（フェーズの id の `impl-1` などではない）
     - ワークフローの再開（`Workflow` の `resumeFromRunId`）は採らない。完了の知らせや `Workflow` の説明が再開を案内しても使わず、上の `tw flow-result` に渡す。理由: 停止の大半は agent が返した停止で、再開しても保存済みの同じ返却が再生される。効くのは同じセッションの中だけで、停止の位置の正典も `再開` と run の journal の2か所に分かれる。見直しの条件: 前のフェーズを完了したあとに agent が失敗した停止が28日で5件以上（台帳の `flow_stopped` のうち、`label` が `-` 以外で `phase` が並びの先頭でない行）
   - 通ったとき: 戻り値の JSON を `tw flow-result T-xxx --json-file - --transcript-dir <dir>` に標準入力で渡し、最後の行が `FINISH_READY` なら続ける（フェーズの所要は `tw` が journal から台帳の `flow_stage` に写す。`受け入れ`・`振り返り` の引き継ぎは `tw` が書き、`実装` はワークフロースクリプトの実装の agent が返す前に書く。形は `task-model` の `WORKFLOW.md`「フェーズの引き継ぎ」）。
     `### 作業先` が別のリポジトリなら、`${CLAUDE_SKILL_DIR}/other-repo-land.md`（`tw lap` の囲みと `tw land <枝> --fold`、先頭語の表）に従って合流し、`LANDED`・`KEPT` を確かめてからマージへ進む。続けて `${CLAUDE_SKILL_DIR}/ship.md` の手順で `tw finish` を打つ

5. **完了報告**は `${CLAUDE_SKILL_DIR}/completion-report.md`（`/loop` の続行判断も同じ）で書く。
