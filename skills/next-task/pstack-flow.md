# pstack 流の流れ（着手の流れ〔`CLAIMED` の `flow=`〕が `pstack`）

手順4で着手を登録したあと、plugin のワークフロースクリプト `pstack-flow` で 設計 → 実装 → 検証 を進め、完了の通知を受けてマージする。
レビュー役と1件ごとの振り返りは走らせない。PR は作らない。形の正典は tsukumo の ADR 0107（`docs/architecture/adr/0107-pstack-task-flow.md`）。
`Workflow` を呼べるのはメインだけで、委譲先には呼べない。`args`・戻り値は plugin の README「ワークフロースクリプト `workflows/pstack-flow.js`」。

1. **再開の位置を読む**: `tw relay T-xxx 再開` が `NONE` でなければ、本文の1行目のフェーズの名前（`architect`・`implement`・`verify`）をワークフロースクリプトの `from` に渡す。
   本文の1行目がこの3つでなければ、`from` は渡さず最初から始める。

1a. **計画を確かめ、必要なら書き直す**: `script-flow.md` 手順1a と同じ（ワークフロースクリプトを起こす前に、メインの手順で済ませる）。

2. **pstack の配置先を解く**（ワークフロースクリプトを起こす前に、メインが済ませる）:
   `~/.claude/plugins/installed_plugins.json` の `pstack@cursor-plugins` の `installPath` を読む。キャッシュの版のディレクトリを並べて選ばない。
   次の3つが `installPath` の下にあることを確かめる。

   - `skills/poteto-mode/SKILL.md`
   - `skills/poteto-mode/worker.md`
   - `docs/harness/claude-code.md`

   記録が無い・3つのどれかが欠けるときは、ワークフロースクリプトを起こさず `tw release T-xxx` を打ち、`flow` を `script` に戻す（`tw config set flow script`）か pstack を入れ直すよう報告して終える。`/loop` から回っていても続行しない。
   解けたら、`installPath` の絶対パスを手順4の `pstackRoot` に渡す。

3. **プログレスバーを渡す**: 手順1a で計画を書き直したなら、確定した `tw plan-phases T-xxx --through 計画` の JSON を使う（手順1a で `work_plan` に渡し済みなので、渡し直さない）。
   書き直していなければ、`tw plan-phases T-xxx` の第3列の JSON をそのまま `work_plan` に渡す（`delegatedRange` つき）。`phases` は `architect`・`impl-<n>`・`verify`・`ship` の並びで、id は `tw plan-phases` だけが生む（メインが作らない・書き換えない）。
   `phases` に `impl-` で始まる id が無く `impl` だけなら、計画の範囲が未確定なので手順1a へ戻る。
   再開なら `--through` で、`from` の手前のフェーズまでを済ませた位置にする（手前が `architect` なら `設計`、`implement` なら実装の最後のフェーズ、`verify` なら `検証`）。

4. **ワークフロースクリプトを呼ぶ**: `Workflow` に、plugin の名前を接頭辞にしたワークフロースクリプト `pstack-flow` の名前（plugin の README「ワークフロースクリプト `workflows/pstack-flow.js`」の「呼び方」）を渡す。読めなければ `scriptPath` に、この plugin の `workflows/pstack-flow.js` の絶対パスを渡す。`args`:
   - `taskId`: タスクの ID
   - `phaseIds`: 手順3の JSON の `phases`（そのまま）
   - `pstackRoot`: 手順2で解いた絶対パス
   - `kind`: `tw show T-xxx` に種類があるとき（`bug`・`feature`・`refactor`・`docs`）。プレイブックを決める
   - `from`: 手順1で決めたとき

   `tw config` の `steps` と `model` は渡さない（pstack 流は読まない。全役 opus xhigh）。

4a. **進み具合は `phase_result` の知らせで受ける**: 設計・実装・検証の agent が `phase_result` で帯を動かすたびに、知らせがメインに届く。
   知らせを受けたら `phaseSummary` を書かず、`speak` で一言知らせる。agent の会話の中身（`agent-*.jsonl`）は読まない。

5. **完了の通知を受ける**: 先にプログレスバーの位置を確かめて `work_plan` を渡す（渡すまで作業のツールは拒まれる）。位置は `tw plan-phases T-xxx --through <走った最後のフェーズ>`
   （`検証`・`実装`・`設計` のうち、ワークフロースクリプトが走らせた最後のもの）。`phaseSummary` は戻り値から書く。
   - 戻り値が `{ stopped: true, phase, reason }`（設計でフェーズの数が合わない・検証の3回目の `FAIL`・`pstackRoot` 無しなど）: `script-flow.md` 手順4の「`stopped: true`」と同じ順で進める。
     `tw flow-result T-xxx --json-file - --transcript-dir <dir>` に戻り値の JSON を標準入力で渡し（退避は `tw` が行う）、`RELEASED` を確かめて、止まったフェーズ（`phase`）と `reason` を `workPlanClosing: stopped` の `report` に書く。
   - 通ったとき: 戻り値の JSON を `tw flow-result T-xxx --json-file - --transcript-dir <dir>` に標準入力で渡し、最後の行が `FINISH_READY` なら続ける。
     戻り値の `verify.verdict` が `PASS+NOTES` なら、完了報告では判定を「合格（補足事項あり）」と書き、`verify.notes` を補足事項（直さなくてもマージしてよい確認点）として直さずに完了報告へ写す。
     `### 作業先` が別のリポジトリなら、`${CLAUDE_SKILL_DIR}/other-repo-land.md` に従って合流し、`LANDED`・`KEPT` を確かめてからマージへ進む。続けて `${CLAUDE_SKILL_DIR}/ship.md` の手順で `tw finish` を打つ（レビューの記録は要らない。並びに振り返りのフェーズが無いので `--reflection skipped`）。

6. **完了報告**は `${CLAUDE_SKILL_DIR}/completion-report.md`（`/loop` の続行判断も同じ）で書く。tsukumo のレポートの記法と日本語で書く（pstack の返答の書き方より先）。
