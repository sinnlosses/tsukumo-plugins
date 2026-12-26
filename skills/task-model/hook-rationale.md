# hook を tools・deny・git の hook で置き換えられない理由

hook を足すか、別の仕組みに置き換えられるかを迷ったときだけ読む。hook の仕様（拒むもの・掛かる口）は `tw-reference.md`「hook の関門」節。

#### tools・permissions.deny で置き換えられない理由

**この3つの hook は、サブエージェント定義の `tools`・`disallowedTools` や設定の `permissions.deny` では置き換えられない**
（公式の説明: https://code.claude.com/docs/en/sub-agents ・ https://code.claude.com/docs/en/permissions ）。
`disallowedTools` に `Bash(git push *)` のような指定子を書いても、Bash というツールごと外れ、コマンド単位の拒否にならない。
コマンド単位で拒むには `permissions.deny` の `Bash(...)` か hook になるが、`permissions.deny` は設定にパターンで静的に書く規則で、
着手の登録や `loopable` のような状態によって拒むかを変えられず、`sh -c '…'`・フルパスの呼び出しは素通しする。
plugin のサブエージェントは frontmatter の `hooks`・`permissionMode` を無視する。
すでに `tools`（許可の列）でやっているのは、同梱の実装役・レビュー役・振り返り役のエージェント定義で使う道具だけを許し、`Agent` と（レビュー役・振り返り役は）`Edit`・`Write`・`NotebookEdit` を許可の列に書かないことだけ。

| 関門 | tools・`permissions.deny` で防げるか | 理由 |
| --- | --- | --- |
| `commit-guard`・`ref-guard` のコミット拒否 | 一部だけ | `Bash(git commit *)` の deny は書けるが、`sh -c` とフルパスは素通しし、着手の登録の有無で出し分けられない（`ref-guard` は git の側で書き方を問わずに拒む） |
| `commit-guard` の Bash での書き換え拒否 | 不可 | 委譲先は `tw verify` と git の読み取りに Bash が要り、Bash を外せない |
| `commit-guard` の検証コマンドの直打ち拒否 | 不可 | 検証コマンドはプロジェクトの設定にあり静的に書けない。`tw verify` の内部実行との区別もできない |
| `ask-guard` | 不可 | 着手したタスクの `loopable` で拒むかが変わる |

#### git の hook で置き換えられないもの

コミットの拒否は `ref-guard` へ移したが、`commit-guard` の残りの2つは git の hook で置き換えられないので残す。

| 関門 | 置き換えられない理由 |
| --- | --- |
| シェルでのファイルの書き換え拒否 | git の hook はコミット・参照の更新・checkout などの git の操作のときにしか走らず、ファイルを書いた時点では何も起こらない。事後の差分検査（`handback-guard`・`plan-check`・`verify-check`）は中身を見るが書いた手段を見ないので、「`Edit`・`Write` で書く」は差分から判定できない |
| 検証コマンドの直打ち拒否 | 検証コマンドは git を通らないので、git の hook は打ったことを知らない。打った結果は `verify-check` の記録の有無として事後に分かるが、記録を残さない直打ちそのものは止められない |

#### `handback-guard` の返却の関門

**採る形**: `StructuredOutput`（ワークフローの agent）と `SubagentHandback`（`Agent` の委譲）の `PreToolUse` で、`PLAN_OR_VERIFY_MISSING` の返却を agent ごとに1回だけ拒否する。2回目は通して `additionalContext` で知らせ、`hook-denials/` に `mode: "log-only"` の行を残す。停止の返却（`stopped` が真、`outcome` が `stopped`、`tw pause` の記録がある）は判定しない。ほかの規則のキー（`FRICTION_LOG_MISSING`・`STRUCTURE_SECTION_*`）は知らせと log-only の記録だけ。`--fail-closed` は付けない。`SubagentHandback` は auto mode でだけ提供されるので（公式 docs https://code.claude.com/docs/en/hooks ）、auto mode 以外の `Agent` の委譲には掛からない（受け手は `tw accept` の `NOT_VERIFIED` と ship の `verify_before_ship`）。

**`SubagentStop` の block を使わない理由**: 前提の裏取り（2026-12-18 の監査）: `PLAN_OR_VERIFY_MISSING` の拒否は 11/1〜12/18 に91件（全件 `actor` が `subagent`）。transcript に残る `SubagentStop` の block 33件のうち27件は、ワークフローの agent が `StructuredOutput` のあとで受けて何もせず終わり、続けて `tw pause`・`tw verify`・`tw step` を打った6件は Agent の委譲4件と `StructuredOutput` を出さずに止まった2件だった（12-20 までは39件で30件・9件）。ワークフローの agent は `StructuredOutput` で返すので `SubagentStop` の block は届かず、効く拒否にならない。未検証の返却の受け手は、レビューの `tw accept` の `NOT_VERIFIED` と ship の `verify_before_ship`。
log-only の行は拒否の数から外れる（`tw metrics --rules` は log-only の列に出し、介入の判定は規則の発火に数える）。
`SubagentStop` で書いていた `long-delegation`（歩数が100超の委譲）は `lap-hook` の `SubagentStop` へ移した（matcher なし。pstack 流の agent の名前 `pstack:poteto-agent` は名前の matcher では漏れる）。書いた印は `handback-guard` の `Edit|Write|NotebookEdit` の `PreToolUse` が残す。
`## 構造の変更` の節の欠けは `graph` の見栄えにしか効かず、作業の安全に効かない。知らせと記録の仕組み（`ledger.record_denial` の `mode`。tsukumo の `hook-denial-tally` は数えず `hook-denial-replay` が拾い、`material.py` の `read_denials` と `intervention_effect.py` の兆候の数え `measure` も除く）。
確かめた範囲（2026-12-22、2.1.354 の auto mode で `Agent` の委譲を1回試行）: `permissionDecision` を省いて `additionalContext` だけを返す `PreToolUse` で、返却は通る。知らせは委譲した側の文脈に届かない。返却が通ると agent は次の手を打たずに終了するので、知らせを読んで直すこともできない。通した返却の知らせで効くのは `hook-denials/` の記録だけ。ほかの許可モードの委譲は `SubagentStop` だけを起動する。

- `SubagentStop` に戻さない理由: ワークフローの agent の構造化出力への block は 2.1.353 が追加し、2.1.354 が撤回して `StructuredOutput` の `PreToolUse` を案内した（Claude Code の changelog）。版で効きが分かれる。
- `PreToolUse` の拒否が効く根拠（2026-12-22 の試行）: `StructuredOutput` は 2.1.337・2.1.353・2.1.354、`SubagentHandback` は 2.1.354 で、拒否の理由が agent に届き、agent は続行した。
- 1回だけにする理由: 拒否が続くと、`StructuredOutput` は `agent()` が例外で失敗して run の戻り値が残らず（4回の拒否で確認）、`SubagentHandback` は報告なしで終了する（公式 docs）。同じ理由で、この2つの matcher には `--fail-closed` も `onFailure: "block"` も付けない。
- 確かめていないこと: 拒否された agent が次の一手に従う割合（依頼文に関門の扱いを書いた形で2回中2回、書かない形で2回中1回）。
- 文を役で分ける理由: `agent_type` の最後の `:` より後ろが実装役の名のときだけ実装の手順を言う。`pstack:poteto-agent` は設計・実装・検証・直しを1つの名前で起こし、独自のフェーズの役の依頼文に `tw step` が無いので、名前だけでは実装と決められない。役の分からない委譲先の文は、実装の手に加えて、書き換えを求められていなければ新しいファイルを作業ツリーの外へ移して報告に書く手を言う（消す・`git restore` で戻す手は、実装役が自分を調べもの役と読み違えたときに作業を失うので採らない）。
- 見直しの条件: 送ってから14日で、拒否の行に対する log-only の行（1回拒否しても欠けたまま通った返却）が半分以上なら、知らせに戻す。

#### hook の `onFailure: "block"` を採らない件

採らない。`PreToolUse` の関門が落ちたときの扱いは、殻 `bin/tw-hook` の `--fail-closed` だけが持つ（仕様は `tw-reference.md`「落ちたときの扱い」）。

- `onFailure: "block"` の効き方（公式 docs https://code.claude.com/docs/en/hooks 、2.1.295 以降）: 起動できない・終了コードが0と2以外・時間切れ・壊れた JSON を、終了コード2と同じ扱いにする。`Stop`・`SubagentStop` には効かない。2.1.353 の試行でも、殻が無いときと終了コード1のときに Bash を拒否した。
- 理由: hook ごとの静的な値で、`agent_id` の有無を見分けられない。殻が主のセッションを通すために返す終了コード1まで拒否に変わる。`tw` か plugin が壊れると主のセッションの Bash・`Edit`・`AskUserQuestion` が全部止まり、直す手段が無くなる（無人の `/loop` は復旧できない）。
- 残る穴: 殻が起動できないか時間切れになると、サブエージェントの呼び出しも通る。受け手は、コミットが git の hook の `ref-guard`（殻を経由しない）、未検証の返却が `tw accept` の `NOT_VERIFIED` と ship の `verify_before_ship`、殻の欠落と実行ビットの欠けがこのリポジトリの検証コマンド（`scripts/check_repo.py`・`scripts/selftest_tw_hook.py`）。シェルでの書き換え・検証コマンドの直打ち・作業先の本体の作業ツリーへの `Edit`・`Write`・`NotebookEdit`（`work-repo-guard`）・`ask-guard` の質問は、受け手が無いまま通る。返却の関門（`SubagentHandback|StructuredOutput`）は `--fail-closed` を持たないので、殻が起動できても落ちれば通る。起動できなかった回数はどこにも記録が無い。
- 見直しの条件: hook の設定をサブエージェントだけに限定できるようになるか、殻が起動できずに関門を素通しした例が見つかったとき。

#### `commit-guard`・`handback-guard` の判定の細部

`tw-reference.md` の表の行から外した細部。正典は `tw commit-guard --help`・`tw handback-guard --help`。

- `commit-guard` が通す形: コミットを作る git のサブコマンドのうち `merge`・`pull`・`rebase` は、その作業ツリーで `ref-guard` が効いていれば git の hook に任せる（主ブランチへの早送りや祖先への更新で通ることがある）。`commit`・`cherry-pick`・`revert`・`am` は主ブランチの祖先にならないコミットを必ず作るので、委譲先（入力に `agent_id`）なら `ref-guard` が効いていても任せずに拒み、拒否を `subagent` として残す（`ref-guard` は呼び手を見分けられず `不明` で残す）。`ref-guard` を外す書き方でも読むだけのコマンドは通す。設定 `shell_write_guard = "project"` ならシェルでの書き換えは見ない。検証コマンドは `--plan`・`--help`・`-h` を含む打ち方（段を流さない読むだけの旗）なら通す。作業先が別のリポジトリのときは、作業先の作業ツリー（枝の名前がタスクIDの小文字）での書き換えと検証コマンドの直打ちも拒み、そこでのコミットは拒まない。
- 委譲先への拒否の例外: `git stash` は `list`・`show`・`--help` を通す。`git add` は `--` の後ろの `-A` をファイル名として通し、`-n`/`--dry-run` も通す。`git push` は `-n`/`--dry-run` を除いて拒む。`tw land`・`tw ship` は Python から git を打つので Bash の hook を通らず、対象外。
- 書き込みの `bd`（`update`・`close`・`create`・`reclaim`・`unclaim`・`reopen`・`delete`・`label`・`dep add|remove`・`kv set|clear`・`config set` など）は主のセッションにも拒む。`show`・`list`・`ready`・`kv get`・`dep list`・`--readonly` 付きは通し、コマンドに `bd` の語があるときだけ解析する。
- レビュー役（`agent_type` の最後の `:` より後ろがレビュー役のエージェント名、または手で付ける `--acceptor`）には、書き込みの `tw` を打つ単純コマンドと検証コマンドの直打ちを拒む。読むだけの `tw`（`show`・`status`・`verify-check` など。一覧は `commit_guard.py` の `ACCEPTOR_TW_READS`）は通す。読む `tw show` が拒まれて往復になるのを避けるため（2026-12-18 の監査で、拒否88件のうち対応の付いた17件はすべて `tw show`）。判定は書き方の文字列で、`sh -c '…'` の中は見ない。レビュー役への拒否では `tw verify` は案内しない（出力を読んで判定だけを返させるため）。
- 実装役（`agent_type` の最後の `:` より後ろが実装役のエージェント名）には、一覧の外の `tw` を打つ単純コマンドを拒む。着手・マージ・登録はメインが行うので、打てるのは読み取り（`ACCEPTOR_TW_READS`）と `brief`・`edit`・`pause`・`plan-phases`・`relay`・`step`・`verify`（`commit_guard.py` の `IMPLEMENTER_TW_WRITES`）だけ。掛ける役を実装役に限るのは、`general-purpose`・`fork`・`pstack:poteto-agent` は依頼の中身が分からず、要る `tw` を決められないため。
- `agent_type` を見ない理由: `agent_type` は `--agent` で起こした主のセッションにも入る。だから掛かるかどうかは `agent_id` の有無で決め、`agent_type` はレビュー役・実装役の規則を足すときと、`handback-guard` の拒否文を選ぶときだけ使う。
- `handback-guard` が `## 構造の変更` の節の欠けを見るのは、最後のフェーズの返却の本文（`SubagentHandback`）だけ。
- `handback-guard` は、`steps` に振り返りがある script 流で、作業のある返却（途中のフェーズも含む）の本文（`SubagentHandback`）に `friction log:` の箇条が1行も無くても拒まず、`FRICTION_LOG_MISSING` を log-only で記録して知らせる（レビュー役の材料では missing）。書き忘れ1件でタスク全体を止めないため。作業の無い返却と `SubagentStop` には何も出さない。書き方は `implementer-brief.md` の `## 報告` の friction log の項。
- `handback-guard` の印は `agent_id` ごとの `.tw/local/task-agent-writers/<agent_id>`（書いた印）と `.tw/local/task-agent-denied/<agent_id>`（拒否済み）に残り、着手の記録が無くなると消える。外への書き込みは印を残さない。レビュー役の返却には掛からない。
- `handback-guard` が知らせない返却: 作業の無い返却（前提が誤り・`dropped`・計画だけの回）。作業先で `tw verify` が `MISSING`・`INVALID` を返すか、設定に検証コマンドが無ければ、検証の欠けを知らせない。フェーズの記録の数えは、作業先の作業ツリーの判定では着手した作業ツリーのフェーズの記録も含める。

#### `accept-hook` でレビューの準備と締めを打つ件

ワークフロースクリプト（`flow = "script"`）のレビューの準備（`tw accept`・`tw brief acceptor`）と締め（`tw accept --after-review`）は判断の要らない決まった手順で、レビュー役は書き込みの `tw` を打てない（上の `commit-guard` のレビュー役の規則）。そのため以前は周回ごとに準備と締めの agent を起こしていた。レビュー役の `SubagentStart`・`SubagentStop` の hook で打てば、その起動が消える。仕様の正典は `tw accept-hook --help`。

- 確かめた範囲（2026-11-08）: `SubagentStart` の hook が返す `hookSpecificOutput.additionalContext` は、`claude -p` の `Agent` で起こした `general-purpose` の最初の文脈に届いた。ワークフローの agent の transcript の先頭には `SubagentStart` の `hook_success` が1件ずつある。レビュー役の transcript では `StructuredOutput` の行が `SubagentStop` の行より前にあり、`SubagentStop` の入力には `agent_transcript_path`・`stop_hook_active` が入る。
- 確かめていないこと: ワークフローの agent に `additionalContext` が届くか（`Agent` の起動では届いた）、`SubagentStop` の起動時点で transcript の書き込みが済んでいるか（読めなければ 0.5 秒おきに最大4回読み直し、それでも読めなければ締めを打たない）、同じイベントの hook が `hooks.json` の順に走るか（`accept-hook` を `lap-hook` の前に置く）。
- 締めで `VERIFIED` でない回は差し戻さない（2026-12-21）: `SubagentStop` の `decision: block` は、ワークフローのレビュー役が `StructuredOutput` のあとで受けて終わり、2026-11-01〜12-20 の5件（11月3・12月2）とも効かなかった（block のあとの assistant の行は0件で、`record_denial` にも残らない）。`VERIFIED` でない回は周回を開いたまま何も出さない。受け手は `tw flow-result`（開いた周回を `round` 0 で閉じる）と、未検証のままのマージを止める ship の検証（`verify_before_ship`）。`handback-guard` の `SubagentStop` を外した件と同じ根拠。戻す条件は介入の「やめる条件」（`VERIFIED` でない締めのまま ship の検証でも止まらずマージへ進んだタスクが出たら）。
- 届かないときの形: レビュー役は判定の行を見つけられず `acceptKind` を `STOP` で返し、ワークフロースクリプトは `stopped` で止まる。
- 設定 `flow` は見ない: 並びはワークフロースクリプトだけで、`skills` の値は `script` として読む。
- やめる条件: hook の失敗でレビューが止まる run が出続けるなら、準備・締めの agent に戻す。

#### `added-line-hook` の知らせ

サブエージェントの `Edit`・`Write` の `PostToolUse` で、足したコメントの行と言い切りの行、およびコードから消えた名前を指す行を `hookSpecificOutput.additionalContext` で知らせる。仕様の正典は `tw added-line-hook --help`。

- 確かめた範囲（2026-12-26、Claude Code 2.1.358）: ワークフローの agent は `PostToolUse` の `additionalContext` を読める。手順は、呼び出しごとに乱数の目印を返す試し用の hook を `claude -p --setting-sources project --settings <設定> --allowedTools "Workflow,Write,Edit,Read"` に渡し、agent 1つのワークフローに `Write`（新規）・`Edit`・`Write`（上書き）を1回ずつさせ、見えた目印を `StructuredOutput` で返させる。結果は、返った目印3件が hook の記録と順番まで一致した。
- 同じ実行で見た入力の形: `agent_id` があり、`agent_type` は `workflow-subagent`。`tool_response` は、新規の `Write` が `type: "create"`・`originalFile` が null・`structuredPatch` が空、上書きの `Write` が `type: "update"`、`Edit` は `type` が無く、後の2つは `structuredPatch` に1要素（キーは `oldStart`・`oldLines`・`newStart`・`newLines`・`lines`）。
- 実物の hook での確認（同じ日・同じ版）: 着手の記録を置いた一時のリポジトリで `bin/tw-hook added-line-hook --agent-scoped` を掛け、ワークフローの agent に `Write` 1回と `Edit` 2回をさせた。コメントを足した `Edit` 2回では知らせの全文が agent の戻り値に載り、コードだけの `Write` では何も出なかった。
- 確かめていないこと: `Agent` で起こした委譲先に届くか、2.1.358 以外の版、実装役が知らせを読んで直す割合。
- 知らせだけにする理由: 残してよいコメントか、言い切りが正しいかは、語の一致では決められない。拒むと、残すべきコメントを書く編集まで止まる。
- 1回だけ出す理由: 同じファイルを直すたびに同じ行を出すと、委譲先の文脈を埋める。鍵はファイルの絶対パスと、前後の空白を除いた字の sha1。行番号は上の行を足すとずれるので鍵に入れない。印は `.tw/local/task-agent-shown-lines/<agent_id>` に sha1 だけを残し（行の字は残さない）、着手の記録が無くなると消える。1回の上限で「ほか n 行」に入った行も出した扱いにする。印を残せなければ何も出さない。
- 行の字を編集後のファイルから読む理由: 差分の字は、同じ編集で走る整形の hook が行をずらすと実物と合わない。番号の行の字が差分と違えば、その行は出さない。
- 制限: Python の docstring とコードの行末のコメントは、コメントの行に数えない（コメントの監査のスキルの数え方と同じ）。言い切りの語は並びの固定の一覧で、否定や引用の中の語も拾う。同じファイルの中で動かした行も、足した行として出る。
- 所要（2026-12-26、`Edit` 1回あたり、`handback-guard` と交互に各30回の中央値）: 作業先が同じリポジトリなら 116ms で `handback-guard` は 139ms、別のリポジトリなら 264ms で 317ms。当たる行が無ければ git も `bd` も打たず、89ms と 94ms。差は子プロセスの数（同じリポジトリで git 3回と6回、別のリポジトリで git 7回と12回・`bd` はどちらも1回）。
- 消えた名前の対象: 5字以上で、小文字の直後の大文字か `_`・`-` を含む識別子。ありふれた1語は、指す行がその名前のことを言っているとは限らないので外す。指す行は5行まで。
- 消えた名前の `git grep` は、識別子がコードの行から消えた編集でだけ打つ。
- 消えた名前の制限: 文字列の中と、コードの行末のコメントはコードの行に数えるので、そこに残る名前は出ない。移し先を後で書く移動は、書く前の知らせに一度出る。
- 消えた名前を足したあとの所要（2026-12-26、同じリポジトリで追跡ファイル約180本の一時のリポジトリ、`Edit` 1回あたり各30回の中央値）: 名前が消えて指す行を出す入力は 178ms、消えず当たる行も無い入力は 121ms。`git grep` だけは、追跡ファイル6938本の tsukumo で中央値 73ms（10回）。
