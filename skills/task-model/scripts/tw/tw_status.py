"""`tw status`・`config`・`show`・`find`（読むだけのサブコマンド）。"""

from __future__ import annotations

import json
import os
import sys
import unicodedata
from collections.abc import Mapping
from datetime import date
from typing import Callable

import beads
import cross_review
import layout
import ledger
import lanes
import gitinfo
import metrics
import taskfile
import tracker
import tw_base
import tw_config


# WORKFLOW.md「summary」の「1行に収める」に反すると見なす幅。80桁はその一行だけで端末が
# 折り返す長さ（旧 status.py の実測: 52件中14件が該当。狭めると大半に火が点いて通知にならない）。
LONG_SUMMARY_WIDTH = 80


def priority_rank(task: taskfile.Task) -> int:
    """行の並びの階級（0 が最優先）。緊急高かつ重要高 → 緊急高 → 重要高 → それ以外。"""
    urgent = task.urgency == "high"
    important = task.importance == "high"
    if urgent and important:
        return 0
    if urgent:
        return 1
    return 2 if important else 3


def display_width(s: str) -> int:
    """端末に出したときの桁数。日本語（East Asian Wide/Fullwidth）は2桁。"""
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def unlockable_holds(
    tasks: dict[str, taskfile.Task], unlock_after: Mapping[str, str], today: date, open_ids: set[str]
) -> list[str]:
    """解除の条件を照合できる `hold` の ID（番号順）。依存か `unlock_after` を持ち、依存がすべて解決済みで、日付が `today` 以前。

    `open_ids` は閉じていない課題の ID。振り分け前と INVALID の課題は `tasks` に無いので、これに載る依存は未解決と数える。
    `unlock_after` が日付として読めない値（手で壊れた値）の `hold` は載せない。
    """

    def unlockable(task: taskfile.Task) -> bool:
        if task.status != "hold" or not (task.dependencies or task.id in unlock_after):
            return False
        if not all(tw_base.is_resolved(dep, tasks) and (dep in tasks or dep not in open_ids) for dep in task.dependencies):
            return False
        if task.id not in unlock_after:
            return True
        after = taskfile.parse_unlock_after(unlock_after[task.id])
        return after is not None and after <= today

    return sorted((tid for tid, task in tasks.items() if unlockable(task)), key=beads.sort_key)


def cmd_status_claims(toplevel: str) -> None:
    """この作業ツリーが着手を登録したタスクを 1行の JSON で出す（読むだけ）。

    `claim` は Beads の `started_at`（`claim` のたびに変わる）、`stage` は最後の `claim` 以降の最後の `lap` のフェーズ（無ければ `null`）。

    定期的に呼ばれる口なので、全件の一覧を読む `tw_base.claimed_issues` は使わず `in_progress` だけを読む。引けなければ空。
    """
    events, _skipped = metrics.read_events(ledger.ledger_root(toplevel))
    try:
        me = tw_base.actor(toplevel)
        mine = [i for i in beads.list_in_progress(toplevel) if i.assignee == me]
    except Exception:
        mine = []
    claims = []
    for issue in mine:
        shown = beads.to_task_id(issue.bd_id)
        claims.append({"task": shown, "stage": metrics.last_lap_stage(events, shown), "claim": issue.started_at})
    print(json.dumps({"claims": claims}, ensure_ascii=False))


def cmd_status_lanes(toplevel: str) -> None:
    """登録簿のレーンを `LANE\\tT-xxx\\t<状態>\\t<作業ツリー>\\t<起点>` で1行ずつ出す（読むだけ）。"""
    for lane in lanes.all_lanes(toplevel):
        if not os.path.isdir(lane.worktree):
            state = "GONE"
        else:
            issue = beads.show(toplevel, tw_base.bd_task_id(lane.task_id))
            state = "ACTIVE" if issue is not None and issue.status == "in_progress" else "LEFTOVER"
        print(f"LANE\t{lane.task_id}\t{state}\t{lane.worktree}\t{lane.origin}")


def cmd_status(toplevel: str, show_all: bool, check: bool) -> None:
    snap = tw_base.beads_snapshot(toplevel)
    if check:
        if snap.invalid:
            print("INVALID\t" + "; ".join(f"{k}:{v}" for k, v in snap.invalid.items()))
            raise SystemExit(3)
        print("OK")
        return

    base = gitinfo.base_branch(toplevel)
    worktree_names = {os.path.basename(w.path) for w in gitinfo.list_worktrees(cwd=toplevel)}
    labels = {tid: _classify_claim(toplevel, snap.issues[tid], worktree_names, base) for tid in snap.claims}

    def marker_of(tid: str) -> str:
        if tid not in labels:
            return "-"
        label, detail = labels[tid]
        return detail if label == "CLAIMED" else f"{label}({detail})"

    stale_entries = [
        f"{tid}:{label}({detail})" if detail else f"{tid}:{label}"
        for tid, (label, detail) in sorted(labels.items())
        if label != "CLAIMED"
    ]
    open_triage = [i for i in snap.triage if i.status != "closed"]
    triage_rows = [
        [beads.to_task_id(i.bd_id), "todo", "-", "-", ",".join(beads.to_task_id(d) for d in i.dependencies) or "-",
         "TRIAGE", i.assignee or "-", " ".join(i.title.split()) or "-", "-", "-"]
        for i in open_triage
    ]
    candidates = {tid for tid in snap.tasks if beads.is_candidate(snap.issues[tid])}
    unlock_after = {
        tid: values[0]
        for tid in snap.tasks
        if (values := beads.attribute_values(snap.issues[tid], beads.UNLOCK_AFTER_KEY))
    }
    open_ids = {tid for tid, i in snap.issues.items() if i.status != "closed"}
    _print_status_table(
        snap.tasks,snap.invalid, snap.claims, show_all, marker_of, stale_entries, triage_rows, beads.sort_key, candidates,
        lambda tid: (beads.attribute_values(snap.issues[tid], beads.WORK_REPO_KEY) or ["-"])[0],
        unlockable_holds(snap.tasks, unlock_after, date.today(), open_ids),
    )
    triage_ids = [row[0] for row in triage_rows]
    print(f"triage\t{len(triage_ids)}\t" + (",".join(triage_ids) or "-"))
    candidate_ids = sorted(candidates, key=beads.sort_key)
    print(f"CANDIDATE\t{len(candidate_ids)}\t" + (",".join(candidate_ids) or "-"))
    _print_epics(snap)
    if tracker.read_tracker(toplevel).kind == "jira":
        waiting = [tid for tid, i in sorted(snap.issues.items()) if beads.JIRA_CLOSE_LABEL in i.labels]
        print(f"jira_close\t{len(waiting)}\t" + (",".join(waiting) or "-"))
    _print_retrospect_due(toplevel)


def _print_epics(snap: tw_base.BeadsSnapshot) -> None:
    """閉じていないエピックを `EPIC\\t<ID>\\t<done・dropped でない子の数>/<子の数>\\t<題>` で1行ずつ出す。"""
    children: dict[str, list[taskfile.Task]] = {}
    for task in snap.tasks.values():
        if task.epic is not None:
            children.setdefault(task.epic, []).append(task)
    for eid in sorted((e for e, i in snap.epics.items() if i.status != "closed"), key=beads.sort_key):
        mine = children.get(eid, [])
        open_count = sum(1 for t in mine if t.status not in ("done", "dropped"))
        print(f"EPIC\t{eid}\t{open_count}/{len(mine)}\t{' '.join(snap.epics[eid].title.split()) or '-'}")


CONFIG_COMMAND_KEYS = layout.COMMAND_SETTABLE_KEYS


def config_rows(toplevel: str, config: layout.Config) -> list[tuple[str, str | list[str], str]]:
    """解けた設定の `(キー, 値, config|default)`。値は文字列で、`steps`・`review_code_globs` だけ文字列の配列。"""
    rows: list[tuple[str, str | list[str], str]] = []
    for key in layout.CONFIG_KEYS:
        value = getattr(config, key)
        if key == layout.STEPS_KEY:
            value = tw_config.script_steps(toplevel, config)
        elif key == layout.REVIEW_CODE_GLOBS_KEY:
            value = list(value)
        elif key == "base_branch" and value is None:
            try:
                value = gitinfo.base_branch(toplevel)
            except gitinfo.NoBaseBranch:
                value = None
        elif key == "backup" and value is None:
            value = beads.backup_dir(toplevel)
        elif key in ("loop_max_ships", "lanes"):
            value = str(value)
        if value is None:
            value = layout.NO_COMMAND if key in CONFIG_COMMAND_KEYS else "-"
        rows.append((key, value, "config" if key in config.written else "default"))
    return rows


def cmd_config(toplevel: str, as_json: bool = False) -> None:
    """解けた設定を `<キー>\\t<値>\\t<config|default>`（`as_json` なら 1行の JSON）で出し、登録簿があれば `REPO` の行（`repos` の欄）を続ける（読むだけ）。"""
    config = layout.read_config(toplevel)
    if config.source is None:
        print(f"MISSING\t{layout.CONFIG_PATH}")
        raise SystemExit(6)
    rows = config_rows(toplevel, config)
    if as_json:
        keys = [{"key": key, "value": value, "source": source} for key, value, source in rows]
        out: dict = {"config": config.source, "keys": keys}
        if config.repos:
            out["repos"] = [
                {"name": r.name, "base_branch": r.base_branch, "land": r.land, "verify": r.verify} for r in config.repos
            ]
        print(json.dumps(out, ensure_ascii=False))
        return
    print(f"CONFIG\t{config.source}")
    for key, value, source in rows:
        text = layout.steps_text(value) if isinstance(value, list) else value
        print(f"{key}\t{text}\t{source}")
    for r in config.repos:
        print(f"REPO\t{r.name}\t{r.base_branch or '-'}\t{r.land or layout.LAND_FF}\t{r.verify or '-'}")


def cmd_show(toplevel: str, task_id: str) -> None:
    """タスク1件を front matter と本文の形で出す（読むだけ）。"""
    bd_id = tw_base.bd_task_id(task_id)
    issue = beads.show(toplevel, bd_id)
    if issue is None:
        print(f"NOT_READY\t{beads.to_task_id(bd_id)}\t存在しない")
        raise SystemExit(4)
    task, err = beads.to_task(issue)
    if err is not None:
        print(f"INVALID\t{err}")
        raise SystemExit(3)
    if task is None:
        task = taskfile.Task(beads.to_task_id(bd_id), issue.title or "-", "todo", "-", "-", (), "")
    no_comments = issue.raw.get("comment_count") == 0
    result = None if no_comments else beads.last_result(beads.comments(toplevel, bd_id))
    sys.stdout.write(beads.render_task(task, issue, result))


# `MANY` のあとに出す候補の数（next-task が `AskUserQuestion` で見せる上限）。
FIND_CANDIDATES = 4


def cmd_find(
    toplevel: str, words: list[str], kind: str | None, repo: str | None = None, epic: str | None = None
) -> None:
    """`READY` を語・種類・作業先・エピックで絞り、`FOUND`・`MANY`・`NONE` で返す（読むだけ。WORKFLOW.md「kind（種類）」）。"""
    folded = [w for w in (_fold(w) for w in words) if w]
    if not folded and kind is None and repo is None and epic is None:
        print("usage: 語・--kind・--repo・--epic のどれかを渡す", file=sys.stderr)
        raise SystemExit(2)
    if epic is not None:
        epic = beads.to_task_id(tw_base.bd_task_id(epic))
    snap = tw_base.beads_snapshot(toplevel)
    if epic is not None and epic not in snap.epics:
        print(f"usage: {epic} はエピックでない", file=sys.stderr)
        raise SystemExit(2)
    ready = [
        tid
        for tid in sorted(snap.tasks, key=lambda tid: (priority_rank(snap.tasks[tid]), beads.sort_key(tid)))
        if snap.tasks[tid].status == "todo" and tw_base.readiness(snap.tasks[tid], snap.tasks, snap.claims) == "READY"
    ]
    hits = [tid for tid in ready if _find_hit(snap.tasks[tid], snap.issues[tid], folded, kind, repo, epic)]
    if not hits:
        print(f"NONE\t{len(ready)}")
        return
    rows = [f"{tid}\t{snap.tasks[tid].loopable}\t{snap.tasks[tid].summary}" for tid in hits]
    if len(hits) == 1:
        print(f"FOUND\t{rows[0]}")
        return
    print(f"MANY\t{len(hits)}")
    for row in rows[:FIND_CANDIDATES]:
        print(f"CANDIDATE\t{row}")
    if len(hits) > FIND_CANDIDATES:
        print(f"MORE\t{len(hits) - FIND_CANDIDATES}")


def _fold(s: str) -> str:
    return unicodedata.normalize("NFKC", s).casefold().strip()


def _find_hit(
    task: taskfile.Task, issue: beads.Issue, words: list[str], kind: str | None, repo: str | None, epic: str | None
) -> bool:
    """語は summary と `### 名指すファイル` のどれかに含まれれば当たり（語どうしは OR）。

    種類を渡したら、種類の違うタスクは外す。種類の無いタスクは語だけで決め、語が無ければ当たらない。
    作業先・エピックを渡したら、metadata `work_repo`・属するエピックが違うタスクは外し、語も種類も無ければそれだけで当たる。
    """
    if repo is not None and beads.attribute_values(issue, beads.WORK_REPO_KEY) != [repo]:
        return False
    if epic is not None and task.epic != epic:
        return False
    own = beads.kind_of(issue)
    if kind is not None and own is not None and own != kind:
        return False
    if not words:
        return kind is None or own == kind
    body = beads.issue_body(issue)
    paths, _ = taskfile.plan_files(body)
    targets = [_fold(task.summary), *(_fold(p) for p in paths)]
    return any(w in t for w in words for t in targets)


def _print_status_table(
    tasks: dict[str, taskfile.Task],
    invalid: dict[str, str],
    claims: set[str],
    show_all: bool,
    marker_of: Callable[[str], str],
    stale_entries: list[str],
    extra_rows: list[list[str]],
    sort_key: Callable[[str], object],
    hidden: set[str],
    repo_of: Callable[[str], str],
    unlockable: list[str],
) -> None:
    """`status` の行と `---` 以降の集計（`unlockable` の行まで）。

    行の末尾の2列は `repo_of` が返す作業先と属するエピック（無ければ `-`）。

    `extra_rows` は階級順・番号順の行のあとに足す行（振り分け前の課題）。集計には数えない。
    `hidden`（候補）は行にも集計にも出さないが、依存の解決には `tasks` のまま数える。
    """
    shown = {tid: t for tid, t in tasks.items() if tid not in hidden}
    for tid in sorted(shown, key=lambda tid: (priority_rank(shown[tid]), sort_key(tid))):
        t = tasks[tid]
        if not show_all and t.status in ("done", "dropped"):
            continue
        ready = tw_base.readiness(t, tasks, claims)
        print(
            "\t".join(
                [
                    tid,
                    t.status,
                    t.difficulty,
                    t.loopable,
                    ",".join(t.dependencies) or "-",
                    ready,
                    marker_of(tid),
                    t.summary,
                    repo_of(tid),
                    t.epic or "-",
                ]
            )
        )

    for row in extra_rows:
        print("\t".join(row))

    print("---")
    counts = {s: sum(1 for t in shown.values() if t.status == s) for s in taskfile.STATUS_VALUES}
    counts["claimed"] = len(claims)
    print("counts\t" + "\t".join(f"{k}={v}" for k, v in counts.items()))

    ready_count = sum(
        1 for tid, t in tasks.items() if t.status == "todo" and tw_base.readiness(t, tasks, claims) == "READY"
    )
    print(f"ready\t{ready_count}")

    todo_loopable_n = sum(1 for t in tasks.values() if t.status == "todo" and t.loopable == "N")
    print(f"todo_loopable\tN={todo_loopable_n}")

    long_ids = [
        tid
        for tid in sorted(shown, key=sort_key)
        if shown[tid].status in ("todo", "hold", "draft") and display_width(shown[tid].summary) > LONG_SUMMARY_WIDTH
    ]
    print(f"long_summary\t{len(long_ids)}\t" + (",".join(long_ids) or "-"))

    print(f"stale\t{len(stale_entries)}\t" + (",".join(stale_entries) if stale_entries else "-"))

    print(f"invalid\t{len(invalid)}\t" + (",".join(sorted(invalid)) if invalid else "-"))

    print(f"unlockable\t{len(unlockable)}\t" + (",".join(unlockable) or "-"))


def _print_retrospect_due(toplevel: str) -> None:
    found = cross_review.due(toplevel)
    if found is not None:
        last, elapsed = found
        print(f"retrospect_due\t{last}\t{elapsed}d")


def _classify_claim(toplevel: str, issue: beads.Issue, worktree_names: set[str], base: str) -> tuple[str, str]:
    """着手の登録の判定（WORKFLOW.md「status と着手の登録」の取り残しの表）。"""
    owner = issue.assignee
    if owner is None:
        return "STALE:no-owner", ""
    shown = beads.to_task_id(issue.bd_id)
    if beads.ship_mark(issue) is not None and (
        _shipped_by_record(toplevel, issue, base) or _task_commit_on_base(toplevel, shown, base, issue.started_at)
    ):
        return "STALE:shipped", owner
    if owner not in worktree_names:
        return "STALE:gone", owner
    age = tw_base.age_seconds(issue.started_at)
    return "CLAIMED", f"{owner} {tw_base.format_elapsed(age) if age is not None else '?'}"


def _shipped_by_record(toplevel: str, issue: beads.Issue, base: str) -> bool:
    """`tw ship` が metadata に書いた範囲の先端が、主ブランチに入っているか。使えない記録は偽（件名照合へ戻る）。"""
    return beads.shipped_range_on_base(issue, base, toplevel) is not None


def _task_commit_on_base(toplevel: str, task_id: str, base: str, since: str | None) -> bool:
    """主ブランチに、着手より後の `T-xxx:`（`T-xxx, …` を含む）の件名のコミットがあるか。"""
    args = ["log", base, "-E", f"--grep=^{task_id}[:,]", "--format=%H", "-1"]
    age = tw_base.age_seconds(since)
    if age is not None:
        # コミットの時刻は秒で丸まるので、着手と同じ秒のコミットを落とさないよう1秒さかのぼる。
        args.insert(2, f"--since={int(age) + 1} seconds ago")
    r = tw_base.run_git(toplevel, args)
    return r.returncode == 0 and r.stdout.strip() != ""
