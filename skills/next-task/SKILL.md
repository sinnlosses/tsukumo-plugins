---
name: next-task
description: "Beads に置いた未着手タスクを1件選び、tw コマンドで着手を登録し、ワークフロースクリプト（`flow` の設定が決める。script なら task-flow で difficulty に応じたモデルに委譲しレビューしてから main へ送る流れ、pstack なら pstack-flow で設計・実装・検証を進めて main へ送る流れ）に渡す。ユーザーが「次のタスクを進めて」「タスクをやって」と言ったとき、または /loop と組み合わせて全タスク完了までの自動進行に使う。ID を名指して「タスク GH-123 を進めて（bd show GH-123 で読める）」「T-001 をやって」のように頼まれたときも使う（選ばずにその ID で着手する）。「不具合修正のどれか」「表示まわりを1つ」のように、ID は無いが対象の種類・範囲を言って頼まれたときも使う（`READY` を頼み文の語と種類で `tw find` に絞らせて1件に決める）。タスクの一覧を見たいだけのとき・対象の種類を言わない雑談には使わない（一覧は list-tasks）。"
metadata:
  workflow-entry: "true"
  workflow-entry-title: "タスクの実行"
---

タスクを1件に決めて着手を登録し、`flow` に応じたワークフロースクリプト（`task-flow` か `pstack-flow`）に渡して1サイクルぶん前に進める（全件は `/loop /next-task`。続行/停止は `completion-report.md` の「`/loop` の続行判断」で決める）。ルールは `task-model` の `WORKFLOW.md`（以下「正典」）、`tw` のコマンドは同じ `tw-reference.md`。
**`tw` の代わりに `bd` や台帳を手で操作しない。**

## このプロジェクトの設定（`tw config`）

!`tw config 2>&1 || true`

タスクは Beads に置かれている（正典「Beads とトラッカー」）。`tracker` の行が
`github` なら、タスクID は Issue 番号の `GH-<n>` のことがある（`tw status` の1列目の形のまま使い、下の
`T-xxx` をそう読み替える）。
設定が読めないとき（`MISSING` の行など）は手順0の `preflight.md` に従う。

## 手順

0. **依存を確かめる**: `task-model` スキルの `preflight.md` に従う。

1. **見渡す**: `tw status`（前のサイクルのあとに取り直した `tw status` が会話に残っていて、その後に状態を変える `tw` を打っていなければ打ち直さない。トラッカーが `jira`・`github` なら先に `tw sync`。
   `TRACKER\tFAILED` は報告に添えて先へ進む）。終了コードが 6 `MISSING`・1・3 なら、
   `${CLAUDE_SKILL_DIR}/start-stopped.md` の「手順1の表」に従って終了する。

1a. **週ごとの振り返り**: `retrospect_due` の行（`tw status` の `---` の後ろ）があれば、
   `${CLAUDE_SKILL_DIR}/weekly-retrospect.md` を読んで従う

1b. **停止規則**: `/loop` から呼ばれたら毎回 `tw loop-check` を打つ（会話の最初のサイクルも。会話は1件ごとに更新されることがあり、前のサイクルの結果は残らない）。`STOP` なら着手せず理由・残りの `READY` 数・`SHIPPED_TODAY` を報告し、
   `${CLAUDE_SKILL_DIR}/completion-report.md` の「予約と `report` の順」の「続けない」で終える。

2. **取り残しを見る**: 行の `着手可否` が `CLAIMED` で、印の列の作業ツリー名が自分
   （`basename "$(git rev-parse --show-toplevel)"`）なら、`${CLAUDE_SKILL_DIR}/leftover-claim.md` を読んで従う。

3. **選ぶ**: `/loop` から呼ばれ、頼み文に ID も対象の種類も無いときは、先に `tw lanes` を打つ。`PICK` が2行以上、または `LANES` の3列目（起点のレーンの数）が1以上なら `${CLAUDE_SKILL_DIR}/lane-flow.md` に従う（ほかは下へ進む）。
   `着手可否` が `READY` の行（先頭ほど優先）から1件。次のとおり選ぶ:

   | 候補 | `/loop` から | ユーザーが直接呼んだとき |
   | --- | --- | --- |
   | `READY` で `loopable: Y` | 選ぶ | 選ぶ |
   | `READY` で `loopable: N` | 選ばない | 選んでよい（着手前に判断の要る点を確かめる） |
   | `HOLD` | 選ばない | ユーザーが ID か「hold を」と指したとき、または `READY` が無いときに、依存がすべて解決済みのものを選んでよい（選んだら手順4を飛ばし、手順5で `HOLD` と添えて渡す。`hold.md`） |
   | 頼み文に ID がある（「タスク GH-123 を進めて」の形も含む） | （頼み文は無い） | `READY` から選ばずにその ID を対象にする |
   | 頼み文に ID は無いが、対象の種類・範囲を言う語がある（「不具合修正のどれか」「表示まわりを1つ」） | （頼み文は無い） | 下の「頼み文の語で絞るとき」に従う |
   | 候補が無い | `${CLAUDE_SKILL_DIR}/no-candidate.md` を読んで従う | 同左 |

   **頼み文の語で絞るとき**（ユーザーが直接呼んだときだけ）:

   頼み文から次の2つを取り出して `tw find [<語>…] [--kind <種類>]` を打つ。summary を自分で突き合わせない（当たるかと件数は `tw find` が決める。正典「kind（種類）」）。

   - 種類: 頼み文が正典「kind（種類）」の語彙表の行に当たるとき（「不具合修正」なら `bug`）だけ `--kind` に渡す
   - 語: 対象・範囲を言う語（「表示まわり」なら `表示`）。言い換えも並べてよい（どれか1つに当たれば当たり）。「どれか」「1つ」「修正」のように対象を言わない語は渡さない

   | 先頭語 | すること |
   | --- | --- |
   | `FOUND` | 2列目の ID で手順4へ（3列目の `loopable` が `N` なら上の表のとおり着手前に確かめる） |
   | `MANY` | 続く `CANDIDATE` の行（ID・`loopable`・summary）を `AskUserQuestion` で見せて聞く。`MORE` の行があれば「ほかにもある」と添える |
   | `NONE` | `${CLAUDE_SKILL_DIR}/no-candidate.md` を読んで従う。別のタスクへ勝手に切り替えない |

4. **着手を登録する**: `tw claim T-xxx`。

   | 出力 | すること |
   | --- | --- |
   | `CLAIMED` | 手順5へ。`branch=` が作業する枝、`flow=` が流れ |
   | `TAKEN`・`NOT_READY` | 先を越された・状態が変わった。手順1から別の1件を選び直す（3回続いたら止まる） |
   | `DIRTY`・`UNSHIPPED`・`INVALID`・`GIT_READ_ONLY` | `${CLAUDE_SKILL_DIR}/start-stopped.md` の「手順4の表の残り」に従って終了する |

5. **流れを選ぶ**: `HOLD` を選んだなら `${CLAUDE_SKILL_DIR}/hold.md`。ほかは `CLAIMED` の行の `flow=` で分ける。`script` なら `${CLAUDE_SKILL_DIR}/script-flow.md`、`pstack` なら `${CLAUDE_SKILL_DIR}/pstack-flow.md` に従う。

## マージ

マージは `${CLAUDE_SKILL_DIR}/ship.md`、完了報告と `/loop` の続行判断は `${CLAUDE_SKILL_DIR}/completion-report.md`。

## 手順5より前で止まったとき

次で止まったら、`${CLAUDE_SKILL_DIR}/start-stopped.md` の「止まったときの報告」に従う（手順1b の `STOP` は手順1b のとおり）:
手順1・4の表が終了とした行、手順1a の振り返りが送れない停止、手順2の取り残し、手順3の候補なし、`lane-flow.md` の手順1で `ACTIVE` の行を報告して終える停止。
