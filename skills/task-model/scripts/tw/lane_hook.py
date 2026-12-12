"""`tw lane-hook`: Claude Code の `WorktreeCreate` の入力（stdin の JSON）から、実行の agent の作業ツリーのパスを返す。

判定の順（`name` が `wf_<実行の ID>-<連番>` の形のとき規則1・2）:
1. 実行の ID が登録簿でレーンに結び付いていれば、そのレーンの作業ツリー。
2. 入力の `cwd`（起点の作業ツリー）に有効な予約があれば、消費して実行の ID を結び付け、そのレーンの作業ツリー。
3. それ以外は `<起点の根>/.claude/worktrees/<name>` に、`cwd` の HEAD から枝 `worktree-<name>` で作成する。

`SubagentStop` では、規則3で作成した作業ツリーに変更が無ければ作業ツリーと枝を削除し、あれば残す。
stdout はパスの1行だけ。返せないときは stderr に1行出して終了コード1（agent の起動を失敗させる）。
"""

from __future__ import annotations

import json
import os
import re
import sys
from typing import IO

import gitcmd
import gitinfo
import lanes

RUN_NAME = re.compile(r"^wf_(.+)-(\d+)$")
DELEGATED_PARENT = os.path.join(".claude", "worktrees")
BRANCH_PREFIX = "worktree-"


class HookFailed(Exception):
    pass


def run(stdin: IO[str], stdout: IO[str]) -> None:
    try:
        payload = json.loads(stdin.read())
    except ValueError:
        return
    if not isinstance(payload, dict):
        return
    event = payload.get("hook_event_name")
    if event == "WorktreeCreate":
        try:
            path = _create(payload)
        except HookFailed as e:
            print(f"lane-hook: {e}", file=sys.stderr)
            raise SystemExit(1)
        stdout.write(path + "\n")
    elif event == "SubagentStop":
        _cleanup(payload)


def _cleanup(payload: dict) -> None:
    """規則3で作成した作業ツリーに変更が無ければ、作業ツリーと枝を削除する。

    全部の `SubagentStop` で呼ばれるので、`.claude/worktrees/` の下でない cwd は git を起動せずに返す。"""
    cwd = payload.get("cwd")
    if not isinstance(cwd, str) or DELEGATED_PARENT not in os.path.realpath(cwd):
        return
    try:
        rec = lanes.delegated_of_worktree(cwd, cwd)
    except gitinfo.GitCommandError:
        return
    if rec is None or not os.path.isdir(rec.worktree):
        return
    wt = rec.worktree
    status = gitcmd.run(["status", "--porcelain", "--untracked-files=all"], wt)
    ahead = gitcmd.run(["rev-list", f"{rec.base}..HEAD"], wt)
    if status.returncode != 0 or ahead.returncode != 0 or status.stdout.strip() or ahead.stdout.strip():
        return
    if gitcmd.run(["worktree", "remove", wt], rec.origin).returncode == 0:
        gitcmd.run(["branch", "-D", rec.branch], rec.origin)
        lanes.delete_delegated(rec.name, rec.origin)


def _create(payload: dict) -> str:
    name, cwd = payload.get("name"), payload.get("cwd")
    if not isinstance(name, str) or not name or "/" in name or name.startswith("."):
        raise HookFailed("入力の name が使えない")
    if not isinstance(cwd, str) or not os.path.isdir(cwd):
        raise HookFailed("入力の cwd が無い")
    try:
        origin = gitinfo.git_toplevel(cwd)
    except gitinfo.GitCommandError as e:
        raise HookFailed(f"cwd が git の作業ツリーでない: {e}")
    run_match = RUN_NAME.match(name)
    if run_match:
        run_id = run_match.group(1)
        lane = lanes.lane_of_run(run_id, origin)
        if lane is None:
            task_id = lanes.consume_reservation(origin, origin)
            lane = lanes.read_lane(task_id, origin) if task_id else None
            if lane is not None:
                lanes.bind_run(run_id, lane.task_id, origin)
        if lane is not None:
            return _existing(lane.worktree)
    return _create_delegated(name, origin)


def _existing(path: str) -> str:
    if not os.path.isdir(path):
        raise HookFailed(f"レーンの作業ツリーが無い: {path}")
    return path


def _create_delegated(name: str, origin: str) -> str:
    path = os.path.join(origin, DELEGATED_PARENT, name)
    branch = BRANCH_PREFIX + name
    base = gitcmd.run(["rev-parse", "HEAD"], origin)
    if base.returncode != 0:
        raise HookFailed(_first_line(base.stderr) or "HEAD を読めない")
    r = gitcmd.run(["worktree", "add", "-b", branch, path, "HEAD"], origin)
    if r.returncode != 0:
        raise HookFailed(_first_line(r.stderr or r.stdout) or "git worktree add が失敗")
    if not os.path.isdir(path):
        raise HookFailed(f"作成した作業ツリーが無い: {path}")
    lanes.write_delegated(lanes.Delegated(name, path, branch, origin, base.stdout.strip()), origin)
    return path


def _first_line(text: str) -> str:
    return next((l.strip() for l in reversed(text.splitlines()) if l.strip()), "")
