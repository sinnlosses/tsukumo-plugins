---
name: task-model
description: "タスクの形（本文の枠・status・difficulty・ドラフト・結果）と tw コマンドの正典。タスク運用のスキルが名前で呼ぶ。手順は持たず、何も書き換えない。"
user-invocable: false
---

このスキルは**規則の格納先**で、手順を持たない（参照専用）。タスクを選ぶ・進める・登録する・一覧する・
用意する手順は、それぞれの入口のスキルが持つ。

タスクの本文・着手の登録・履歴は Beads（`bd`）に置き、`tw` が Beads とトラッカーと git をつなぐ
（WORKFLOW.md「Beads とトラッカー」。同期の実装の詳細は [TRACKER.md](TRACKER.md)）。
ルール本文は [WORKFLOW.md](WORKFLOW.md)。サブコマンドの表と終了コード表は [tw-reference.md](tw-reference.md)。冒頭の目次で節を1つ選んで読む（通読しない）。
プロジェクト固有の値（検証コマンド・整形コマンド・ブランチ・トラッカー）は、そのプロジェクトの `.tw/config.toml`
（`tw config` で見る。WORKFLOW.md「ファイル配置と設定ファイル」）。

手順は `scripts/tw/task.py`（PATH 上の `tw`）が持つ。**モデルが手で代用しない**（`bd` を直に打って着手・採番・マージを行うと、
取り合いの判定と自己テストで守った手順を素通りする）:

```bash
tw status   # 一覧（読み取り専用）
```
