"""並行のレーンの解放（変更を patch に退避し、作業ツリーと枝を消し、登録簿から外す）。"""

from __future__ import annotations

import os
import time

import gitinfo
import lanes
import ledger
import ship
import tw_base

PATCH_DIR_NAME = "lane-patches"
STOPPED_PATCH_DIR_NAME = "stopped-patches"


def save_patch(lane: lanes.Lane, base: str) -> tuple[str | None, str | None]:
    """主ブランチとの分岐点からの差分（コミット済み・未コミット・未追跡。ignore は除く）を `git apply` で読み戻せる patch に保存する。
    (パス, None)。差分が無ければ (None, None)、失敗なら (None, 理由)。"""
    tree = lane.worktree
    mb = tw_base.run_git(tree, ["merge-base", base, "HEAD"])
    if mb.returncode != 0 or not mb.stdout.strip():
        return None, f"分岐点を求められない: {_first_line(mb.stderr)}"
    fork = mb.stdout.strip()
    others = tw_base.run_git(tree, ["ls-files", "--others", "--exclude-standard", "-z"])
    if others.returncode != 0:
        return None, f"未追跡のファイルを読めない: {_first_line(others.stderr)}"
    paths = [p for p in others.stdout.split("\0") if p]
    if paths:
        added = tw_base.run_git(tree, ["add", "-N", "--", *paths])
        if added.returncode != 0:
            return None, f"未追跡のファイルを差分に入れられない: {_first_line(added.stderr)}"
    diff = tw_base.run_git(tree, ["diff", "--binary", fork])
    if diff.returncode != 0:
        return None, f"差分を読めない: {_first_line(diff.stderr)}"
    if not diff.stdout.strip():
        return None, None
    return _write_patch(lane, tree, diff.stdout)


def save_branch_patch(lane: lanes.Lane, base: str, base_tree: str) -> tuple[str | None, str | None]:
    """作業ツリーのディレクトリが無いレーン用。枝に残るコミット済みの差分（分岐点から枝まで）を patch に保存する。
    枝が無ければ (None, None)。"""
    ref = f"refs/heads/{lane.branch}"
    if tw_base.run_git(base_tree, ["rev-parse", "--verify", "--quiet", ref]).returncode != 0:
        return None, None
    mb = tw_base.run_git(base_tree, ["merge-base", base, ref])
    if mb.returncode != 0 or not mb.stdout.strip():
        return None, f"分岐点を求められない: {_first_line(mb.stderr)}"
    diff = tw_base.run_git(base_tree, ["diff", "--binary", mb.stdout.strip(), ref])
    if diff.returncode != 0:
        return None, f"差分を読めない: {_first_line(diff.stderr)}"
    if not diff.stdout.strip():
        return None, None
    return _write_patch(lane, base_tree, diff.stdout)


def save_and_clean_worktree(toplevel: str, task_id: str) -> tuple[str | None, str | None]:
    """レーンでない着手の作業ツリーの未コミットの変更（`tw_base.leftover_paths` の範囲）を台帳の根の `stopped-patches/` の patch に保存し、
    保存できたときだけ作業ツリーを戻す（追跡済みは `git restore`、未追跡・新規は `git rm -f`）。
    (パス, None)。変更が無ければ (None, None)、失敗なら (None, 理由) で作業ツリーは触らない。"""
    paths = tw_base.leftover_paths(toplevel)
    if not paths:
        return None, None
    in_head = tw_base.run_git(toplevel, ["ls-tree", "-r", "--name-only", "-z", "HEAD", "--", *paths])
    if in_head.returncode != 0:
        return None, f"HEAD のファイルを読めない: {_first_line(in_head.stderr)}"
    tracked = {p for p in in_head.stdout.split("\0") if p}
    new_paths = [p for p in paths if p not in tracked and os.path.lexists(os.path.join(toplevel, p))]
    if new_paths:
        added = tw_base.run_git(toplevel, ["add", "-N", "--", *new_paths])
        if added.returncode != 0:
            return None, f"新規のファイルを差分に入れられない: {_first_line(added.stderr)}"
    diff = tw_base.run_git(toplevel, ["diff", "--binary", "HEAD", "--", *paths])
    if diff.returncode != 0:
        return None, f"差分を読めない: {_first_line(diff.stderr)}"
    if not diff.stdout.strip():
        return None, None
    saved, reason = _write_patch_file(task_id, toplevel, diff.stdout, STOPPED_PATCH_DIR_NAME)
    if saved is None:
        return None, reason
    restore = [p for p in paths if p in tracked]
    if restore:
        done = tw_base.run_git(toplevel, ["restore", "--staged", "--worktree", "--", *restore])
        if done.returncode != 0:
            return saved, f"作業ツリーを戻せない: {_first_line(done.stderr)}"
    if new_paths:
        removed = tw_base.run_git(toplevel, ["rm", "-q", "-f", "--", *new_paths])
        if removed.returncode != 0:
            return saved, f"新規のファイルを消せない: {_first_line(removed.stderr)}"
    return saved, None


def _write_patch(lane: lanes.Lane, tree: str, text: str) -> tuple[str | None, str | None]:
    return _write_patch_file(lane.task_id, tree, text, PATCH_DIR_NAME)


def _write_patch_file(task_id: str, tree: str, text: str, directory_name: str) -> tuple[str | None, str | None]:
    directory = os.path.join(ledger.ledger_root(tree), directory_name)
    path = os.path.join(directory, f"{task_id}-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}.patch")
    try:
        os.makedirs(directory, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text)
    except OSError as exc:
        return None, f"patch を保存できない: {exc}"
    return path, None


def release_lane(toplevel: str, task_id: str, patch: str | None = None, announce: bool = False) -> list[str]:
    """レーンのタスクなら、退避 → 作業ツリーと枝の削除 → 登録簿から外す。出力の行を返す。レーンでなければ `[]`。
    `patch` が渡されていれば退避は済んでいるので、もう行わない（`LANE_PATCH` を出すのは `announce` のときだけ）。"""
    lane = lanes.read_lane(task_id, toplevel)
    if lane is None:
        return []
    lines: list[str] = []

    def kept(reason: str) -> list[str]:
        return [*lines, f"LANE_KEPT\t{lane.task_id}\t{lane.worktree}\t{reason}"]

    base = gitinfo.base_branch(toplevel)
    exists = os.path.isdir(lane.worktree)
    if exists:
        tree = os.path.realpath(lane.worktree)
        try:
            here = os.path.realpath(os.getcwd())
        except OSError:
            here = tree
        if here == tree or here.startswith(tree + os.sep):
            return kept("cwd がレーンの作業ツリーの中にある")
        if patch is None:
            patch, reason = save_patch(lane, base)
            if reason is not None:
                return kept(reason)
            announce = True
        if patch is not None and announce:
            lines.append(f"LANE_PATCH\t{lane.task_id}\t{patch}")
    base_tree = _git_tree(lane)
    if base_tree is None:
        return kept("git を打てる作業ツリーが無い")
    if exists:
        removed = tw_base.run_git(base_tree, ["worktree", "remove", "--force", lane.worktree])
        if removed.returncode != 0:
            return kept(_first_line(removed.stderr))
    else:
        if patch is None:
            patch, reason = save_branch_patch(lane, base, base_tree)
            if reason is not None:
                return kept(reason)
            announce = True
        if patch is not None and announce:
            lines.append(f"LANE_PATCH\t{lane.task_id}\t{patch}")
        tw_base.run_git(base_tree, ["worktree", "prune"])
    on_base = ship.find_base_worktree(gitinfo.list_worktrees(cwd=base_tree), os.path.realpath(lane.worktree), base)
    deleted = tw_base.run_git(on_base.path if on_base is not None else base_tree, ["branch", "-D", lane.branch])
    if deleted.returncode != 0 and tw_base.run_git(base_tree, ["rev-parse", "--verify", "--quiet", f"refs/heads/{lane.branch}"]).returncode == 0:
        return kept(f"枝を残す:{_first_line(deleted.stderr)}")
    lanes.delete_lane(lane.task_id, base_tree)
    return [*lines, f"LANE_REMOVED\t{lane.task_id}\t{lane.worktree}"]


def _git_tree(lane: lanes.Lane) -> str | None:
    import tw_ship

    return tw_ship._lane_base_tree(lane)


def _first_line(text: str) -> str:
    return next((line.strip() for line in text.splitlines() if line.strip()), "")
