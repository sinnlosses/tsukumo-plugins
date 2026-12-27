"""`tw hold`（判断待ちのタスクを着手から外して `hold` にし、`/loop` が続けられるかを出す）。"""

from __future__ import annotations

import sys

import beads
import taskfile
import tracker
import tw_base
import tw_claim
import tw_lane_release


def cmd_hold(
    toplevel: str, task_id: str, reason_path: str, unlock_path: str | None = None, unlock_after: str | None = None
) -> None:
    """自分の着手中なら印を外し、`hold` にして `## 注意` の最後に `reason_path` の論点を足す。

    `## 解除の条件` は `unlock_path` の中身で置き換える（省けばいまの節を残す）。置き換えたあとに節が空・「なし」・
    3行超なら、何も書かず終了コード2。`reason_path` と `unlock_path` の両方に `-` は渡せない。
    `unlock_after` は metadata `unlock_after` に書く日付（`-` で外し、`None` なら残す）。形が違えば印も外さず終了コード2。

    出力の最後は `HELD\\tT-xxx` と、取り直した一覧での `CONTINUE\\tY|N\\t<READY かつ loopable: Y の件数>`。
    """
    shown = beads.to_task_id(tw_base.bd_task_id(task_id))
    reason = tw_base.read_body(reason_path).strip()
    error = "--reason-file の中身が空（空白だけ）" if not reason else taskfile.check_section_content(reason)
    if error is not None:
        print(f"usage: {error}。書き換えない", file=sys.stderr)
        raise SystemExit(2)
    if unlock_after not in (None, taskfile.UNLOCK_CLEAR) and taskfile.parse_unlock_after(unlock_after) is None:
        print(f"usage: --unlock-after の {unlock_after!r} が YYYY-MM-DD の日付でない。書き換えない", file=sys.stderr)
        raise SystemExit(2)
    unlock = tw_base.read_body(unlock_path).strip() if unlock_path is not None else None
    hold_task(toplevel, shown, reason, unlock, unlock_after)


def hold_task(toplevel: str, task_id: str, reason: str, unlock: str | None, unlock_after: str | None = None) -> None:
    """`cmd_hold` の書く側。`reason` は検査済みの論点、`unlock` は `## 解除の条件` に置く文（`None` ならいまの節を残す）。"""
    bd_id = tw_base.bd_task_id(task_id)
    shown = beads.to_task_id(bd_id)
    issue = beads.show(toplevel, bd_id)
    if issue is None:
        print(f"NOT_READY\t{shown}\t存在しない")
        raise SystemExit(4)
    if beads.is_draft(issue):
        print(f"NOT_READY\t{shown}\tDRAFT")
        raise SystemExit(4)
    if issue.status not in ("open", "in_progress", *beads.HOLD_STATUSES):
        print(f"NOT_READY\t{shown}\t{issue.status}")
        raise SystemExit(4)
    error = taskfile.check_section_content(unlock) if unlock else None
    if error is None:
        error = taskfile.unlock_refusal(_with_unlock(beads.issue_body(issue), unlock))
    if error is not None:
        print(f"usage: {error}。書き換えない", file=sys.stderr)
        raise SystemExit(2)
    if issue.status == "in_progress":
        tw_claim.cmd_release(toplevel, shown, False, retire=False)
    _write_hold(toplevel, bd_id, shown, reason, unlock, unlock_after)
    print(f"HELD\t{shown}")
    tw_base.record(toplevel, "hold", shown, issue)
    ready = _ready_loopable(toplevel, shown)
    print(f"CONTINUE\t{'Y' if ready else 'N'}\t{ready}")
    tw_base.print_lines(tw_lane_release.release_lane(toplevel, shown))


def _with_unlock(body: str, unlock: str | None) -> str:
    if unlock is None:
        return body
    return taskfile.put_section(body, taskfile.UNLOCK_HEADING, unlock) or body


def _write_hold(
    toplevel: str, bd_id: str, shown: str, reason: str, unlock: str | None, unlock_after: str | None
) -> None:
    trk = tracker.session(toplevel)
    issue = beads.show(toplevel, bd_id)
    if issue is None:
        print(f"NOT_READY\t{shown}\t存在しない")
        raise SystemExit(4)
    current = beads.issue_body(issue)
    caution = taskfile.section_content(current, taskfile.CAUTION_HEADING)
    added = reason if taskfile.is_blank(caution) else f"{caution}\n{reason}"
    body = taskfile.replace_section(current, taskfile.CAUTION_HEADING, added)
    if body is None:
        print(f"usage: いまの本文に {taskfile.CAUTION_HEADING} が無い。書き換えない", file=sys.stderr)
        raise SystemExit(2)
    body = _with_unlock(body, unlock)
    parts = beads.split_body(body)
    cmd = ["update", bd_id, *beads.body_update_args(parts)]
    if issue.status not in beads.HOLD_STATUSES:
        cmd += ["--status", beads.HOLD_STATUS]
    if unlock_after == taskfile.UNLOCK_CLEAR:
        if beads.attribute_values(issue, beads.UNLOCK_AFTER_KEY):
            cmd += ["--unset-metadata", beads.UNLOCK_AFTER_KEY]
    elif unlock_after is not None:
        cmd += ["--set-metadata", f"{beads.UNLOCK_AFTER_KEY}={unlock_after}"]
    r =beads.run(toplevel, cmd, tw_base.actor(toplevel), parts.description)
    if r.returncode != 0:
        raise beads.BeadsError(f"bd update が失敗: {(r.stderr or r.stdout).strip()}")
    tw_base.print_lines(trk.after([bd_id]))


def _ready_loopable(toplevel: str, shown: str) -> int:
    snap = tw_base.beads_snapshot(toplevel)
    return sum(
        1
        for tid, t in snap.tasks.items()
        if tid != shown
        and t.status == "todo"
        and t.loopable == "Y"
        and tw_base.readiness(t, snap.tasks, snap.claims) == "READY"
    )
