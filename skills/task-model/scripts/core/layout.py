"""配置先と ID の形と、設定（`.tw/config.toml`）を読む口。

正典は WORKFLOW.md「ファイル配置と設定ファイル」。

別のスキルのスクリプトは、`sys.path` にこのファイルのディレクトリを足してから `import layout` する。
`task-model` が入っていない環境では
`ImportError` で止まる（データの不備ではなく環境の不備として扱う。他のスクリプトの docstring の
「環境の故障」の扱いと同じ）。
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

# 設定・作業ツリーごとの記録の保存先
TW_DIR = ".tw"
LOCAL_DIR = ".tw/local"
TW_GITIGNORE_PATH = ".tw/.gitignore"
TW_GITIGNORE = "local/\n"
# `.tw/` 直下の記録を git の外に置いていたころの `.tw/.gitignore`
OLD_TW_GITIGNORES = ("*", "*\n", "*\n!config.toml", "*\n!config.toml\n")

# docs/history/tasks.md（旧形式の履歴・採番の下限。正典5.3）
HISTORY_TASKS_PATH = "docs/history/tasks.md"

# 横断の振り返りの記録（1回ごとに `## YYYY-MM-DD（開始日〜終了日）` の見出しを1つ。retrospect の detail.md「週ごとに振り返る」）
RETROSPECT_RECORD_PATH = "docs/history/retrospect.md"
RETROSPECT_RECORD_HEADING_PATTERN = re.compile(r"^## (\d{4}-\d{2}-\d{2})", re.MULTILINE)

# タスクID: "T-" + 3桁以上の数字（正典3.1）
ID_FRAGMENT = r"T-\d{3,}"
ID_PATTERN = re.compile(rf"^{ID_FRAGMENT}$")  # 全体一致
# トラッカーが github なら、タスクID は Issue 番号の `GH-<n>`（ゼロ埋めしない）。
GH_ID_FRAGMENT = r"GH-\d+"
# Jira のキー（`PROJ-123`。プロジェクトキーは2文字以上・英大文字始まり）。
JIRA_ID_FRAGMENT = r"[A-Z][A-Z0-9_]+-\d+"
ANY_ID_FRAGMENT = rf"(?:{ID_FRAGMENT}|{GH_ID_FRAGMENT}|{JIRA_ID_FRAGMENT})"
ANY_ID_PATTERN = re.compile(rf"^{ANY_ID_FRAGMENT}$")  # --deps・retrospect の引数
ID_SEARCH_PATTERN = re.compile(rf"\b{ANY_ID_FRAGMENT}\b")  # 文中から拾う（コミット件名・トランスクリプト）
HISTORY_HEADING_PATTERN = re.compile(rf"^## ({ID_FRAGMENT})\b", re.MULTILINE)  # docs/history/tasks.md の見出し

# 作業ブランチの接頭辞（`claim` が切る `feature/T-xxx`。正典「ファイル配置と設定ファイル」6.1）
FEATURE_BRANCH_PREFIX = "feature/"
FEATURE_BRANCH_PATTERN = re.compile(rf"{FEATURE_BRANCH_PREFIX}({ANY_ID_FRAGMENT})")

# --- 設定（`.tw/config.toml`。正典「ファイル配置と設定ファイル」） ---------------

CONFIG_PATH = ".tw/config.toml"
STEPS_KEY = "steps"
REVIEW_CODE_GLOBS_KEY = "review_code_globs"
SHELL_WRITE_GUARD_KEY = "shell_write_guard"
FLOW_KEY = "flow"
FLOW_SKILLS = "skills"  # 旧い値。読むときは `FLOW_SCRIPT` として扱う
FLOW_SCRIPT = "script"
FLOW_PSTACK = "pstack"
FLOW_VALUES = (FLOW_SCRIPT, FLOW_PSTACK)  # 解いた流れ（`resolve_task_flow` の戻り値）
FLOW_BY_DIFFICULTY = "by-difficulty"
FLOW_SETTING_VALUES = (*FLOW_VALUES, FLOW_BY_DIFFICULTY)  # 設定の `flow` に書ける値
PSTACK_DIFFICULTY = "opus"  # taskfile.DIFFICULTY_VALUES の1つ（layout は taskfile を import できない）
SHELL_WRITE_GUARD_TW = "tw"
SHELL_WRITE_GUARD_PROJECT = "project"
SHELL_WRITE_GUARD_VALUES = (SHELL_WRITE_GUARD_TW, SHELL_WRITE_GUARD_PROJECT)
COMMIT_TASK_ID_KEY = "commit_task_id"
COMMIT_TASK_ID_ON = "付ける"
COMMIT_TASK_ID_OFF = "付けない"
COMMIT_TASK_ID_VALUES = (COMMIT_TASK_ID_ON, COMMIT_TASK_ID_OFF)
DEFAULT_LOOP_MAX_SHIPS = 12
DEFAULT_LANES = 1

STORE_BEADS = "beads"
STORE_VALUES = (STORE_BEADS,)
TRACKER_VALUES = ("なし", "github", "jira")
BRANCH_VALUES = ("既定", "作業ブランチを切る", "切らない")
DEFAULT_BRANCH = "既定"
NO_COMMAND = "なし"
# コマンド型のキーの持ち主。`なし` を None に読む判定・`set` の対象・`--schema` の欄はここから導く。
COMMAND_FIELDS = {
    "step_check": ("フェーズごとの検査", "フェーズを1つ終えるたびに安く打つ検査"),
    "verify": ("検証", "実装を終えたあとに打つ全体の検証"),
    "verify_before_ship": ("送る前の検証", "主ブランチへ入れる直前に打つ検証"),
    "format": ("整形", "検証の前に打つ整形"),
    "hook_tally": ("hook の集計", "直近30日の hook ごとの拒否の回数を出す"),
    "weekly_material": ("プロジェクトの集計", "週次の振り返りの材料。CANDIDATE で始まる行が当たり。会話の文面は出さない"),
    "size_budget": ("大きさの残り", "名指すファイルの上限までの残り。1行に パス<TAB>残り<TAB>上限"),
    "lane_setup": ("並行の用意", "並行の作業ツリーを作成した直後に打つ用意（依存の導入など）"),
}
COMMAND_SETTABLE_KEYS = tuple(COMMAND_FIELDS)
# 書けない設定の持ち主。--schema の readonly 欄はここから導く。set の対象には入れない。
READONLY_FIELDS = {
    "store": ("保存先", "タスクを置く台帳の種類"),
    "tracker": ("トラッカー", "タスクの同期先（なし・github・jira）"),
    "github_project": ("GitHub Project", "tracker が github のときの <owner>/<番号>"),
    "backup": ("バックアップ先", "台帳の記録を置くディレクトリ"),
    "base_branch": ("主ブランチ", "送り先の主ブランチの名前"),
    "loop_max_ships": ("連続で送る上限", "ループが続けて主ブランチへ送る件数の上限"),
    "lanes": ("並行の上限", "1つの会話が並行に進めるタスクの上限。1 は並行なし"),
}

CONFIG_KEYS = (
    "verify",
    "verify_before_ship",
    "format",
    "step_check",
    "branch",
    "base_branch",
    "store",
    "tracker",
    "github_project",
    "backup",
    "hook_tally",
    "weekly_material",
    "size_budget",
    "steps",
    "review_code_globs",
    "shell_write_guard",
    "commit_task_id",
    "flow",
    "loop_max_ships",
    "lanes",
    "lane_setup",
)

# 廃止したキーと表。設定に残っていれば `ConfigError` で知らせる。
REMOVED_PARTS_TABLE = "parts"

# 作業先の登録簿（`[repos.<名前>]`。正典 WORKFLOW.md「作業先の登録簿」）
REPOS_TABLE = "repos"
REPO_NAME_FRAGMENT = r"[a-z0-9][a-z0-9-]*"
REPO_NAME_PATTERN = re.compile(REPO_NAME_FRAGMENT)  # fullmatch で使う
REPO_KEYS = ("base_branch", "land", "verify")
LAND_FF = "ff"
LAND_VALUES = (LAND_FF, "branch", "pr")

# 保存先の根を選んでいたころのキー。書いてあっても読み捨てる。
IGNORED_KEYS = ("root",)
GITHUB_PROJECT_PATTERN = re.compile(r"([^/\s]+)/(\d+)")


class ConfigError(RuntimeError):
    """設定が読めない（呼ぶ側が `INVALID`・終了コード3にする）。"""


@dataclass(frozen=True)
class RepoEntry:
    """登録簿の1件（`[repos.<名前>]`）。書いていないキーは `None`。"""

    name: str
    base_branch: str | None = None
    land: str | None = None
    verify: str | None = None


@dataclass(frozen=True)
class Config:
    """解けた設定。`source` は読んだファイル（`CONFIG_PATH`。無ければ `None`）。

    `written` は設定に書いてあったキー。
    """

    source: str | None
    verify: str | None = None
    verify_before_ship: str | None = None
    format: str | None = None
    step_check: str | None = None
    branch: str = DEFAULT_BRANCH
    base_branch: str | None = None
    store: str = STORE_BEADS
    tracker: str = "なし"
    github_project: str | None = None
    backup: str | None = None
    hook_tally: str | None = None
    weekly_material: str | None = None
    size_budget: str | None = None
    steps: tuple[str, ...] | None = None
    review_code_globs: tuple[str, ...] = ()
    shell_write_guard: str = SHELL_WRITE_GUARD_TW
    commit_task_id: str = COMMIT_TASK_ID_ON
    flow: str = FLOW_SCRIPT
    loop_max_ships: int = DEFAULT_LOOP_MAX_SHIPS
    lanes: int = DEFAULT_LANES
    lane_setup: str | None = None
    written: frozenset = frozenset()
    repos: tuple[RepoEntry, ...] = ()

    def repo(self, name: str) -> RepoEntry | None:
        return next((r for r in self.repos if r.name == name), None)

    @property
    def project_owner_number(self) -> tuple[str, str] | None:
        m = GITHUB_PROJECT_PATTERN.fullmatch(self.github_project or "")
        return (m.group(1), m.group(2)) if m else None


_config_cache: dict[str, tuple[tuple, Config]] = {}


def read_config(toplevel: str) -> Config:
    """`toplevel` の設定。`.tw/config.toml` が無ければ既定の `Config(source=None)`。

    根ごとに覚え、設定のファイルが変わっていれば読み直す。読めなければ `ConfigError`。
    """
    root = os.path.realpath(toplevel)
    stamp = _mtime(os.path.join(root, CONFIG_PATH))
    cached = _config_cache.get(root)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    path = os.path.join(root, CONFIG_PATH)
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            config = _config_from_values(CONFIG_PATH, parse_config_text(f.read(), CONFIG_PATH))
    else:
        config = Config(source=None)
    _config_cache[root] = (stamp, config)
    return config


def _mtime(path: str) -> tuple[int, int] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


_LINE_PATTERN = re.compile(r"([A-Za-z0-9_-]+)[ \t]*=[ \t]*(.*)")
_TABLE_PATTERN = re.compile(r"\[[ \t]*([A-Za-z0-9_.-]+)[ \t]*\][ \t]*(?:#.*)?")
_REPO_TABLE_PATTERN = re.compile(rf"{REPOS_TABLE}\.({REPO_NAME_FRAGMENT})")


def parse_config_text(text: str, label: str) -> list[tuple[int, str, str]]:
    """TOML の部分集合（空行・`# コメント`・`key = "値"`／`key = '値'`・`[repos.<名前>]` の表）を `(行番号, キー, 値)` にする。

    表の見出しは `(行番号, "repos.<名前>", "")`、表の中のキーは `(行番号, "repos.<名前>.<キー>", 値)`。
    ほかの表（廃止した `[parts]` を含む）と、表の後ろの最上位のキーは `ConfigError` にする。
    """
    entries: list[tuple[int, str, str]] = []
    seen: dict[str, int] = {}
    table: str | None = None
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        t = _TABLE_PATTERN.fullmatch(line)
        if t is not None:
            name = t.group(1)
            if name == REMOVED_PARTS_TABLE:
                raise ConfigError(f"{label}:{lineno}: [{name}] は廃止した（スキルの差し替えは steps に書く。tw config set steps）")
            if _REPO_TABLE_PATTERN.fullmatch(name) is None:
                raise ConfigError(f"{label}:{lineno}: 知らない表 [{name}]（書ける表は [{REPOS_TABLE}.<名前>] だけ。名前は {REPO_NAME_FRAGMENT}）")
            if name in seen:
                raise ConfigError(f"{label}:{lineno}: 表 [{name}] が {seen[name]} 行目にもある")
            seen[name] = lineno
            table = name
            entries.append((lineno, name, ""))
            continue
        m = _LINE_PATTERN.fullmatch(line)
        if m is None:
            raise ConfigError(f"{label}:{lineno}: `key = \"値\"` の形でない: {line}")
        key, rest = m.group(1), m.group(2)
        if table is not None:
            if key not in REPO_KEYS:
                raise ConfigError(
                    f"{label}:{lineno}: [{table}] の知らないキー {key!r}（{' / '.join(REPO_KEYS)} だけ。最上位のキーは最初の表より前に書く）"
                )
            full = f"{table}.{key}"
            if full in seen:
                raise ConfigError(f"{label}:{lineno}: キー {key!r} が [{table}] の {seen[full]} 行目にもある")
            seen[full] = lineno
            entries.append((lineno, full, _parse_string(rest, f"{label}:{lineno}")))
            continue
        if key not in CONFIG_KEYS and key not in IGNORED_KEYS:
            raise ConfigError(f"{label}:{lineno}: 知らないキー {key!r}")
        if key in seen:
            raise ConfigError(f"{label}:{lineno}: キー {key!r} が {seen[key]} 行目にもある")
        seen[key] = lineno
        if key == STEPS_KEY:
            value = _parse_steps_array(rest, f"{label}:{lineno}")
        elif key == REVIEW_CODE_GLOBS_KEY:
            value = _parse_globs_array(rest, f"{label}:{lineno}")
        else:
            value = _parse_string(rest, f"{label}:{lineno}")
        if key not in IGNORED_KEYS:
            entries.append((lineno, key, value))
    return entries


def _parse_array(rest: str, where: str, key: str) -> list:
    if not rest.startswith("["):
        raise ConfigError(f"{where}: {key} の値は [\"…\", \"…\"] の文字列の配列だけ: {rest}")
    try:
        items, end = json.JSONDecoder().raw_decode(rest)
    except ValueError:
        raise ConfigError(f"{where}: {key} の配列が読めない: {rest}")
    tail = rest[end:].strip()
    if tail and not tail.startswith("#"):
        raise ConfigError(f"{where}: 値の後ろに続きがある（説明は # コメントに書く）: {tail}")
    return items


def _parse_steps_array(rest: str, where: str) -> str:
    """`steps = ["…", "…"]` の右辺を、1行の JSON の配列（`steps_text`）にして返す。"""
    items = _parse_array(rest, where, STEPS_KEY)
    problem = steps_problem(items)
    if problem is not None:
        raise ConfigError(f"{where}: {problem}")
    return steps_text(items)


def _parse_globs_array(rest: str, where: str) -> str:
    """`review_code_globs = ["…", "…"]` の右辺を、1行の JSON の配列にして返す。空の配列は書ける。"""
    items = _parse_array(rest, where, REVIEW_CODE_GLOBS_KEY)
    if not all(isinstance(i, str) and i != "" and i.strip() == i for i in items):
        raise ConfigError(f"{where}: {REVIEW_CODE_GLOBS_KEY} は空でない glob の文字列の配列でなければならない")
    return steps_text(items)


def _parse_string(rest: str, where: str) -> str:
    if not rest or rest[0] not in "\"'":
        raise ConfigError(f"{where}: 値は \"…\" か '…' の文字列だけ: {rest}")
    quote = rest[0]
    chars: list[str] = []
    i = 1
    while i < len(rest):
        c = rest[i]
        if c == quote:
            break
        if c == "\\" and quote == '"':
            nxt = rest[i + 1 : i + 2]
            if nxt not in ('"', "\\"):
                raise ConfigError(f"{where}: 使えるエスケープは \\\" と \\\\ だけ")
            chars.append(nxt)
            i += 2
            continue
        chars.append(c)
        i += 1
    else:
        raise ConfigError(f"{where}: 文字列が閉じていない")
    tail = rest[i + 1 :].strip()
    if tail and not tail.startswith("#"):
        raise ConfigError(f"{where}: 値の後ろに続きがある（説明は # コメントに書く）: {tail}")
    return "".join(chars)


def _repo_entries(source: str, entries: list[tuple[int, str, str]]) -> tuple[RepoEntry, ...]:
    tables: dict[str, dict[str, str]] = {}
    for lineno, key, value in entries:
        name, _, field = key[len(REPOS_TABLE) + 1 :].partition(".")
        fields = tables.setdefault(name, {})
        if not field:
            continue
        if value == "":
            raise ConfigError(f"{source}:{lineno}: [{REPOS_TABLE}.{name}] の {field} の値が空")
        if field == "land" and value not in LAND_VALUES:
            raise ConfigError(f"{source}:{lineno}: land の値 {value!r} が {' / '.join(LAND_VALUES)} のどれでもない")
        fields[field] = value
    return tuple(RepoEntry(name, **fields) for name, fields in tables.items())


def _config_from_values(source: str, entries: list[tuple[int, str, str]]) -> Config:
    values: dict[str, str | None] = {}
    lines: dict[str, int] = {}
    repo_prefix = REPOS_TABLE + "."
    repos = _repo_entries(source, [e for e in entries if e[1].startswith(repo_prefix)])
    for lineno, key, value in entries:
        if key.startswith(repo_prefix):
            continue
        if value == "":
            raise ConfigError(f"{source}:{lineno}: {key} の値が空")
        if key in COMMAND_SETTABLE_KEYS and value == NO_COMMAND:
            values[key] = None
        else:
            values[key] = value
        lines[key] = lineno
    if "verify" not in values:
        raise ConfigError(f"{source}: verify が無い（打つものが無ければ verify = \"{NO_COMMAND}\"）")
    for key, vocabulary in (("branch", BRANCH_VALUES), ("store", STORE_VALUES), ("tracker", TRACKER_VALUES)):
        if key in values and values[key] not in vocabulary:
            raise ConfigError(
                f"{source}:{lines[key]}: {key} の値 {values[key]!r} が {' / '.join(vocabulary)} のどれでもない"
            )
    return build_config(source, values, repos)


def _positive_int(source: str | None, key: str, text: str | None, default: int) -> int:
    if text is None:
        return default
    if not re.fullmatch(r"[0-9]+", text) or int(text) < 1:
        raise ConfigError(f"{source}: {key} の値 {text!r} が 1 以上の整数の文字列でない")
    return int(text)


def build_config(source: str | None, values: dict[str, str | None], repos: tuple[RepoEntry, ...] = ()) -> Config:
    defaults = Config(source=source)
    config = Config(
        source=source,
        verify=values.get("verify"),
        verify_before_ship=values.get("verify_before_ship"),
        format=values.get("format"),
        step_check=values.get("step_check"),
        branch=values["branch"] if values.get("branch") is not None else defaults.branch,
        base_branch=values.get("base_branch"),
        store=values.get("store") or defaults.store,
        tracker=values.get("tracker") or defaults.tracker,
        github_project=values.get("github_project"),
        backup=values.get("backup"),
        hook_tally=values.get("hook_tally"),
        weekly_material=values.get("weekly_material"),
        size_budget=values.get("size_budget"),
        steps=tuple(json.loads(values["steps"])) if values.get("steps") else None,
        review_code_globs=tuple(json.loads(values.get(REVIEW_CODE_GLOBS_KEY) or "[]")),
        shell_write_guard=values.get(SHELL_WRITE_GUARD_KEY) or defaults.shell_write_guard,
        commit_task_id=values.get(COMMIT_TASK_ID_KEY) or defaults.commit_task_id,
        flow=FLOW_SCRIPT if values.get(FLOW_KEY) == FLOW_SKILLS else values.get(FLOW_KEY) or defaults.flow,
        loop_max_ships=_positive_int(source, "loop_max_ships", values.get("loop_max_ships"), defaults.loop_max_ships),
        lanes=_positive_int(source, "lanes", values.get("lanes"), defaults.lanes),
        lane_setup=values.get("lane_setup"),
        written=frozenset(values),
        repos=repos,
    )
    if config.shell_write_guard not in SHELL_WRITE_GUARD_VALUES:
        raise ConfigError(
            f"{source}: {SHELL_WRITE_GUARD_KEY} の値 {config.shell_write_guard!r} は {' / '.join(SHELL_WRITE_GUARD_VALUES)} のどちらか"
        )
    if config.commit_task_id not in COMMIT_TASK_ID_VALUES:
        raise ConfigError(
            f"{source}: {COMMIT_TASK_ID_KEY} の値 {config.commit_task_id!r} は {' / '.join(COMMIT_TASK_ID_VALUES)} のどちらか"
        )
    if config.flow not in FLOW_SETTING_VALUES:
        raise ConfigError(f"{source}: {FLOW_KEY} の値 {config.flow!r} は {' / '.join(FLOW_SETTING_VALUES)} だけ")
    if config.github_project is not None and config.project_owner_number is None:
        raise ConfigError(f"{source}: github_project の値 {config.github_project!r} が \"<owner>/<番号>\" の形でない")
    if config.tracker == "github" and config.github_project is None:
        raise ConfigError(f"{source}: tracker = \"github\" には github_project = \"<owner>/<番号>\" が要る")
    return config


def resolve_task_flow(config_flow: str, difficulty: str | None) -> str:
    """タスクを進める流れ（`FLOW_VALUES` の1つ）。`config_flow` は `read_config` が検査した設定の `flow`。

    `by-difficulty` のときだけ `difficulty` で分け、`PSTACK_DIFFICULTY` は pstack 流、ほか（無い・語彙の外も）は script 流。
    """
    if config_flow == FLOW_BY_DIFFICULTY:
        return FLOW_PSTACK if difficulty == PSTACK_DIFFICULTY else FLOW_SCRIPT
    return config_flow


# --- 設定の欄の形（`tw config --schema`）と書く口（`tw config set`） -----------------

BRANCH_KEY = "branch"
SETTABLE_KEYS = (STEPS_KEY, *COMMAND_SETTABLE_KEYS, BRANCH_KEY, SHELL_WRITE_GUARD_KEY, COMMIT_TASK_ID_KEY, FLOW_KEY)


class ConfigValueError(ValueError):
    """`set` に渡したキー・値が書けない（呼ぶ側が引数の誤り・終了コード2にする）。"""


# --- 並び（`steps`）の候補はワークフロースクリプトのフェーズ（`SCRIPT_STEPS`）と `workflow-step` の印を持つスキル。入口の候補は `workflow-entry` の印を持つスキル ---

ENTRY_MARK_KEY = "workflow-entry"  # タスクの実行の入口にできるスキル（ID を渡すと着手する）の印
ENTRY_TITLE_KEY = "workflow-entry-title"
STEP_MARK_KEY = "workflow-step"  # 並びに独自のフェーズとして置けるスキルの印
STEP_TITLE_KEY = "workflow-step-title"
PLUGIN_MANIFEST_PATH = os.path.join(".claude-plugin", "plugin.json")


@dataclass(frozen=True)
class StepCandidate:
    value: str  # Skill ツールで呼ぶ全名
    label: str
    description: str
    own: bool  # `tw` と同じチェックアウトの plugin のスキルか
    order: int | None = None
    title: str = ""  # 日本語のフェーズの名前。無ければ `label` と同じ


def _scalar(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        try:
            return json.loads(text)
        except ValueError:
            return text[1:-1]
    if len(text) >= 2 and text[0] == "'" and text[-1] == "'":
        return text[1:-1].replace("''", "'")
    return text


def parse_skill_frontmatter(text: str) -> dict[str, str | dict[str, str]]:
    """SKILL.md 先頭の frontmatter を、最上位は文字列、`metadata` のような入れ子は文字列の対応にして返す。

    読むのは YAML の部分集合（`key: 値`・`>`／`|` の複数行・字下げした `k: v` の入れ子）。frontmatter が無ければ空。
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        return {}
    out: dict[str, str | dict[str, str]] = {}
    i = 1
    while i < end:
        m = re.fullmatch(r"([A-Za-z0-9_-]+):[ \t]*(.*)", lines[i])
        i += 1
        if m is None:
            continue
        children: list[str] = []
        while i < end and (not lines[i].strip() or lines[i][0] in " \t"):
            children.append(lines[i])
            i += 1
        key, rest = m.group(1), m.group(2).strip()
        if rest == "":
            nested = {}
            for child in children:
                cm = re.fullmatch(r"[ \t]+([A-Za-z0-9_-]+):[ \t]*(.*)", child)
                if cm is not None:
                    nested[cm.group(1)] = _scalar(cm.group(2))
            out[key] = nested
        elif rest[0] in ">|":
            out[key] = " ".join(c.strip() for c in children if c.strip())
        else:
            out[key] = _scalar(" ".join([rest, *(c.strip() for c in children if c.strip())]))
    return out


def _skill_dirs(skills_root: str) -> list[str]:
    try:
        names = sorted(os.listdir(skills_root))
    except OSError:
        return []
    return [os.path.join(skills_root, n) for n in names if os.path.isfile(os.path.join(skills_root, n, "SKILL.md"))]


@dataclass(frozen=True)
class _Skill:
    name: str
    description: str
    entry_marked: bool
    entry_title: str | None
    step_marked: bool = False
    step_title: str | None = None


def _read_skill(skill_dir: str) -> _Skill | None:
    """SKILL.md を読んだ `_Skill`。読めなければ `None`。"""
    try:
        with open(os.path.join(skill_dir, "SKILL.md"), encoding="utf-8") as f:
            front = parse_skill_frontmatter(f.read())
    except (OSError, UnicodeDecodeError):
        return None
    name = front.get("name")
    description = front.get("description")
    metadata = front.get("metadata")
    entry_marked = isinstance(metadata, dict) and metadata.get(ENTRY_MARK_KEY) == "true"
    entry_title = metadata.get(ENTRY_TITLE_KEY) if isinstance(metadata, dict) else None
    step_marked = isinstance(metadata, dict) and metadata.get(STEP_MARK_KEY) == "true"
    step_title = metadata.get(STEP_TITLE_KEY) if isinstance(metadata, dict) else None
    return _Skill(
        name=name if isinstance(name, str) and name else os.path.basename(skill_dir),
        description=description if isinstance(description, str) else "",
        entry_marked=entry_marked,
        entry_title=entry_title if isinstance(entry_title, str) and entry_title else None,
        step_marked=step_marked,
        step_title=step_title if isinstance(step_title, str) and step_title else None,
    )


def own_plugin_root() -> tuple[str, str] | None:
    """このファイルと同じチェックアウトの plugin の `(根, plugin の名前)`。上へたどって `.claude-plugin/plugin.json` が無ければ `None`。"""
    here = os.path.dirname(os.path.realpath(__file__))
    while True:
        manifest = os.path.join(here, PLUGIN_MANIFEST_PATH)
        if os.path.isfile(manifest):
            try:
                with open(manifest, encoding="utf-8") as f:
                    name = json.load(f).get("name")
            except (OSError, ValueError, AttributeError):
                return None
            return (here, name) if isinstance(name, str) and name else None
        parent = os.path.dirname(here)
        if parent == here:
            return None
        here = parent


def _marked_skills(
    project_root: str | None,
    home: str | None,
    plugin: tuple[str, str] | None,
    wanted: Callable[[_Skill], bool],
) -> list[tuple[str, bool, _Skill]]:
    """走査先（作業ツリー・`home` の `.claude/skills/` と plugin の `skills/` の順）から、`wanted` が真のスキルを `(全名, own, _Skill)` で返す。

    同じスキル（実体が同じ）は先に見つけた1つにする。`.claude/skills/` で先に当たったものは `<名前>`、
    当たらなければ plugin の `<プラグイン>:<名前>`。全名が同じで実体が違うものも先の1つだけ。
    """
    roots: list[tuple[str, str | None]] = []
    if project_root is not None:
        roots.append((os.path.join(project_root, ".claude", "skills"), None))
    if home is not None:
        roots.append((os.path.join(home, ".claude", "skills"), None))
    if plugin is not None:
        roots.append((os.path.join(plugin[0], "skills"), plugin[1]))
    found: list[tuple[str, bool, _Skill]] = []
    real_seen: set[str] = set()
    value_seen: set[str] = set()
    for skills_root, prefix in roots:
        for skill_dir in _skill_dirs(skills_root):
            real = os.path.realpath(skill_dir)
            if real in real_seen:
                continue
            skill = _read_skill(skill_dir)
            if skill is None or not wanted(skill):
                continue
            value = f"{prefix}:{skill.name}" if prefix else skill.name
            if value in value_seen:
                continue
            real_seen.add(real)
            value_seen.add(value)
            own = plugin is not None and real.startswith(os.path.realpath(plugin[0]) + os.sep)
            found.append((value, own, skill))
    return found


def entry_candidates(
    project_root: str | None,
    home: str | None,
    plugin: tuple[str, str] | None,
) -> list[StepCandidate]:
    """タスクの実行の入口にできるスキル（`workflow-entry` の印）。走査の決まりは `_marked_skills`、名前は `workflow-entry-title`。"""
    return [
        StepCandidate(value, skill.name, skill.description, own, title=skill.entry_title or skill.name)
        for value, own, skill in _marked_skills(project_root, home, plugin, lambda s: s.entry_marked)
    ]


def step_candidates(
    project_root: str | None,
    home: str | None,
    plugin: tuple[str, str] | None,
) -> list[StepCandidate]:
    """並びに独自のフェーズとして置けるスキル（`workflow-step` の印）。走査の決まりは `_marked_skills`、名前は `workflow-step-title`。"""
    return [
        StepCandidate(value, skill.name, skill.description, own, title=skill.step_title or skill.name)
        for value, own, skill in _marked_skills(project_root, home, plugin, lambda s: s.step_marked)
    ]


def config_entries(project_root: str | None, home: str | None = None, plugin: tuple[str, str] | None = None) -> dict:
    """`tw config --entries` が出す形。"""
    return {
        "entries": [
            {"value": c.value, "label": c.label, "title": c.title, "description": c.description}
            for c in entry_candidates(project_root, home, plugin)
        ]
    }


# ワークフロースクリプト（`workflows/task-flow.js`）のフェーズ。script 流に解いたタスクの `steps` の候補で、マージはワークフロースクリプトのフェーズにしない。
SCRIPT_STEPS = (
    ("implement", "実装", "`## やること` のフェーズを順に実装する"),
    ("accept", "レビュー", "レビュー役が判定し、差し戻しを回す"),
    ("retrospect", "振り返り", "改善候補をドラフトの課題として登録する"),
)


def script_step_candidates() -> list[StepCandidate]:
    return [
        StepCandidate(name, name, description, True, order, title)
        for order, (name, title, description) in enumerate(SCRIPT_STEPS, start=1)
    ]


def step_short_name(step: str) -> str:
    """並びの名前をフェーズの短い名前にする（旧いスキルの全名も短い名前も同じフェーズの名前になる）。"""
    name = step.rsplit(":", 1)[-1]
    return name[: -len("-step")] if name.endswith("-step") else name


def script_steps(steps: object, custom: Iterable[str] = ()) -> list[str]:
    """並びをワークフロースクリプトのフェーズの名前にする。`custom`（独自のフェーズの候補の値）にある値はそのまま残し、
    ほかはスキルの全名で書いてあってもワークフロースクリプトのフェーズ（`SCRIPT_STEPS`）の名前に読み替え、
    マージとどちらにも無いフェーズは落とし、重複は先の1つにする。"""
    known = {name for name, _, _ in SCRIPT_STEPS}
    allowed = set(custom)
    names = [s if s in allowed else step_short_name(s) for s in steps or ()]
    return [n for i, n in enumerate(names) if (n in allowed or n in known) and n not in names[:i]]


def default_steps() -> list[str]:
    """`steps` を書いていないときの並び（ワークフロースクリプトのフェーズを `SCRIPT_STEPS` の順に）。"""
    return [name for name, _, _ in SCRIPT_STEPS]


LAND_FIELD_DESCRIPTIONS = {
    LAND_FF: "作業先の主ブランチへ ff-only で合流して、作業ツリーと枝を消す",
    "branch": "合流せず、検証を通した枝の先端を work_landed に書いて、作業ツリーと枝を残す",
    "pr": "branch と同じに残し、PR_READY を出す（push も PR の作成もしない）",
}

BRANCH_FIELD_DESCRIPTIONS = {
    "既定": "tw の既定のブランチの扱い",
    "作業ブランチを切る": "着手のたびに作業ブランチを切る",
    "切らない": "いま居るブランチへそのまま積む",
}


@dataclass(frozen=True)
class ConfigGroup:
    """`tw config --schema` の群（設定の面の見出し1つ）。`keys` は群の中の欄の順で、表に無い欄は schema に出ない。"""

    id: str
    label: str
    note: str
    keys: tuple[str, ...]


CONFIG_GROUPS = (
    ConfigGroup("progress", "進め方", "タスクを着手から送るまで、どのフェーズで進めるか", (FLOW_KEY, STEPS_KEY)),
    ConfigGroup(
        "checks",
        "検査のコマンド",
        f"上から打つ順。無効にするときは「{NO_COMMAND}」と書く",
        ("format", "step_check", "verify", "verify_before_ship"),
    ),
    ConfigGroup(
        "branch",
        "ブランチとコミット",
        "着手のブランチ・作業中の書き換え・送るときの件名",
        (BRANCH_KEY, SHELL_WRITE_GUARD_KEY, COMMIT_TASK_ID_KEY, "lane_setup"),
    ),
    ConfigGroup(
        "material",
        "計画と振り返りの材料",
        f"計画の検査と振り返りが読む集計のコマンド。無効にするときは「{NO_COMMAND}」と書く",
        ("size_budget", "hook_tally", "weekly_material"),
    ),
    ConfigGroup(
        "fixed",
        "画面から変えられない値",
        "外部の書き込み先や承認なしで送る範囲が変わるので、.tw/config.toml を直接書き換える",
        tuple(READONLY_FIELDS),
    ),
)


def config_schema(project_root: str | None, home: str | None = None, plugin: tuple[str, str] | None = None) -> dict:
    """`tw config --schema` が出す欄の形（schema 2）。`keys` は `CONFIG_GROUPS` の群の順・群の中の順。`steps` の候補はワークフロースクリプトのフェーズ（`SCRIPT_STEPS`）の後ろに `step_candidates`、既定の並びは `SCRIPT_STEPS`。"""
    entries = [
        {
            "key": FLOW_KEY,
            "label": "流れ",
            "description": "どのワークフロースクリプトでフェーズを進めるか",
            "kind": "choice",
            "default": FLOW_SCRIPT,
            "values": [
                {"value": FLOW_SCRIPT, "label": "ワークフロースクリプト", "description": "plugin の workflows/task-flow.js を Workflow で呼ぶ"},
                {"value": FLOW_PSTACK, "label": "pstack 流", "description": "設計 → 実装 → 検証 → マージ。1件ごとの振り返りが無い"},
                {"value": FLOW_BY_DIFFICULTY, "label": "難しさで分ける", "description": "difficulty が opus は pstack 流、ほかは script 流"},
            ],
        },
        {
            "key": STEPS_KEY,
            "label": "並び",
            "description": "タスクを進めるフェーズの並び（上から順に進める）",
            "kind": "steps",
            "default": default_steps(),
            "values": [
                {"value": c.value, "label": c.label, "title": c.title, "description": c.description}
                for c in (*script_step_candidates(), *step_candidates(project_root, home, plugin))
            ],
            "when": {"key": FLOW_KEY, "values": [FLOW_SCRIPT, FLOW_BY_DIFFICULTY]},
        },
        {
            "key": SHELL_WRITE_GUARD_KEY,
            "label": "シェル書き込みの判定",
            "description": "作業ツリーでのシェルの書き換えを、どの hook が止めるか",
            "kind": "choice",
            "default": SHELL_WRITE_GUARD_TW,
            "values": [
                {"value": SHELL_WRITE_GUARD_TW, "label": "tw が止める", "description": "tw commit-guard が SHELL_WRITE で拒む"},
                {
                    "value": SHELL_WRITE_GUARD_PROJECT,
                    "label": "プロジェクトが止める",
                    "description": "プロジェクト自前の hook に任せ、tw は SHELL_WRITE を見ない",
                },
            ],
        },
        {
            "key": COMMIT_TASK_ID_KEY,
            "label": "コミットのタスクID",
            "description": "送るときのコミットの件名の先頭にタスクIDを付けるか",
            "kind": "choice",
            "default": COMMIT_TASK_ID_ON,
            "values": [
                {"value": COMMIT_TASK_ID_ON, "label": "付ける", "description": "件名を T-xxx: 本文 の形にする"},
                {"value": COMMIT_TASK_ID_OFF, "label": "付けない", "description": "件名は --message の本文だけにする"},
            ],
        },
        *(
            {"key": key, "label": label, "description": description, "kind": "command", "default": NO_COMMAND, "off": NO_COMMAND}
            for key, (label, description) in COMMAND_FIELDS.items()
        ),
        {
            "key": BRANCH_KEY,
            "label": "ブランチの扱い",
            "description": "着手のときにブランチをどう扱うか",
            "kind": "choice",
            "default": DEFAULT_BRANCH,
            "values": [{"value": v, "label": v, "description": BRANCH_FIELD_DESCRIPTIONS[v]} for v in BRANCH_VALUES],
        },
        *(
            {"key": key, "label": label, "description": description, "kind": "readonly"}
            for key, (label, description) in READONLY_FIELDS.items()
        ),
    ]
    by_key = {e["key"]: e for e in entries}
    return {
        "schema": 2,
        "groups": [{"id": g.id, "label": g.label, "note": g.note} for g in CONFIG_GROUPS],
        "keys": [{**by_key[key], "group": g.id} for g in CONFIG_GROUPS for key in g.keys],
        "repos": {
            "keys": [
                {
                    "key": "land",
                    "label": "合流の方針",
                    "description": "作業先のタスクの枝を tw land でどう扱うか（登録簿の [repos.<名前>] の land）",
                    "kind": "choice",
                    "default": LAND_FF,
                    "values": [{"value": v, "label": v, "description": LAND_FIELD_DESCRIPTIONS[v]} for v in LAND_VALUES],
                },
            ],
        },
    }


_VALUE_LINE_PATTERN = re.compile(
    r"""([ \t]*([A-Za-z0-9_-]+)[ \t]*=[ \t]*)("(?:[^"\\]|\\.)*"|'[^']*'|\[(?:"(?:[^"\\]|\\.)*"|[ \t,])*\])(.*)""",
    re.DOTALL,
)


def steps_problem(items: object) -> str | None:
    """並びとして書けない理由（形・空・重複）。書けるなら `None`。候補との突き合わせは呼ぶ側が行う。"""
    if not isinstance(items, list) or not all(isinstance(i, str) and i != "" and i.strip() == i for i in items):
        return "steps は空でない名前の文字列の配列でなければならない"
    if not items:
        return "steps は1つ以上要る（空にできない）"
    dup = sorted({i for i in items if items.count(i) > 1})
    if dup:
        return f"steps に同じ名前を2度並べられない: {', '.join(dup)}"
    return None


def steps_text(items: list[str]) -> str:
    """`tw config` の値の列・`set` の出力に使う1行の JSON の配列。"""
    return json.dumps(items, ensure_ascii=False, separators=(",", ":"))


def config_text_with(text: str, key: str, value: str, label: str = CONFIG_PATH) -> str:
    """設定の全文 `text` の `key` を `value` にした全文。ほかの行・並び・コメントは変えない。

    見るのは最初の表の見出しより前の行だけ（表の後ろの行は TOML ではその表のキーになる）。キーの行があれば
    値の文字列だけを差し替え、無ければその範囲の最後のキーの行の次（キーが無ければ先頭）へ足す。書けないキー・値は
    `ConfigValueError`、書いた結果が読めなければ `ConfigError`。
    """
    if key not in SETTABLE_KEYS:
        raise ConfigValueError(f"書けるキーは {' / '.join(SETTABLE_KEYS)} だけ: {key!r}")
    if key in COMMAND_SETTABLE_KEYS:
        if not value.strip() or not value.isprintable():
            raise ConfigValueError(f"{key} の値は空でない1行（タブ・改行などの制御文字なし）のコマンドか {NO_COMMAND}: {value!r}")
        quoted = '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    elif key == BRANCH_KEY:
        if value not in BRANCH_VALUES:
            raise ConfigValueError(f"{key} の値は {' / '.join(BRANCH_VALUES)} のどれか: {value!r}")
        quoted = json.dumps(value, ensure_ascii=False)
    elif key == SHELL_WRITE_GUARD_KEY:
        if value not in SHELL_WRITE_GUARD_VALUES:
            raise ConfigValueError(f"{key} の値は {' / '.join(SHELL_WRITE_GUARD_VALUES)} のどちらか: {value!r}")
        quoted = json.dumps(value)
    elif key == COMMIT_TASK_ID_KEY:
        if value not in COMMIT_TASK_ID_VALUES:
            raise ConfigValueError(f"{key} の値は {' / '.join(COMMIT_TASK_ID_VALUES)} のどちらか: {value!r}")
        quoted = json.dumps(value, ensure_ascii=False)
    elif key == FLOW_KEY:
        if value not in FLOW_SETTING_VALUES:
            raise ConfigValueError(f"{key} の値は {' / '.join(FLOW_SETTING_VALUES)} だけ: {value!r}")
        quoted = json.dumps(value)
    else:
        try:
            items = json.loads(value)
        except ValueError:
            raise ConfigValueError(f"steps の値が JSON の配列でない: {value!r}")
        problem = steps_problem(items)
        if problem is not None:
            raise ConfigValueError(problem)
        quoted = "[" + ", ".join(json.dumps(i, ensure_ascii=False) for i in items) + "]"
    name = key
    lines = text.splitlines(keepends=True)
    insert_at: int | None = None  # 足す位置（最後のキーの行の次）
    for i, raw in enumerate(lines):
        stripped = raw.strip()
        if _TABLE_PATTERN.fullmatch(stripped):
            break
        if not stripped or stripped.startswith("#"):
            continue
        m = _VALUE_LINE_PATTERN.fullmatch(raw)
        if m is None:
            continue
        if m.group(2) == name:
            lines[i] = m.group(1) + quoted + m.group(4)
            return _checked("".join(lines), label)
        insert_at = i + 1
    new_line = f"{name} = {quoted}\n"
    if insert_at is None:
        insert_at = 0
    if insert_at > 0 and not lines[insert_at - 1].endswith("\n"):
        lines[insert_at - 1] += "\n"
    lines.insert(insert_at, new_line)
    return _checked("".join(lines), label)


def _checked(text: str, label: str) -> str:
    _config_from_values(label, parse_config_text(text, label))
    return text
