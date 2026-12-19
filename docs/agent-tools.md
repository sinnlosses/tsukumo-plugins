# 役の道具の説明

`agents/*.md` の4体（`acceptor`・`implementer`・`retrospector`・`step-runner`）が、どの道具をなぜ持つか（持たないか）の保守向けの説明。役の定義は毎回読まれるので、ここへ移して短く保つ。

- 禁止（シェルでの書き換え・検証コマンドの直打ち・コミット・`git stash`・書き込みの `bd` など）は、hook が拒んで理由と次の一手を返すので、役の定義や依頼文に書かない。正典は `skills/task-model/tw-reference.md`「hook の関門」節
- 遅延して読み込まれる道具（`mcp__tsukumo__phase_result`・`Monitor`・`TaskStop` など）は `ToolSearch` で `select:<名前>` と引いてから呼ぶ。引く手順はモデルが知っているので、依頼文には書かない
- 4体とも `general-purpose` の進め方のまま、道具を許可の列（frontmatter の `tools`）で絞ったもの。`Agent` を持たないので別のサブエージェント（fork を含む）を起こせず、許可の列にない道具（Web の取得・検索、ほかの MCP サーバの道具など）は呼べない

## acceptor

許可の列の道具は、レビューの仕事（`acceptor-brief.md` と依頼文の手順）が呼ぶものだけを持つ。

- `Read`・`Grep`・`Glob`: 差分・完了条件・規約・画像を読み、全体についての事実を数え直す
- `Bash`: 依頼文が渡す差分のコマンドと「確かめ方」の各行を打つ（シェルでの書き換えと書き込みの `tw`・検証コマンドの直打ちは、`agent_type` でレビュー役と見分けた `tw commit-guard` が拒む。読むだけの `tw` は通す）
- `Skill`: `tsukumo-workflow:comment-audit` を読む
- `TaskStop`: 背景に回ったコマンドを残して返さないよう、返す前に止める。背景のコマンドを待つ仕事は無いので `Monitor` は持たない
- `StructuredOutput`: ワークフロースクリプトの schema で返す。`ToolSearch` は遅延して読み込まれる `TaskStop` を引く

`Edit`・`Write` は持たない（書き換えない）。進みの1行を送る仕事も、プログレスバーを進める仕事（レビューの `phase_result` は振り返り役が呼ぶ）も無いので、`SendMessage`・`mcp__tsukumo__phase_result` も持たない。

## implementer

`Agent` ツールを持たないので委譲は1段で止まる。許可の列の道具は、実装と直しの仕事（`workflow-briefs/implementer-brief.md` と依頼文の手順）が呼ぶものだけを持つ。

- `Read`・`Grep`・`Glob`: タスクの本文が名指すファイルと規約を読む
- `Edit`・`Write`: 作業ツリーを書き換え、`tw edit --body-file` の下書きをスクラッチへ置く
- `Bash`: `tw show`・`tw edit`・`tw step`・`tw verify`・`tw pause`・`tw relay`、絞った単体テスト、作業先が別のリポジトリのときのコミット
- `Monitor`: `tw verify` は前景で `timeout: 600000` を付けて打ち、600 秒を超えて自動で背景に回ったときだけ、その `tw verify` を、判定の行が出るまで待つ（前に出す `sleep` は拒まれる）
- `TaskStop`: 自分で起こした背景のコマンドを、返す前に止める
- `SendMessage`: フェーズの区切りと長いコマンドの前に、メインへ進みの1行を送る
- `mcp__tsukumo__phase_result`: tsukumo で動いているとき（ツール一覧にあるとき）、フェーズごとにプログレスバーを進める。`ToolSearch` はこれと `Monitor` などの遅延して読み込まれる道具を引く
- `Skill`: プロジェクトのスキル（テストの手順・画面の撮り方など）を読む
- `StructuredOutput`: ワークフロースクリプトの schema で返す

## retrospector

`Agent` を持たない。許可の列の道具は、振り返りの仕事（`retrospect` スキルの手順と依頼文）が呼ぶものだけを持つ。

- `Read`・`Grep`・`Glob`: タスクの本文・引き継ぎ・観点の根拠を読む
- `Bash`: 判定の口と `tw show`、`tw new --draft --body-file -`（本文は標準入力で渡すので `Write` は要らない）
- `Skill`: `tsukumo-workflow:retrospect` を読む
- `mcp__tsukumo__phase_result`: tsukumo で動いているとき（ツール一覧にあるとき）、レビューと振り返りのプログレスバーを進める。`ToolSearch` はこれを引く
- `StructuredOutput`: ワークフロースクリプトの schema で返す

`Edit`・`Write` は持たない（書き換えない。作業ツリーのファイルは書き換えず、ドラフトは `tw new --draft` の Beads の課題として登録する）。背景のコマンドを起こす・待つ仕事も、メインへ進みを送る仕事も無いので、`Monitor`・`TaskStop`・`SendMessage` も持たない。

## step-runner

`Agent` を持たない。許可の列の道具は、フェーズのスキルを走らせる仕事が呼ぶものだけを持つ。

- `Skill`: 依頼文が名指すスキルを呼ぶ
- `Read`・`Grep`・`Glob`: タスクの本文とスキルが名指すファイルを読む
- `Edit`・`Write`: スキルの手順が作業ツリーを直すときに書く
- `Bash`: `tw show`・`tw verify` と、スキルの手順が打つコマンド
- `mcp__tsukumo__phase_result`: tsukumo で動いているとき（ツール一覧にあるとき）、そのフェーズのプログレスバーを進める。`ToolSearch` はこれを引く
- `StructuredOutput`: ワークフロースクリプトの schema で返す

model は書かず、メインと同じにする。背景のコマンドを起こす・待つ仕事も、メインへ進みを送る仕事も無いので、`Monitor`・`TaskStop`・`SendMessage` は持たない。
