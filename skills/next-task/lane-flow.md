# レーンで2件を並行に進める流れ

`SKILL.md` の手順3の前に `tw lanes` を打ち、`PICK` が2行以上、または `LANES` の3列目（起点に登録されたレーンの数。状態を問わない）が1以上のときに読む。頼み文がエピックを指すなら、`tw lanes` を打つたびに `--epic <ID>` を付ける（残ったレーンは別のエピックのものでも手順1のとおり片付ける）。`PICK` が1行以下でも残ったレーンは手順1で片付ける。1件の流れ（`script-flow.md`・`ship.md`・`completion-report.md`）を写さず、レーンで違う点だけを書く。同じ点は元の手順書の手順の番号で指す。
進み具合の形は tsukumo の ADR 0130（`docs/architecture/adr/0130-lane-progress-contract-and-pill-dropdown.md`）、レーンの決まりは ADR 0129「5.」「7.」。

**メインの作法**: `cd` しない。`tw` はタスクの ID を渡して起点の作業ツリーから打つ（レーンの作業ツリーが対象になる）。レーンの作業ツリーのファイルは変更しない。確かめるときは `git -C <パス> …` で読む（パスは `CLAIMED` の `lane=`）。

1. **残ったレーンを確かめる**: `tw status --lanes` の `LANE` の行を、起点が自分の作業ツリーのものだけ読む。

   | 状態 | すること |
   | --- | --- |
   | `LEFTOVER`・`GONE` | `tw release <ID>` で片付けてから進む（`LANE_PATCH` のパスは報告に書く） |
   | `ACTIVE`、会話の最初のサイクル（`/loop` の途中で更新された会話の最初も含む）で、実行中のワークフロースクリプトが無い | `tw release <ID>` で退避して解放する（`LANE_PATCH` のパスを報告に書く） |
   | `ACTIVE`（上の場合以外） | 新しい組を開始せず、その行を報告して終える |

   片付けたら `tw lanes` を打ち直し（頼み文がエピックを指すなら `--epic <ID>` を付ける）、`PICK` が2行以上なら手順2へ、1行以下なら `SKILL.md` の手順3の表へ戻る。

2. **タスクごとに起動する**: `PICK` の順に、1件ずつ次を打つ。前のタスクのワークフロースクリプトを起動してから、次のタスクに着手する（`tw claim --lane` が未消費の予約で `INVALID` を返したら、前の起動が漏れている）。
   1. `tw claim <ID> --lane`（`CLAIMED` の `lane=` を控える。ほかの先頭語は `SKILL.md` の手順4の表）
   2. `tw plan-check <ID>`（出力の読みは `script-flow.md` の手順1a）
   3. 進み具合の登録（下）
   4. `Workflow` を `script-flow.md` の手順3の `args` に `isolated: true` を足して起動する

   **進み具合の登録**（メインは id を作らない）:
   - メインの `work_plan`: `tw plan-phases --lanes <ID>,<ID>` の JSON をそのまま渡す（並列の群1つ。委譲の範囲は無い）
   - 起動の `args`: `taskId`・`phaseIds`（`tw plan-phases <ID>` の `phases`）・`workPlan`（`tw plan-phases <ID>`（タスク単体）の JSON そのもの。直前の箇条の `--lanes` の JSON ではない）・`isolated: true`
   - 完了の通知が届くたびに委譲ゲートが立つので、同じ並びで `work_plan` を1回呼ぶ。マージした（`SHIPPED`）レーンと、`tw flow-result` で解放した止めたレーンは `finishedInGroup` に追加する。最後に決着したレーンは追加せず、`report` の `workPlanClosing` で閉じる
   - 前の依頼から持ち越したレーン（ADR 0140）の完了では `work_plan` を呼ばず、マージだけを同じ手順で行う（ゲートは立たない）
   - `report` は、走っているレーンがあるあいだは呼ばない（差し戻される）。閉じ方は、全レーンがマージ済みなら `finished`、1つでも止めたら `stopped`。マージ待ちのまま解放したレーンは `finishedInGroup` に追加せず、`stopped` で閉じる

3. **組から外すタスク**:

   | 出力 | すること |
   | --- | --- |
   | `tw lanes` の `SKIP` の `plan-stale`・`plan-not-first`・`plan-uncovered` | 組に入れない。組の全部がマージか停止になったあと、今の流れ（`script-flow.md` の手順1a で書き直す）で1件ずつ進める |
   | `tw plan-check` の `PLAN_STALE`・`PLAN_NOT_FIRST`・`PLAN_UNCOVERED`（`tw lanes` のあとに主ブランチが動いたときに出る） | `tw release <ID>` でレーンを解放し、上の行と同じに扱う |
   | `tw claim --lane` の `TAKEN`・`NOT_READY` | 組から外して次の ID へ進む |

4. **完了の通知ごとにマージする**: 通知が届いた順に、そのタスクの `tw flow-result <ID> --json-file - --transcript-dir <dir>` を打つ（`script-flow.md` の手順4の「通ったとき」）。`FINISH_READY` なら `ship.md` の手順で `tw finish <ID> …` を打つ。マージは1件ずつで、前の `tw finish` が終了してから次を打つ。

5. **停止のタスク**（戻り値が `{ stopped: true }`）: `tw flow-result <ID> --json-file - --transcript-dir <dir>` に戻り値を渡す。`--patch` は付けない（退避と解放は tw が行う）。出た `LANE_PATCH` のパスを報告に書く。ほかのレーンは継続する。

6. **`tw finish` が止まったタスク**: `VERIFY_FAILED`・`CONFLICT` は `ship-stopped.md` の表のまま進める。待つあいだ、ほかのレーンのマージを先に進めてよい。

7. **完了報告**: 組の全部のタスクがマージか停止になってから、`completion-report.md` をタスクごとに書き、続行判断へ進む。`tw loop-check` はマージした件数を1件ずつ数える。

push と PR の作成はしない。
