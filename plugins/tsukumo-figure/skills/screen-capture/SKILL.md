---
name: screen-capture
description: tsukumo 以外のリポジトリの Web 画面（開発サーバー・静的 HTML）を変えたとき、または「画面を見て確かめて」と頼まれたとき、画面を実際に開いて撮影・操作し、ページの例外とエラーを集めて最終レポートに画を載せる。Storybook の部品単位は story-capture、tsukumo 自身の画面は `capture-view`、ネイティブアプリ・TUI には使わない。
---

# Web 画面を撮影・操作して検査する

**画面を開いて操作し、各場面を PNG と aria スナップショットに撮り、ページの例外・`console.error`・失敗したリクエスト・5xx を `ERROR` の行に集める。**
Playwright は `lib/playwright.mjs` の共通の解決で読む（対象のリポジトリの `node_modules` → 無ければ lib の位置から上）。Playwright もブラウザ本体も取得しない。
撮った画と作業ファイルは `/tmp` に置き、対象のリポジトリには書かない。

## いつ使うか

| 場面 | 手段 |
| --- | --- |
| 開発サーバー・静的 HTML の画面を直す、画面を見て確かめてと頼まれた | このスキル。**着手時（変更の前）に `before` を撮る** |
| Storybook の部品単位 | story-capture |
| tsukumo 自身の画面 | tsukumo の `capture-view` |
| ネイティブアプリ・TUI | 使わない |

## 手順

`SC=${CLAUDE_SKILL_DIR}/scripts/screen_capture.mjs`。

1. **起動の手順を決める。** 対象に `.claude/skills/verify-*/SKILL.md` があれば、起動の手順をそこから読む。無ければ `package.json` の scripts（`dev`・`start`・`preview`）と README から組み立てる。静的 HTML なら起動は要らず、ファイルかディレクトリをそのまま `--url` に渡せる（このスクリプトが配る）。
   同梱外のスキルには依存しない。
2. **起動して待つ。** 起動は背景で行い、出力は `/tmp` のログへ。URL が応答するまで上限つきで待つ（例 `curl` を数秒おき・最大 60 秒）。応答しなければ撮らず、手順 7 の `unobserved` へ。
3. **変更の前に撮る。** `--out` を `/tmp/screen/<タスク>/before` と `after` に分ける。
4. **操作が要るなら `--steps` の JSON を書く**（`/tmp` に置く）。

   ```json
   [
     { "action": "shot", "name": "initial" },
     { "action": "fill", "label": "メール", "value": "a@example.com" },
     { "action": "click", "role": "button", "name": "送信" },
     { "action": "wait", "text": "完了しました" },
     { "action": "shot", "name": "done" }
   ]
   ```

   `action` は `goto`（`url`）・`click`・`fill`（`value`）・`press`（`key`。要素無しならページ）・`wait`（`text` か `url`）・`shot`（`name`）。
   要素は `role`＋`name`・`label`・`text`・`testid` のどれか1つで指し、座標では指さない。`--steps` が無ければ開いた直後を `initial` の名で1枚撮る。

   ```bash
   node $SC shoot --url http://localhost:5173 --out /tmp/screen/<タスク>/before --steps /tmp/screen/<タスク>/steps.json [--viewport 1280x720] [--timeout 10000] [--repo <根>]
   ```

   出力は `SHOT\t<名前>\t<PNG>\t<aria のファイル>`、`ERROR\t<種類>\t<要約>`（種類は `pageerror`・`console`・`requestfailed`・`http5xx`）、最後に `SUMMARY\tshots=<n>\terrors=<n>`。
5. **直したあとに同じ手順で `after` を撮る。**
6. **撮った PNG を開いて読む。** 空白・はみ出し・崩れ・`ERROR` の行を見てから載せる。
7. tsukumo の口（`report`）がツール一覧にあれば、それで載せる。画は `Shots`・`Picture`、前後がそろえば `Compare`（`relation: before-after`、側は `kind: image`）。画像のパスは `/tmp` の下のまま渡せる。
   撮れなかったときは `checks` に `unobserved` の行（理由に終了コードや応答しなかった URL）。`report` が無ければ返却の本文に同じ理由を書く。
8. **後始末。** 自分が起こしたプロセスだけを止める（起こした pid を控えておく）。ほかのプロセスは止めない。

## 終了コード

| 終了コード | 意味 |
| --- | --- |
| 0 | 全手順を実行し、`ERROR` が 0 件 |
| 1 | 全手順を実行したが `ERROR` が 1 件以上 |
| 2 | 引数か `--steps` の形の誤り（知らない `action`・要素の指し方が無い・`shot` に `name` が無い） |
| 3 | Playwright かブラウザ本体が無い・URL に届かない（`install` の1行が標準エラーに出る） |
| 4 | 手順の要素が見つからない・待ちが時間切れ（何番目のどの `action` かが標準エラーに出る。それまでの `SHOT`・`ERROR`・`SUMMARY` は出る） |

3 のとき、`npx` での取得やグローバルな導入はしない。導入は人がやる。
