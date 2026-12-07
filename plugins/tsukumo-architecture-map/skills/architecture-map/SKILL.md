---
name: architecture-map
description: リポジトリのアーキテクチャの地図（大・中・小の3段のモジュールと、モジュールどうしのエッジ、地図と実装のずれ）を地図のファイル `.architecture-map.json` に書く。dependency-cruiser で依存を抽出できる JS・TS のリポジトリと、同梱の抽出器（`scala_dependencies.py`）で依存を抽出する Scala のリポジトリが対象。地図の定義（TOML）が無ければ、ディレクトリ・README・決定の記録から大・中のモジュールを下書きして利用者に直させ、あれば下書きせず抽出と照合を走らせて地図のファイルを書き直す。ユーザーが「アーキテクチャの地図を作って」「地図を更新して」「構成図の元になる地図を書いて」「地図と実装のずれを見て」と言ったとき、依存の構造をモジュールとエッジで俯瞰したいときに使う。JS・TS・Scala 以外の言語・依存を抽出できないリポジトリには使わない。
---

# アーキテクチャの地図を書く

**大・中のモジュールは人が決め、小のモジュールと実際のエッジは依存の抽出が作る。** このスキルは、地図の定義（TOML）と dependency-cruiser の JSON（Scala では同じ形の JSON を同梱の抽出器が書く）から
地図のファイル（`.architecture-map.json`）を書くスクリプトを持ち、定義が無いリポジトリでは定義の下書きの手順を持つ。
地図のファイルを読むのは地図を描く側で、このスキルはファイルを書くだけで、どの描き手の口も呼ばない。
契約は版 1（欄・モジュールの ID・パスの書き方・ずれの種類）で、正典は tsukumo の `docs/architecture/architecture-map.md`。
tsukumo が無い環境でも、このスキルは同じに動く。

## 前提

- 対象のリポジトリが JS・TS なら、dependency-cruiser（`npx dependency-cruiser`）が動くこと。Scala なら `.scala` のソースがあればよい（同梱の抽出器は sbt もコンパイルも使わない）。ほかの言語の抽出器は無い
- Python 3.13 以降（モジュールに属するかの判定に `glob.translate` を使う）。標準ライブラリだけで動く
- JS・TS で抽出の設定（`.dependency-cruiser.cjs` など）があれば、そのまま使う。設定の依存の規則（`forbidden`）の名前に共通の接頭辞があれば、意図したエッジの2つ目の出どころになる。Scala には依存の規則が無く、意図したエッジは定義に書いたものだけ

## 手順

### 1. 依存を抽出する

```sh
mkdir -p /tmp/architecture-map
npx dependency-cruiser <対象のディレクトリ> --output-type json --config <設定のファイル> > /tmp/architecture-map/dependencies.json
```

出力は対象のリポジトリの外（`/tmp/architecture-map/`）に置く。設定が無いときは `--config` を外す（意図したエッジは定義に書いたものだけになる）。

Scala のリポジトリでは、リポジトリの根を cwd にして同梱の抽出器を打つ（走査するディレクトリは1つ以上。既定は `.`）。

```sh
mkdir -p /tmp/architecture-map
python3 ${CLAUDE_SKILL_DIR}/scripts/scala_dependencies.py <走査するディレクトリ> > /tmp/architecture-map/dependencies.json
```

`.scala` を再帰で集め（`target/`・`.bloop/`・`.metals/`・`.bsp/` などのビルドと道具の出力は読まない）、dependency-cruiser と同じ形の JSON を書く。
パスは cwd からの相対なので、`src/main/scala` だけを渡しても定義の `paths` は根から書ける。渡したディレクトリが無ければ終了コード 2。
コンパイルせず字句で読むので、解決の範囲には次の限界がある。

- 明示の import（`{C, D => E}`・`C as D` を含む）は、名前を定義するファイルへ張る。`C => _` は張らない
- 同じパッケージ（連ねた `package` の親を含む）とワイルドカードの import の名前は字句で照合し、本文に名前が出る定義のファイルへだけ張る。トップレベルの名前と同じ局所の名前があると過大なエッジになる
- 索引に入るのはトップレベルの定義だけ（入れ子の `object` の中身は入らない）。無名の `given`・`extension` のメソッド・`export` 句は追わず、局所の import もファイル全体に効くものとして読む
- 依存の規則を出さないので、意図したエッジは定義に書いたものだけになる
- エントリポイントの自動選択は `index`・ディレクトリと同名・`main` のファイル名を字のまま見るので、`Main.scala` などは定義の `entrypoints` に書く

### 2. 地図の定義があるか見る

リポジトリに地図の定義（TOML。配置先の例は `docs/architecture-map.toml`）があるかを、利用者に聞くか、ファイル名で探して決める。

- **ある**: 下書きしない。手順 4 へ進み、スクリプトを走らせて地図のファイルを書き直すだけにする。定義は人が直すもので、このスキルは書き換えない
- **無い**: 手順 3 で下書きする

### 3. 定義を下書きする（定義が無いときだけ）

ディレクトリの並び・README・決定の記録（ADR など）を読み、TOML の定義を書く。**書いたら利用者に読ませて直してもらい、直った版でだけ手順 4 へ進む**（下書きのまま走らせない）。

書く欄と形は次のとおり（IDs は人が付ける名前で、親の ID を頭に付けなくてよい）。

```toml
overview = "このリポジトリは何で、どんな部分からなり、外と何をやり取りするかを3文まで"
forbidden_prefixes = ["<依存の規則の名前の共通の接頭辞>"]   # 規則から意図したエッジを読むとき。無ければ省く

[[lanes]]                       # 任意。実行の境界の区画。書くなら大のモジュールは全部 lane を持つ
id = "backend"                  # 区画の id（区切り1つの形。モジュールの ID と同じ字でもよい）
title = "サーバー側"             # 任意
kind = "runtime"                # runtime・crosscut・external のどれか。色の欄は無い

[[boxes]]                       # 大のモジュール
id = "server"
lane = "backend"                # lanes の id。大のモジュールだけ。external = true のモジュールは kind = "external" の区画へ
title = "サーバー"               # 任意。無ければ id を出す
summary = "動詞で1行。何を受け持つか"
purpose = "なぜほかと分かれているかを1行"   # 任意
overview = "3文までの地の文"                 # 任意
aliases = ["旧い ID"]            # 改名したときだけ
external = true                 # リポジトリの外の相手のときだけ。paths・children は書かない
place = { column = 0, row = 0 } # 任意。親の図の格子の位置
links = { adr = ["docs/adr/0001-x.md"], terms = ["用語"] }   # 任意

  [[boxes.children]]            # 中のモジュール
  id = "server/report"
  summary = "..."
  paths = ["src/server/report/**", "src/server/report/.*"]
  entrypoints = ["src/server/report/index.ts"]   # 任意。読み始めるファイル。書かなければ決まった名前から選ぶ

[[edges]]                       # 意図したエッジ（どの段のモジュールの ID でもよい）
from = "server/report"
to = "shared"
label = "import"
reason = "報告の組み立ては共通の型を読むだけで、逆向きは許さない"   # 任意。この向きの依存を許す理由

[measures]                      # 任意。物差しと兆候の集計の入力。書くのは閾値と日数で、地図のファイルには写らない
days = 30                       # 集計期間の日数（以下、数はどれも1以上の整数）
max_commit_boxes = 10           # これより多くの中のモジュールに及ぶコミットは、隠れた結合の数から除く
kinds = ["cycle", "hidden-coupling", "unstable-base", "reason-gap", "outcome"]   # 集計する種類。[] なら measures を書かない
task_pattern = "^(T-\\d+):"       # 任意。コミットの題からタスクの ID を取り出す正規表現。成果を数えるときだけ要る

[measures.cycle]                # 循環依存
min_commits = 20
[measures.hidden-coupling]      # 隠れた結合
min_co_changes = 10
[measures.unstable-base]        # 不安定な基盤
min_dependents = 10
min_commits = 60
[measures.reason-gap]           # 理由の網羅
min_commits = 50
[measures.outcome]              # 成果（レビューのやり直しが多いモジュール）
min_tasks = 10
min_rework_percent = 70         # 100 以下

[[measures.acknowledged]]       # 任意。利用者が承知した兆候（1件ごとにテーブルを足す。4つの鍵はどれも必須）
kind = "hidden-coupling"        # 種類
boxes = ["api", "domain"]       # 兆候のモジュールの ID（順は問わない）
count = 12                      # 承知した時点の根拠の数（種類ごとの数。0以上の整数）
reason = "同じ画面の2層で、一緒に変わるのは意図どおり"   # 承知した理由。1行・80字以内
```

小のモジュールは書かない（ディレクトリから抽出が作る）。段ごとに答える問いを決めて欄を書く。識別子や名前を並べず、地の文で書く。

| 段 | 答える問い | 書く欄 |
| --- | --- | --- |
| 全体 | このリポジトリは何で、どんな部分からなり、外と何をやり取りするか | 頭の `overview`、大の `summary` |
| 大 | 何を受け持ち、なぜほかと分かれているか | `summary`（動詞で1行）、`purpose`（分かれている理由を1行） |
| 中 | 何を受け持ち、どこから受けてどこへ渡すか | `summary`、必要なら `overview`（3文まで） |
| 小 | 何が置かれ、親の機能の中でどの役か | 抽出が作る。`summary` は付けなくてよい |

`summary` はファイルの中身を写さず、決定の記録・要件・用語への導線にする。`overview` は3文まで。

切り方の決まり:

- 中のモジュールは、小の段（ディレクトリ）が20前後に収まるように切る。1つの中のモジュールに小が多すぎるときは分ける
- `paths` は glob の配列で、区切りは `**`（0個以上の区切り）か、字と `*` の並び。`?`・`[...]`・`{a,b}`・`!` は使わず、頭に `./`・`/` を付けない
- **ワイルドカード（`*`・`**`）は `.` で始まる区切りに当たらない。** `.` で始まるファイルやディレクトリを中のモジュールに入れるときは、その区切りを字のまま `paths` に書く（`src/x/.*`・`plugin/.claude-plugin/*`）。書き漏らすと、その `.` ファイルは `unmapped-file` になる
- 同じディレクトリ直下のファイルは1つの中のモジュールに入れる（分かれると `split-directory`）。1つのファイルを2つの中のモジュールに入れない（`overlapping-file`）
- 大のモジュールの `paths` は書かない（子の和をスクリプトが書く）。外の世界のモジュールは `paths` も `children` も無い
- `entrypoints`（任意）は読み始めるファイルのパスの配列（1件以上。`*` を含めず、頭に `./`・`/` を付けない）。大・中のモジュールに書け、外の世界のモジュールには書かない。書いたものが最優先で、そのモジュールの `paths` に当たる抽出したファイルでなければスクリプトは書き出さずに止める（終了コード 2）。書かなければスクリプトが、モジュールの `paths` の共通の頭のディレクトリの直下から `index.<拡張子>` → ディレクトリと同名のファイル → `main.<拡張子>` の順で最初の1つを選ぶ（小のモジュールも同じ。どれも無ければ欄を書かない）
- `edges` の `reason`（任意）は、なぜその向きの依存を許すかを1行の文で書く。改行を含めず80字以内で、決定の記録のパスは書かない（モジュールの `links.adr` に書く）。スクリプトは字を作文せずそのまま地図のファイルの意図したエッジへ運び、改行を含む・80字を超える・空や文字列でない値は書き出さずに止める（終了コード 2）。`label` は図に添える短い語で、`reason` の代わりにならない。依存の規則から読んだエッジは `reason` を持たず、同じ `from`・`to` を定義にも書けば定義の1本にまとまって定義の `reason` が運ばれる。理由の無いエッジはずれにならない
- `[measures]`（任意）は、上の見本の値が既定の値。表が無ければ全部の種類を既定の値で集計し、欠けた鍵は鍵ごとに既定の値を使い、`kinds = []` なら `measures` を書かない。数は1以上の整数で、`kinds` に知らない種類・重なりがある、知らない鍵や知らない種類の表がある、数が整数でないときは書き出さずに止める（終了コード 2）。閾値は地図のファイルに写らない。`task_pattern`（任意）は正規表現で、題への当たりに捕獲の組があれば1つ目の組、無ければ当たり全体をタスクの ID とする（`task_pattern` の既定は無く、書かなければ成果は数えない）。`min_rework_percent` は100以下で、100を超える・`task_pattern` が正規表現として読めない・文字列でないときも書き出さずに止める
- `[[measures.acknowledged]]`（任意）は、利用者が承知した兆候で、書くのは人。エージェントは利用者が承知すると決めて頼んだときだけ足す。`kind`・`boxes`・`count`・`reason` はどれも必須で、`count` の根拠は `cycle` が輪の `edges` の `count` の和・`hidden-coupling` が `coChanges`・`unstable-base` が `dependents`・`reason-gap` が `commits`・`outcome` が `reworked`。種類と `boxes`（字の順に並べて比べる）で兆候を引き当て、根拠の数が `count` 以下なら `signs` から外して `measures.acknowledged` に書き、`count` を超えた兆候と引き当たらない新しい兆候は `signs` に書く。引き当たる兆候が無い承知（対処された・閾値を下回った・場所が変わった・`kinds` から外れた）は書き出さず、標準エラーに1行を出して続ける（終了コードは変わらない）。欠けた欄・型の違い・改行を含むか80字を超える `reason`・知らない `kind`・同じ種類と `boxes` の重なりは、書き出さずに止める（終了コード 2）

### 4. 地図のファイルを書く

```sh
python3 ${CLAUDE_SKILL_DIR}/scripts/architecture_map.py \
  --definition <定義の TOML> \
  --dependencies /tmp/architecture-map/dependencies.json \
  --output .architecture-map.json
```

リポジトリの根を cwd にして打つ。`--tree <sha>` は、作業ツリーの木の SHA を `source.tree` に書きたいときだけ渡す。`--root` で根を、`--commit` で `source.commit`（既定は `git rev-parse HEAD`）を替えられる。

物差しと兆候の集計のため、スクリプトは `--root` で `source.commit` から辿れるコミットを `git log --no-merges --no-renames --name-only` 相当で読む（日時・変えたパス・題で、題は `task_pattern` で ID を取り出すのに読むだけで書かず、作者は読まない。起こす側から履歴は渡さない）。git が打てない・`source.commit` のコミットが `--root` に無いときは `measures` を書かない。浅い履歴で集計期間の始まりまで遡れなければ、ある分で集計して `measures.window.complete` を `false` にする。兆候は `findings` に入らず、終了コードも変えない（1 は error のずれだけ）。承知した兆候は `measures.acknowledged` に、兆候の欄に `reason`（定義の字のまま）と `acknowledgedCount` を足して書く。傾向は `measures.trend` に、種類ごとに `{ kind, points: [{ end, count }] }` を書く。点は `window.end` から7日ずつ4回遡った最大5点で新しい順、`count` はその点で変更履歴だけを数え直した兆候の件数（承知した兆候も数える）。浅い履歴でその点の集計期間の始まりまで遡れない点と、`outcome` の `since` 以前の点は書かない。同じ入力から同じ字を書く。欄の形・判定は tsukumo の `docs/architecture/architecture-map-measure.md`（「承知した兆候」「傾向」）と `docs/architecture/adr/0101-architecture-map-acknowledgment-and-trend.md` に従う。

成果（`outcome`）を数えるときだけ、任意の引数 `--outcomes <JSON のファイル>` を足す。形は `{"since": "<ISO 8601、時差つき>", "tasks": [{"id": "<タスクの ID>", "rounds": <レビューの回数。1以上の整数>}]}`。タスクの台帳は作り手が読まず、入力は起こす側が作って渡す。`--outcomes` を渡さないとき、形が違うとき（JSON でない・欄が欠ける・型が違う・`id` が重なる）、定義に `task_pattern` が無いときは、`outcome` だけを `measures` に書かず、標準エラーに理由を1行出して続ける（地図のファイルは書き、終了コードも変わらない）。地図のファイルに書くのは数とモジュールの ID だけで、タスクの ID・題は書かない。欄の形・閾値の決まりは tsukumo の `docs/architecture/architecture-map-measure.md`（「成果の入力」）と `docs/architecture/adr/0099-architecture-map-outcome-measure.md` に従う。

終了コードは次のとおり。

| コード | 意味 |
| --- | --- |
| 0 | error のずれが無い。ファイルを書いた |
| 1 | error のずれがある。ファイルは書いた。出力のずれの行を読み、定義を直すか実装を直す |
| 2 | 定義か入力が壊れている。ファイルは書かない。出力の理由を直す |

ずれは `undeclared-edge`・`unmapped-file`・`overlapping-file`・`split-directory`・`empty-box`・`missing-link`（error）と `unused-intended-edge`（warn）。
意味と覆い方は契約の正典に従う。同じ入力からは同じバイト列を書く。

### 5. 結果を利用者へ渡す

出力の1行目（実際のエッジの件数と本数、閉じた本数、ずれの件数）と、ずれの種類ごとの件数を伝える。
ずれが error なら、定義を直す案（`paths` の足し引き、意図したエッジの追加）を添える。定義を直すのは利用者で、このスキルは直さない。

`.architecture-map.json` を git にコミットするかは、リポジトリが決める。検証のたびに書き直すなら git の外に置き（`.gitignore`）、
差分を読むなら置く。スクリプトは同じ入力から同じバイト列を書くので、置いても差分は変わった所だけになる。

## 作り手の義務（要点）

- 書くのは地図のファイル（と自分の入力・一時ファイル）だけ。一時ファイルに書いてから名前を替えて置く
- ファイルの中身・差分・会話の中身を書かない。書くのはパス・ID・表示名・役割の1行・用語・数・コミットの日時だけ。コミットの題・差分・作者の名前は書かない
- 定義を書き換えない
