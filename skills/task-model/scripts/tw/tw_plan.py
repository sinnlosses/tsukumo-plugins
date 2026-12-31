"""`## やること` の判定の部品（登録時の計画の記録と着手時の比べ・作業より先に書いたか）。"""

from __future__ import annotations

import os
import sys
from collections.abc import Sequence
from dataclasses import dataclass

import gitinfo
import layout
import repos
import taskfile
import tw_base

PLAN_FIRST = "first"
PLAN_AFTER_WORK = "after-work"
PLAN_REGISTERED = "registered"


@dataclass(frozen=True)
class ClaimPlanMark:
    """着手が決める計画の印。`judged` が偽なら着手は `task_plan_tip`・`task_plan` を書き換えず、`mark` はいまの印のまま。"""

    judged: bool
    tip: str | None
    mark: str | None
    drift: tuple[list[str], str] | None


def claim_plan_mark(toplevel: str, base_sha: str | None, mark: str | None, notes: str, body: str) -> ClaimPlanMark:
    """登録時の記録（`base_sha`）と計画（`notes`）があれば、主ブランチの先端と比べて着手のあとの印を決める。"""
    if not base_sha or taskfile.is_blank(notes):
        return ClaimPlanMark(False, None, mark, None)
    tip = plan_tip(toplevel, body)
    drift = registered_plan_drift(toplevel, base_sha, tip, body)
    registered = drift is not None and not drift[0]
    return ClaimPlanMark(True, tip, PLAN_REGISTERED if registered else None, drift)


@dataclass(frozen=True)
class PlanVerdict:
    """`tw plan-check` の先頭語と理由の列、完了条件の覆いの欠け（存在しない行は `?` 付き）。"""

    word: str
    reasons: tuple[str, ...]
    uncovered: tuple[str, ...]


def plan_verdict(body: str, mark: str | None, drift: tuple[list[str], str] | None) -> PlanVerdict:
    """計画の本文・印・変わりの記録（`registered_plan_drift`）から `PLAN_*` を決める。

    フェーズ（`taskfile.plan_step_specs`）の読めない計画は、印によらず書き直しの経路（`PLAN_NOT_FIRST`・`steps`）へ回す。
    """
    has_plan = taskfile.has_plan(body)
    specs, steps_error = taskfile.plan_step_specs(body) if has_plan else ((), None)
    if has_plan and steps_error is not None:
        return PlanVerdict("PLAN_NOT_FIRST", ("steps",), ())
    uncovered: tuple[str, ...] = ()
    if specs:
        missing, unknown = taskfile.plan_coverage(body)
        uncovered = tuple([str(n) for n in missing] + [f"{n}?" for n in unknown])
    if has_plan and mark == PLAN_FIRST:
        return PlanVerdict("PLAN_FIRST", (), uncovered)
    if has_plan and mark == PLAN_REGISTERED:
        return PlanVerdict("PLAN_REGISTERED", (), uncovered)
    if has_plan and mark is None and drift is not None:
        return PlanVerdict("PLAN_STALE", (",".join(drift[0]) or "?", drift[1] or "?"), uncovered)
    return PlanVerdict("PLAN_NOT_FIRST", ("missing" if not has_plan else (mark or "unrecorded"),), uncovered)


def warn_report_names(body: str) -> None:
    """計画に basename が `report` で始まる `.md` のパスがあれば、標準エラーに `WARN_REPORT_NAME` を1行出す（拒まない）。"""
    paths = taskfile.report_named_paths(body)
    if paths:
        print(
            f"WARN_REPORT_NAME\t{','.join(paths)}\t委譲先は report で始まる名の .md を新しく書けない（.ts などと既存ファイルの Edit は通る）。名前を変えるか、メインが置くフェーズにする",
            file=sys.stderr,
        )


def warn_id_in_docs(task_id: str, body: str) -> None:
    """`## 完了条件` に課題の ID と文書の配置先が並ぶ行があれば、標準エラーに `WARN_ID_IN_DOCS` を1行出す（拒まない）。"""
    lines = taskfile.acceptance_id_docs_lines(body)
    if lines:
        print(
            f"WARN_ID_IN_DOCS\t{task_id}\t{','.join(map(str, lines))}\t課題の ID を文書に書かせる完了条件は、課題番号を書かない規約の検査と衝突しうる。代わりの対応づけにするか、書いてよいと分かっているなら無視する",
            file=sys.stderr,
        )


def warn_large_plan(task_id: str, body: str) -> None:
    """計画が大きければ、標準エラーに `WARN_LARGE_PLAN` を1行出す（拒まない）。"""
    reason = taskfile.large_plan_reason(body)
    if reason is not None:
        print(f"WARN_LARGE_PLAN\t{task_id}\t{reason}", file=sys.stderr)


def warn_main_only_tools(task_id: str, body: str, loopable: str) -> None:
    """`loopable: Y` の計画のフェーズに委譲先に無い道具の名があれば、標準エラーに `WARN_MAIN_ONLY_TOOL` を1行出す（拒まない）。"""
    if loopable != "Y":
        return
    names = taskfile.main_only_tools(body)
    if names:
        print(
            f"WARN_MAIN_ONLY_TOOL\t{task_id}\t{','.join(names)}\t委譲先には無い道具。メインで進めるなら loopable N にする",
            file=sys.stderr,
        )


def warn_red_steps(task_id: str, body: str) -> None:
    """最後でないフェーズが赤のテストを残して終わる書き方なら、標準エラーに `WARN_RED_STEP` を1行出す（拒まない）。"""
    numbers = taskfile.red_steps(body)
    if numbers:
        print(
            f"WARN_RED_STEP\t{task_id}\t{','.join(map(str, numbers))}\tフェーズの終わりに赤のテストを残すと tw step が STEP_CHECK_FAILED で止まる。同じフェーズで緑にするか、赤にならない形にする",
            file=sys.stderr,
        )


def warn_plan_uncovered(task_id: str, filled: tuple[int, ...]) -> None:
    """どのフェーズにも引かれていなかった完了条件の行を最後のフェーズに引いたとき、標準エラーに `WARN_PLAN_UNCOVERED` を1行出す（拒まない）。"""
    if filled:
        print(
            f"WARN_PLAN_UNCOVERED\t{task_id}\t{','.join(map(str, filled))}\t完了条件のこの行がどのフェーズにも引かれていなかったので、最後のフェーズの `- 満たす完了条件:` に足した。フェーズを見直す",
            file=sys.stderr,
        )


def refuse_unregistered_work_repo(toplevel: str, body: str) -> None:
    """`### 作業先` が登録簿に無い名前なら `usage:`・終了コード2、登録簿の名前でパスが引けなければ `MISSING`・終了コード6。"""
    reason = repos.registry_refusal(toplevel, body)
    if reason is not None:
        print(f"usage: {reason}", file=sys.stderr)
        raise SystemExit(2)
    work_repo_root(toplevel, body)


def registered_plan_base(toplevel: str, body: str) -> str:
    """登録時に記録する SHA（計画のリポジトリの `HEAD` と主ブランチの分かれ目）。

    名指すファイルがその木に無い、または `### 作業先` が git のリポジトリの根でなければ終了コード2。
    """
    repo = _plan_repo(toplevel, body)
    if repo is None:
        print(
            f"usage: {taskfile.PLAN_WORK_REPO_HEADING} の {taskfile.plan_work_repo(body)[0]} が git のリポジトリの根でない",
            file=sys.stderr,
        )
        raise SystemExit(2)
    base = gitinfo.base_branch(repo)
    r = tw_base.run_git(repo, ["merge-base", "HEAD", base])
    if r.returncode != 0:
        print(f"INVALID\t{base} との分かれ目が引けない（{r.stderr.strip()}）")
        raise SystemExit(3)
    sha = r.stdout.strip()
    paths, _ = taskfile.plan_files(body)
    missing = [p for p in paths if tw_base.run_git(repo, ["cat-file", "-e", f"{sha}:{p.rstrip('/')}"]).returncode != 0]
    if missing:
        where = base if repo == toplevel else f"{repo} の {base}"
        print(
            f"usage: {taskfile.PLAN_FILES_HEADING} の {', '.join(missing)} が {where} に無い"
            "（新しいファイルは置くディレクトリを名指す）",
            file=sys.stderr,
        )
        raise SystemExit(2)
    return sha


def rewritten_plan_base(toplevel: str, body: str) -> str | None:
    """着手中に書き直した計画が読んだ主ブランチの SHA。`registered_plan_base` と同じ分かれ目で、引けなければ `None`（検査はしない）。"""
    repo = _plan_repo(toplevel, body)
    if repo is None:
        return None
    r = tw_base.run_git(repo, ["merge-base", "HEAD", gitinfo.base_branch(repo)])
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def work_repo_root(toplevel: str, body: str) -> str | None:
    """`repos.work_repo_root`。名前のパスが引けなければ `MISSING\\t作業先 <名前>`・終了コード6。"""
    try:
        return repos.work_repo_root(toplevel, body)
    except repos.RepoPathMissing as e:
        print(f"MISSING\t作業先 {e.name}")
        raise SystemExit(6)


def other_repo_root(toplevel: str, plan_body: str) -> str | None:
    """`### 作業先` が名指す、着手した作業ツリーとは別のリポジトリの根。同じリポジトリか無ければ `None`。読めなければ `GitCommandError`。"""
    root = work_repo_root(toplevel, plan_body)
    if root is None or not os.path.isdir(root):
        return None
    if gitinfo.git_common_dir(root) == gitinfo.git_common_dir(toplevel):
        return None
    return root


@dataclass(frozen=True)
class WorkTree:
    """別のリポジトリの作業先・枝（タスクIDの小文字）・作業ツリーの道・作業先の主ブランチ。`exists` は枝の作業ツリーが既にあるか。"""

    root: str
    branch: str
    worktree: str
    base: str
    exists: bool


class WorkTreeUnavailable(RuntimeError):
    """作業先の作業ツリーの道が決まらない（呼ぶ側が `INVALID`・終了コード3にする）。"""


def work_tree_path(toplevel: str, shown: str, plan_body: str) -> WorkTree | None:
    """`### 作業先` が別のリポジトリなら、その作業先と枝と作業ツリーの道。同じリポジトリか無ければ `None`。

    作業ツリーの道は、枝の作業ツリーがあればそのパス。無ければ、着手した作業ツリーが本体でなければ
    `<着手した作業ツリーの親の親>/<作業先の名前>/<枝>`、本体なら `<作業先の親>/<作業先の名前>-<枝>`。
    作業先が読めない・主ブランチが決まらない・決めた道に別のものがある・作業先の中に入るなら `WorkTreeUnavailable`。
    """
    root: str | None = None
    try:
        root = other_repo_root(toplevel, plan_body)
        if root is None:
            return None
        branch = shown.lower()
        existing = [w.path for w in gitinfo.list_worktrees(cwd=root) if w.branch == branch]
        base = gitinfo.base_branch(root)
        if existing:
            return WorkTree(root, branch, existing[0], base, True)
        claimed_trees = gitinfo.list_worktrees(cwd=toplevel)
    except gitinfo.GitCommandError as e:
        raise WorkTreeUnavailable(f"作業先 {root} が読めない（{e}）") from e
    except gitinfo.NoBaseBranch as e:
        raise WorkTreeUnavailable(f"作業先 {root} の主ブランチが決まらない（{e}）") from e
    name = os.path.basename(os.path.normpath(root))
    is_main = bool(claimed_trees) and os.path.realpath(claimed_trees[0].path) == os.path.realpath(toplevel)
    if is_main:
        path = os.path.join(os.path.dirname(os.path.normpath(root)), f"{name}-{branch}")
    else:
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.normpath(toplevel))), name, branch)
    if os.path.lexists(path) or os.path.realpath(path).startswith(os.path.realpath(root) + os.sep):
        raise WorkTreeUnavailable(f"作業先の作業ツリーの道 {path} に別のものがあるか、作業先の中に入る")
    return WorkTree(root, branch, path, base, False)


def lane_tree_path(toplevel: str, shown: str) -> WorkTree:
    """並行のレーンの作業ツリーの道。起点（`toplevel`）が本体でなければ `<起点の親>/<枝>`、本体なら `<本体の親>/<本体の名前>-<枝>`。

    道に別のものがある・同名の枝が既にある・主ブランチが決まらないなら `WorkTreeUnavailable`。
    """
    branch = shown.lower()
    try:
        trees = gitinfo.list_worktrees(cwd=toplevel)
        base = gitinfo.base_branch(toplevel)
        taken = tw_base.run_git(toplevel, ["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"]).returncode == 0
    except gitinfo.GitCommandError as e:
        raise WorkTreeUnavailable(f"作業ツリーの一覧が読めない（{e}）") from e
    except gitinfo.NoBaseBranch as e:
        raise WorkTreeUnavailable(f"主ブランチが決まらない（{e}）") from e
    main = os.path.normpath(trees[0].path)
    if taken:
        raise WorkTreeUnavailable(f"枝 {branch} が既にある")
    if os.path.realpath(main) == os.path.realpath(toplevel):
        path = os.path.join(os.path.dirname(main), f"{os.path.basename(main)}-{branch}")
    else:
        path = os.path.join(os.path.dirname(os.path.normpath(toplevel)), branch)
    if os.path.lexists(path):
        raise WorkTreeUnavailable(f"作業ツリーの道 {path} に別のものがある")
    return WorkTree(main, branch, path, base, False)


def _plan_repo(toplevel: str, body: str) -> str | None:
    """計画の名指すファイルを読むリポジトリ。`### 作業先` が無ければ `toplevel`、あってもリポジトリの根でなければ `None`。"""
    return _checked_repo(toplevel, work_repo_root(toplevel, body))


def _checked_repo(toplevel: str, path: str | None) -> str | None:
    """`_plan_repo` の、作業先の根 `path` が解けたあとの判定。"""
    if path is None:
        return toplevel
    if not os.path.isdir(path):
        return None
    r = tw_base.run_git(path, ["rev-parse", "--show-toplevel"])
    if r.returncode != 0 or os.path.realpath(r.stdout.strip()) != os.path.realpath(path):
        return None
    return path


def registered_plan_drift(toplevel: str, base_sha: str | None, tip: str | None, body: str) -> tuple[list[str], str] | None:
    """登録時の計画が古いか。記録が無ければ `None`、あれば `(変わったファイル, 理由)`。ファイルが空なら古くない（理由も空）。

    名指すファイルが記録した `base_sha` から `tip` までに変わっていても、覆いが保たれ（`PLAN_UNCOVERED` が出ない）、
    名指すパスが `tip` の木に残り、差分の追加・削除行にフェーズの本文の識別子（`taskfile.plan_identifiers`）が出なければ古くない。
    理由は `touched:<語,…>`・`legacy`（満たす完了条件の欄が無い旧い計画）・`uncovered`・`path-missing`・`no-identifier`・`unreadable`。
    """
    if base_sha is None:
        return None
    repo = _plan_repo(toplevel, body)
    if repo is None:
        return ["(作業先が読めない)"], "unreadable"
    if tip is None or tw_base.run_git(repo, ["cat-file", "-e", f"{base_sha}^{{commit}}"]).returncode != 0:
        return ["(記録した SHA が無い)"], "unreadable"
    paths, _ = taskfile.plan_files(body)
    if not paths:
        return ["(名指すファイルが読めない)"], "unreadable"
    r = tw_base.run_git(repo, ["diff", "--name-only", base_sha, tip, "--", *paths])
    if r.returncode != 0:
        return ["(差分が引けない)"], "unreadable"
    changed = [line for line in r.stdout.splitlines() if line]
    if not changed:
        return [], ""
    specs, error = taskfile.plan_step_specs(body)
    if error is not None or all(s.covers is None for s in specs):
        return changed, "legacy"
    if any(taskfile.plan_coverage(body)):
        return changed, "uncovered"
    if any(tw_base.run_git(repo, ["cat-file", "-e", f"{tip}:{p.rstrip('/')}"]).returncode != 0 for p in paths):
        return changed, "path-missing"
    words = taskfile.plan_identifiers(body)
    if not words:
        return changed, "no-identifier"
    diff = tw_base.run_git(repo, ["diff", "-U0", base_sha, tip, "--", *paths])
    if diff.returncode != 0:
        return changed, "unreadable"
    shown = diff.stdout.splitlines()
    lines = [x[1:] for x in shown if x[:1] in ("+", "-") and not x.startswith(("+++", "---"))]
    if not lines or any(x.startswith("Binary files ") for x in shown):
        return changed, "unreadable"
    touched = [w for w in words if any(w in line for line in lines)]
    return (changed, f"touched:{','.join(touched)}") if touched else ([], "")


def plan_tip(toplevel: str, body: str) -> str | None:
    """着手時に比べる、計画のリポジトリの主ブランチの先端。"""
    repo = _plan_repo(toplevel, body)
    return _base_tip(repo) if repo is not None else None


def main_touched(toplevel: str, tree: str, body: str) -> list[str]:
    """着手のあとに主ブランチが変えたファイルのうち、計画の名指すファイルか `tree` が変えたファイルに当たるもの（辞書順）。

    主ブランチ側は `merge-base HEAD <主ブランチ>` から主ブランチの先端まで、`tree` 側は同じ分かれ目からの
    作業ツリーの差分（コミット済み・未コミット・未追跡）。名前の変更は元と先を別のファイルとして数える。作業先の名前は
    着手した作業ツリー `toplevel` の登録簿で解く。`tree` が計画の作業先のリポジトリの木でないか、名前のパスが引けないか、
    設定が読めないか、git が引けなければ空（知らせなので落とさない）。
    """
    try:
        repo = _checked_repo(toplevel, repos.work_repo_root(toplevel, body))
    except (repos.RepoPathMissing, layout.ConfigError):
        return []
    try:
        if repo is None or gitinfo.git_common_dir(repo) != gitinfo.git_common_dir(tree):
            return []
    except gitinfo.GitCommandError:
        return []
    base = gitinfo.base_branch(tree)
    mb = tw_base.run_git(tree, ["merge-base", "HEAD", base])
    if mb.returncode != 0:
        return []
    fork = mb.stdout.strip()
    theirs = tw_base.run_git(tree, ["diff", "--name-only", "--no-renames", "-z", fork, base])
    mine = tw_base.run_git(tree, ["diff", "--name-only", "--no-renames", "-z", fork])
    fresh = tw_base.run_git(tree, ["ls-files", "--others", "--exclude-standard", "-z"])
    if theirs.returncode != 0 or mine.returncode != 0 or fresh.returncode != 0:
        return []
    named = [p.rstrip("/") for p in taskfile.plan_files(body)[0]]
    ours = set(mine.stdout.split("\0")) | set(fresh.stdout.split("\0"))
    return sorted(
        f for f in set(theirs.stdout.split("\0")) if f and (f in ours or any(f == p or f.startswith(p + "/") for p in named))
    )


def _base_tip(toplevel: str) -> str | None:
    r = tw_base.run_git(toplevel, ["rev-parse", gitinfo.base_branch(toplevel)])
    return r.stdout.strip() if r.returncode == 0 else None


def commits_since_claim(toplevel: str, head: str | None) -> list[str]:
    """`head`（claim 時の HEAD）から今の HEAD までにできた、主ブランチに無いコミット（古い順、短縮ハッシュ）。

    `head` が無い（metadata の `task_claim_head` が無い古い印）か `git log` が引けなければ空のまま返す（`task done` はそれを「委譲先の
    コミットは無い」と同じに扱い、落とさない）。
    """
    if not head:
        return []
    base = gitinfo.base_branch(toplevel)
    r = tw_base.run_git(toplevel, ["log", "--format=%h", "--reverse", "HEAD", f"^{head}", f"^{base}"])
    if r.returncode != 0:
        return []
    return [line for line in r.stdout.splitlines() if line]


def plan_state(toplevel: str, head: str | None, body_files: Sequence[str]) -> str:
    """いま `## やること` を書くと、作業より先（`first`）か作業が始まってから（`after-work`）か。

    作業が始まっているとは、claim した時点の `head` より後のコミットがあるか、`body_files`（標準入力の `-` は数えない）
    以外に `git status` の変更があること（submodule のずれは数えない）。
    """
    if commits_since_claim(toplevel, head):
        return PLAN_AFTER_WORK
    ignored: set[str] = set()
    for path in body_files:
        if path != "-":
            ignored.add(os.path.relpath(os.path.realpath(path), os.path.realpath(toplevel)))
    r = tw_base.run_git(toplevel, ["status", "--porcelain", "-z", "--untracked-files=all", "--ignore-submodules=all"])
    changed = _porcelain_paths(r.stdout) if r.returncode == 0 else []
    return PLAN_AFTER_WORK if any(p not in ignored for p in changed) else PLAN_FIRST


def _porcelain_paths(out: str) -> list[str]:
    """`git status --porcelain -z` の出力から変更のあるパスを取り出す（名前の変更は元の名前を読み飛ばす）。"""
    paths: list[str] = []
    entries = iter(out.split("\0"))
    for entry in entries:
        if len(entry) < 4:
            continue
        paths.append(entry[3:])
        if entry[0] in "RC":
            next(entries, None)
    return paths
