"""`tw` のサブコマンドが共有する部品（設定の有無・git の薄いラッパ・タスクの読み取り・出力の整形・Beads の actor・流れの記録）。"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone

import beads
import gitcmd
import layout
import gitinfo
import ledger
import repos
import taskfile


def format_refusal(toplevel: str, registry: bool = False) -> tuple[str, int] | None:
    """設定ファイルが無いために、サブコマンド（`config-doctor`・`land` を除く）を打たずに出す行と終了コード。打てるなら `None`。

    `registry`（`verify`・`verify-check`）なら、設定ファイルが無くても作業先の作業ツリー（`.tw/local/work-home` がある）なら打てる。
    検証コマンドはホームの登録簿の `verify` で決まり、決まらなければ `NOTHING`（`ship.read_stamp_command`）。
    """
    if os.path.exists(os.path.join(toplevel, layout.CONFIG_PATH)):
        return None
    if registry and repos.work_home(toplevel) is not None:
        return None
    return "MISSING", 6


def run_git(toplevel: str, args: list[str]) -> subprocess.CompletedProcess:
    return gitcmd.run(args, toplevel)


GITMODULES = ".gitmodules"


def is_local(path: str) -> bool:
    return path == layout.LOCAL_DIR or path.startswith(layout.LOCAL_DIR + "/")


def submodule_paths(toplevel: str) -> set[str]:
    """索引か `HEAD` がサブモジュール（モード 160000）として持つパス。"""
    paths: set[str] = set()
    for args in (["ls-files", "-s", "-z"], ["ls-tree", "-r", "-z", "HEAD"]):
        out = run_git(toplevel, args)
        for entry in out.stdout.split("\0"):
            meta, _, path = entry.partition("\t")
            if meta.startswith("160000 ") and path:
                paths.add(path)
    return paths


def skipped_kind(toplevel: str, path: str, submodules: set[str]) -> str | None:
    """`--add` 省略時に対象から外す種類（`symlink`／`submodule`）。通常のファイルなら `None`。

    サブモジュールは、指す先のずれ・中の変更・削除・移動（索引か `HEAD` に載るパス）と、
    追加前の入れ子のリポジトリ（`git status` が末尾 `/` のディレクトリで出す）、
    それらの設定の `.gitmodules`（追加・削除・移動・URL の変更のどれでも）。
    """
    if path.rstrip("/") in submodules or path.endswith("/") or path == GITMODULES:
        return "submodule"
    if os.path.islink(os.path.join(toplevel, path)):
        return "symlink"
    return None


def split_dirty(toplevel: str, submodules: set[str]) -> tuple[list[str], list[tuple[str, str]]]:
    """未コミットの変更のあるパスを、対象（`.tw/local` を除く）と、外す（パス・種類）に分ける。"""
    targets: list[str] = []
    skipped: list[tuple[str, str]] = []
    for path in gitinfo.dirty_paths(cwd=toplevel):
        if is_local(path):
            continue
        kind = skipped_kind(toplevel, path, submodules)
        if kind is not None:
            skipped.append((path.rstrip("/"), kind))
        else:
            targets.append(path)
    return targets, skipped


def leftover_paths(toplevel: str) -> list[str]:
    """`tw finish` の `--add` 省略時の対象と同じ範囲の、未コミットの変更のあるパス。"""
    return split_dirty(toplevel, submodule_paths(toplevel))[0]


def history_ids_at_base(toplevel: str) -> set[str]:
    base = gitinfo.base_branch(toplevel)
    r = run_git(toplevel, ["show", f"{base}:{layout.HISTORY_TASKS_PATH}"])
    if r.returncode != 0:
        return set()
    return {m.group(1) for m in layout.HISTORY_HEADING_PATTERN.finditer(r.stdout)}


def is_resolved(dep_id: str, tasks: dict[str, taskfile.Task]) -> bool:
    """4.1: done/dropped は解決済み。一覧に無い ID（アーカイブ済み）も解決済み。"""
    t = tasks.get(dep_id)
    return t is None or t.status in ("done", "dropped")


def readiness(task: taskfile.Task, tasks: dict[str, taskfile.Task], claims: set[str]) -> str:
    if task.status == "hold":
        return "HOLD"
    if task.status == "draft":
        return "DRAFT"
    if task.status != "todo":
        return "-"
    if task.id in claims:
        return "CLAIMED"
    blocked = [d for d in task.dependencies if not is_resolved(d, tasks)]
    if blocked:
        return "BLOCKED:" + ",".join(blocked)
    return "READY"


def format_elapsed(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds}s"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes}m"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h{minutes}m" if minutes else f"{hours}h"


def age_seconds(iso: str | None) -> float | None:
    if not iso:
        return None
    try:
        at = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    return (datetime.now(timezone.utc) - at).total_seconds()


def read_body(path: str) -> str:
    if path == "-":
        return sys.stdin.read()
    with open(path, encoding="utf-8") as f:
        return f.read()


def _task_difficulty(toplevel: str, task_id: str, issue: beads.Issue | None = None) -> str:
    """記録に入れる `difficulty`。引けなければ `?`（記録のために元のサブコマンドを落とさない）。"""
    try:
        if issue is None:
            issue = beads.show(toplevel, beads.to_bd_id(task_id))
        task = beads.to_task(issue)[0] if issue is not None else None
    except Exception:
        return "?"
    return task.difficulty if task is not None else "?"


def record(
    toplevel: str, event: str, task_id: str, issue: beads.Issue | None = None, **fields: str | int | bool | dict[str, str]
) -> None:
    shown = beads.to_task_id(beads.to_bd_id(task_id))
    ledger.record_event(toplevel, event, shown, _task_difficulty(toplevel, task_id, issue), **fields)


def claimed_issues(toplevel: str) -> list[beads.Issue]:
    """`claimed_here` の課題そのもの（一覧の読みから引く。`raw` は `show` と形が違う項目がある）。引けなければ空。"""
    try:
        me = actor(toplevel)
        return [i for i in beads.list_issues(toplevel) if i.status == "in_progress" and i.assignee == me]
    except Exception:
        return []


def claimed_here(toplevel: str) -> list[str]:
    """この作業ツリーが着手を登録したタスク（`done` にしたあと `ship` までのものも含む）。引けなければ空。"""
    return [beads.to_task_id(i.bd_id) for i in claimed_issues(toplevel)]


def owns(toplevel: str, shown: str) -> bool:
    """この作業ツリーが `shown`（表示のタスクID）の着手を登録したか。"""
    return shown in claimed_here(toplevel)


def require_claimed(toplevel: str, task_id: str) -> None:
    """引数で渡されたタスクIDが、この作業ツリーの着手の登録と一致するか確かめる。違えば `NOT_OWNER`（終了コード4）。"""
    if not beads.is_initialized(toplevel):
        print("usage: この作業ツリーには着手の登録が無い。タスクIDを付けずに打つ", file=sys.stderr)
        raise SystemExit(2)
    shown = beads.to_task_id(bd_task_id(task_id))
    if not owns(toplevel, shown):
        print(f"NOT_OWNER\t{shown}")
        raise SystemExit(4)


def record_claimed(toplevel: str, event: str, **fields: str | int | bool | dict[str, str]) -> None:
    for issue in claimed_issues(toplevel):
        record(toplevel, event, beads.to_task_id(issue.bd_id), issue, **fields)


def print_lines(lines: list[str]) -> None:
    for line in lines:
        print(line)


def actor(toplevel: str) -> str:
    """Beads の actor（着手の登録の持ち主）は作業ツリーの名前。"""
    return os.path.basename(toplevel)


def bd_task_id(task_id: str) -> str:
    """`T-123`・`GH-5`・`PROJ-123`・Beads の ID（仮の `gh-new-…`・取り込んだままの `gh-1790…-1-4dfc`）を受ける。"""
    if not re.fullmatch(r"(?i:t|gh)-[0-9a-z.-]+|(?i:[a-z][a-z0-9_]+)-\d+", task_id):
        print(f"usage: {task_id!r} が T-999・GH-5・PROJ-123 の形式でない", file=sys.stderr)
        raise SystemExit(2)
    return beads.to_bd_id(task_id)


def epic_refusal(toplevel: str, epic_id: str, self_id: str | None) -> str | None:
    """`--epic` の先にできないわけ（`bd` は2つ目の親・エピックでない親・閉じた親を拒まないので、打つ前にここで見る）。通れば `None`。"""
    if not layout.ANY_ID_PATTERN.match(epic_id):
        return f"--epic の {epic_id!r} が T-999・GH-5・PROJ-123 の形式でない"
    shown = beads.to_task_id(beads.to_bd_id(epic_id))
    if self_id is not None and shown == beads.to_task_id(beads.to_bd_id(self_id)):
        return f"--epic に自分自身（{shown}）は付けられない"
    issue = beads.show(toplevel, beads.to_bd_id(epic_id))
    if issue is None:
        return f"--epic の {shown} が Beads に無い"
    if not beads.is_epic(issue):
        return f"--epic の {shown} はエピックでない（tw epic new で作った課題だけ）"
    if issue.status == "closed":
        return f"--epic の {shown} は閉じている"
    return None


@dataclass(frozen=True)
class BeadsSnapshot:
    tasks: dict  # T-xxx → taskfile.Task
    invalid: dict  # 見せる ID → 理由
    triage: list  # 振り分け前の beads.Issue（番号・difficulty・loopable が無い）
    issues: dict  # 見せる ID → beads.Issue
    claims: set  # in_progress の見せる ID
    epics: dict  # 見せる ID → 型 `epic` の beads.Issue（tasks・triage・invalid・claims には入れない）


def beads_snapshot(toplevel: str) -> BeadsSnapshot:
    tasks: dict[str, taskfile.Task] = {}
    invalid: dict[str, str] = {}
    triage: list[beads.Issue] = []
    issues: dict[str, beads.Issue] = {}
    claims: set[str] = set()
    epics: dict[str, beads.Issue] = {}
    for issue in beads.list_issues(toplevel):
        shown = beads.to_task_id(issue.bd_id)
        issues[shown] = issue
        if beads.is_epic(issue):
            epics[shown] = issue
            continue
        task, err = beads.to_task(issue)
        if err is not None:
            invalid[shown] = err
            continue
        if task is None:
            triage.append(issue)
            continue
        tasks[shown] = task
        if issue.status == "in_progress":
            claims.add(shown)
    return BeadsSnapshot(tasks, invalid, triage, issues, claims, epics)

