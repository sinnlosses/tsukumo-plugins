"""`tw lanes`（1つの会話が並行に進めてよいタスクの組を返す。読むだけで着手しない）。"""

from __future__ import annotations

import sys
from collections.abc import Callable

import beads
import lanes
import layout
import taskfile
import tw_base
import tw_status

Candidate = tuple[str, str, str, str]


def pick_lanes(
    candidates: list[Candidate],
    limit: int,
    active_files: list[tuple[str, tuple[str, ...]]],
    is_resumed: Callable[[str], bool],
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """`candidates`（ID・summary・本文・着手の流れ。一覧の順）から並行にできる組を選ぶ。

    戻りは（選んだ `(ID, summary)`, 外した `(ID, 理由)`）。`limit` は進行中のレーンを含む上限で、
    選んだ数と進行中の数の和が `limit` に達したら走査を終える。
    `active_files` は進行中のレーンのタスクの `(ID, 名指すファイル)`。
    `is_resumed` は ID から `再開` の引き継ぎの有無を引く（手前の3条件を通った候補でだけ呼ぶ。`bd` の起動を伴うため）。
    """
    picked: list[tuple[str, str]] = []
    skipped: list[tuple[str, str]] = []
    taken: list[tuple[str, tuple[str, ...]]] = list(active_files)
    for tid, summary, body, flow in candidates:
        if len(picked) + len(active_files) >= limit:
            break
        files, _ = taskfile.plan_files(body)
        reason = _reason(tid, body, flow, files, taken, is_resumed)
        if reason is not None:
            skipped.append((tid, reason))
            continue
        picked.append((tid, summary))
        taken.append((tid, files))
    return picked, skipped


def _reason(
    tid: str,
    body: str,
    flow: str,
    files: tuple[str, ...],
    taken: list[tuple[str, tuple[str, ...]]],
    is_resumed: Callable[[str], bool],
) -> str | None:
    if flow != "script":
        return "flow"
    if taskfile.plan_work_repo(body)[0] is not None:
        return "work-repo"
    if not files:
        return "no-files"
    if is_resumed(tid):
        return "resume"
    for other, other_files in taken:
        if taskfile.overlap(files, other_files):
            return f"overlap:{other}"
    return None


def cmd_lanes(toplevel: str, epic: str | None = None) -> None:
    """並行にできる組を `PICK`・`SKIP`、最後に `LANES` で出す。設定の `lanes` が 1 なら `LANES_OFF` だけ。

    `epic` を渡すと候補をそのエピックの子だけにする（進行中のレーンは全部数える）。エピックでない ID は終了コード2。
    """
    config = layout.read_config(toplevel)
    if config.lanes <= 1:
        print("LANES_OFF")
        return
    if epic is not None:
        epic = beads.to_task_id(tw_base.bd_task_id(epic))
    snap = tw_base.beads_snapshot(toplevel)
    if epic is not None and epic not in snap.epics:
        print(f"usage: {epic} はエピックでない", file=sys.stderr)
        raise SystemExit(2)
    active = lanes.lanes_of_origin(toplevel, toplevel)
    active_files = [
        (lane.task_id, taskfile.plan_files(beads.issue_body(snap.issues[lane.task_id]))[0])
        for lane in active
        if lane.task_id in snap.issues
    ]
    candidates: list[Candidate] = []
    if config.lanes > len(active):
        order = sorted(snap.tasks, key=lambda tid: (tw_status.priority_rank(snap.tasks[tid]), beads.sort_key(tid)))
        for tid in order:
            t = snap.tasks[tid]
            if epic is not None and t.epic != epic:
                continue
            if t.status != "todo" or t.loopable != "Y" or tw_base.readiness(t, snap.tasks, snap.claims) != "READY":
                continue
            body = beads.issue_body(snap.issues[tid])
            candidates.append((tid, t.summary, body, layout.resolve_task_flow(config.flow, t.difficulty)))

    def is_resumed(tid: str) -> bool:
        return beads.last_relay(beads.comments(toplevel, beads.to_bd_id(tid)), "再開") is not None

    picked, skipped = pick_lanes(candidates, config.lanes, active_files, is_resumed)
    for tid, summary in picked:
        print(f"PICK\t{tid}\t{summary}")
    for tid, reason in skipped:
        print(f"SKIP\t{tid}\t{reason}")
    print(f"LANES\t{len(picked)}\t{len(active)}\t{config.lanes}")
