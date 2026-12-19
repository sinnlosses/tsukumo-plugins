# tsukumo-figure

図の構造（ノードと流れを書いた spec の JSON）から HTML を作り、図の部分だけを PNG に撮るプラグイン。使い方は `skills/figure-capture/SKILL.md`。
ほかに、Storybook の変えた部品の story を前後で撮る `story-capture` と、Web 画面を撮影・操作して検査する `screen-capture` を持つ。

## 撮る段の前提

- PNG に撮る段（`figure_render.py --png`）は、Python の `playwright` と chromium が要る。
- 入れるのは人がやる。グローバルな導入にあたるので、エージェントは入れない。
- 入っていない環境では撮る段が終了コード 3 で止まる。`--png` を外せば HTML までは作れる。

## Node のスクリプト（story-capture・screen-capture）の Playwright

- 静的配信（`serveStatic`）も `lib/static_server.mjs` に共通化してある。
- 探す順は、対象のリポジトリ（`--repo`）の `node_modules` → `lib/playwright.mjs` の位置から上へたどる Node の解決。解決はこのファイルに共通化してある。
- どちらにも無ければ終了コード 3 で止まり、探した先を示す。chromium を起こせないときも終了コード 3 で、読んだ Playwright の `playwright-core` の `cli.js` で `install chromium-headless-shell` を打つ1行を示す。
- Playwright もブラウザ本体も、スクリプトは取得しない。導入は人がやる。
