# Beads とトラッカー（同期の実装の記録）

WORKFLOW.md「Beads とトラッカー」から切り出した。トラッカーの同期（`tracker.py`・`beads.py`）を直すときに読む。
断りのない「…」の節名は WORKFLOW.md の節を指す。

**用意**: 用意の入口（WORKFLOW.md の用語）が打つ `scripts/core/init.py` が、主ブランチを出している作業ツリー（本体）で
`bd init --stealth -p gh`（トラッカーが `github`）か `-p t`（それ以外）を打つ。`hold` は組み込みの
状態 `deferred` に置く（独自の状態は GitHub では `status::` の label を持たない `open` の Issue として出るので使わない）。ドラフトも `deferred` に置き、
metadata `draft` で `hold` と見分ける。`.beads` は本体の根に1つで、
どの作業ツリーの `bd` も同じデータベースを読む。`--stealth` は `.git/info/exclude` で `.beads` を外し、
コミットも `AGENTS.md`・`CLAUDE.md` への書き足しもしない（**`--stealth` なしの `bd init` を打たない**。
両方を書き足して自動でコミットする）。ただし `--stealth` は利用者の `~/.config/bd/config.yaml` に `no-git-ops: true` を
書き足す（端末全体の設定）。`bd` を同時に何本も `init` すると、この設定ファイルの
ほかの値（使用状況の送信を止めた `metrics.disabled`）まで書き戻したことがあるので、`init` は1本ずつ打つ
（自己テストは `HOME` を一時ディレクトリへ向けて利用者の設定に触れない）。`github` なら人が `gh auth login`（`project` スコープ）と
`bd config set github.repository <owner>/<repo>` を済ませる。

**タスクの要素と Beads の保存先**（`beads.py` の docstring に抜粋がある）:

| タスクの要素 | Beads の保存先 |
| --- | --- |
| タスクID | `github`: 外は `GH-5`、Beads の中は `gh-5`（Issue 番号）。`なし`・`jira`: 外は `T-123`、Beads の中は `t-123`（接頭辞は小文字だけ）。`jira` で取り込んだ課題は外が `PROJ-123`、中が `proj-123` |
| 採番 | `github`: GitHub の採番（下の「GitHub への送り」の登録）。`なし`・`jira`: `bd create --id t-<n>`（同じ番号は1つしか作れない。負けたら次の番号で打ち直し、20回で `LOCKED`）。最後の番号は `bd kv` の `task-workflow.last-id`。候補は Beads の番号・`bd kv`・主ブランチの旧いアーカイブの最大（[legacy.md](legacy.md)） |
| 着手の登録 | `bd update --claim`（actor は作業ツリーの名前）。`claim` した時点の `HEAD` と枝は metadata `task_claim_head`・`task_branch` |
| `NOT_OWNER` | `done`・`release` の前に assignee が自分かを見る（`bd close` も actor が違えば拒む） |
| `todo`・`hold` | `open`・`deferred`（`bd ready` から外れる。GitHub では label `status::deferred`）。旧形式の `pending` も `hold` と読む（[legacy.md](legacy.md)） |
| `draft`（ドラフト） | `deferred` ＋ metadata `draft`（値 `Y`。GitHub には載らない） |
| 受付から来たドラフトの依頼の文 | metadata `intake_request`（`tw new --draft --intake-request` の逐語。空でなければ受付から来た印。GitHub には載らない） |
| ドラフトから進めた課題の出自 | metadata `from_draft`（値は `- 観点:` の観点か `不明`。GitHub には載らない） |
| `done`・`dropped` | `bd close`（`dropped` は label `cancelled` を足す。独自の状態 `cancelled` は依存を解決しないので使わない） |
| `difficulty`・`loopable` | metadata `difficulty`・`loopable`（GitHub には載らない。label `difficulty:`・`loopable:` は読まない） |
| `importance`・`urgency` | metadata `importance`・`urgency`（`high\|normal\|low`。無ければ `normal` で、振り分け前の判定に入れない。語彙の外は INVALID。GitHub には載らない） |
| hold の日付の解除の条件 | metadata `unlock_after`（`YYYY-MM-DD`。GitHub には載らない） |
| 種類（WORKFLOW.md「kind（種類）」） | label `kind:<種類>`（種類が無ければ label を置かない。`kind:` の label が語彙の外か2つ以上なら INVALID） |
| `dependencies` | `blocks` の依存（`bd create --deps`。後から変えるのは `tw edit --add-deps`・`--remove-deps` が打つ `bd dep add`・`bd dep remove`） |
| エピック（WORKFLOW.md「エピック」） | 型 `epic` の課題（`tw epic new`）と、子からの `parent-child` の依存（`tw new --epic` は `bd create --deps parent-child:<ID>`、`tw edit --epic` は `bd dep add --type parent-child`・`bd dep remove`）。親が2つ以上は INVALID。`github` では GitHub の sub-issue にも送る（下の「GitHub への送り」の「エピックの親子」） |
| `summary` | `title` |
| `## 完了条件` | `acceptance_criteria` |
| `## やること` | `notes` |
| `## やること` を作業より先に書いたかの記録（`first`・`after-work`・`registered`） | metadata `task_plan` |
| 登録時に `## やること` を書いたときの SHA と、着手時に比べた主ブランチの先端 | metadata `task_plan_base`・`task_plan_tip` |
| `ship` が送ったコミットの範囲（`<送る前の主ブランチの先端>..<送ったコミット>`。`NOTHING` では書かない。閉じた課題にも残る） | metadata `task_shipped` |
| `## 目的・背景`・`## 決まっていること`・`## 解くべき論点`・`## 注意`・`## 参考情報`・`## 介入` | `description`（見出しのまま）。`tw show` は枠の7節を空でもこの順に出し、`## 介入` があればその後ろに出す |
| `## 結果`（`- 振り返り:` を含む） | `## 結果` で始まる comment（最後のものが正） |
| フェーズの引き継ぎ（WORKFLOW.md「フェーズの引き継ぎ」） | `## 申し送り: <鍵>` で始まる comment（鍵ごとに最後のものが正。`tw relay` が書き・読む） |
| 登録から完了までの本文の差（振り返りの材料） | `bd history`（振り返りのフェーズのスキルが最初と最後の版の差を出す） |
| git に残る過去の `develop/task/` と `docs/history/` | 動かさない（[legacy.md](legacy.md)） |

**サイクルの各フェーズで Beads に起きること**（入口と流れの手順と tw-reference.md の「`tw` コマンドの参照」の補足）:

- **読む・書く**: `tw show T-xxx` で読み、`tw edit T-xxx` で直す（コミットも `ship` も要らない。引数は `tw edit --help`）
- **`done`・`ship`**: `done` は `## 結果` を comment に入れて label `ship:done`／`ship:dropped` を立てるだけで、
  `bd close` は `ship` が送り終えたあとに打つ（「マージ」）
- **取り残し**: 「status と着手の登録」の表
- **振り分け前**（番号でない ID か、`difficulty`・`loopable` が無い課題。Jira から
  取り込んだものなど）: `status` の `着手可否` が `TRIAGE` で、末尾の `triage` 行に出る。`claim` は
  `NOT_READY\tT-xxx\tTRIAGE`。人の確認つきで `tw adopt <ID> --difficulty … --loopable … --body-file …`
  （metadata `difficulty`・`loopable` を付け、`## 完了条件` を書き起こす。`jira` はキーの無い課題にだけ番号を振り、キーのある課題は
  キーの ID のまま（まだなら付け替える。行き先が既にあれば `TRACKER\tINVALID` の行を出して終了コード3で、
  番号も振らない）してから着手する
- **`status` の末尾**: `invalid` の次に `triage\t<件数>\t<ID>` が必ず、`jira` なら `jira_close` 行が付く

**トラッカー**（錠と本文は Beads が持ち、トラッカーは写し。**失敗はタスクの操作を止めない**——
`new`・`edit --epic`・`ship`・`sync` は `TRACKER\tFAILED\t…` の行を足して終了コードは
そのまま。打ち直しは `tw sync`。`claim`・`release`・`--epic` の無い `edit`・`adopt`・`done` は GitHub に書かない。
`bd github` は GitHub に届かなくても終了コード0を返すので、`tw` は
`--json` の `stats.errors` と `Warning: Failed` の行で失敗を見る。1件の `new` の反映は、始めから
25 秒で打ち切って `TRACKER\tFAILED` にする（`bd` の内側の再試行は外から切れないので時間で切る。Beads への
書き込みは残るので、`tw sync` で打ち直す。`ship`・`sync` の全件は期限なし。環境変数
`TASK_WORKFLOW_TRACKER_TIMEOUT`〔秒〕で1件の上限を変えられる）:

| 方式 | すること | しないこと |
| --- | --- | --- |
| `github` | Beads から送るだけ（GitHub 側の変更は取り込まない。下の「GitHub への送り」）。書くのは `new`（`gh` なら Issue を立てて採番、`t` なら作った1件を `bd github push <ID>` で送る）と、`edit --epic`（親子の sub-issue だけ）と、`ship`・`sync` だけ。`ship`・`sync` は、`gh` なら変えた課題（送った時刻が無いか `updated_at` がそれより新しい）だけを `bd github sync --push-only --issues <ID,…>` で送り（`bd` の `github.last_sync` が無いと全件が更新対象になり遅いため）、`t` なら全件を `bd github sync --push-only` で送る。そのあと Project の Status 欄を `gh api graphql` で書く（`deferred` → `Pending`〔ドラフトも。`open` に戻っていても印 `draft` があれば `Pending`〕、`open` → `Todo`、`in_progress` → `In progress`、閉じた → `Done`、`cancelled` → `Cancel`。Project に無い Issue は足す）。`bd` は Status 欄を触らない。token は `GITHUB_TOKEN` が無ければ `gh auth token` | `bd` の pull 系（`--pull-only`・引数なしの `bd github sync`）。`gh project` のコマンド（`item-list` は入れ子の上限で1回約101点かかり、どれも持ち主の照会を足す）。Status 欄を読んで合わせる（人が Project で変えた Status は、次にその課題の Beads の状態が変わるまで戻らない） |
| `jira` | `tw sync`（と各操作のあと）で `bd jira sync --pull` だけ。取り込んだ課題の ID は `issue_prefix` の hash（`t-aby`。数字だけにもなりうる）なので、`external_ref`（`https://<site>/browse/PROJ-123`）のキーと ID が違う振り分け前の課題を `bd rename` で `proj-123` にする（行き先が既にあれば付け替えず `TRACKER\tINVALID\t<ID>\t<行き先> が既にある（付け替えない）`。`bd rename` は接頭辞が `issue_prefix` と違っても通り、次の取り込みは `external_ref` で同じ課題に当てる）。ローカルで閉じた Jira の課題（`external_ref` あり）には label `jira:close` を付け、`status` の `jira_close` 行に出す。人が Jira で閉じたら `tw jira-closed T-xxx` で外す | Jira へ書く（`--push`・引数なしの `sync`）。状態は人が Jira で変える |
| `なし` | 何もしない（`tw sync` は `NOTHING`） | ― |

**Status 欄の記録**（GraphQL の枠は1時間に5000点・アカウント単位で、点数は要求の上限で数えられる）:
Project・Status 欄・選択肢の ID は `bd kv` の `task-workflow.project` に記録し、記録で書いて落ちたら（欄や
選択肢を作り直したとき）1回だけ読み直す。Issue ごとの項目 ID と最後に書いた Status は
`task-workflow.project-item.<Issue 番号>`（課題ごとの1キー。値は `{"item", "status"}`。1つの JSON にまとめると
`bd kv` の1値の上限を超える）に記録する。Beads の状態から決まる Status が記録と同じ課題には
触らない。項目 ID が記録に無い課題は Issue の `projectItems(first: 10)` だけを引き、記録の無い課題が10件を
超えるとき（最初の1回）は Project を `items(first: 100)` の `id`・`content.url`・`fieldValueByName("Status")`
だけで一巡して記録を埋める。Issue の読み書きと二重に立てないための一覧は REST で、GraphQL の枠を食わない。

**Jira の方式は本物の Jira で試していない**（サイトとトークンが要る）。取り込んだ課題の ID・`external_ref` の形と、
付け替えたあとの取り込みが同じ課題に当たることは、`jira.url` を手元の偽の HTTP サーバへ向けた `bd` で確かめた。`bd jira sync --pull` が
ローカルで閉じた課題をどう扱うか（開き直すか）は未確認で、試すときは人に用意を頼む。

**GitHub への送り**（`github` のとき。`bd` 1.3.0 の実測に合わせた形）:

- **登録**（`tw new`）: `bd create --id gh-new-<作業ツリーの名前>-<時刻>`（仮の ID。`bd` の採番は
  数字だけの hash になりうるので使わない）→ `bd github push <仮の ID>` → `external_ref` の末尾の番号 →
  `bd rename <仮の ID> gh-<番号>`（依存・comment・履歴ごと付け替わる）→ もう一度 `bd github push`（付け替えも
  Beads の更新なので、前回の同期の時刻を進めておく）。push で落ちたら仮の ID のまま
  `TRACKER\tFAILED` を出し、`tw sync` が push と付け替えをやり直す。立てた直後に上限で落ちて番号が
  Beads に無い仮の ID は、送り直す前に題・本文が同じ Issue があればその番号を `external_ref` に記録するだけにし
  （Issue を2つ立てない）
- **写る欄**（Beads → GitHub の向きだけ）: `title` → 題、`description` → 本文、label → label（`ship:*`・
  `cancelled` も）、`open`／`closed` → 開閉、`in_progress`・`deferred` → label `status::in_progress`・
  `status::deferred`。`acceptance_criteria`・`notes`・comment（`## 結果`・`## 申し送り:`）は Beads だけに置き、GitHub には出さない
- **エピックの親子**（Beads → GitHub の向きだけ。GitHub 側の付け替えは取り込まない）: Beads の親を GitHub の
  sub-issue に合わせる（`addSubIssue`・`removeSubIssue`）。契機は `new`（`--batch` も）・`edit --epic`・`sync`・`ship`。
  子ごとに最後に送った親の Issue の URL を `bd kv` の `task-workflow.sub-issue.<子の Issue 番号>` に記録し、
  Beads の親と記録が同じ子には `gh` を打たない。外すのは `tw` が付けた親子（GitHub の今の親が記録と同じ）だけで、
  人が付け替えた親子は残して記録だけ消す。失敗した子は記録を変えず `TRACKER\tFAILED` を出し、次の `sync` が送り直す
- **タスクの操作**（`claim`・`release`・`edit`・`adopt`・`done`・`hold`）: GitHub に書かない（`edit --epic` の親子だけが例外）。
  Beads が正で、GitHub は `ship` か `tw sync` までずれる
  （`claim` の直後に label `status::in_progress` や担当者は付かず、Status 欄は間に `sync` を挟まなければ `In progress` を経ず `Done` へ1回で変わる）。
  送るのは `new`・`edit --epic`・`ship`・`sync` だけ。GitHub で人が立てた・閉じた・直した Issue は Beads に入らない
- **`tw sync` の順**: 題・本文が同じ Issue の番号を記録する → 前回の送りより後に変えた課題だけを
  `bd github sync --push-only --issues <ID,…>` で送る（無ければ打たない）→ 仮の ID を付け替える →
  送りの印と違う着手中の課題をまとめて送り直し（1回の `bd github push <ID>…`）、届いたら
  その課題の送りの印を書く → Status 欄を書く → エピックの親子を合わせる
- **重ねて打った `tw sync` は錠で1本にする**: 台帳の `sync.lock` を持つ1本だけが走り、後から来た `tw sync` は待たず `BUSY\tsync\t<持ち主の情報>` を出して終了コード5で返る（持ち主のプロセスが無い古い錠は壊さず、行に添えて人に委譲する）。ほかのコマンド末尾の送りは錠に包まない

**Jira の方式との違い**:

| | `github` | `jira` |
| --- | --- | --- |
| タスクID | Issue 番号（`GH-5`） | 取り込んだ課題は Jira のキー（`PROJ-123`。取り込みの直後に `external_ref` のキーへ付け替える）、ローカルで `tw new` した課題は `tw` の採番（`T-123`）で、混ざる |
| 登録 | Issue を先に作って番号を得る | Beads だけに作る（Jira に書かない） |
| 同期の向き | Beads から送るだけ | 取り込みだけ（`bd jira sync --pull`） |
| 状態を変える場所 | Beads（GitHub での変更は入らない） | Beads。Jira で閉じるのは人（`jira_close`） |

**バックアップ**: `.beads` は git の外なので、タスクの記録は git の履歴に残らない。`tw ship` の
最後と `tw backup` が、保存先へ `bd backup sync`（Dolt の履歴ごと。保存先が未設定なら
`bd backup init <保存先>/dolt`）と `bd export -o <保存先>/issues.jsonl` を取る（`BACKUP\tOK|FAILED\t<保存先>`）。
**保存先がリポジトリの中なら取らない**——`bd export` の JSONL には作成者のメールアドレス（`owner`）が
入るので、公開リポジトリにコミットされうる場所へ置かない。戻すのは `bd backup restore`（人が行う）。
保存先が `.beads` と同じディスクなら、`tw config-doctor` が `WARN_BACKUP_SAME_DISK` で知らせる。

**触らないもの**: `bd metrics`（端末全体の設定）、`bd reclaim`、`bd init` の `--stealth` なし。
