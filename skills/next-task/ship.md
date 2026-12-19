# マージ

| 入力 | 返すもの | 守る関門 |
| --- | --- | --- |
| タスクの ID | `tw finish` の最後の行 | `tw ship` |

完了にしてコミットして送る手順 1 と、送ったあとを読む手順 2。`SKILL.md` の「マージ」から読まれる。
止まったときの表と `COMMITS_SINCE_CLAIM` の扱いは同じディレクトリの `ship-stopped.md`・`commits-since-claim.md`。

1. **完了にしてコミットして送る**: `tw finish` が `tw done`・コミット・`tw ship` を順に打つ。
   `## 結果`（正典「結果の書き方と知見の保存先」。3行程度、自分のコミットのハッシュは書かない）を標準入力で渡す:

   ```bash
   tw finish T-xxx --reflection none --result-file - --message '<何をしたか>' <<'EOF'
   - 検証コマンド: 1204 pass / 0 fail（+9）
   - 規約: coding-standards「テスト」
   - 規約の指摘: 0
   - 振り返り: 兆候なし
   EOF
   ```

   台帳の `reflection` は `--reflection` が決める（`## 結果` の `- 振り返り:` の行は人向けの表示。`--reflection` を渡せば機械はこの行を見ない。無いときだけ従来どおりこの行から読む）。
   振り返りが兆候なしなら `none`、ドラフトを登録したか兆候に当たったなら `some`、振り返りを通らなかった（並びに振り返りのフェーズが無い）なら `skipped`。
   並びに振り返りのフェーズが無く振り返りを通らなかったときは、`--reflection skipped` を打ち、`- 振り返り:` の行を `- 振り返り: 設定で外した` にする。

   完了条件に印 `[目視]` の項目があるときは レビュー役の `- 目視:` の行を写した `- 目視: <見比べた画像のパス> を <完了条件の行> と見比べて可` の1行を足す。

   **必須行**: `--dropped` でない `tw done`・`tw finish` は、`## 結果` に `- 検証コマンド:`・`- 規約:`・`- 規約の指摘:`・`- 振り返り:`
   （完了条件の項目の頭に印 `[目視]` があれば `- 目視:` も。語「目視」を含むだけでは要らない）の行が無いと、終了コード 2 で何も書かずに欠けた行の名前を出して拒む。
   `- 検証コマンド:` だけは、行が無く台帳の直近の `tw verify` が `VERIFIED`・`VERIFIED_UNSTAMPED` なら tw が `- 検証コマンド: 通過（直近の tw verify が通過）` と補う（件数を書くなら自分で書く）。
   `- 委譲すること:`・`- 取り下げた指摘:` は、あるときだけ書く。`--dropped` は理由だけでよい。

   返却は Beads に残らないので、規約の2行を `## 結果` に写す（欠けると上の検査が拒む）。
   実装役の最後のフェーズの返却の `- 規約:` の行をそのまま `- 規約: <読んだ節の名前>`（読まなかったら `- 規約: なし`）として写し、
   レビュー役の `- 指摘:` のうち `規約:` で始まる行を差し戻しの回をまたいで数えて `- 規約の指摘: <件数>` として写す。

   `dropped` にするときは `--dropped` を付け、理由を結果に書く。コミットは作業のファイルだけ（`DONE` は `## 結果` を stage しない。振り返りのドラフトも入れない）。
   `--add` を省くと通常のファイルが個別に `git add` されて1コミットになる（`git add -A` は使わない）。`--add` は意図と違うときだけ、ファイルごとに繰り返す。
   `--message` は `<何をしたか>` だけを渡す（`T-xxx:` は tw が付ける）。末尾の署名は正典「コミットメッセージ」に従って入れる。
   知見は `## 結果`・`## 注意`・正典の docs・新しいタスクへ置く。`tw finish` は `tw done`・コミット・`tw ship` の行をそのまま並べ、
   止まる行（`NOT_OWNER`・`CONFLICT` など）が出たら以降を打たず、`${CLAUDE_SKILL_DIR}/ship-stopped.md` の表で読む。出力の読み方は次の表。

   | 出力 | すること |
   | --- | --- |
   | `NO_COMMIT` | 差分が無い。コミットせず ship へ進む（`tw ship` が `NOTHING` を返して閉じる） |
   | `UNADDED\t<パス>` | コミットのあとに作業ツリーへ残った変更（`--add` で渡さなかったもの）。要るなら `--add` で明示して送り直す |
   | `SKIPPED\t<パス>\t<symlink\|submodule>` | `--add` 省略時に除いた symlink・サブモジュール（`.gitmodules` は URL の変更だけでも `submodule`）。作業ツリーに残り、続く `tw ship` が `DIRTY` で止まる。サブモジュールは新しくして送り直すか、意図してコミットするなら `--add` で明示する。symlink は `.gitignore` に入れるか消すかを人が決める |
   | 先頭が `CHANGED_AFTER_ACCEPT` | 並びのレビューより後ろの独自のフェーズが、レビューしたあとの作業ツリーを変えている（何も書かれていない）。その差分を戻して打ち直すか、変更を残すならもう一度レビューを通してから打ち直す |
   | `DONE` の次に `COMMITS_SINCE_CLAIM`（終了コード12） | `tw done` は済んだまま、コミットも `tw ship` も打たずに止まる。`${CLAUDE_SKILL_DIR}/commits-since-claim.md` に従って判断し、同じ `--message` で `tw finish T-xxx --resume --message '<何をしたか>'` を打つ（`--result-file` は要らない。`RESUMED` を出し、コミット→`tw ship` まで進む） |
   | `ALREADY_DONE`（終了コード4） | `--resume` なしで `tw finish`・`tw done` を打ち直した。`${CLAUDE_SKILL_DIR}/ship-stopped.md` の表で読む |
   | `OPEN_SPAN\tT-xxx\t<フェーズ>` | `start` だけで `end` の無いフェーズ（出力のみ。終了コードは変わらない）。手順の打ち漏れの印なので完了報告に写す。`sync` の start・end は `tw finish`／`tw ship` が自分で出す |

2. **送ったあとを読む**: 手順 1 の `tw finish`（`COMMITS_SINCE_CLAIM` で止まったあとは `tw finish --resume`）の出力の最後の行（`tw ship` の判定）で分ける。

   | 出力 | すること |
   | --- | --- |
   | `SHIPPED`・`NOTHING` | 完了。`kept=feature/T-xxx` が付いていたら、枝を消せなかったことを報告して人に委譲する（消さない）。続く行に `NOT_CLOSED`・`TRACKER\tFAILED`・`BACKUP\tFAILED` があれば、行を添えて報告する（送れてはいる。`TRACKER` は `tw sync` で打ち直せる） |
   | それ以外 | `${CLAUDE_SKILL_DIR}/ship-stopped.md` の表に従う |

   `/loop` を続けるかは `${CLAUDE_SKILL_DIR}/completion-report.md` の「`/loop` の続行判断」で決める。push はしない。
