# tsukumo-architecture-map

リポジトリのアーキテクチャの地図を、地図のファイル `.architecture-map.json`（作業ディレクトリの根。JSON）として書く作り手。
地図のファイルを書くだけで、読む側（tsukumo など）の口を呼ばない。ほかのどのリポジトリでも使える。

## 範囲

- **地図を作れるのは、dependency-cruiser で依存を抽出できる JS・TS のリポジトリと、同梱の抽出器（`scala_dependencies.py`）で依存を抽出する Scala のリポジトリ**。ほかの言語の抽出器は後から足す
- Scala の抽出器はコンパイルせず字句で読む。同じパッケージとワイルドカードの import の名前は本文の語で照合し、無名の `given`・`extension` のメソッドは追わない（限界は `skills/architecture-map/SKILL.md` の手順 1）
- Python 3.13 以降が要る（モジュールに属するかの判定に `glob.translate` を使う）。標準ライブラリだけで動く

## 契約

地図のファイルの形は**契約の版 1**。欄・モジュールの ID・パスの書き方・ずれの種類・作り手の義務の正典は、tsukumo の
`docs/architecture/architecture-map.md`（判断の経緯は `docs/architecture/adr/0082-architecture-map-contract.md`）。
契約を満たす作り手なら、これ以外のものも同じに当てられる。

## 作り手の役

| 役 | 内容 |
| --- | --- |
| 抽出 | dependency-cruiser の JSON（Scala では同じ形の JSON を `scala_dependencies.py` が書く）から、小のモジュール（ディレクトリ）と実際のエッジ（ファイルの組の本数つき）を作る |
| 照合 | 人が直す地図の定義の大・中のモジュールと意図したエッジを抽出と比べ、契約の7種類のずれを出す |
| 集計 | 変更履歴（`git log`）と実際のエッジから、循環依存・隠れた結合・不安定な基盤・理由の網羅の物差しと兆候を数える。成果の入力（`--outcomes`）があれば、レビューのやり直しが多いモジュール（成果）も数える |
| 下書き | 地図の定義が無いリポジトリで、ディレクトリと文書から大・中のモジュールを AI が下書きする（スキル） |

スキルは `tsukumo-architecture-map:architecture-map`。手順と定義の書き方は `skills/architecture-map/SKILL.md`、スクリプトは
`skills/architecture-map/scripts/architecture_map.py` と Scala の抽出器 `scala_dependencies.py`（自己テストは同じ場所の `architecture_map_selftest.py`）。

```
/plugin install tsukumo-architecture-map@tsukumo-plugins
```

## 入力と出力

- 入力: 地図の定義（TOML。人が直す。このスクリプトは書き換えない）と、dependency-cruiser の JSON（`--output-type json`）か、Scala のリポジトリで `scala_dependencies.py` が書く同じ形の JSON（`modules[].source`・`dependencies[].resolved`。依存の規則は無い）
- 出力: `.architecture-map.json`。一時ファイルに書いてから名前を替えて置く。同じ入力からは同じバイト列を書く
- 区画（任意）: 定義の頭の欄のあとの `[[lanes]]`（`id`・`title`・`kind = "runtime" | "crosscut" | "external"`）と大のモジュールの `lane` を、地図のファイルの頭の `lanes`（`overview` と `boxes` のあいだ）とモジュールの `lane` へ写す。書かない定義からは今と同じファイルが出る。決まりは tsukumo の `docs/architecture/adr/0085-architecture-map-lanes.md`
- エントリポイント（任意）: モジュールの `entrypoints`（読み始めるファイルのパスの配列）を地図のファイルのモジュールへ写す。定義に書いたものが最優先で、モジュールの `paths` に当たらないものは書き出さずに止める。書かなければ、モジュールの `paths` の共通の頭のディレクトリの直下から `index.*` → ディレクトリと同名 → `main.*` の順で最初の1つを選び、無ければ欄を書かない（外の世界のモジュールには書かない）。決まりは tsukumo の `docs/architecture/adr/0089-architecture-map-entrypoints.md`
- エッジの理由（任意）: 定義の `[[edges]]` の `reason`（なぜその向きの依存を許すかの1行の文。改行なし・80字以内）を、字のまま地図のファイルの意図したエッジへ写す。依存の規則から読んだエッジには付けず、定義と規則の両方にある `from`・`to` は定義の1本にまとめる。改行を含む・80字を超える・空や文字列でない値は書き出さずに止める。`label` とは別の欄で、理由の無いエッジはずれにしない。決まりは tsukumo の `docs/architecture/adr/0092-architecture-map-edge-reason.md`
- 物差しと兆候（任意）: 地図のファイルの頭の `measures`（`window`・`measured`・`signs`。`findings` の後ろ）に、`cycle`・`hidden-coupling`・`unstable-base`・`reason-gap` の4種類を集計して書く。閾値と日数は定義の `[measures]`（`days`・`max_commit_boxes`・`kinds`、種類ごとの表 `[measures.cycle]` の `min_commits`・`[measures.hidden-coupling]` の `min_co_changes`・`[measures.unstable-base]` の `min_dependents`・`min_commits`・`[measures.reason-gap]` の `min_commits`）に書き、既定の値は 30 日・10・循環依存 20・隠れた結合 10・不安定な基盤 依存元10とコミット60・理由の網羅 50。表が無ければ既定の値で全種類を集計し、`kinds = []` なら書かない。変更履歴は `--root` で `source.commit` から読み（日時・変えたパス・題。題は `task_pattern` で ID を取り出すのに読むだけで書かない）、git が打てない・履歴が無いときは `measures` を書かず、浅い履歴で期間の始まりまで遡れなければ `window.complete` を `false` にする。兆候は `findings` に入らず、終了コードを変えない。決まりは tsukumo の `docs/architecture/adr/0093-architecture-map-measures-and-signs.md`
- 成果（任意。`outcome`）: 任意の引数 `--outcomes <JSON のファイル>`（`since`・`tasks[].id`・`tasks[].rounds`。起こす側が作り、作り手はタスクの台帳を読まない）と、定義の `[measures]` の `task_pattern`（題からタスクの ID を取り出す正規表現）が揃うときだけ、レビューのやり直し（`rounds` が2以上）が多い中のモジュールを `outcome` の物差しと兆候（`tasks`・`reworked` の整数）に書く。閾値は `[measures.outcome]` の `min_tasks`（既定 10）と `min_rework_percent`（既定 70。100以下）。`--outcomes` が無い・形が違う・`task_pattern` が無いときは `outcome` だけを書かず、標準エラーに1行出して続ける（地図のファイルは書く）。集計期間より後の `since` は `window.outcomeSince` に書く。タスクの ID・題は書かない。決まりは tsukumo の `docs/architecture/architecture-map-measure.md`（「成果の入力」）と `docs/architecture/adr/0099-architecture-map-outcome-measure.md`
- 承知と傾向（任意）: 定義の `[[measures.acknowledged]]`（`kind`・`boxes`・`count`・`reason` がどれも必須。`reason` は1行・80字以内）を読み、根拠の数が `count` 以下の兆候を `signs` から外して `measures.acknowledged`（兆候の欄に `reason`・`acknowledgedCount`）に書く。増えた兆候と新しい兆候は `signs` に残す。引き当たらない承知は標準エラーに1行を出して続け、書式に合わない承知は書き出さずに止める。種類ごとの件数の傾向を `measures.trend`（`points` の `end`・`count`。最大5点・7日おき・新しい順。浅い履歴で遡れない点と `outcome` の `since` 以前の点は書かず、承知した兆候も数える）に書く。決まりは tsukumo の `docs/architecture/architecture-map-measure.md`（「承知した兆候」「傾向」）と `docs/architecture/adr/0101-architecture-map-acknowledgment-and-trend.md`
- 終了コード: 0（error のずれ無し）・1（error のずれあり。ファイルは書く）・2（定義か入力が壊れている。書かない）
- コミットするかはリポジトリが決める
