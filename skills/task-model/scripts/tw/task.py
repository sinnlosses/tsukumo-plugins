#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# 宣言が無いと Python 3.9 が、長い日本語の行の読み込み位置によって「Non-UTF-8 code」で落ちる。
"""Beads に置いたタスクの運用を操作する入口コマンド。

使い方: tw <status|new|epic|claim|release|hold|done|ship|finish|land|config|config-doctor|show|find|edit|plan-check|plan-phases|verify|verify-check|accept|brief|pause|step|lap|loop-check|lanes|flow-result|metrics|adopt|sync|backup|jira-closed|commit-guard|handback-guard|work-repo-guard|ask-guard|lap-hook|added-line-hook|accept-hook|lane-hook|ref-guard> ...

plugin の `bin/tw` から呼ぶ。`commit-guard`・`handback-guard` の
`--agent-scoped` は plugin の `hooks/hooks.json` が付け、入力に `agent_id` があるとき（サブエージェント）だけ関門を掛ける（`commit-guard` は主のセッションの書き込みの `bd` だけ例外）。
`ask-guard` は `--agent-scoped` を持たず、主のセッションにもサブエージェントにも掛かる。
スキル側の呼び方の正典は task-model の tw-reference.md「`tw` コマンドの参照」。

出力は常に stdout（先頭語で種類を判定する TSV）、stderr は使い方の誤りだけ、
終了コードは tw-reference.md の表のとおり。データの不備で traceback を出さない
（traceback は「環境の故障」の通知として取っておく）。ここは引数を解釈して、
`tw_*.py` のサブコマンドへ振り分けるだけ。
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "core"))

import accept_hook
import added_line_hook
import ask_guard
import beads
import commit_guard
import handback_guard
import lane_hook
import lanes
import lap_hook
import layout
import gitinfo
import metrics
import ref_guard
import taskfile
import tracker
import tw_accept
import tw_base
import tw_brief
import tw_claim
import tw_config
import tw_edit
import tw_finish
import tw_flow_result
import tw_handback
import tw_hold
import tw_lanes
import tw_loop
import tw_maint
import tw_new
import tw_relay
import tw_ship
import tw_status
import tw_verify
import work_repo_guard


HOOK_NOTE = """commit-guard・handback-guard・ask-guard は Claude Code の hook の取り決めに従う: 出力は TSV でなく JSON で、終了コードはいつも0。
読めない入力も何も出さずに通す。タスク運用を始めていないリポジトリ・git の外でも打てる。

この3つの hook を `tools`・`permissions.deny` で置き換えられない理由は task-model の hook-rationale.md、3つが拒むもの・掛かる口は tw-reference.md「hook の関門」節。"""

SUBCOMMAND_HELP: dict[str, tuple[str, str]] = {
    "status": (
        "一覧（読むだけ。done/dropped は件数だけ。`--all` で行も）。",
        r"""一覧（読むだけ。done/dropped は件数だけ。`--all` で行も）。`--check` は検証コマンド向けの判定で、Beads の課題がこの運用の形（状態・`difficulty`・`loopable`・題）に読めないものがあれば `INVALID`、無ければ `OK`（本文の枠は見ない。枠は `new`・`adopt`・`edit` が書くときに検査する）。`--claims` は一覧の代わりに、この作業ツリーが着手を登録したタスクを 1行の JSON `{"claims": [{"task", "stage", "claim"}, …]}` で出す（`tw` の「stdout は先頭語の TSV」の例外。着手なしは `{"claims": []}`、2件以上なら全部）。`task` は表示のタスクID、`stage` は最後の `claim` 以降の最後の `lap` のフェーズ（無ければ `null`）、`claim` は Beads の `started_at`（`claim` し直すと変わる、着手の同一性の鍵）。`--claims` を付けると一覧の旗（`--all`・`--check`）は読まない。`--lanes` は一覧の代わりに、登録簿のレーンを `LANE\tT-xxx\t<状態>\t<作業ツリー>\t<起点>` で1行ずつ出す（状態は着手の記録があれば `ACTIVE`、無ければ `LEFTOVER`、作業ツリーのディレクトリが無ければ `GONE`。レーンが無ければ何も出さない。一覧の旗は読まない）

出力: 行 `id/status/difficulty/loopable/dependencies/着手可否/印/summary/作業先/エピック`（作業先は metadata `work_repo`、エピックは子から親への `parent-child` の依存の親で、どちらも無ければ `-`。summary は8列目のまま。エピック〔Beads の型 `epic`〕は行・`counts`・`ready`・`triage` に出さない。ドラフトは status が `draft`・着手可否が `DRAFT`。候補〔label `candidate` のドラフト〕は `--all` でも行に出さない）、`---` の後に `counts`（ドラフトの件数は `draft=` で、候補は数えない）・`ready`（ドラフトは数えない）・`todo_loopable`・`stale`・`invalid`・`unlockable\t<件数>\t<ID,…|->`（解除の条件を照合できる `hold`: 依存と metadata `unlock_after` の少なくとも一方を持ち、依存がすべて解決済みで、`unlock_after` が今日以前のもの。状態と着手可否の `HOLD` は変えない）・`triage\t<件数>\t<ID>`（振り分け前の課題。TRACKER.md の「サイクルの各フェーズで Beads に起きること」）・`CANDIDATE\t<件数>\t<ID>`（候補。無ければ `-`）・閉じていないエピック1件ごとの `EPIC\t<ID>\t<done・dropped でない子の数>/<子の数>\t<題>`・（`jira` なら）`jira_close`・（横断の振り返りの時期なら）`retrospect_due`。`retrospect_due\t<最後の記録の日付>\t<経過日数>d` は `docs/history/retrospect.md` の見出しの日付（主ブランチの版と作業ツリーの版の遅いほう）から7日以上経ったときに出る。記録が無いあいだは台帳の `flow/` の最も古い出来事から7日以上で `retrospect_due\t-\t<経過日数>d`（`flow/` が無ければ出ない）""",
    ),
    "new": (
        "採番して Beads に課題を作る（コミットしない）。",
        r"""採番して Beads に課題を作る（コミットしない。採番は TRACKER.md の「タスクの要素と Beads の保存先」）。`--draft` はドラフト（WORKFLOW.md の「ドラフトの課題」）を作る: 本文は「タスクの本文」のドラフトの緩い検査で見て、`deferred` と metadata `draft`=`Y` で作り、`task_plan_base` は記録しない。`--hold` と同時は何も作らずに終了コード2。`--intake-request=<文>` は受付の依頼の文を1字も変えずに metadata `intake_request` に書く（どの出力にも出さない。`--draft` が無い・空白だけ・`--batch` との併用は何も作らずに終了コード2）。`--hold` は本文の `## 解除の条件` に中身（無い・空・「なし」・4行以上は不可）が要り、無ければ何も作らずに終了コード2（`--batch` の `hold` も同じ）。ドラフトの本文に `- 観点:` の行があって観点が語彙（`skills/retrospect/detail.md` の7観点と、横断の振り返りの4観点）の外か、色が赤・黄以外なら何も作らずに終了コード2。`--candidate <SIGNAL の種類> <場所>` は黄1件のドラフトを候補（label `candidate`、metadata `candidate_signal`・`candidate_place`）で登録する。場所はファイル単位で比べ、囲みの `` ` ``・頭の `./`・末尾の `×N`・`:<行>` を落として記録する。`--draft` が無い・`- 観点:` の行の色が黄でない（赤は候補にせず登録する）・値が空かタブ・改行を含めば何も作らずに終了コード2。同じ（`- 観点:` の観点・SIGNAL の種類・場所）の候補が28日以内にあれば、新しい課題は作らず、最も古い候補の label `candidate` を外して承認の列へ上げ、渡した本文を見出し `## 再発` の comment に入れて `PROMOTED\tT-xxx\t<観点>\t<SIGNAL の種類>\t<場所>` を出す（`--deps`・`--fixes`・`--reverts`・`--kind` はそのとき使わない）。以下は `--draft` でないとき。`--difficulty opus` で `## 解くべき論点` が空か「なし」なら何も作らずに終了コード2（`adopt` も同じ）。`--difficulty`・`--loopable` は metadata `difficulty`・`loopable` に書く（label は付けない）。`--importance`・`--urgency`（`high|normal|low`）は省けば書かず（読むときは `normal`）、metadata `importance`・`urgency` に書く（`--batch` には無い）。`--kind` は種類（WORKFLOW.md の「kind（種類）」の語彙）を label `kind:<種類>` で付ける（省くと付けない。`--draft` でも付けられる）。`--epic <ID>` は既存のエピック（`epic new` で作った課題）の子として、子からエピックへの `parent-child` の依存を `bd create --deps parent-child:<ID>` で付ける（ID は変わらない）。形の違う ID・Beads に無い ID・型が `epic` でない ID・閉じたエピックは何も作らずに終了コード2。`--deps` にエピックがあっても何も作らずに終了コード2（エピックへは `--epic` で付ける）。`## やること` の中身が要る（空にできるのは `--hold` だけ。フェーズの形に沿わない・`### 名指すファイル` が無い・形が違う・パスが木に無い・`### 作業先` が1行でない・登録簿〔WORKFLOW.md「作業先の登録簿」〕の名前でも絶対パスでもない・登録簿に無い名前・絶対パスが git のリポジトリの根でなければ、何も作らずに終了コード2。`### 作業先` の名前が登録簿にあってパスが引けなければ、何も作らずに `MISSING\t作業先 <名前>`・終了コード6。`adopt`・`edit` も同じ）。中身があれば、計画のリポジトリ（`### 作業先` があればそこ）の `HEAD` と主ブランチの分かれ目の SHA を metadata `task_plan_base` に記録する。`--fixes <ID,…>` は、この課題が直すマージ済みの元のタスクを metadata `fixes` にカンマ区切りで置き（`--draft` とも組める。形の違うIDと Beads に無いIDは何も作らずに終了コード2）、`CREATED` のとき台帳に `new` の出来事（`fixes` つき）を足す。`tw metrics` の `fix_within_7d` がこれを数える。`--reverts <ID,…>` は、この課題が戻す元の介入を metadata `reverts` にカンマ区切りで置く（`--fixes` と同じ検査で、`--batch` には無い）。振り返りの介入の判定は、どれかの課題の `reverts` に名指された介入と、`reverts` を持つ課題そのものを数えない。`--batch <JSON>` は複数件をまとめて登録する（単件の引数とは同時に使えず、打てば終了コード2）: JSON は要素（`summary`・`difficulty`・`loopable`・`body_file`〔JSON のあるディレクトリからの相対か絶対。`-` は不可〕と、あれば `deps`・`fixes`〔文字列の配列〕・`hold`・`kind`・`epic`〔既存のエピックの ID だけで `@<n>` は受けない〕）の配列。`deps` には既存のIDと、同じ配列の前の要素を指す `@<n>`（1始まり）を混ぜてよい。先に全要素を単件と同じ検査にかけ、1つでも落ちれば何も作らず終了コード2（どの要素かを標準エラーに出す）。通れば順に作って要素ごとに `CREATED` を出し、トラッカーへの反映（`TRACKER`）は最後に1回だけ行う（`github` では Issue を立てる・付け替える・Status 欄を書くのを全件まとめて行う）。作る途中で失敗したら、作った分は残して反映し、続きは作らず `NOT_CREATED\t@<n>\t<題>` の行を出して終了コード4

出力: `CREATED`・`LOCKED`（20回打ち直しても番号が取れない）・`NOT_CREATED`（`--batch` で作れなかった要素）・`MISSING\t作業先 <名前>`（終了コード6）""",
    ),
    "epic": (
        "エピックを Beads の型 `epic` の課題で作る（コミットしない）。",
        r"""`epic new --summary <題>`: エピック（WORKFLOW.md の「エピック」）を Beads の型 `epic` の課題で作る（コミットしない）。本文・`difficulty`・`loopable` を持たず、着手しない（`claim` は `NOT_READY\t<ID>\tTRIAGE`）。採番は `new` と同じ（`github` の `issue_prefix` `gh` なら仮の ID で作って Issue 番号へ付け替える）。題が空か改行を含めば何も作らずに終了コード2。タスクをエピックに付けるのは `new --epic`・`edit --epic`。`ship` が最後の子を閉じたらエピックも閉じる

出力: `CREATED\t<ID>\tbeads:<Beads の ID>`・`TRACKER` の行・`LOCKED`（20回打ち直しても番号が取れない）""",
    ),
    "claim": (
        "clean・未送りなしを確かめ、主ブランチへ追い付き、印を立てる。",
        r"""clean・未送りなしを確かめ、主ブランチへ追い付き（主ブランチが `HEAD` の祖先なら `merge` を打たない）、印を立て（`.tw/local/task-open-claims/T-xxx` の記録も置く）、共有の git dir の `hooks/reference-transaction` に `ref-guard` の殻を置き（`core.hooksPath` があるときと印の無い利用者の hook があるときは置かない。置かなかったときと、置いても効かないとき〔効かない場面は tw-reference.md「hook の関門」節〕は標準エラーに `ref-guard:` の1行を出す。出力と終了コードは変えない）、設定の `branch` が `既定`・`作業ブランチを切る`（無ければ `既定`）なら枝を切る。`## やること` の `### 作業先` が別のリポジトリなら、印を立てる前に作業先の本体で枝（タスクIDの小文字）の作業ツリーを `git worktree add -b` で作り（在れば作らない。道は `brief` と同じ）、その `.tw/local/work-home` にホームの本体の根と登録簿の名前を書く（作れなければ印を立てずに `INVALID\t作業先の作業ツリーを作れない（<理由>）`・終了コード3。`TAKEN` でも作った木は消さない）。また、その本体（`git worktree list` の先頭）の `git status --porcelain` のパスを `.tw/local/task-main-dirty/T-xxx` に記録する（`accept` が本体の汚れを分けるのに使う。記録できなければ標準エラーに `main-dirty:` の1行を出し、出力と終了コードは変えない）。追い付くか枝を切るのに `.git` へ書けなければ、印を立てる前に `GIT_READ_ONLY` で止まる。印は `bd update --claim`（actor は作業ツリーの名前）で、`claim` した時点の `HEAD` と枝を metadata `task_claim_head`・`task_branch` に記録する。登録時の計画の記録があれば、名指したファイルが記録から主ブランチの先端までに変わったかを判定し（変わっていても、満たす完了条件の欄があり覆いが保たれ、名指したパスが先端の木に残り、差分の追加・削除行にフェーズの本文の識別子が出なければ古くない）、比べた先端を metadata `task_plan_tip` に記録し、古くなければ印に `registered` を残す（出力は変えない）。ドラフトは何もせずに `NOT_READY\tT-xxx\tDRAFT`（終了コード4）。`再開` の引き継ぎつきで2回止まったタスクは掴まず `hold` にして `HELD_STUCK\tT-xxx\t<回数>`（終了コード4）を出す。`--lane` は起点の作業ツリーから、同じリポジトリのタスク用の作業ツリー（枝はタスクIDの小文字）を主ブランチの先端から作り、サブモジュールの更新と設定 `lane_setup` で用意し、着手をその作業ツリー側に登録する（起点は clean を求めない。別のリポジトリが作業先のタスクは `INVALID`。作る・用意が失敗したら作業ツリーも枝も残さず `INVALID\t並行の作業ツリーを用意できない（<理由>）`・終了コード3）。登録簿は台帳の根の `lanes/T-xxx.json`

出力: `CLAIMED\tT-xxx\t<場所>\tbranch=<枝>\tflow=<script|pstack>`（`flow=` は設定の `flow` をタスクの `difficulty` で解いた流れで、台帳の `claim` の欄 `flow` と同じ値。`--lane` では末尾に `\tlane=<作業ツリーのパス>`）・`TAKEN`・`NOT_READY`・`HELD_STUCK`・`DIRTY`・`UNSHIPPED`・`GIT_READ_ONLY`""",
    ),
    "release": (
        "印（`bd unclaim`）と `task-open-claims/T-xxx` の記録を消すだけ（本文は戻さない）。",
        r"""印（`bd unclaim`）と `task-open-claims/T-xxx` の記録を消すだけ（本文は戻さない）。`--force` は人が取り残しを片付けるときで、記録は印の持ち主の作業ツリーのものを消す（その作業ツリーが消えていれば何もしない）。担当者が無い `in_progress` の印も `--force` で外せる（status を `open` に戻す）

出力: `RELEASED`（未コミットの変更が残れば続けて `LEFTOVER\tT-xxx\t<件数>`。作業ツリーは書き換えない）・`NOT_CLAIMED`・`NOT_OWNER`""",
    ),
    "hold": (
        "判断待ちのタスクを着手から外して `hold` にし、`## 注意` に論点を足して、`/loop` が続けられるかを出す。",
        r"""判断待ちのタスクを1回で外す（WORKFLOW.md「loopable」の「`hold` との違い」）。この作業ツリーが着手を登録した `in_progress` なら、先に `release` と同じく印を外す（他の作業ツリーの印なら何も書かずに `NOT_OWNER`、終了コード4）。続けて status を `hold` にし（すでに `hold` ならそのまま）、`--reason-file`（`-` で標準入力）の論点を `## 注意` の最後に足す（いまの中身は残し、空か「なし」なら置き換える）。`--unlock-file`（`-` で標準入力。`--reason-file` と両方は `-` にできない）の中身は `## 解除の条件`（何が決まれば `todo` に戻せるか。`## 介入` の前）の中身を置き換え、省けばいまの節を残す。着手していない `todo` は印を外さずに同じく書く。`--unlock-after <YYYY-MM-DD>` は日付の解除の条件を metadata `unlock_after` に書く（`-` は外すだけ、省けば残す）。論点が空・行頭の `## ` を含む、`--unlock-after` が `-` でも `YYYY-MM-DD` の実在する日付でもない、または書いたあとの `## 解除の条件` が無い・空・「なし」・4行以上なら、印も外さず何も書かずに終了コード2。ドラフト・`done`・`dropped`・無い ID は何も書かずに `NOT_READY`（終了コード4）。書いたら台帳の `flow/` に `hold` を1行足し、一覧を取り直して `READY` かつ `loopable: Y` のタスク（自分は `hold` なので入らない）を数える

出力: 外したときは先に `RELEASED`、続けて `HELD\tT-xxx` と `CONTINUE\tY\t<件数>`（1件以上）か `CONTINUE\tN\t0`。`NOT_OWNER`・`NOT_READY`""",
    ),
    "done": (
        "`## 結果` を comment に入れ、label `ship:done`／`ship:dropped` を立てる。",
        r"""`## 結果` を comment に入れ、label `ship:done`／`ship:dropped` を立てる（`--reflection none|some|skipped` を渡すと、台帳の `done` の `reflection` はその値になり `## 結果` の `- 振り返り:` の行を見ない。渡さなければその行から決める（読み方は WORKFLOW.md「結果の書き方と知見の保存先」）。ほかの値は終了コード2。`--dropped` でなければ `## 結果` に `- 検証コマンド:`・`- 振り返り:`（と、完了条件の項目の頭に印 `[目視]` があれば `- 目視:`。語「目視」を含むだけでは要らない）の行が要り、欠ければ何も書かず欠けた行の名前を標準エラーに出して終了コード2。`- 検証コマンド:` だけは、行が無く台帳の直近の `verify` が `VERIFIED`・`VERIFIED_UNSTAMPED` なら件数なしの行を tw が補う。stage もコミットもしない・印は残す。`bd close` は `ship` が打つ）。`task-open-claims/T-xxx` の記録は消すので、このあとのコミットを `commit-guard` は拒まない。本文が枠（`## 結果` を除く7節）と違えば書かずに `INVALID`（終了コード3）。`claim` した時点の `HEAD` より後に、主ブランチに無いコミットがあれば `DONE` に続けて知らせる（`commit-guard` をすり抜けたコミットの事後の知らせ。記録の無い古い印では出さない）。`.git` に書かないので、読み取り専用の `.git` でも通る。ドラフト（印は立たない）に `--dropped` を打つと、`## 結果` を comment に入れ、label `cancelled` を足して `bd close` までその場で打つ（`claim`・コミット・`ship` は要らず、着手の記録と `COMMITS_SINCE_CLAIM` は見ない）。ドラフトに `--dropped` なしで打つと `NOT_READY\tT-xxx\tDRAFT`（終了コード4）

出力: `DONE`（`COMMITS_SINCE_CLAIM` が続くことがある。ドラフトは `DONE\tT-xxx\tbeads:<id>\tドラフトを閉じた`）・`NOT_OWNER`・`NOT_READY`・`INVALID`""",
    ),
    "ship": (
        "rebase → （付け替えたら）検証 → ff-only で送り、自分の印を `bd close` する。",
        r"""rebase → （付け替えたら）検証（`verify`。`verify_before_ship` があり借りがあれば打たない） → （`verify_before_ship` があれば）借りがある・付け替えの無い回で記録が今の中身と違うときだけそれを（借りが無く付け替えた回は打たず検証だけ） → ff-only で送る（主ブランチを出している別の作業ツリー〔本体〕があれば、そこに `.gitmodules` があるとき `git submodule update --init` を本体で打って、サブモジュールを記録した版へ揃える。揃えるのは本体のサブモジュールだけで、ほかの作業ツリーには触らない。揃えられなくても送りは取り消さず、結果は変えない） → `ship:*` の立った自分の印に、送った範囲を metadata `task_shipped`（`<送る前の主ブランチの先端>..<送ったコミット>`。`NOTHING` では書かず、送る段が無いときは `task_claim_head..HEAD`）として書いてから `bd close` し、`task-open-claims/T-xxx` の記録を消す → 作業ブランチから降りる → トラッカーへ送り、バックアップを取る。送るものがあって `.git` に書けなければ、rebase の前に `GIT_READ_ONLY` で止まる

出力: `SHIPPED`・`NOTHING`（どちらも `NOT_CLOSED`・`TRACKER`・`BACKUP` の行が続くことがある。`SHIPPED` の次に `SUBMODULE_NOT_SYNCED\t<本体の作業ツリーのパス>\t<理由の1行>` が出ることがある。本体のサブモジュールを揃えられなかった警告で、終了コードは変わらない。閉じたタスクがエピックの子なら `NOT_CLOSED` の行の次に `EPIC_CLOSED\t<ID>\t<題>`〔開いた子が無くなりエピックも閉じた〕か `EPIC_OPEN\t<ID>\t<残り>/<子の数>`。ドラフトの子も残りに数える。エピックの `bd close` が落ちれば `NOT_CLOSED\t<エピックの ID>\t<理由>`）・`MAIN_DIRTY`・`CONFLICT`・`VERIFY_FAILED`・`RACE`・`GIT_READ_ONLY`""",
    ),
    "land": (
        "主ブランチを出している作業ツリーで `<枝>` を `git merge --ff-only` し、作業ツリーと枝を消す（登録簿の `land` が `branch`・`pr` なら合流せず枝を残す）。`--fold` で先に主ブランチを取り込んで検証する。",
        r"""主ブランチを出している作業ツリーで `<枝>` を `git merge --ff-only` し、`git merge-base --is-ancestor` で主ブランチに入ったことを確かめてから、`<枝>` を出している作業ツリーを `git worktree remove` し（サブモジュールを持つ作業ツリーは git が断るので、作業ツリーと各サブモジュールの `git status --porcelain` が空のときだけ `--force` で消す。汚れがあれば消さずに `NOT_REMOVED`）、枝を `git branch -d` する（合流のあと、作業ツリーを消す前に、主ブランチを出している作業ツリーに `.gitmodules` があれば `git submodule update --init` をそこで打って、サブモジュールを記録した版へ揃える。揃えるのは本体のサブモジュールだけ。作業先が別のリポジトリのタスクのレビューで、作業先の作業ツリーから打つ。消す作業ツリーの中から打ってもよい）。ff できない（主ブランチに入っていない）・主ブランチを出している作業ツリーか `<枝>` の作業ツリーに未コミットの変更か未追跡のファイルがある・どちらかの作業ツリーが無い（ディレクトリが消えているときも）ときは、何も変えずに `NOT_LANDED` で止まる。主ブランチ・無い枝を渡すと終了コード2。タスク運用を始めていないリポジトリでも打て、`ff` では Beads と台帳に何も書かない。登録簿の `land`（作業ツリーの `work-home` が指すホームの `[repos.<名前>]`。件・`land`・`work-home` が無ければ `ff`）が `branch`・`pr` なら合流せず、前提の検査は枝の作業ツリーの汚れと `.git` の書き込みだけにして、`--fold` の取り込みと検証のあと、検証を通した枝の先端をホームのタスクの metadata `work_landed`（`<名前>:<枝>@<SHA>`）に書き、作業ツリーと枝を消さない（ホームに Beads かそのタスクが無い・`bd` が落ちたときは何も変えずに `NOT_LANDED`。`pr` も push と PR の作成は打たない）。`.git` に書けなければ合流の前に `GIT_READ_ONLY` で止まる。`--fold` を付けると、前提の検査（汚れ・作業ツリーの有無）のあと・合流の前に、`<枝>` の作業ツリー（ちょうど1つでなければ `NOT_LANDED`）で (1) 主ブランチが `HEAD` の祖先でなければ、`git merge-tree` で衝突を先に確かめてからマージコミットを作って枝を進め（衝突すれば何も書き換えず `CONFLICT` と `NOT_LANDED`）、取り込んだらその作業ツリーに `.gitmodules` があれば `git submodule update --init` で取り込んだ記録の版へ揃え（検証する中身を合流する中身に合わせる。揃えられなければ `SUBMODULE_NOT_SYNCED` と `NOT_LANDED`）、(2) 検証を多くて1回打つ（`verify` と同じ。取り込みが要らず、記録が今の中身と同じなら打たずに省く。落ちれば合流せず `NOT_LANDED`）。取り込んだあとに止まったとき（検証の落ち・サブモジュール・検証の間に主ブランチが進んで ff できない）は、取り込んだマージコミットが枝に残る。その作業ツリーの設定に検証コマンド（`verify` と同じ順で決める）が無ければ、何も変えずに `NOT_LANDED`。止まったときの `NOT_LANDED` の理由に続きの打ち方が入る

出力: `--fold` のときは先に、取り込んだら `FOLDED\t<枝>\t<取り込む前の HEAD>..<マージコミット>`、検証を省いたら `VERIFIED_SAME\t<木の SHA>\tverify=skipped`、打ったら `verify` の出力（`VERIFIED`・`VERIFY_NOT_PASSED`・`FORMAT_FAILED` など）、衝突したら `CONFLICT\t<ファイル,…>`、取り込んだサブモジュールを揃えられなければ `SUBMODULE_NOT_SYNCED\t<枝の作業ツリーのパス>\t<理由の1行>`（このときは `NOT_LANDED` が続く）。続けて `LANDED\t<枝>\t<主ブランチ>\t<合流後の SHA>` に続けて、サブモジュールを揃えられなかったときだけ `SUBMODULE_NOT_SYNCED\t<本体の作業ツリーのパス>\t<理由の1行>`（警告で、終了コードは変わらない）、そのあとに `REMOVED\t<作業ツリー>`・`DELETED\t<枝>`。合流のあとに消せなかったものは `NOT_REMOVED\t<作業ツリーか枝>\t<git の理由>`（終了コード4。合流は済んでいる）。`NOT_LANDED\t<枝>\t<理由>`（終了コード4）・`GIT_READ_ONLY`。`branch`・`pr` では `LANDED`・`REMOVED`・`DELETED` の代わりに `KEPT\t<作業先の根>\t<枝>\t<枝の先端の SHA>`、`pr` は続けて `PR_READY\t<作業先の根>\t<枝>\t<主ブランチ>`""",
    ),
    "finish": (
        "`done` → 対象のファイルを個別に `git add` して1コミット（件名の `T-xxx:` は tw が付ける）→ `ship` を順に打つ。",
        r"""`done` → 対象のファイルを個別に `git add` して1コミット → `ship` を順に打つ（件名の `T-xxx:` は tw が一度だけ付けるので `--message` は本文のみ。旧形式の `T-xxx: …` も二重にならない。設定 `commit_task_id = "付けない"` なら付けず、先頭の `T-xxx:` も外す。対象は `--add` のファイル。`--add` を省くと作業ツリーの変更のうち通常のファイル〔`.tw/local`・symlink・サブモジュール（指す先のずれ・中の変更・追加・削除・移動）とその設定の `.gitmodules`（URL の変更だけでも）は除く。入れたいときは `--add`〕。`git add -A` は打たない。`done` の前に、最後の `claim` 以降でフェーズ `retro`・`accept` が開いていれば、それぞれの `end` を `flow/` に書く。出力の行は足さない。`--reflection` は `done` へそのまま渡す。`## 結果` の必須行の欠けは `done` と同じく終了コード2で、コミットも `ship` も打たない）。差分が無ければコミットせず `NO_COMMIT` を出して `ship` へ進む。コミットのあとに残った変更は `UNADDED\t<パス>`、省略時に除いたものは `SKIPPED\t<パス>\t<symlink|submodule>` で知らせる（残れば `ship` が `DIRTY` で止まる）。`--resume` は `done` 済みの自分の着手のタスクで `done` を飛ばし、`RESUMED` を出してコミット→`ship` だけ行う（`--result-file` は省ける。済んでいなければ通常どおり `done` から）。`done` 済みに `--resume` なしで打てば `ALREADY_DONE`（終了コード4）。`done` が `NOT_OWNER` で止まればコミットも `ship` も打たない。`git` が失敗したら標準エラーに出して終了コード1

最初に、`--dropped` でなければ、`### 作業先` が別のリポジトリでそこにタスクIDの小文字の枝があり主ブランチへ合流していないとき、`WORK_NOT_LANDED\tT-xxx\t<作業先>\t<枝>` を出して終了コード4で何も書かずに止まる（枝が無いときは通す）。登録簿の `land` が `branch`・`pr` の作業先は、主ブランチへの合流の代わりに、枝の先端が metadata `work_landed` の SHA と同じなら通し、違う・印が無いなら止まる。続けて（`--dropped` でも `--resume` で `done` 済みでもなければ）、`tw config` の並びの `accept` より後ろに独自のフェーズ（組み込みの3フェーズでない値）があり、最後の `claim` 以降に `tw accept` がレビューの終わり（`verify-check` が通ったあと）に台帳へ書いた出来事 `accepted`（着手した作業ツリーの `head`・`tree`、別のリポジトリなら枝の作業ツリーの `work_head`・`work_tree`）があれば、今の HEAD と中身の木を比べ、違えば `CHANGED_AFTER_ACCEPT\tT-xxx\t<作業ツリーのパス>\t<head|content>` を出して終了コード4で何も書かずに止まる（レビューより後ろのフェーズが変えた差分を戻すか、もう一度レビューを通す）。枝の作業ツリーが消えたあと（`ff` で合流した作業先）は比べない。
出力: `done` の行（`DONE`・`COMMITS_SINCE_CLAIM` など）、`COMMITTED\t<sha>`／`NO_COMMIT\t(理由)`、`WARN_FIX_LINK\t<ID>`（コミットの件名・本文が直近7日に送った ID を含むか、「戻す」「撤去」「revert」の件名の戻し先がその ID。警告のみで拒まず、`fixes` も書かない）、`ship` の行。最後の行が `ship` の判定で、`SHIPPED`・`NOTHING` 以外は `ship` の説明のとおり止まる。`done` の出力に `COMMITS_SINCE_CLAIM` の行があれば、`done` は済んだまま、コミットも `ship` も打たずにその行までを出して終了コード12で止まる（続きは同じ `--message` で `finish --resume`。`--resume` なしで `finish` や `done` を打ち直すと `ALREADY_DONE`）""",
    ),
    "edit": (
        "本文と属性と依存を直す。",
        r"""本文と属性と依存を直す（`--difficulty`・`--loopable`・`--importance`・`--urgency`（`high|normal|low`）は metadata を書き換える。この作業ツリーが着手中の `loopable: Y` のタスクへの `--loopable N` は、ほかの旗ごと何も書かずに終了コード2で拒み、`tw hold` を案内する。コミットも `ship` も要らない。`## 完了条件`・`## やること` はそれぞれの欄へ分けて入れ、版は `bd history` に残る。`## 結果` は拒む）。`--status` は着手前（`open`・`deferred`）だけ。`--status hold` は、同じ呼び出しの本文を当てたあとの `## 解除の条件` に中身（無い・空・「なし」・4行以上は不可）が要り、無ければ何も書かずに終了コード2（ドラフトからの `hold` は下の `NOT_READY\tT-xxx\tDRAFT\t<理由>`）。`--unlock-after <YYYY-MM-DD>|-`（`--body-file` が無くてもよい）は hold のタスクの metadata `unlock_after`（日付の解除の条件）を書く（`-` は外すだけ）。いま `hold` でないタスク（ドラフトを含む。`--status hold` と同時でも拒むので、`tw hold --unlock-after` を使う）・形の違う日付・`--status todo` と日付の併用は、何も書かずに終了コード2。`hold` から `--status todo` へ進めると `unlock_after` を同じ `bd update` で外す。ドラフトに `--status todo|hold` を打つと、書いたあとの本文（同じ呼び出しの `--body-file` を当てたもの）を `new` と同じ検査（`hold` なら `--hold` の検査）にかけ、通らなければ何も書かずに `NOT_READY\tT-xxx\tDRAFT\t<理由>`（終了コード4）。通れば状態と印 `draft` の取り外しを同じ `bd update` で書き、`## やること` に中身があれば `new` と同じく `task_plan_base` を記録する。ドラフトの本文の編集は WORKFLOW.md の「タスクの本文」のドラフトの緩い検査で見る。変えた節だけを見る検査もある（既存のタスクは壊さない）: difficulty を opus に上げるか `## 解くべき論点` を変えて、opus の論点が空か「なし」なら、`--difficulty` だけの編集でも書かずに終了コード2。`## 目的・背景` を変えて `- 観点:` の観点が語彙の外・色が赤・黄以外なら書かずに終了コード2。`--kind <種類>|-`（`--body-file` が無くてもよい）は label `kind:` をすべて外してから `kind:<種類>` を付ける（`-` は外すだけ）。`--epic <ID>|-`（`--body-file` が無くてもよい）は子からエピックへの `parent-child` の依存を指定の1つに収める: いまの親のうち指定と違うものを `bd dep remove` で外し、指定がまだ親でなければ `bd dep add --type parent-child` で付ける（`-` は外すだけ、同じエピックなら何も打たない。`bd` で親が2つになった INVALID の子もこれで直る。ID は変わらない。トラッカーが `github` なら親子を GitHub の sub-issue にも合わせ、書いたら `TRACKER\tOK\tgithub\tsub_issue=1`、届かなければ `TRACKER\tFAILED` の行を足す。終了コードは変わらない。`--epic` の無い `edit` は GitHub を読みも書きもしない）。編集するのがエピックそのもの、指定が形の違う ID・Beads に無い ID・型が `epic` でない ID・閉じたエピック・自分自身・依存（`blocks`）の先にあるエピックなら、何も書かずに終了コード2。`--add-deps` にエピックがあっても何も書かずに終了コード2。`--add-deps`・`--remove-deps`（`--body-file` が無くてもよく、その場合は本文に触れない）は Beads の依存を `bd dep add`・`bd dep remove` で1エッジずつ直す（`bd` の循環検査の前に `tw` が先に拒む）。削除してから追加し、すでにある依存の追加は通る。自分自身・Beads に無い ID・循環になるエッジ・形の違う ID・依存にない ID の削除・追加と削除に同じ ID は、何も書かずに終了コード2。以下は本文について。本文を丸ごと書き換える。`--section` を付けると、その節の中身だけを渡した中身に置き換え、ほかの節は1バイトも変えない（節名は `やること`・`## やること` のどちらでも受ける。枠に無い見出し・渡した中身に行頭の `## ` の行があれば、書き込まずに終了コード2。置き換えた全文に以降の検査が効く）。`--section` と `--body-file` の組は繰り返せて、先頭から順に同じ呼び出しの中で置き換える（組の数が違う・同じ節を2回指す・`--body-file -` を2回使うのは書き込まずに終了コード2）。検査と Beads への書き込みは結合した本文に対して1回だけ通るので、何節も書くときは繰り返して1回で打つ（`--status`・`--summary` なども同じ呼び出しに付けられる）。渡した本文の `## 目的・背景`・`## 完了条件` がいまの本文と違えば、書き込まずに `FRAME_CHANGED\tT-xxx\t<違う節>` で止まる（終了コード4。行末の空白と空行の数の差は違いに数えない。いまの本文に節が無いもの・中身が空か「なし」のものは比べない）。変えてよいときだけ `--change-frame` を付けて打ち直す。ほかの節だけの書き換えは通る。`claim` の後に、着手の登録の持ち主が `## やること` に初めて中身を入れたとき、その時点で作業が始まっていたか（`claim` した時点の `HEAD` より後のコミットか、渡した本文のファイル以外の変更があるか。submodule のずれは数えない）を1回だけ metadata `task_plan` に残す（値は `first`／`after-work`）。`after-work` になるときは書き込まずに `WORK_BEFORE_PLAN\tT-xxx\t<次の一手>` で止まる（終了コード4）。`--after-work` を付けると書き込んで `after-work` を残し、`EDITED` の次に `PLAN_AFTER_WORK\tT-xxx\t作業の後に書いた` の行を足す（作業が始まっていなければ `--after-work` は何も変えず `first`）。front matter 付きの本文は拒む（終了コード2。除いて渡す）

出力: `EDITED`（`PLAN_AFTER_WORK` が続くことがある）・`NOT_READY`・`WORK_BEFORE_PLAN`・`FRAME_CHANGED`""",
    ),
    "adopt": (
        "振り分け前の課題に metadata `difficulty`・`loopable` と本文を付ける。",
        r"""振り分け前の課題（TRACKER.md の「サイクルの各フェーズで Beads に起きること」）に metadata `difficulty`・`loopable` と本文を付ける（`jira` はキーの無い課題に番号も）。本文の検査は `new` と同じで `## やること` の中身が要り（`--hold` は無い）、`notes` に入れて metadata `task_plan_base` を記録する。`--importance`・`--urgency` は `new` と同じ（省けば書かない）。`--kind` は label `kind:` をすべて外してから `kind:<種類>` を付ける（省くと label `kind:` に触らない）

出力: `ADOPTED\t<元のID>\t<ID>`""",
    ),
    "accept": (
        "レビューの機械的な並びを打つ。",
        r"""レビューの機械的な並びを打つ。最後のフェーズの記録の確かめ（フェーズが2つ以上の計画で、着手した作業ツリーのフェーズの記録〔`step`・フェーズを名指した `pause`〕が `1..N-1` のどれかを欠けば止まる。着手していない・`loopable: N`・フェーズが読めないか1つの計画は見ない）→ `lap T-xxx accept start`（開いた `delegate` を閉じる。`lap` の説明）→ （作業先が別のリポジトリなら）作業先の本体の汚れの判定 → `plan-check T-xxx` → `scripts/review_needed.py`（タスクの `difficulty` で判定）の順で、`REVIEW` なら `lap T-xxx review start` を打って木のコピーを出して区切る。`SKIP`・`NOTHING`・`NO_RANGE` なら続けて設定の `format`（あれば）→ `verify-check` → `accept` の `end`（開いているときだけ）。`--after-review` は最後のフェーズの確かめ・`lap accept`・`plan-check`・判定を飛ばし、（作業先が別のリポジトリなら本体の汚れの判定 →）`format` → `verify-check` → `accept` の `end` だけ打つ。`## やること` の `### 作業先` が別のリポジトリなら、判定（主ブランチから枝〔タスクIDの小文字〕までの範囲つき）・木のコピー・`verify-check` をその枝の作業ツリーで打ち、`format` は打たない。本体の汚れは、本体（`git worktree list` の先頭）の `git status --porcelain` のパスを `claim` の記録と比べ、記録にあれば `MAIN_DIRTY_BEFORE`、中身が枝の同じパスの blob と同じなら `MAIN_DIRTY_FROM_DELEGATE`、どちらでもなければ `MAIN_DIRTY_UNKNOWN`（記録の無い着手では `BEFORE` を判定しない）。部品の出力の行をそのまま打った順に並べ、止まる行が出たらそこで以降を打たない

出力: 部品の行に加え、`NOT_LAST_STEP\tT-xxx\t<欠けたフェーズの番号,…>/<フェーズの数>`（終了コード4。lap を書かない）、`MAIN_DIRTY_BEFORE\t<パス>`（止まらない）・`MAIN_DIRTY_FROM_DELEGATE\t<パス>`・`MAIN_DIRTY_UNKNOWN\t<パス>`（後ろ2つが1行でもあれば全部出してから終了コード4）、`REVIEW\topus`・`REVIEW\tcode\t<数>`・`SKIP\tdocs-only`・`NOTHING`・`NO_RANGE`（判定。`NO_RANGE` は範囲なしで作業ツリーの変更が空）、`SNAPSHOT\t<木の SHA>`（レビューが要るとき。最後の行）、`FORMATTED`（整形が通った）、`FORMAT_FAILED\t<コマンド>`（続けて出力の末尾40行。終了コード10）、`MISSING\t<パス>`（`review_needed.py` が無い。終了コード6）・`MISSING\t作業先 <本体> の作業ツリー（枝 <枝>）`（作業先の枝の作業ツリーが無い。終了コード6）、`INVALID\t…`（判定の失敗。終了コード3）。`NOT_CLAIMED`・`NOT_OWNER` は終了コード4で止まる。それ以外の終了コードは部品のもの""",
    ),
    "brief": (
        "実装役・レビュー役への依頼文を、並びのスキルが持つ型から場合に当たる節を選んで出す。",
        r"""自分が着手を登録したタスクについて、実装役（`implementer`）かレビュー役（`acceptor`）への依頼文を出す（Beads にも作業ツリーにも書かない。レビュー役の木のコピーは git の object を書く）。依頼文の文面は型が持ち、ここは場合に当たる節を選んで値を埋めるだけ。型は、この `tw` と同じ plugin の根の `workflow-briefs/<役>-request.md`（根が引けない・ファイルが無ければ `MISSING`）。型は `## <節名>` の節の並びで、最初の `## ` より前は出さず、`{{名前}}` を値で埋める。役 `implementer`（実装役）の節は、いつも `常に`。`plan-check` と同じ印で、登録時の計画（`registered`）か作業より先に書いた計画（`first`）でフェーズが読め、`- 満たす完了条件:` の欄が `## 完了条件` を覆い、`--rewrite` が無ければ `計画どおり`（全フェーズを順に実装する文）、それ以外は `書き直し`。`書き直し` で登録時の計画が古ければ（`PLAN_STALE` と同じ判定）`古い計画`。`### 作業先` が別のリポジトリなら `別のリポジトリ`。`--visual` なら `目視`（本文の語では決めない。目視が要るかはメインが決めて旗で渡す）。値は `task_id`・`here`（型のディレクトリの絶対パス）・`task_model`（この `tw` の配置先の絶対パス）・`claimed`（着手した作業ツリー）・`stale_files`（変わったファイル）・`work_repo`・`branch`（タスクIDの小文字）・`worktree`・`base`（作業先の主ブランチ）。作業先の作業ツリーの道は、作業先に枝 `branch` の作業ツリーがあればそのパス、無ければ、着手した作業ツリーが本体でなければ `<着手した作業ツリーの親の親>/<作業先の名前>/<branch>`、本体なら `<作業先の親>/<作業先の名前>-<branch>`。役 `acceptor`（レビュー役）の見る作業ツリーは、`### 作業先` が別のリポジトリなら枝 `branch` の作業先の作業ツリー（無ければ `INVALID`）、それ以外は着手した作業ツリー。旗の組は2つ: 既定は `--accept-file <path|->`（`accept` か `review_needed.py` の出力。判定の行 `REVIEW`・`SKIP`・`NOTHING`・`NO_RANGE` が要る。続く `MARK` の行〔テストの削除・skip・expected だけ〕は `verdict` の値に `印:` として続ける）で、節は `常に`・`同じリポジトリ`か`別のリポジトリ`（差分のコマンドとコメント行の範囲。別のリポジトリは、差分のコマンドもコメント行の範囲も `<base>...<branch>`）・判定が `REVIEW` なら `レビュー`（木は `SNAPSHOT` の行、無ければ見る作業ツリーで `review_snapshot.py` を打って取る）・判定が `SKIP\tdocs-only` なら `文書`（値 `steps`＝計画の `## やること` の本文。理由が `docs-only` でない `SKIP`・`NOTHING`・`NO_RANGE`・`REVIEW` には付けない）・`--image` か `--visual` があれば `目視`（`--visual` だけなら画像の欄は「報告に画像のパスが無い」。本文の語では決めない）。`--round <n> --since <前の木>` は `2回目以降` に、`--image` か `--visual` があれば続けて `目視` を足して、見る作業ツリーで `review_snapshot.py` を打ったいまの木を添える。値は `task_id`・`here`・`worktree`・`criteria`（`## 完了条件` の本文）・`rules`（見る作業ツリーの根の `AGENTS.md`・`CLAUDE.md`）・`verdict`・`how`（計画の `- 確かめ方:` の欄。無ければ `無い`）・`tree`・`images`・`steps`・`friction`（引き継ぎ `実装` から決めた材料の値 `none`・`some`・`missing` の1語。委譲先の報告の行は渡さない）・`branch`・`base`・`round`・`since`・`now`。旗の組が合わない・役に無い旗は終了コード2

出力: 1行目 `BRIEF\tT-xxx\t<役>\t<選んだ節名,…>`（`2回目以降` は末尾に `\t<いまの木>`。次の回の `--since` に渡す）、2行目から依頼文（そのまま渡す）。`NOT_OWNER`（終了コード4）。`MISSING\tbrief-<役>\tplugin の根が引けない`・`MISSING\t<型のパス>`（読めない。どちらも終了コード6）。`INVALID`（終了コード3。型に知らない節・選んだ節が無い・埋まらない値、作業先が読めない、作業ツリーの道に別のものがあるか作業先の中に入る）""",
    ),
    "verify": (
        "タスクIDは基本付けない。主ブランチを取り込んでから検証コマンドを打つ。",
        r"""タスクIDは基本付けない。付けるなら着手が登録された自分のタスク1つだけで、引数なしと同じに動く（違えば何も打たず `NOT_OWNER`。`.beads` の無い作業先の作業ツリーでは付けられず usage）。主ブランチを取り込んでから検証コマンドを打つ。取り込むのは、主ブランチが `HEAD` より先へ進んでいて `HEAD` がその祖先のとき（`claim` のあとに自分のコミットがあれば取り込まず、`ship` が付け替える）で、未コミットの中身を一時のコミットにして `git merge-tree` で主ブランチと合わせ、衝突が無ければ作業ツリーに当てて `HEAD` を主ブランチへ進める（作業は未コミットのまま残る。`git add` 済みの区別は消える）。衝突すれば何も書き換えず、検証コマンドを打たずに記録を消して `CONFLICT` で止まる。取り込みが要るのに `.git` へ書けなければ、検証コマンドを打たずに記録を消して `GIT_READ_ONLY` で止まる（取り込みが要らなければ読み取り専用の `.git` でも通る）。取り込みのあと・検証の前に、設定に `format` があれば打つ（無ければ打たない。整形で変わった中身を鍵に取るので、続く `verify-check` は `VERIFIED_SAME` になる。整形が落ちたら検証コマンドを打たずに記録を消して `FORMAT_FAILED` で止まる）。打つ前後で作業ツリーの中身の鍵（`HEAD` の SHA・一時の index に `git add -A` して `.tw/local/` を外してから `write-tree` した木の SHA・検証コマンドの文字列。本物の index は変えず、新しい object は一時ディレクトリに書くので `.git` に書かない。`.tw/local/` の中身は木に入らない）を取り、通って前後で同じなら `.tw/local/task-verify-stamp` に記録する。落ちたら記録を消す。全出力は同じ場所の `task-verify.log`（整形の出力のあとに検証の出力が続く。検証が落ちた回は `task-verify.failed-<時刻>.log` にも写して直近3本を残し、判定行のパスはこちら）。この作業ツリーが着手を登録したタスク（`done`・`dropped` にしたものを除く）の `## やること` が空か「なし」のまま作業が始まっていれば（`edit` と同じ判定）、検証コマンドを打たずに記録を消して `PLAN_MISSING` で止まる

出力: 取り込んだときは先頭に `FOLDED\t<前の HEAD>..<主ブランチ>` の1行。`CONFLICT\t<ファイル,…>`（終了コード7）。`VERIFIED\t<木の SHA>\t<ログのパス>`（記録した）／`VERIFIED_UNSTAMPED\t<ログのパス>`（通ったが検証のあいだに中身が変わったので記録しない）／`VERIFY_NOT_PASSED\t<ログのパス>`（終了コード10）／`FORMAT_FAILED\t<ログのパス>`（整形コマンドが落ちた。終了コード10）。どれも出力の末尾40行が続き、そのあとに同じ判定行をもう一度出す（取り込んだときは `FOLDED` の行も判定行の前にもう一度出す）。出力を `tail` で切るときは、最後の行（取り込んだときは最後の2行）だけで判定と `FOLDED` の有無が取れる。`PLAN_MISSING\tT-xxx\t<次の一手>`（終了コード10。該当するタスクごとに1行）。`GIT_READ_ONLY`（終了コード11）。検証コマンドは作業ツリーの設定の `verify`（無ければ `verify_before_ship`）、無ければ作業先の作業ツリーの `.tw/local/work-home` の指すホームの登録簿の `verify` で、どれも無ければ `NOTHING`。設定ファイルが無くても `work-home` があれば `MISSING` で止まらない""",
    ),
    "pause": (
        "いまの中身の鍵を `.tw/local/task-pause-stamp` に記録し、`flow/` に `pause` を1行足す。",
        r"""タスクIDだけを付けたときは、着手が登録された自分のタスクなら引数なしと同じに動く（違えば `NOT_OWNER`。基本は引数なし）。いまの中身の鍵（`verify` と同じ取り方）を `.tw/local/task-pause-stamp` に記録し、`flow/` に `pause` を1行足す。着手中のタスクの `### 作業先` が別のリポジトリで、枝の名前がタスクIDの小文字の作業ツリーがあれば、その作業ツリーの `.tw/local/task-pause-stamp` にもその中身の鍵を記録する。`handback-guard` は、この記録がいまの中身と同じなら計画・検証が欠けていても返却を通す（判断が要って止める・計画を作業の後に書いた回の委譲先が、返す直前に打つ）。タスクIDとフェーズの番号を付けると、`step` と同じ保存先・同じ鍵の取り方で種類 `pause` のフェーズの印を記録する（並列のフェーズの担当が打つ。最後のフェーズにも打てる。フェーズの読めない計画・フェーズの外の番号・自分の着手でなければ `NOT_OWNER`）

出力: `PAUSED\t<木の SHA>`・`NOT_OWNER`""",
    ),
    "step": (
        "`## やること` のフェーズ `n` を済ませた印として、いまの中身の鍵を記録する。",
        r"""自分が着手を登録したタスクの `## やること` のフェーズ `n` を済ませた印として、いまの中身の鍵（`verify` と同じ取り方から、フェーズ `n` と並列の組になるフェーズの触るファイルも外す）とタスクID・フェーズの番号を `.tw/local/task-step-stamps/<ID>.<n>` に記録し（フェーズごとに1つで、ほかのフェーズの記録を上書きしない。着手中でないタスクの記録は消す）、`flow/` に `step` を1行足す。`pause` と同じく、作業先の作業ツリーがあればそこにもその中身の鍵で記録する（作業先の作業ツリーでは打たず、着手した作業ツリーで打つ）。`handback-guard` は、そのタスクのフェーズの記録のどれかが同じ外し方で取ったいまの中身と同じで、フェーズがいまの計画の最後より前なら、`plan-check` が通っている限り検証が欠けていても返却を通す（委譲先が、最後でないフェーズを済ませるたびに打つ）。フェーズの読めない計画・1〜フェーズの数の外の番号は終了コード2。最後のフェーズは記録せずに `LAST_STEP`（終了コード4。`tw verify` を通して返す）。記録を書いたあと、`merge-base HEAD <主ブランチ>` から主ブランチの先端までに変わったファイルのうち、計画の名指すファイルか着手のあとにその作業ツリー（別のリポジトリなら作業先の枝の作業ツリー、その主ブランチ）が変えたファイルに当たるものを `MAIN_TOUCHED` の行で `STEPPED` の前に1ファイル1行で知らせる（パスは生の文字列。名前の変更は元と先を別のファイルとして数え、名指した側かこの作業ツリーが変えた側が出る。知らせだけで終了コードは変えず、取り込みもしない）。`STEPPED` の後ろに、`flow/` の記録から着手からの経過秒と前の区切り（着手・委譲の開始・別の番号の `step` のうち最も新しいもの）からの経過秒を `ELAPSED` の行で1行出す。中央値は、直近28日にマージした同じ difficulty のタスクの着手からマージまでの中央値で、5件未満なら省く。着手の記録が引けなければこの行は出さない

出力: `MAIN_TOUCHED\tT-xxx\t<ファイル>`（0行以上）・`STEPPED\tT-xxx\t<n>/<フェーズの数>\t<木の SHA>`・`ELAPSED\tT-xxx\t着手から <秒>s[ / 中央値 <秒>s]\t前の区切りから <秒>s`（0行か1行）・`LAST_STEP\tT-xxx\t<n>/<フェーズの数>\t<次の一手>`・`NOT_OWNER`""",
    ),
    "lap": (
        "オーケストレーターのフェーズの頭を、`flow/` に `lap` の1行として足す。",
        r"""自分が着手を登録したタスクのオーケストレーターのフェーズの頭を、`flow/` に `{"event":"lap","stage":"<フェーズ>"}` の1行として足す（メインが打つ。`delegate`・`retro` の `start` は plugin の hook〔`lap-hook`〕も書き、`end` は `lap T-xxx accept start`〔`tw accept` が打つものも手で打つものも。最後の `claim` 以降でフェーズ `delegate` が開いていれば、続けてその `end` を書く。出力の行は足さない〕・`finish`〔`retro`〕・`lap-hook`〔`retrospector` の停止の `retro`。開いているときだけ〕が書く。`start` は打ったものも重ねて書き、所要の集計は閉じていない同じフェーズの2つ目の `start` を数えない。`end` は、最後の `claim` 以降でそのフェーズが開いているときだけ書く〔開いていなくても `LAPPED` は出す〕ので、`tw` が閉じたフェーズに手で `end` を重ねても1つ。第3引数を付けると `"edge":"start"`／`"end"` も入り、フェーズの所要時間は同じフェーズの `end − start`。省くと `edge` の欄は書かず、旧い呼び方のまま、その出来事から同じタスクの次の出来事までの差。第3引数が `start`・`end` のどちらでもなければ終了コード2）。`<フェーズ>` は `delegate`（委譲を投げた。メインで行う流れでは実装のフェーズに入った）・`accept`（最後のフェーズの返りを受けてレビューに入った）・`review`（レビュー役を起こした。差し戻しのあとも打つ）・`retro`（振り返りに入った）・`land`（別のリポジトリへの合流。台帳は着手側と作業先で別なので `tw land` は記録せず、着手した作業ツリーでメインが `start`／`end` を打つ）・`sync`（`tw ship` のあとのトラッカー反映とバックアップ）。ほかのフェーズは終了コード2。着手の登録が無ければ記録しない。記録に失敗しても終了コードは 0

出力: `LAPPED\tT-xxx\t<フェーズ>`（第3引数を付けたときは末尾に `\t<start|end>`）・`NOT_CLAIMED\tT-xxx`""",
    ),
    "loop-check": (
        "`/loop` を続けてよいかを、台帳の今日の出来事から数えて返す（読むだけ）。",
        r"""台帳の `flow/` のうちローカル日付の今日の出来事から、停止規則を順に見る: `max_ships`（`ship` が `SHIPPED` の件数が設定 `loop_max_ships`〔既定12〕に達した）・`hold_streak`（`SHIPPED`・`NOTHING` を挟まずに `hold` が3件続いた）・`verify_failed`（直近3件の `ship` のうち `VERIFY_FAILED` が2件以上）。複数当たればこの順の最初の理由を返す

出力: `CONTINUE` か `STOP\t<理由>\t<数>`、続けて `SHIPPED_TODAY\t<件数>\t<ID,… か ->`。終了コードはいつも0""",
    ),
    "lanes": (
        "並行に進めてよいタスクの組を返す（読むだけで着手しない）。",
        r"""設定の `lanes` が 1（既定）なら候補を読まず `LANES_OFF` だけを出す。そうでなければ、着手できて `loopable` が Y のタスクを一覧の順に見て、次の全部を満たすものを選ぶ: 着手の流れが `script`・本文に `### 作業先` が無い・`### 名指すファイル` が1件以上ある・`再開` の引き継ぎが無い・着手した直後の `tw plan-check` が `PLAN_REGISTERED` か `PLAN_FIRST` で `PLAN_UNCOVERED` を出さない・名指すファイルが選んだタスクと、この作業ツリーを起点に進行中のレーンのタスクのどれとも重ならない。選ぶ数は `lanes` から進行中のレーンの数を引いた値まで。`--epic <ID>` を付けると候補をそのエピックの子だけにする（進行中のレーンはエピックによらず全部数える。外した子でないタスクは `SKIP` に出さない。エピックでない ID は終了コード2。`LANES_OFF` のときは ID を見ない）

出力: `PICK\tT-xxx\t<summary>`（選んだ）・`SKIP\tT-xxx\t<理由>`（外した。理由は `flow`・`work-repo`・`no-files`・`resume`・`plan-stale`・`plan-not-first`・`plan-uncovered`・`overlap:<相手のID>`）・最後に `LANES\t<選んだ数>\t<進行中の数>\t<lanes>`。終了コードは候補が無くてもいつも0""",
    ),
    "relay": (
        "フェーズの結果を、後のフェーズが読む引き継ぎ（Beads の comment）として鍵ごとに書く・読む。",
        r"""`--body-file` を付けると、本文を鍵 `<鍵>` の引き継ぎとして、`## 申し送り: <鍵>` で始まる comment に書く（WORKFLOW.md「フェーズの引き継ぎ」。書けるのは自分が着手を登録したタスクだけで、違えば何も書かずに `NOT_OWNER`、終了コード4）。空の本文は消した扱いになる。付けなければ、その鍵の最後の comment の本文を出す（着手の登録によらない）。鍵を省けば、そのタスクにある鍵の一覧を出す（終了コード0。`--body-file` との組は終了コード2）。鍵は自由な語で、空かタブ・改行を含めば終了コード2。comment は `release`・`claim` で消えず、GitHub に出さない。無い ID は `NOT_READY`（終了コード4）

出力: `RELAYED\tT-xxx\t<鍵>`・`RELAY\tT-xxx\t<鍵>`（次の行から本文）・`NONE\tT-xxx\t<鍵>`（無いか空）・`KEYS\tT-xxx\t<鍵,…>`（鍵を省いたとき。鍵が1つも無ければ `NONE\tT-xxx`）・`NOT_OWNER\tT-xxx`・`NOT_READY\tT-xxx\t存在しない`""",
    ),
    "flow-result": (
        "ワークフロースクリプトの戻り値の JSON から、引き継ぎを書き、止まっていれば release までを行う。",
        r"""`--json-file`（`-` は標準入力）の JSON を読む（読む欄は `stopped`・`phase`・`reason`・`accept.judgment`・`retrospect.line`）。書けるのは自分が着手を登録したタスクだけで、違えば何も書かずに `NOT_OWNER`（終了コード4）。壊れた JSON・オブジェクトでない・`stopped` が真偽値でないときは何も書かずに終了コード2
- 通った（`stopped` が偽）: `accept.judgment` があれば鍵 `受け入れ`（`判定: 受け入れ`・`- 材料:`・`- 指摘:`・`- 目視:`・`- 委譲すること:`・notes）、`retrospect.line` があれば鍵 `振り返り` を書く。`accept`・`retrospect` が無いフェーズの鍵は書かない。鍵 `実装` は書かない（ワークフロースクリプトの実装の agent が書く）。最後の行は `FINISH_READY\tT-xxx`。通る・止まるどちらでも、`accept-hook` の開いた周回を閉じる（`accept_round` の `round` 0）
- 止まった（`stopped` が真）: 鍵 `再開` に 1行目 `<phase>`、`--patch <パス>` があれば2行目 `- patch: <パス>` を書き、続けて `release` する。`--patch` があれば渡されたパスを書くだけ（通ったときは無視）。`--patch` が無く、レーンのタスクでもなければ、`release` の前に作業ツリーの未コミットの変更（`LEFTOVER` の範囲）を台帳の根の `stopped-patches/` の patch（`git apply` で戻せる）へ退避して作業ツリーを戻し、そのパスを `- patch:` に書く
- `--transcript-dir <dir>`（ワークフロー起動の戻りの `Transcript dir`）: 通る・止まるどちらでも、`journal.jsonl` の label が `実装`・`直し n`（フェーズ `delegate`）・`レビュー n`（フェーズ `review`）・`振り返り`（フェーズ `retro`）の agent（旧い名札 `implement`・`fix-n`・`acceptor-n`・`受け入れ n`・`retrospect` も同じフェーズに数える。n は数字） ごとに、台帳へ出来事 `flow_stage`（`stage`・`label`・`start`・`end`・`seconds`・`source: journal`、レビュー役だけ `verdict`、差し戻しは `findings`〔件数〕・`kinds`〔種類ごとの件数〕も）を書く。止まったときは `release` の前に `flow_stopped`（戻り値の JSON の `phase`・`result` の無い最後の agent の `label`）も書く。読むのは journal の `type`・`label`・`agentId`・`result.verdict`・`result.findings` の長さ・`result.findingKinds` と `agent-<agentId>.jsonl` の先頭行・末尾行の時刻だけ（`phase` は journal でなく戻り値の JSON から取る）。ディレクトリが無ければ何も書かずに終了コード2

出力: `RELAYED\tT-xxx\t<鍵>`・`FINISH_READY\tT-xxx`・`STOPPED_PATCH\tT-xxx\t<パス>`（退避したとき）・`LEFTOVER\tT-xxx\t<件数>`（退避できず残ったとき）・`RELEASED\tT-xxx\t<phase>\t<reason>`（`phase`・`reason` が欠ければ `-`）・`NOT_CLAIMED`・`NOT_OWNER`""",
    ),
    "show": (
        "タスク1件を front matter と本文の形で出す（読むだけ）。",
        r"""タスク1件を front matter と本文の形で出す（読むだけ。WORKFLOW.md の「タスクの本文」）。枠の7節を空でもこの順に出す（`## 解除の条件`・`## 介入` があればその後ろにこの順で、本文のとおり）

出力: front matter 末尾の `created:`・`updated:`（Beads の日時をローカルの `YYYY-MM-DD HH:MM` で。値が無ければ `-`）つきの本文。エピックの子なら `dependencies:` の次に `epic: <ID>` の行。親子の依存が2つ以上なら `INVALID`。無ければ `NOT_READY`""",
    ),
    "find": (
        "`READY` のタスクを語・種類・作業先・エピックで絞る（読むだけ）。",
        r"""`READY`（`status` の着手可否が `READY` の行）のタスクを、語と `--kind` と `--repo <名前>`（metadata `work_repo` が一致するものだけ。語も `--kind` も無くてよい）と `--epic <ID>`（そのエピックの子だけ。語も `--kind` も無くてよい。Beads の型 `epic` でない ID は終了コード2）で `status` の並びのまま絞る（読むだけ。WORKFLOW.md の「kind（種類）」）。語は NFKC と大文字小文字を揃えて、summary か `### 名指すファイル` のパスに含まれれば当たり、語どうしは言い換えとしてどれか1つでよい。`--kind` を付けると label `kind:` が違う種類のタスクを外し、種類の無いタスクは語だけで決める（語が無ければ当たらない）。語・`--kind`・`--repo`・`--epic` のどれも無ければ終了コード2

出力（どれも終了コード0）: 1件なら `FOUND\t<ID>\t<loopable>\t<summary>`。2件以上なら `MANY\t<件数>` に続けて先頭4件の `CANDIDATE\t<ID>\t<loopable>\t<summary>`、5件以上ならそのあとに `MORE\t<残りの件数>`。0件なら `NONE\t<絞る前の READY の件数>`""",
    ),
    "plan-check": (
        "自分が登録した着手について、`## やること` を作業より先に `tw edit` で書いたかを出す（読むだけ）。",
        r"""自分が登録した着手について、`## やること` を作業より先に `tw edit` で書いたかを出す（読むだけ）

出力: `PLAN_FIRST\tT-xxx`、そうでなければ `PLAN_NOT_FIRST\tT-xxx\t<理由>`（`missing`＝空か「なし」／`after-work`＝作業が始まってから書いた／`unrecorded`＝`tw edit` が印を残さなかった。`claim` の前に書いた・着手の登録の持ち主でない作業ツリーから書いた・`tw edit` を通さずに書いた／`steps`＝中身はあるがフェーズの形（WORKFLOW.md の「タスクの本文」の「フェーズの形」）に沿わない。印によらずこれを先に出す）。登録時に書いた計画（`new`・`adopt`）は、名指したファイルが変わっていなければ `PLAN_REGISTERED\tT-xxx\t<記録した SHA>`（`PLAN_FIRST` と同じに扱ってよい）、変わっていて書き直していなければ `PLAN_STALE\tT-xxx\t<変わったファイル,…>\t<理由>`（理由は `legacy`・`uncovered`・`path-missing`・`no-identifier`・`touched:<語,…>`・`unreadable`。書き直すと `PLAN_FIRST`）。ただしフェーズが `- 満たす完了条件:` の欄で完了条件を覆い、名指したパスが先端の木に残り、差分の追加・削除行にフェーズの本文の識別子が出なければ、ファイルが変わっていても `PLAN_REGISTERED` のまま。比べる先は `claim` が記録した着手時の主ブランチの先端なので、レビューで打っても変わらない。フェーズが読めて、フェーズの `- 満たす完了条件:` の欄が `## 完了条件` を覆わなければ、2行目に `PLAN_UNCOVERED\tT-xxx\t<n,…>`（どのフェーズにも引かれていない行はそのまま、存在しない番号は `n?`。欄が1つも無い計画では出ない）。フェーズが読めれば続けて、並列の組（「タスクの本文」の「フェーズの形」）ごとに `PARALLEL\tT-xxx\t<a>,<b>`、触るファイルが重なって1本道にした組ごとに `SERIAL\tT-xxx\t<a>,<b>\t<重なったパス,…>` を番号の順に出す（欄の無い計画では出ない。最後のフェーズは合流するので並列の組に入らない）。`PARALLEL` が1行でもあれば続けてフェーズの順に `STEP\tT-xxx\t<n>\t<待つフェーズ,…|なし>`（`前の段`・`SERIAL`・合流で決まる前後のうち、ほかの待つフェーズより先に済むものを除いた直の待ち）を出す。`### 名指すファイル` のパスが毎回読まれる文書の字数の上限の表（`core/doc_budget.py`）にあれば、`SERIAL` のあと `STEP` の前に、名指した順で `DOC_BUDGET\tT-xxx\t<パス>\t<残りB>\t<上限B>`（残りは超過なら負）を1行ずつ出す。根は `### 作業先`（無ければ着手した作業ツリー）で、この `tw` 自身のリポジトリでなければ・読めなければ出さない。作業先（無ければ着手した作業ツリー）の設定に `size_budget` があれば、`DOC_BUDGET` のあと `STEP` の前に、名指したファイルのうち作業先に実在するものを引数に足してその作業先で打ち（時間切れは20秒）、標準出力のうち `\t` で3列に割れた行を `SIZE_BUDGET\tT-xxx\t<パス>\t<残り>\t<上限>` で出す。設定が無い・読めない・コマンドの失敗・時間切れ・3列でない行では出さない。どれも終了コード0。`NOT_OWNER`""",
    ),
    "plan-phases": (
        "自分が登録した着手について、`work_plan` に渡すフェーズの並びと位置を出す（読むだけ）。",
        r"""自分が登録した着手について、`work_plan` の引数（`phases`・`current`・`finishedInGroup`・あれば `delegatedRange`・`skippedPhases`）をそのまま写せる形で出す（読むだけ）。プログレスバーのフェーズは `tw config` の `steps` の並びの順にマージを足して組む: `implement` なら下の実装のフェーズ、`accept` は「レビュー」、`retrospect` は「振り返り」（並びに `retrospect` が無ければ省く）、`ship` は「マージ」、独自のフェーズ（`config --schema` の候補にある `workflow-step` の印のスキル）は id がスキルの全名・名前が `title` の1フェーズで `delegatedRange` に数えず、候補に無い値はフェーズにしない。既定の並びならレビュー以降は「レビュー」「マージ」。実装のフェーズは `plan-check` と同じ印で決める: `PLAN_REGISTERED` は計画のフェーズなしで各フェーズ、`PLAN_FIRST` と、フェーズが読める `PLAN_NOT_FIRST after-work` は先頭に済みの「計画」を足し、それ以外（`missing`・`unrecorded`・`steps`）は仮の「実装」1フェーズと `delegatedRange` の `{first}` だけ（フェーズの数が未定）。フェーズの数が決まっていれば、`delegatedRange` の `count` は実装のフェーズの直後に続く「レビュー」「振り返り」も含む（間に別のフェーズがあればそこまで）。並びに `implement` が無ければ実装のフェーズも `delegatedRange` も無い。`loopable: N` なら `delegatedRange` なし。`--skipped <フェーズ,…>` は済んだフェーズのうち飛ばしたフェーズの名前で、出力の `skippedPhases` に入る（並びに無い名前と、その位置で済んでいないフェーズは `NO_PHASE`）。連続するフェーズのすべての組が並列の組なら1つの配列にまとめる（`current` は配列を1要素に数える）。`--through <フェーズ>` は、そのフェーズまでと、それ以前を済ませた位置（フェーズは `計画`・`実装`（全フェーズ）・`レビュー`・`振り返り`・フェーズの番号・独自のフェーズのスキルの全名。省略は何も済んでいない位置）。`--also <n,…>` は、並列のまとまりの中で `--through` の後ろにあるが先に済んだフェーズの番号。全部済みにする指定（並びの最後のフェーズまで）と、並びに無いフェーズは何も出さず `NO_PHASE`

`--lanes <ID>,<ID>` は `<ID>` の代わりに渡し（一緒には渡せない。終了コード2）、レーンの組を並列の群1つにして出す（`phases` は `[[{id: タスクID, name: summary}, …]]`・`current` 0・`finishedInGroup` 空・`delegatedRange` なし。順は引数の順）。着手の登録は要らない。ID が2つ未満・重複・Beads に無いときは何も出さず終了コード2

出力: `PHASES\tT-xxx\t<JSON 1行>`（`--lanes` は2列目が `<ID>,<ID>`）。`NO_PHASE\tT-xxx\t<理由>`（終了コード2）。`NOT_OWNER`（終了コード4）""",
    ),
    "verify-check": (
        "いまの中身の鍵を `verify` の記録と照らす（読むだけ）。",
        r"""いまの中身の鍵を `verify` の記録と照らす（読むだけ）

出力: `VERIFIED_SAME\t<木の SHA>`（検証を省いてよい）、そうでなければ `NOT_VERIFIED\t<理由>`（`none`＝記録が無い／`base`＝主ブランチが進んでいて `verify` が取り込める。`verify_before_ship` があり取り込みが衝突しないときは、この理由にせず鍵（`verify` のコマンド）で照らす／`head`／`scheme`＝別の版の `tw` が記録した。第3列にこの `tw` のチェックアウトの `tw_verify.py` の実パス／`content`／`command`）。どちらも終了コード0。検証コマンドは `verify` と同じ順で決め（登録簿の `verify` を書き換えれば `command`）、決まらなければ `NOTHING`""",
    ),
    "config": (
        "解けた設定を出す（読むだけ）。`--json` で JSON、`--schema` で欄の形、`--entries` で入口のスキル、`set <キー> <値>` で書く。",
        r"""解けた設定を出す（読むだけ）。`--json` は同じ値を 1行の JSON で出し、`--schema` は欄の形を出し（読むだけ）、`set <キー> <値>` は検査してから `.tw/config.toml` に書く

`--json`: 下の出力と同じキー・値・出どころを、1行の JSON `{"config": "<設定ファイルのパス>", "keys": [{"key", "value", "source"}, …]}` で出す（`tw` の「stdout は先頭語の TSV」の例外）。`keys` は TSV の行の順。`value` は文字列で、`steps` と `review_code_globs` だけ文字列の配列。`source` は `config` か `default`。設定が無いとき（`MISSING`、終了コード6）と読めないとき（`INVALID`、終了コード3）は JSON にせず、TSV と同じ先頭語の行を出す。`--schema`・`set` とは一緒に打てない。

`--schema`: 設定にはよらず、1行の JSON を出す（`tw` の「stdout は先頭語の TSV」の、hook の口に続く例外）。形は `{"schema": 2, "groups": [...], "keys": [...], "repos": {"keys": [...]}}`。`groups` は群の表 `{"id","label","note"}` で、表の順が群の順。`keys` は群の順・群の中の順に並び、各欄は群の `id` を `group` に持つ。群と欄は `progress`（流れの欄 `flow`＝`kind: choice`・`default: "script"`・`values`＝`script`・`pstack`・`by-difficulty`。並びの欄 `steps`＝`kind: steps`・`when`＝`{"key": "flow", "values": ["script","by-difficulty"]}`〔流れが `script`・`by-difficulty` のときだけ使う〕・`default`＝ワークフロースクリプトのフェーズの名前の配列 `["implement","accept"]`・`values`＝候補 `{"value","label","title","description"}` で、候補は `implement`・`accept`・`retrospect` の3フェーズの後ろに、SKILL.md の frontmatter の `metadata` に `workflow-step: "true"` を持つスキル〔独自のフェーズ。走査先と `value` の全名の決まりは `--entries` と同じ。`title` は `workflow-step-title`、無ければ `label` と同じ〕）・`checks`（`format`・`step_check`・`verify`・`verify_before_ship`）・`branch`（`branch`＝`kind: choice`・`default: "既定"`・`values`＝`既定`・`作業ブランチを切る`・`切らない`。`shell_write_guard`＝`kind: choice`・`default: "tw"`・`values`＝`tw`・`project`。`commit_task_id`＝`kind: choice`・`default: "付ける"`・`values`＝`付ける`・`付けない`。`lane_setup`＝並行の作業ツリーを作成した直後に打つ用意のコマンド）・`material`（`size_budget`・`hook_tally`・`weekly_material`）・`fixed`（`store`・`tracker`・`github_project`・`backup`・`base_branch`・`loop_max_ships`・`lanes`。`kind: readonly`）。`checks` と `material` の7欄と `lane_setup` は `kind: command`・`default: "なし"`・`off: "なし"`（打たない値）。`repos` は登録簿の `[repos.<名前>]` の欄で、`land`＝`kind: choice`・`default: "ff"`・`values`＝`ff`・`branch`・`pr` と各値の説明の文。`--version` は知らない引数として終了コード2。

`--entries`: タスクの実行の入口にできるスキルを、設定にはよらず（走査先は作業ツリーの `.claude/skills/`・`~/.claude/skills/`・この `tw` と同じチェックアウトの plugin の `skills/`。git の外なら作業ツリーは飛ばす）、1行の JSON `{"entries": [{"value","label","title","description"}]}` で出す（読むだけ）。候補は SKILL.md の frontmatter の `metadata` に `workflow-entry: "true"` を持つスキルだけで、`title` は `workflow-entry-title`（無ければ `label` と同じ）。`--schema`・`--json`・`set` とは一緒に打てない（終了コード2）。
`set <キー> <値>`: 書けるキーは `steps`・`step_check`・`verify`・`verify_before_ship`・`format`・`hook_tally`・`weekly_material`・`size_budget`・`branch`・`shell_write_guard`・`commit_task_id`・`flow`・`lane_setup` の13だけ。`steps` の値は1行の JSON の文字列の配列（例 `'["a","b"]'`）で、1つ以上・重複なし・`--schema` の `values` か今の値にある名前だけで、組み込みの3フェーズでない値（独自のフェーズ）は `implement` より後ろだけ（`implement` が無い並びには置けない。外れると終了コード2）。`.tw/config.toml` には最上位の `steps = ["a", "b"]` として書き、`SET` の値は詰めた JSON。`step_check`・`verify`・`verify_before_ship`・`format`・`hook_tally`・`weekly_material`・`size_budget`・`lane_setup` の値は空でない1行のコマンドか `なし`（空・タブや改行などの制御文字を含む値は終了コード2。`SET` の TSV を壊すため）で、`step_check = "…"` のように書く。`branch` の値は `既定`・`作業ブランチを切る`・`切らない` だけ（外れると終了コード2）。`shell_write_guard` の値は `tw` か `project` だけ（外れると終了コード2）で、`shell_write_guard = "project"` のように書く。`commit_task_id` の値は `付ける` か `付けない` だけ（外れると終了コード2）。`flow` の値は `script`・`pstack`・`by-difficulty` だけ（`skills` を含め外れると終了コード2。`pstack` は `tw plan-phases` が設計・実装・検証・マージのフェーズを出す流れで、レビューと1件ごとの振り返りは出さない。`by-difficulty` は `difficulty` が `opus` のタスクを `pstack`、ほかを `script` に解く。設定ファイルに残った `flow = "skills"` は `script` として読む）。キーの行があれば値だけを差し替え（行末のコメントは残す）、無ければ最後のキーの行の次へ足す。ほかの行と並びは変えない。出力 `SET\t<キー>\t<値>`。知らないキー・語彙の外の値は stderr に理由を出して終了コード2（ファイルは変えない）。設定が無ければ `MISSING`（終了コード6）、読めなければ `INVALID`（終了コード3）

出力: 1行目 `CONFIG\t.tw/config.toml`、続けて全キーを `<キー>\t<解けた値>\t<config|default>`（`config` は設定に書いてある、`default` は既定。コマンドのキーで値が無ければ `なし`、ほかは `-`。`base_branch` を書いていなければ git で決めた主ブランチ。`steps` は詰めた JSON の配列で、無ければ既定の並び）。設定に廃止した `[parts]` が残っていれば `INVALID`（終了コード3。行番号つき）。設定が無ければ `MISSING`（終了コード6）。`.beads` が無くても打てる""",
    ),
    "config-doctor": (
        "このリポジトリが今の読み取りに合っているかを点検する（読むだけ。`--fix` は無い）。",
        r"""このリポジトリが今の読み取りに合っているかを点検する（**読むだけ。`--fix` は無い**）。主ブランチが何で決まったか・設定が読めるか、の2検査を必ず1行ずつ出し、続けて前提のコマンド（python・git・bd・dolt・gh・tw）の行を出し、設定が読めれば Beads の用意とトラッカーの行を足す

終了コード1の意味が他と違う（「直すものがある」。環境の故障ではない）。検査の最悪値を返し、`INVALID` があれば3、直すもの（必須の前提の欠落・古さを含む）があれば1、全部OKで0。点検のコマンドなので、1で止まっても報告するだけでよい。

出力: `base_branch`・`config` の2行。`config\t<OK|MISSING|INVALID>\t<ファイル>\t<詳細>`（読めない・語彙の外は `INVALID`、設定が無い・検証コマンドが無いは `MISSING`）。前提の行は `<python|git|bd|dolt|gh|tw>\t<OK|MISSING|OPTIONAL>\t<必須|任意>\t<版・詳細>`（必須の欠落と最低版未満が `MISSING`。`gh` はトラッカーが github のときだけ必須、`tw` は任意）。設定が読めれば続けて `store\tOK\tbeads`・`beads\t<OK|MISSING>\t<.beads のパス>`（`MISSING` は直すもの）・`tracker\tOK\t<なし|github|jira>`。`.beads` が `OK` ならさらに `backup\t<OK|WARN_BACKUP_SAME_DISK>\t<保存先>`（`.beads` と同じディスクなら警告。終了コードは変えない）。設定の `steps` に組み込みのフェーズ・マージ・独自のフェーズの候補のどれでもない値があれば `steps\tMISSING\t<値,…>\t候補に無いフェーズ（tw plan-phases はフェーズにしない）`（直すもの。無ければ行を出さない）。各行の2語目が `OK`／`MISSING`／`INVALID`（前提の行は `OPTIONAL`、`backup` は `WARN_BACKUP_SAME_DISK` も）""",
    ),
    "metrics": (
        "台帳の `flow/` の記録から、直近 N 日と前の同じ長さの期間の数を並べる（読むだけ）。",
        r"""台帳の `flow/` の記録（`claim`・`release`・`hold`・`verify`・`pause`・`step`・`lap`・`ship`・`done` のたびに `tw` が1行足す。書けなくても元のサブコマンドの出力と終了コードは変わらず、標準エラーに1行出るだけ）から、直近 N 日（既定 7）と、その前の同じ長さの期間の数を並べる（読むだけ）。`verify` は着手を登録したタスクごと、`ship` は送れたタスクごと（`NOTHING` も着手を登録したタスクごとに1行足すが、出力の `shipped` の数は `SHIPPED` だけ。`VERIFY_FAILED`・`CONFLICT`・`RACE` は印を持つタスクごと）に1行

出力: 1行目 `PERIOD\t<N>d\tcurrent\tprevious`、続けて `shipped`（マージした件数）・`lead_median_seconds`・`lead_max_seconds`（着手からマージまで）・`verify_per_task`（1件あたりの `verify` の回数の平均）・`verify_failed`（`FORMAT_FAILED`・`VERIFY_NOT_PASSED` の件数）・`verify_real`・`verify_flaky`・`verify_infra`（`verify_failed` の内訳。`infra` は検証コマンドの終了コード 2、`flaky` は同じタスクの次の着手までに同じ鍵〔作業ツリーの木〕で通った落ち、ほかは `real`）・`verify_unobserved`・`verify_blocked`（`verify` の記録の `stages` に `unobserved`・`blocked` の段を含む回の数。`stages` は検証コマンドの出力の `STAGE\t<段名>\t<pass|fail|unobserved|blocked>` の行から読む）・`ship_verify_failed`（`ship` の `VERIFY_FAILED`）・`ship_verify_failed_stages`（その記録の `stages` で `fail` の段名ごとの回数を `<段名>=<回数>` で多い順に `,` でつなぐ。`stages` の無い記録は `-=<回数>`。`WORSE` の判定には入らない）・`ship_verify_failed_without_tests`（その記録のうち `fail` の段があるのに `tests` が空の回の数。落ちたテストの名前を出さずに止まった回の候補。`WORSE` の判定には入らない）・`reclaim`（`release` のあとの `claim`）・`reflection_none_ratio`（`done` のうち振り返りが兆候なしの割合。`dropped` と、近道か設定で振り返りを省いた `done`〔`reflection` が `skipped`〕は除く）・`fix_within_7d`（期間内の `SHIPPED` の件数に対する、マージから7日以内に `tw new --fixes` で結ばれた直しのタスクの数。`NN% (n/m)`で、1本の直しが複数の元を指しても1本、1本の元に直しが複数付けばその数なので100% を超えうる。台帳の `new` の出来事から数える）・`revert_within_7d`（期間内の `SHIPPED` のうち、マージから7日以内に主ブランチで revert された元のタスクの数。revert は `This reverts commit <SHA>` のコミットで、元の件名の先頭の課題の ID で元を引く。1つの元が何度 revert されても1本で、`fix_within_7d` とは別。主ブランチが決まらなければ `-`）・`finding_correctness`・`finding_criteria`・`finding_convention`・`finding_simplify`（レビュー役の差し戻しの指摘の種類〔順に 正しさ・完了条件・規約・簡素化〕ごとの件数。台帳の `flow_stage` の欄 `kinds` から数え、`不明` は含まない。期間にレビュー役の `flow_stage` が無いか、差し戻しがあるのにどれにも `kinds` が無ければ、0件でなく `-`）・`long_delegation`（歩数が100を超えた委譲の件数。`lap-hook` が残す `long-delegation` の出来事の数）・`long_handback`（返却の本文が約2,000トークンを超えた件数。`handback-guard` が残す `long-handback` の出来事の数）の各行が `<名前>\t<今>\t<前>`（無ければ `-`）。続けて（`--lane` を付けないときだけ）並行の組の行 `lane_groups\t<組の数>`・`lane_group_median_seconds\t<組の最初の着手から最後のマージまでの中央値秒>`・`lane_ratio\t<組の所要 ÷（レーンでない script のタスクの着手からマージまでの中央値 × 組のマージした件数）の中央値>`（値は今の期間だけで前は付けない。組は、`lane_origin` が同じで着手からマージ〔マージに至らなければ解放〕までの区間が重なるタスクを重なりでつないだ集まりで、マージが2件以上のものだけ。組が無ければ `lane_groups\t0` だけ。レーンでない script のタスクが期間に無ければ `lane_ratio` は出さない）。壊れた行は読み飛ばし `SKIPPED\t<件数>`。記録が無ければ `EMPTY`。`--stages` を付けるとこの出力の代わりに、直近 N 日にマージしたタスク〔`ship` が `SHIPPED`〕と、`done` したが `ship` が `NOTHING` だったタスク〔作業先が別のリポジトリのもの〕のフェーズごとの所要時間を `STAGE\t<フェーズ>\t<difficulty>\t<道>\t<件数>\t<中央値秒>\t<最大秒>` の行で出す（道は、着手からマージまでに `direct` の `lap` があり `delegate` の `lap` が無ければ `direct`〔委譲しない近道〕。ほかは `normal`。並びは `direct`・`normal`。フェーズは計画〔`claim`〕・直し〔`direct` の `lap`〕・委譲〔`delegate` の `lap`・`step`〕・検証〔`verify`。記録された所要秒〕・レビュー・レビュー役・振り返り〔それぞれの `lap`〕・合流〔`land` の `lap`〕・マージ〔`done`〕・反映〔`sync` の `lap`〕の順。`edge` 付きの `lap` のフェーズは同じタスクの同じフェーズの `end` の時刻 − `start` の時刻（検証の秒は引かない）で、`end` の無い `start` は所要に入れず、`STAGE` の行のあとに `OPEN\t<フェーズ>\t<件数>` の行で数を出し、先頭には合計 `OPEN_TOTAL\t<件数>` を出す（5 を超えると続けて `INTEGRITY\tWARN\t<フェーズ>=<件数>,…`）（`edge` の無い旧い `lap` は次の規則）。検証でないフェーズの時間は、次の検証でない出来事までの差から、検証の区間〔記録の時刻から記録の秒だけ前まで〕と重なった秒を引く。並列のフェーズの返却が重なっても区間は時刻順に切れて重ならないので、委譲の時間はフェーズごとの和でなく壁時計の長さになる。メインの手打ちと hook が重なって同じフェーズの start が続いても、閉じていない同じフェーズの2つ目の start は数えない。ワークフローの run で `tw flow-result --transcript-dir` が `flow_stage` を書いた着手では、`lap` の `delegate`・`review`・`retro` を区間にも閉じ残りにも数えず、`flow_stage` の区間を数える。前の期間との比較は付けない。材料が無ければ `EMPTY`）。`--escapes` を付けると、`fix_within_7d` に結び忘れた直しの候補を、直近 N 日にマージした元ごとに `ESCAPE\trevert\t<元のID>\t<revert の SHA>`（7日以内の revert）と `ESCAPE\tbug\t<元のID>\t<bug の ID>\t<共通のファイル,…>`（元のマージのあと7日以内にマージした、種類 `bug` で元と同じファイルを変えたタスク。ファイルは `tw ship` が Beads に書いた送ったコミットの範囲の差分）の行で出す（無ければ `NOTHING`）。すでに `tw new --fixes` で結ばれた組は出さない。候補は判定でなく材料で、`fixes` へ自動では書かない。`--flow script|pstack` は（`--stages` とも組める。`--escapes` とは同時に使えず終了コード2）、その流れで着手したタスク〔最後の `claim` の欄 `flow`。欄の無い旧い着手と `claim` の無いタスクは `script`〕の出来事だけで同じ形の数を出す。付けなければ全体。`--lane yes|no` は（`--flow`・`--days`・`--stages` と組める。`--escapes` とは同時に使えず終了コード2）、最後の `claim` の欄 `lane_origin`（レーンで着手したときの起点の作業ツリーの名前）が、`yes` はあるタスク、`no` は無い・`claim` の無いタスクの出来事だけで同じ形の数を出す。付けなければ全体。`--rules` を付けると、この出力の代わりに tw の関門の規則のキーの表（`core/hook_rules.py` の `RULES`）の全行を、共有の git dir の `hook-denials/` の直近 N 日の行から `RULE\t<hook>\t<rule>\t<拒否の件数>\t<log-only の件数>` で出す（0件の行も出す。`--escapes`・`--stages`・`--flow`・`--lane` とは同時に使えず終了コード2）""",
    ),
    "sync": (
        "トラッカーと同期する（`github` は変えた課題を送って Project の Status 欄を揃える、`jira` は取り込み、打ち直しも兼ねる）。",
        r"""トラッカーと同期する（`github` は変えた課題を送って Project の Status 欄を揃え、GitHub からは取り込まない。`jira` は取り込み。打ち直しも兼ねる）

出力: `TRACKER\tOK|FAILED\t…`・`NOTHING`・`BUSY\tsync\t<持ち主の情報>`（別の `tw sync` が走っている。終了コード5）""",
    ),
    "backup": (
        "Beads のバックアップを取る。",
        r"""Beads のバックアップを取る

出力: `BACKUP\tOK|FAILED\t<保存先>`""",
    ),
    "jira-closed": (
        "`jira:close` を外す。",
        r"""`jira:close` を外す

出力: `CLEARED`""",
    ),
    "commit-guard": (
        "Claude Code の PreToolUse hook から呼ばれ、着手中の作業ツリーでのコミット・書き換え・検証コマンドの直打ちを拒む。",
        r"""Claude Code の PreToolUse hook（plugin の `hooks/hooks.json` だけが掛ける）から呼ばれる。`--agent-scoped`（`hooks/hooks.json` だけが付け、殻 `${CLAUDE_PLUGIN_ROOT}/bin/tw-hook` 越しに呼ぶ）があるときは、入力に `agent_id` があるとき（サブエージェント。名前は問わない）だけ掛け、無ければ（主のセッション）通す。stdin の hook の入力を読み、Bash のコマンドのうちコミットを作る git のサブコマンド（`commit`・`merge`・`pull`・`cherry-pick`・`revert`・`am`・`rebase`）の実効の作業先（入力の `cwd`・`cd <dir>`・`git -C <dir>`）に `.tw/local/task-open-claims/` の記録（読む順は WORKFLOW.md の「ファイル配置と設定ファイル」の記録の行のとおり、`.tw/local/` が無ければ `.tw/` 直下、それも無ければ作業ツリー固有の git dir）があれば拒む。ただし実効の作業先で `ref-guard` が効いていれば（打つたびに確かめる。効かない場面は tw-reference.md「hook の関門」節）コミットは拒まず git の hook に任せる（入力に `agent_id` がある委譲先の `commit`・`cherry-pick`・`revert`・`am` は、主ブランチの祖先にならないコミットを必ず作るので任せずに拒む）。記録があるとき、`ref-guard` を外す書き方のコマンド（`TW_REF_GUARD_ALLOW=`・`export TW_REF_GUARD_ALLOW`・`core.hooksPath` を書き換える形。形の一覧は tw-reference.md「hook の関門」節。名前を読むだけの `grep`・`git config --get core.hooksPath` などは通す）は拒む。コミットのほかに、シェルでのファイルの書き換え（`sed -i`・`perl -i`・`>`・`>>`・`tee`、`-c`・ヒアドキュメントに書き込みが見える python）も、書き先（python は実効の作業先）を含む作業ツリーに記録があれば拒む（入力の `cwd` に記録が無くても、書き先がその作業ツリーの中なら拒む）。書き先の作業ツリーの設定が `shell_write_guard = "project"`（プロジェクトが自前のシェル書き込みの hook を持つ印）なら、その書き先の書き換えは見ない（書き先ごとに設定を読む。入力の `cwd` が project でも書き先が設定の無い別の作業ツリーなら拒む。ほかの規則は変わらない）。作業ツリーの外・`.gitignore` で無視されるパス・`/dev/`・判定しきれない書き方（変数展開・変数やコマンド置換で決まる `cd` のあと・`eval`・`bash -c`）は通す。さらに、実効の作業先に記録があるとき、その作業ツリーの設定の `verify`・`verify_before_ship` と同じコマンドの直打ちも拒んで `tw verify` を案内する。同じと見なすのは、`&&`・`;`・`|` を含まない設定のコマンドの語で始まり、残りが `-` で始まる語（`--full` など）だけのとき。`&&`・`;`・`|` で割れた各コマンドを別々に見る（`./check.sh` を `tail` に渡すパイプも拒む）。先頭の `env`・`command`・`VAR=値` の前置きとリダイレクトは無視し、`cd` は実効の作業先として追う。コマンドがパスで書かれていれば、実効の作業先（設定は作業ツリーの根）から解いて同じファイルを指すかで比べる（`./check.sh` と絶対パスは同じ）。旗でない語が続く絞った実行（`./check.sh path/to.test.ts`）・`bash ./check.sh`・`timeout …`・`tw verify`・設定が読めないか `なし` のときは通す。`cwd` が作業ツリーの外のまま絶対パスで打つものも、作業先に設定が無いので通す（既知の取りこぼし）。入力の `cwd` に記録があり、そのタスクの `### 作業先` が別のリポジトリなら、そのリポジトリの作業ツリーのうち枝の名前がタスクIDの小文字のもの（`handback-guard` と同じ）にも記録があるとみなして、書き換えと検証コマンドの直打ちを拒む（コミットは拒まない）。入力の `cwd` が作業先の作業ツリーそのものなら、着手した作業ツリーを引けないので通す（既知の取りこぼし）。メインのセッションには、書き込みの `bd` の拒否のほか掛からない。別の作業ツリー・別のリポジトリへのコミットには掛からない。Bash のコマンド文字列に `git` が出ないコミット（`sh -c`・スクリプト越し）には効かない（`ref-guard` が効く作業ツリーでは git の側で拒み、効かなければ `finish`・`done` の `COMMITS_SINCE_CLAIM` が事後に拾う）。`bd` は、書き換えか直打ちの先が記録の無い作業ツリーで、入力の `cwd` に記録があるときだけ読む。

追加の規則（どれも実効の作業先に記録があるときだけ）: 委譲先は `git stash`（`list`・`show` を除く）・`git add -A`/`--all`/`.`（`--` の後ろの `-A` はファイル名、`-n` は通す）・`git push`（`-n` を除く）・`git worktree remove|prune`・`git branch -d|-D|--delete` も拒む。書き込みの `bd`（`update`・`close`・`create`・`reclaim`・`dep add|remove`・`kv set|clear` など。`show`・`list`・`ready`・`kv get`・`--readonly` 付きは通す）は、主のセッションにも拒む（コマンドに `bd` の語があるときだけ解析する）。レビュー役（旗 `--acceptor`、または入力の `agent_type` の最後の `:` より後ろが `acceptor`）は、書き込みの `tw` を打つ単純コマンドと検証コマンドの直打ちを拒む（通す `tw` は `commit_guard.py` の `ACCEPTOR_TW_READS`: `show`・`status`・`find`・`plan-check`・`verify-check`・`config`〔`set` なし〕・`config-doctor`・`metrics`・`lanes`・`relay`〔`--body-file` なし〕）（`agents/acceptor.md` は `check_repo.py` の規則で frontmatter に hooks を持てないので、旗は手で付けて呼ぶときの口で、plugin では `agent_type` で見分ける）。実装役（入力の `agent_type` の最後の `:` より後ろが `implementer`）は、一覧の外の `tw` を打つ単純コマンドを拒む（通す `tw` は `commit_guard.py` の `ACCEPTOR_TW_READS` の読み取りと、`IMPLEMENTER_TW_WRITES`: `brief`・`edit`・`pause`・`plan-phases`・`relay`・`step`・`verify`。引数の無い `tw` は拒む）

出力: 拒むときだけ PreToolUse の deny の JSON 1行。理由は「着手（タスクID）が登録されていて tw done の前の作業ツリー（パス）では」で始まり、規則ごとに次の一手を続ける: コミット・`ref-guard` を外す書き方は「コミットせず…報告で返す」、書き換えは「…`Edit`・`Write` で書く」、検証コマンドは委譲先なら「…`tw verify` で打つ」・レビュー役なら「検証はメインが持つ」、`git stash`・`git add -A`・`git push`・`git worktree remove`・`git branch -d` は打った形と次の一手（`git show HEAD:<path>`・個別の `git add`・`tw land` など）、書き込みの `bd` は「`tw` が打つ」、レビュー役の書き込みの `tw` は「レビュー役は状態を変える tw を打たない」、実装役の一覧の外の `tw` は「着手・マージ・登録はメインが行う。…要る操作は報告に書いて返す」。通すときは何も出さない

拒否の判定とは別に、入力に `agent_id`・`session_id` があり `cwd` の作業ツリーの着手の記録がちょうど1件なら、台帳の `flow/` へ `agent` の出来事（`agent`・`session`）を最初の1回だけ足す（印は `.tw/local/task-agent-tasks/<agent_id>`。振り返りが transcript をタスクに紐付ける）

"""
        + HOOK_NOTE,
    ),
    "handback-guard": (
        "Claude Code の hook から呼ばれ、作業があるのに計画・検証が欠けた返却を agent ごとに1回だけ拒否し、friction log（`steps` に `retrospect` がある script 流だけ）・構造の節の欠けは知らせて log-only で記録する。",
        r"""Claude Code の hook（plugin の `hooks/hooks.json` だけが掛ける。`SubagentHandback`〔`Agent` の委譲。auto mode でだけ提供される〕と `StructuredOutput`〔ワークフローの agent〕の `PreToolUse` に掛け、`SubagentStop` には掛けない。ワークフローの agent は `StructuredOutput` のあとの block を受けて終わるので効かない）から呼ばれる。`StructuredOutput` の値の `stopped` が真か `outcome` が `stopped` なら判定しない。`--agent-scoped` の扱いは `commit-guard` と同じで、さらに `Edit`・`Write`・`NotebookEdit` を一度でも使ったサブエージェントの返却だけを判定する（`hooks/hooks.json` が matcher `Edit|Write|NotebookEdit` の `PreToolUse` でも呼び、`cwd` の作業ツリーに着手の記録があれば `agent_id` ごとの印 `.tw/local/task-agent-writers/<agent_id>` を書いて何も出さない。この `PreToolUse` では印より先に `work-repo-guard` の判定も同じ起動で当て〔`agent_id` の有無を問わない。拒むなら deny を出して印は書かない〕、`hooks/hooks.json` は `work-repo-guard` を別に起動しない。書き先 `file_path`・`notebook_path` が作業ツリーとタスクの作業先の外なら書かず、書き先が読めない入力・タスクや作業ツリーが引けないときは書く側に倒す。印は着手の記録が無くなると消える。書き換えないレビュー役の返却は判定しない）。入力の `cwd` の作業ツリーに `.tw/local/task-open-claims/` の記録（`commit-guard` と同じ読む順。`verify`・`step`・`pause` の記録も同じ）があり、記録のタスクのどれかに作業（`claim` した時点の `HEAD` より後のコミットか、タスク自身のファイル以外の変更）があって、`plan-check` が `PLAN_FIRST`・`PLAN_REGISTERED` でないか、`verify-check` が `VERIFIED_SAME`・`NOTHING` でなく `step` の記録も効かず、`pause` の記録（フェーズの印の `pause` を含む）もいまの中身と違えば `PLAN_OR_VERIFY_MISSING`（`agent_id` があってまだ拒否していなければ拒否し、印 `.tw/local/task-agent-denied/<agent_id>` を書く。2回目と `agent_id` の無い呼び出しは通して知らせる。欠けたまま通れば `tw accept` の `NOT_VERIFIED` と ship の `verify_before_ship` が止める）。フェーズの印はどれか1つが効けば通すので、並列のフェーズの担当が `tw step` を打ち忘れて返しても、ほかの並列のフェーズの効いている印で通る（担当を見分けないため。メインが返却の本文と差分でレビューする）。タスクの `### 作業先` が別のリポジトリなら、枝の名前がタスクIDの小文字の作業ツリーにも同じ判定を当てる（作業は主ブランチとの分かれ目より後のコミットか変更で、`verify-check`・`step`・`pause` の記録はその作業ツリーのもの。作業先に `.tw/config.toml` を置けば、`.beads` が無くても作業先の作業ツリーで `tw verify` が打てて記録が効く。作業先の作業ツリーで `tw verify` が設定の判定（`MISSING`・`INVALID`）で打てないとき、または設定に検証コマンドが無いときは、`verify-check` を `NOTHING` と同じに扱って通す。その作業ツリーがまだ無ければ見ない）。`verify-check` が `VERIFIED_SAME` で通る返却でも、計画のフェーズが2つ以上でその作業ツリーにも着手した作業ツリーにも `tw step` の記録（`.tw/local/task-step-stamps/<ID>.<n>`）が1つも無ければ、フェーズを飛ばしたとして同じく知らせる（`1..N-1` の全部まではそろえさせない）。計画・検証が揃った作業のある返却でも、`steps` に `retrospect` があり script 流のときだけ、読める経路（`SubagentHandback`）で本文に `friction log:` の箇条（`- friction log: なし` か色つきの行）が1行も無ければ、`FRICTION_LOG_MISSING` を知らせて log-only で記録する（friction は missing として扱う。途中のフェーズの返却も同じ）。作業の無い返却（前提が誤り・`dropped`・計画だけの回）は何も知らせない。並列のフェーズの印はフェーズごとに残り、並列の組になるフェーズの触るファイルの書き換えでは崩れない（止める返却は `tw pause T-xxx <n>` でフェーズの印にする）。この関門は `hooks/hooks.json` の 1 か所から走り、殻 `${CLAUDE_PLUGIN_ROOT}/bin/tw-hook` 越しに `bin/tw` を呼ぶ。記録した `tw` と照らす `tw` の版が違うと中身の鍵の `scheme` が合わず `NOT_VERIFIED scheme <照らした側のチェックアウトの `tw_verify.py` のパス>` で止まる。クローンと取り込みを同じチェックアウトに揃え、第3列のチェックアウトの `bin/tw`（またはそこへ解決される PATH の `tw`）で `tw verify` を打ち直す。`bd` を呼ぶ

出力: 拒否か知らせのときだけ JSON 1行（`PreToolUse` の `permissionDecision: "deny"` か `additionalContext`。`PLAN_OR_VERIFY_MISSING` の文は欠けた `plan-check`・`verify-check` の行と次の一手で、拒否と通過で分かれる。次の一手は入力の `agent_type` の最後の `:` より後ろが `implementer` なら実装の手順、ほか（無い・`general-purpose`・`pstack:poteto-agent` など）は依頼が書き換えを求めたかで分けた2つの手（求めたなら実装の手順、求めていなければ新しいファイルを作業ツリーの外へ移して報告に書く）。作業先の作業ツリーの行にはそのパスを添える。`Edit`・`Write`・`NotebookEdit` の `PreToolUse` では、`work-repo-guard` の拒みの deny を出す）で、規則のキーごとに `hook-denials/` へ行を残す（拒否は `mode` 無し、通過は `mode: "log-only"`）。出力が無いとき・`SubagentStop` などほかのイベントやツールには何も出さない。通す返却では:`SubagentHandback` の本文が約2,000トークン（ASCII 4文字＝1、ほかの1文字＝1と数えた近似）を超えていれば、同じく着手の記録がちょうど1件のとき `flow/` に `long-handback`（`tokens`・`agent`）を1行足す（`tw metrics` の `long_handback`。出力も終了コードも通す判定も変えない）

"""
        + HOOK_NOTE,
    ),
    "work-repo-guard": (
        "Claude Code の PreToolUse hook から呼ばれ、着手中のタスクの作業先（別のリポジトリ）の本体の作業ツリーへの Edit・Write・NotebookEdit を拒む。",
        r"""Claude Code の `PreToolUse` hook から呼ばれる。plugin の `hooks/hooks.json` は別に起動せず、matcher `Edit|Write|NotebookEdit` の `handback-guard` の1回の起動の中でこの判定を当てる（このサブコマンドは同じ判定を単独で打つ口）。主のセッションにもサブエージェントにも掛かる。`claim` と、着手中の `## やること` を書き換える `edit` が残す `task-work-repo/T-xxx` の印（それより前の版の `claim` が残した `task-main-dirty/T-xxx` も印と見る）の無い着手は、Beads を引かずに通す。入力の `cwd` で着手が登録されたタスクの `### 作業先` が別のリポジトリで、書き先がその本体の作業ツリーの中にあり、枝の名前がタスクIDの小文字の作業先の作業ツリーの中でないときに拒む。理由に `git worktree add` の1行を添える。着手した作業ツリーの中・どちらでもない場所・作業先が無いか同じリポジトリのタスク・着手の登録が無い作業ツリー・タスクや作業ツリーが引けないときは通す。

出力: 拒むときだけ JSON 1行（deny）。通すときは何も出さない

"""
        + HOOK_NOTE,
    ),
    "ask-guard": (
        "Claude Code の PreToolUse hook から呼ばれ、`/loop` に載せたタスクの作業中の AskUserQuestion を拒む。",
        r"""Claude Code の `PreToolUse` hook（plugin の `hooks/hooks.json` の matcher `AskUserQuestion`。殻 `${CLAUDE_PLUGIN_ROOT}/bin/tw-hook` 越しに呼ぶ）から呼ばれる。`--agent-scoped` を持たず、名前（`agent_type`）を見ないので主のセッションにもサブエージェントにも掛かる。入力の `tool_name` が `AskUserQuestion` で、`cwd` の作業ツリーに `.tw/local/task-open-claims/` の記録（`commit-guard` と同じ読む順）があり、記録のタスクのどれかが `loopable: Y` で、作業のフェーズの後でなければ拒む。作業のフェーズの後とは、主のセッション（入力に `agent_id` が無い）で、台帳の `flow/` のそのタスクの最後の `claim` より後の最後の `lap` が `accept` の `end` か、フェーズ `retro`・`land`・`sync` のとき（振り返りの lap を打たない流れでもレビューの後は通す）。サブエージェント（`agent_id` がある）の質問はフェーズによらず拒む。`tw` にも `bd` にも書かない（`bd` は読む）

出力: 拒むときだけ PreToolUse の deny の JSON 1行（理由はタスクIDと次の一手: 論点を `tw hold T-xxx --reason-file - --unlock-file <ファイル>` に渡して外し、作業ツリーに作業が残っておらず出力が `CONTINUE\tY` なら `/loop` は次の1件へ、`CONTINUE\tN` か作業が残っていれば人に委譲して終える）。通すとき・ほかのツールには何も出さない

"""
        + HOOK_NOTE,
    ),
    "lap-hook": (
        "Claude Code の hook から呼ばれ、委譲と振り返りのフェーズの頭と、レビュー役の停止での `review` の end・振り返りの agent〔`retrospector`〕の停止での `retro` の end の `lap` を台帳に書く。手で打たない。",
        r"""Claude Code の hook（plugin の `hooks/hooks.json` の `SubagentStart`・`SubagentStop`。殻 `${CLAUDE_PLUGIN_ROOT}/bin/tw-hook` 越しに呼ぶ）から呼ばれる。関門ではなく記録で、何も拒まない。入力の `cwd` の作業ツリーの `.tw/local/task-open-claims/` の記録（`commit-guard` と同じ読む順）がちょうど1件のとき、そのタスクの `flow/` に次の `lap` を1行足す。`SubagentStop` で `agent_type` の最後の `:` より後ろが `acceptor` でフェーズ `review` が開いていれば `review` の `end`（`agent_type` が無い・文字列でないときは何もしない）。同じく `SubagentStop` で最後の `:` より後ろが `retrospector` でフェーズ `retro` が開いていれば `retro` の `end`。ほかは `start`:`SubagentStart` で `agent_type` の最後の `:` より後ろが `implementer`・`no-delegate`（改名前の実装役）・`general-purpose` ならフェーズ `delegate`（レビュー役 `acceptor` などほかの名前は書かない。`accept` が開いているあいだ〔レビュー中の差し戻しの再開〕も書かない）、`retrospector` ならフェーズ `retro`（最後の `claim` 以降の `accept` の最後の端が `end` のときだけ）。どちらも、最後の `claim` 以降でそのフェーズが開いていれば（`start` に `end` が続かない。手打ちの `lap` を含む）書かない。記録が0件か2件以上・ほかのイベントやツールは何もしない。`SubagentStop` では agent の種類を問わず（matcher なし）、`handback-guard` が残した書いた印のある `agent_id` の `agent_transcript_path` の歩数（`usage` を持つ assistant メッセージの id の種類数）が100を超えていれば、記録がちょうど1件のとき `flow/` に `long-delegation`（`steps`・`agent`）を1行足す（`tw metrics` の `long_delegation`。上の `lap` を書くかとは別に判定する）。end は `lap T-xxx accept start`（`delegate`。`tw accept` が打つ）・`finish`（`retro`）・`lap-hook` 自身（`retrospector` の停止で `retro`）が書く。`bd` は記録の `difficulty` を引くために読む

出力: 何も出さない（`SubagentStart` の stdout は委譲先の文脈に入りうる）。終了コードはいつも0。読めない入力も何もせずに通す""",
    ),
    "added-line-hook": (
        "Claude Code の hook から呼ばれ、サブエージェントが足したコメントの行と言い切りの行、コードから消えた名前を指す行を編集の直後に知らせる。手で打たない。",
        r"""Claude Code の hook（plugin の `hooks/hooks.json` の matcher `Edit|Write` の `PostToolUse`。殻 `${CLAUDE_PLUGIN_ROOT}/bin/tw-hook` 越しに呼ぶ）から呼ばれる。関門ではなく知らせで、何も拒まない。入力に `agent_id` があり、`cwd` の作業ツリーに `.tw/local/task-open-claims/` の記録があり、書き先がその作業ツリーかタスクの作業先の中のときだけ、次の2つを知らせる。1つ目は足した行のうち次の行:コメントの行（拡張子の表は `comment_lines.py` の `LINE_MARKS`。Python の docstring とコードの行末のコメントは数えない）と、言い切りの語（`added_line_hook.py` の `CLAIM_WORDS`）を含む `.md` の行。字も数字も無い行と、パスが `docs/history/`・`docs/research/` の下のファイルは出さない。足した行は `tool_response` の `structuredPatch`（新規の `Write` は全行）で決め、編集後のファイルの同じ番号の行と字が違えば出さない。同じ行（ファイルの絶対パスと、前後の空白を除いた字）は `agent_id` ごとに1回だけ出し、出した印を `.tw/local/task-agent-shown-lines/<agent_id>` に sha1 で残す（着手の記録が無くなると消える）。1回に出すのは 20 行、1行は 160 字まで。2つ目は、この編集でコードの行から消えた識別子（5字以上で、小文字の直後の大文字か `_`・`-` を含むもの）を指すコメントの行と `.md` の行。編集したファイルの拡張子が `LINE_MARKS` に無い編集と新規の `Write` は対象外。指す行は、書き先の git リポジトリを `git grep --untracked`（`docs/history/`・`docs/research/`・`*.json` を除く）で探し、コードの行にまだ残る名前は丸ごと除く。指す行の少ない名前から並べ、同じ行は1回で 5 行まで出し、超えた分は `ほか n 行` にする。同じ名前と行（名前・ファイルの絶対パス・前後の空白を除いた字）は `agent_id` ごとに1回だけ出す

出力: 知らせる行があるときだけ `hookSpecificOutput.additionalContext` の JSON 1行（足した行はファイルのパス・`<行>\t<字>`・コメントの判定の1問・言い切りの行の裏づけの1文。消えた名前は見出しと `<パス>:<行>\t<名前>`。両方あれば改行でつなぐ）。終了コードはいつも0。読めない入力も何も出さずに通す""",
    ),
    "accept-hook": (
        "Claude Code の hook から呼ばれ、レビュー役（`acceptor`）の起動の前にレビューの準備を、停止で締めを打つ。手で打たない。",
        r"""Claude Code の hook（plugin の `hooks/hooks.json` の matcher `(^|:)acceptor$` の `SubagentStart`・`SubagentStop`。殻 `${CLAUDE_PLUGIN_ROOT}/bin/tw-hook` 越しに呼ぶ）から呼ばれる。`agent_type` の最後の `:` より後ろが `acceptor` で、入力の `cwd` の作業ツリーの着手の記録がちょうど1件のときだけ動く（設定 `flow` は見ない）。周回は最後の `claim` 以降の最後の出来事 `accept_round`（`round`・`tree`）で読み、`round` が1以上なら開いている。
- `SubagentStart`: 開いた周回が無ければ `accept <ID>` と、その出力を渡した `brief acceptor <ID> --accept-file -` を打つ。判定が `REVIEW` なら `accept_round`（`round` 1・`SNAPSHOT` の木）を書く。開いた周回があれば `lap <ID> review start` と `brief acceptor <ID> --round <n+1> --since <前の木>` を打ち、`accept_round`（`round` n+1・`brief` の1行目の末尾の木）を書く。`additionalContext` の1行目は判定の行（2周目以降は `REVIEW\tround\t<n>`）、続けて `SNAPSHOT\t<木>`（あれば）・`accept` の出力・依頼文。`accept`・`lap`・`brief` が止まったら（終了コードが0でないか判定の行が無い）1行目を `STOP\t<最後の行>` にし、`accept_round` は書かない
- `SubagentStop`: `agent_transcript_path` の末尾 12 行の `StructuredOutput` の `input.verdict` を読む（読めなければ 0.5 秒おきに最大4回読み直す）。`accept` で周回が開いていれば `accept <ID> --after-review` を打ち、最後の行が `VERIFIED` で始まれば `accept_round`（`round` 0）を書いて閉じる。そうでなければ周回を開いたまま何も出さない（`tw flow-result` が閉じる）。`reject`・読めない・周回が無い（`SKIP`・`NOTHING`・`NO_RANGE` の周）ときは何もしない

周回を閉じるのは、この hook の締めと `flow-result`（`round` 0 を書く）と `claim`（最後の `claim` より前は読まない）。

出力: `SubagentStart` は `hookSpecificOutput.additionalContext` の JSON 1行、`SubagentStop` は何も出さない。終了コードはいつも0。読めない入力も何もせずに通す""",
    ),
    "lane-hook": (
        "Claude Code の hook から呼ばれ、ワークフロースクリプトの実行の agent の隔離（`WorktreeCreate`）に、レーンの作業ツリーのパスを返す。手で打たない。",
        r"""プロジェクトの `.claude/settings.json` に登録する（plugin の `hooks/hooks.json` には入れない。殻 `bin/tw-hook` 越しに呼ぶ）。`WorktreeCreate` の入力の `name` が `wf_<実行の ID>-<連番>` のとき、(1) 実行の ID が登録簿でレーンに結び付いていればそのレーンの作業ツリー、(2) 入力の `cwd` の作業ツリー（起点）に有効な予約〔`tw claim --lane` が置く。期限10分〕があれば、消費して実行の ID を結び付け、そのレーンの作業ツリーを返す。(3) どちらでもなければ（`agent-<ID>` など形が違うときも）`<起点の根>/.claude/worktrees/<name>` に `cwd` の HEAD から枝 `worktree-<name>` で作成して返す（用意は走らせない）。`SubagentStop` では、規則3で作成した作業ツリーに変更が無ければ作業ツリーと枝を削除する。

出力: `WorktreeCreate` は作業ツリーのパスの1行だけ。返せない・作成に失敗したときは stderr に1行出して終了コード1（agent の起動が失敗する）。ほかは何も出さず終了コード0""",
    ),
    "ref-guard": (
        "git の reference-transaction hook から呼ばれ、着手中の作業ツリーで主ブランチに無いコミットへ枝を動かす更新を拒む。手で打たない。",
        r"""`tw claim` が共有の git dir の `hooks/reference-transaction` に置く薄い殻から、状態 `prepared` のときだけ呼ばれる（`core.hooksPath` があるときと、印の無い利用者の hook があるときは置かない）。stdin の `<old> <new> <ref>` の行のうち、`ref` が `HEAD` か今の枝で、`new` が `old` と違うコミットで、主ブランチの祖先でないものがあり、git を打った作業ツリーに着手の記録があれば拒む。呼び手（主のセッションかサブエージェントか）もシェルの書き方（`sh -c`・スクリプト越し・`--no-verify`）も問わない。`tw` 自身の git は環境変数 `TW_REF_GUARD_ALLOW` を付けるので拒まない。記録の無い作業ツリー・ほかの枝の更新・判定できないとき（git や設定が読めない）は通す

出力: 拒むときだけ標準エラーに理由の1行（「委譲先はコミットせず、変更は作業ツリーに残したまま報告で返す。メインは `tw finish` で送る」）を出し、共有の git dir の拒否の記録へ actor `不明` の `MOVE_REF` を足して終了コード1（git の hook の取り決め。TSV の取り決めと、Claude Code の hook の JSON の取り決めの例外）。通すときは何も出さず0""",
    ),
}


class _Commands:
    """サブコマンドを足すとき、`SUBCOMMAND_HELP` の説明を必ず付ける。"""

    def __init__(self, sub: argparse._SubParsersAction) -> None:
        self._sub = sub

    def add_parser(self, name: str) -> argparse.ArgumentParser:
        line, description = SUBCOMMAND_HELP[name]
        return self._sub.add_parser(
            name,
            help=line,
            description=description,
            formatter_class=argparse.RawDescriptionHelpFormatter,
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tw")
    sub = _Commands(parser.add_subparsers(dest="command", required=True))

    p_status = sub.add_parser("status")
    p_status.add_argument("--all", dest="show_all", action="store_true")
    p_status.add_argument("--check", action="store_true")
    p_status.add_argument("--claims", action="store_true")
    p_status.add_argument("--lanes", action="store_true")

    p_new = sub.add_parser("new")
    p_new.add_argument("--summary")
    p_new.add_argument("--difficulty", choices=taskfile.DIFFICULTY_VALUES)
    p_new.add_argument("--loopable", choices=taskfile.LOOPABLE_VALUES)
    p_new.add_argument("--importance", choices=taskfile.LEVEL_VALUES)
    p_new.add_argument("--urgency", choices=taskfile.LEVEL_VALUES)
    p_new.add_argument("--deps", default="")
    p_new.add_argument("--fixes", default="")
    p_new.add_argument("--reverts", default="")
    p_new.add_argument("--hold", action="store_true")
    p_new.add_argument("--draft", action="store_true")
    p_new.add_argument("--candidate", nargs=2, default=None, metavar=("SIGNAL", "PLACE"))
    p_new.add_argument("--intake-request", default=None, metavar="TEXT")
    p_new.add_argument("--kind", default=None, choices=taskfile.KIND_VALUES)
    p_new.add_argument("--epic", default=None)
    p_new.add_argument("--body-file")
    p_new.add_argument("--batch", metavar="JSON")

    p_epic = sub.add_parser("epic")
    p_epic.add_argument("action", choices=("new",))
    p_epic.add_argument("--summary", required=True)

    p_claim = sub.add_parser("claim")
    p_claim.add_argument("task_id")
    p_claim.add_argument("--lane", action="store_true")

    p_release = sub.add_parser("release")
    p_release.add_argument("task_id")
    p_release.add_argument("--force", action="store_true")

    p_hold = sub.add_parser("hold")
    p_hold.add_argument("task_id")
    p_hold.add_argument("--reason-file", required=True)
    p_hold.add_argument("--unlock-file", default=None)
    p_hold.add_argument("--unlock-after", dest="unlock_after", default=None)

    p_done = sub.add_parser("done")
    p_done.add_argument("task_id")
    p_done.add_argument("--dropped", action="store_true")
    p_done.add_argument("--result-file", required=True)
    p_done.add_argument("--reflection", choices=tw_claim.REFLECTION_VALUES, default=None)

    sub.add_parser("ship")
    p_finish = sub.add_parser("finish")
    p_finish.add_argument("task_id")
    p_finish.add_argument("--dropped", action="store_true")
    p_finish.add_argument("--result-file", default=None)
    p_finish.add_argument("--resume", action="store_true")
    p_finish.add_argument("--message", required=True)
    p_finish.add_argument("--reflection", choices=tw_claim.REFLECTION_VALUES, default=None)
    p_finish.add_argument("--add", dest="files", action="append", default=[])
    p_land = sub.add_parser("land")
    p_land.add_argument("branch")
    p_land.add_argument("--fold", action="store_true")

    sub.add_parser("config-doctor")
    p_config = sub.add_parser("config")
    p_config.add_argument("--schema", action="store_true")
    p_config.add_argument("--json", action="store_true")
    p_config.add_argument("--entries", action="store_true")
    p_config.add_argument("action", nargs="?", choices=("set",))
    p_config.add_argument("key", nargs="?")
    p_config.add_argument("value", nargs="?")

    p_show = sub.add_parser("show")
    p_show.add_argument("task_id")

    p_find = sub.add_parser("find")
    p_find.add_argument("words", nargs="*")
    p_find.add_argument("--kind", default=None, choices=taskfile.KIND_VALUES)
    p_find.add_argument("--repo", default=None)
    p_find.add_argument("--epic", default=None)

    p_plan_check = sub.add_parser("plan-check")
    p_plan_check.add_argument("task_id")

    p_plan_phases = sub.add_parser("plan-phases")
    p_plan_phases.add_argument("task_id", nargs="?")
    p_plan_phases.add_argument("--lanes")
    p_plan_phases.add_argument("--through")
    p_plan_phases.add_argument("--also")
    p_plan_phases.add_argument("--skipped")

    p_accept = sub.add_parser("accept")
    p_accept.add_argument("task_id")
    p_accept.add_argument("--after-review", dest="after_review", action="store_true")

    p_brief = sub.add_parser("brief")
    p_brief.add_argument("role", choices=(tw_brief.ROLE_IMPLEMENTER, tw_brief.ROLE_ACCEPTOR))
    p_brief.add_argument("task_id")
    p_brief.add_argument("--rewrite", action="store_true")
    p_brief.add_argument("--visual", action="store_true")
    p_brief.add_argument("--accept-file", dest="accept_file", default=None)
    p_brief.add_argument("--image", dest="images", action="append", default=[])
    p_brief.add_argument("--round", dest="round_number", type=int, default=None)
    p_brief.add_argument("--since", default=None)

    sub.add_parser("verify").add_argument("task_id", nargs="?")
    sub.add_parser("verify-check")
    p_lap = sub.add_parser("lap")
    p_lap.add_argument("task_id")
    p_lap.add_argument("stage")
    p_lap.add_argument("edge", nargs="?", default=None)
    sub.add_parser("loop-check")
    p_lanes = sub.add_parser("lanes")
    p_lanes.add_argument("--epic", default=None)
    p_relay = sub.add_parser("relay")
    p_relay.add_argument("task_id")
    p_relay.add_argument("key", nargs="?", default=None)
    p_relay.add_argument("--body-file", dest="body_file", default=None)
    p_flow = sub.add_parser("flow-result")
    p_flow.add_argument("task_id")
    p_flow.add_argument("--json-file", dest="json_file", required=True)
    p_flow.add_argument("--patch", default=None)
    p_flow.add_argument("--transcript-dir", dest="transcript_dir", default=None)
    p_metrics = sub.add_parser("metrics")
    p_metrics.add_argument("--days", type=int, default=metrics.DAYS_DEFAULT)
    p_metrics.add_argument("--stages", action="store_true")
    p_metrics.add_argument("--escapes", action="store_true")
    p_metrics.add_argument("--rules", action="store_true")
    p_metrics.add_argument("--flow", choices=layout.FLOW_VALUES, default=None)
    p_metrics.add_argument("--lane", choices=("yes", "no"), default=None)
    p_commit_guard = sub.add_parser("commit-guard")
    p_commit_guard.add_argument("--agent-scoped", dest="agent_scoped", action="store_true")
    p_commit_guard.add_argument("--acceptor", action="store_true")
    p_pause = sub.add_parser("pause")
    p_pause.add_argument("task_id", nargs="?")
    p_pause.add_argument("step", nargs="?")
    p_step = sub.add_parser("step")
    p_step.add_argument("task_id")
    p_step.add_argument("step")
    sub.add_parser("handback-guard").add_argument("--agent-scoped", dest="agent_scoped", action="store_true")
    sub.add_parser("work-repo-guard")
    sub.add_parser("ask-guard")
    sub.add_parser("lap-hook")
    sub.add_parser("added-line-hook").add_argument("--agent-scoped", dest="agent_scoped", action="store_true")
    sub.add_parser("accept-hook")
    sub.add_parser("lane-hook")
    sub.add_parser("ref-guard").add_argument("state")

    p_edit = sub.add_parser("edit")
    p_edit.add_argument("task_id")
    p_edit.add_argument("--body-file", action="append", default=None)
    p_edit.add_argument("--section", action="append", default=None)
    p_edit.add_argument("--summary", default=None)
    p_edit.add_argument("--difficulty", default=None, choices=taskfile.DIFFICULTY_VALUES)
    p_edit.add_argument("--loopable", default=None, choices=taskfile.LOOPABLE_VALUES)
    p_edit.add_argument("--importance", default=None, choices=taskfile.LEVEL_VALUES)
    p_edit.add_argument("--urgency", default=None, choices=taskfile.LEVEL_VALUES)
    p_edit.add_argument("--status", default=None, choices=("todo", "hold"))
    p_edit.add_argument("--add-deps", dest="add_deps", default=None)
    p_edit.add_argument("--remove-deps", dest="remove_deps", default=None)
    p_edit.add_argument("--after-work", dest="after_work", action="store_true")
    p_edit.add_argument("--change-frame", dest="change_frame", action="store_true")
    p_edit.add_argument("--kind", default=None, choices=(*taskfile.KIND_VALUES, beads.KIND_NONE))
    p_edit.add_argument("--epic", default=None)
    p_edit.add_argument("--unlock-after", dest="unlock_after", default=None)

    p_adopt = sub.add_parser("adopt")
    p_adopt.add_argument("bd_id")
    p_adopt.add_argument("--difficulty", required=True, choices=taskfile.DIFFICULTY_VALUES)
    p_adopt.add_argument("--loopable", required=True, choices=taskfile.LOOPABLE_VALUES)
    p_adopt.add_argument("--importance", choices=taskfile.LEVEL_VALUES)
    p_adopt.add_argument("--urgency", choices=taskfile.LEVEL_VALUES)
    p_adopt.add_argument("--summary", default=None)
    p_adopt.add_argument("--kind", default=None, choices=taskfile.KIND_VALUES)
    p_adopt.add_argument("--body-file", required=True)

    sub.add_parser("sync")
    sub.add_parser("backup")

    p_jira_closed = sub.add_parser("jira-closed")
    p_jira_closed.add_argument("task_ids", nargs="+")

    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "config":
        if args.schema and args.action is not None:
            parser.error("config: --schema と set は一緒に打てない")
        if args.json and (args.schema or args.action is not None):
            parser.error("config: --json は --schema・set と一緒に打てない")
        if args.entries and (args.schema or args.json or args.action is not None):
            parser.error("config: --entries は --schema・--json・set と一緒に打てない")
        if args.action == "set" and (args.key is None or args.value is None):
            parser.error("config set: <キー> と <値> が要る")
        if args.action is None and args.key is not None:
            parser.error("config: 引数は set <キー> <値> だけ")
        if args.schema:
            tw_config.cmd_config_schema()
            return
        if args.entries:
            tw_config.cmd_config_entries()
            return

    if args.command == "new":
        single = [
            args.summary, args.difficulty, args.loopable, args.deps or None, args.fixes or None, args.reverts or None, args.candidate,
            args.kind, args.epic, args.body_file, args.hold or None, args.draft or None, args.intake_request,
        ]
        if args.batch is not None and any(v is not None for v in single):
            parser.error("new: --batch は --summary・--body-file などの単件の引数と一緒に打てない")
        if args.batch is None and (args.summary is None or args.difficulty is None or args.loopable is None or args.body_file is None):
            parser.error("new: --summary・--difficulty・--loopable・--body-file が要る（まとめて登録するなら --batch）")

    if args.command == "brief":
        acceptor_flags = args.accept_file is not None or args.images or args.round_number is not None or args.since
        implementer_flags = args.rewrite
        if args.role == tw_brief.ROLE_IMPLEMENTER and acceptor_flags:
            parser.error("brief implementer: レビュー役の旗（--accept-file・--image・--round・--since）は付けられない")
        if args.role == tw_brief.ROLE_ACCEPTOR and implementer_flags:
            parser.error("brief acceptor: 実装役の旗（--rewrite）は付けられない")

    if args.command == "commit-guard":
        commit_guard.run(sys.stdin, sys.stdout, args.agent_scoped, args.acceptor)
        return
    if args.command == "handback-guard":
        handback_guard.run(sys.stdin, sys.stdout, tw_handback.handback_notice, args.agent_scoped)
        return
    if args.command == "work-repo-guard":
        work_repo_guard.run(sys.stdin, sys.stdout)
        return
    if args.command == "ask-guard":
        ask_guard.run(sys.stdin, sys.stdout)
        return
    if args.command == "lap-hook":
        lap_hook.run(sys.stdin)
        return
    if args.command == "added-line-hook":
        added_line_hook.run(sys.stdin, sys.stdout, args.agent_scoped)
        return
    if args.command == "accept-hook":
        accept_hook.run(sys.stdin, sys.stdout)
        return
    if args.command == "lane-hook":
        lane_hook.run(sys.stdin, sys.stdout)
        return
    if args.command == "ref-guard":
        raise SystemExit(ref_guard.run(args.state, sys.stdin, sys.stderr))

    try:
        toplevel = gitinfo.git_toplevel()
    except gitinfo.GitCommandError as e:
        print(str(e), file=sys.stderr)
        raise SystemExit(1)
    toplevel = _retarget(args, toplevel)

    if args.command not in ("config-doctor", "land"):
        refusal = tw_base.format_refusal(toplevel, registry=args.command in ("verify", "verify-check"))
        if refusal is not None:
            print(refusal[0])
            raise SystemExit(refusal[1])

    # 主ブランチは要る道でだけ問い合わせる（`gitinfo.base_branch`。決まらなければ INVALID）。
    try:
        if args.command == "land":
            tw_ship.cmd_land(toplevel, args.branch, with_fold=args.fold)
            return
        if args.command == "config-doctor":
            tw_maint.cmd_config_doctor(toplevel)
            return
        layout.read_config(toplevel)  # 読めない設定はどのサブコマンドでも先に INVALID にする
        if args.command == "config":
            if args.action == "set":
                tw_config.cmd_config_set(toplevel, args.key, args.value)
            else:
                tw_status.cmd_config(toplevel, args.json)
            return
        _run(toplevel, args)
    except (gitinfo.NoBaseBranch, layout.ConfigError) as e:
        print(f"INVALID\t{e}")
        raise SystemExit(3)
    except gitinfo.GitReadOnly as e:
        print(
            f"GIT_READ_ONLY\t{e.path}\tsandbox の外で同じコマンドを打ち直す"
            "（Claude Code は sandbox.excludedCommands に tw を足す）"
        )
        raise SystemExit(11)


def _retarget(args: argparse.Namespace, toplevel: str) -> str:
    """起点の作業ツリーから ID を渡されたレーンのタスクは、cwd を変えずにレーンの作業ツリーを対象にする。"""
    task_id = getattr(args, "task_id", None)
    if isinstance(task_id, str) and args.command != "claim":
        return lanes.redirect_target(task_id, toplevel)
    return toplevel


def _run(toplevel: str, args: argparse.Namespace) -> None:
    """`.beads` を要るサブコマンドを振り分ける（`verify`・`verify-check` だけは `.beads` が無くても打てる）。"""
    if args.command in ("verify", "verify-check") and not beads.is_initialized(toplevel):
        if args.command == "verify":
            tw_verify.cmd_verify(toplevel, args.task_id)
        else:
            tw_verify.cmd_verify_check(toplevel)
        return
    if not beads.is_initialized(toplevel):
        print(f"MISSING\t{beads.beads_dir(toplevel)}")
        raise SystemExit(6)
    tracker.read_tracker(toplevel)  # 読めない設定はどのサブコマンドでも先に INVALID にする
    try:
        if args.command == "status" and args.claims:
            tw_status.cmd_status_claims(toplevel)
        elif args.command == "status" and args.lanes:
            tw_status.cmd_status_lanes(toplevel)
        elif args.command == "status":
            tw_status.cmd_status(toplevel, args.show_all, args.check)
        elif args.command == "new":
            if args.batch is not None:
                tw_new.cmd_new_batch(toplevel, args.batch)
            else:
                tw_new.cmd_new(toplevel, args)
        elif args.command == "epic":
            tw_new.cmd_epic_new(toplevel, args.summary)
        elif args.command == "claim":
            tw_claim.cmd_claim(toplevel, args.task_id, lane=args.lane)
        elif args.command == "release":
            tw_claim.cmd_release(toplevel, args.task_id, args.force)
        elif args.command == "hold":
            tw_hold.cmd_hold(toplevel, args.task_id, args.reason_file, args.unlock_file, args.unlock_after)
        elif args.command == "done":
            tw_claim.cmd_done(toplevel, args.task_id, args.dropped, args.result_file, args.reflection)
        elif args.command == "ship":
            tw_ship.cmd_ship(toplevel)
        elif args.command == "finish":
            tw_finish.cmd_finish(toplevel, args.task_id, args.dropped, args.result_file, args.message, args.files, args.reflection, args.resume)
        elif args.command == "show":
            tw_status.cmd_show(toplevel, args.task_id)
        elif args.command == "find":
            tw_status.cmd_find(toplevel, args.words, args.kind, args.repo, args.epic)
        elif args.command == "edit":
            tw_edit.cmd_edit(toplevel, args)
        elif args.command == "plan-check":
            tw_edit.cmd_plan_check(toplevel, args.task_id)
        elif args.command == "plan-phases":
            if bool(args.lanes) == bool(args.task_id):
                print("usage: plan-phases は <ID> か --lanes <ID>,<ID> のどちらか1つ", file=sys.stderr)
                raise SystemExit(2)
            if args.lanes:
                tw_edit.cmd_plan_lanes(toplevel, args.lanes)
            else:
                tw_edit.cmd_plan_phases(toplevel, args.task_id, args.through, args.also, args.skipped)
        elif args.command == "accept":
            tw_accept.cmd_accept(toplevel, args.task_id, args.after_review)
        elif args.command == "brief" and args.role == tw_brief.ROLE_IMPLEMENTER:
            tw_brief.cmd_brief_implementer(toplevel, args.task_id, args.rewrite, args.visual)
        elif args.command == "brief":
            tw_brief.cmd_brief_acceptor(
                toplevel, args.task_id, args.accept_file, args.images, args.visual, args.round_number, args.since
            )
        elif args.command == "verify":
            tw_verify.cmd_verify(toplevel, args.task_id)
        elif args.command == "verify-check":
            tw_verify.cmd_verify_check(toplevel)
        elif args.command == "pause":
            tw_handback.cmd_pause(toplevel, args.task_id, args.step)
        elif args.command == "step":
            tw_handback.cmd_step(toplevel, args.task_id, args.step)
        elif args.command == "lap":
            tw_handback.cmd_lap(toplevel, args.task_id, args.stage, args.edge)
        elif args.command == "loop-check":
            tw_loop.cmd_loop_check(toplevel)
        elif args.command == "lanes":
            tw_lanes.cmd_lanes(toplevel, args.epic)
        elif args.command == "relay":
            tw_relay.cmd_relay(toplevel, args.task_id, args.key, args.body_file)
        elif args.command == "flow-result":
            tw_flow_result.cmd_flow_result(toplevel, args.task_id, args.json_file, args.patch, args.transcript_dir)
        elif args.command == "metrics":
            if args.escapes and (args.flow is not None or args.lane is not None):
                print("usage: --escapes と --flow・--lane は同時に使えない", file=sys.stderr)
                raise SystemExit(2)
            if args.rules and (args.escapes or args.stages or args.flow is not None or args.lane is not None):
                print("usage: --rules と --escapes・--stages・--flow・--lane は同時に使えない", file=sys.stderr)
                raise SystemExit(2)
            if args.rules:
                metrics.cmd_metrics_rules(toplevel, args.days)
            elif args.escapes:
                metrics.cmd_metrics_escapes(toplevel, args.days)
            else:
                (metrics.cmd_metrics_stages if args.stages else metrics.cmd_metrics)(
                    toplevel, args.days, args.flow, args.lane
                )
        elif args.command == "adopt":
            tw_new.cmd_adopt(toplevel, args)
        elif args.command == "sync":
            tw_maint.cmd_sync(toplevel)
        elif args.command == "backup":
            tw_maint.cmd_backup(toplevel)
        elif args.command == "jira-closed":
            tw_maint.cmd_jira_closed(toplevel, args.task_ids)
    except beads.BeadsError as e:
        print(str(e), file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
