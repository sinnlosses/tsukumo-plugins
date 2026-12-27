"""`tw edit`・`plan-check`（本文と依存を書き換え、`## やること` を作業より先に書いたかを出す）。"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Collection, Mapping
from typing import NoReturn

import beads
import doc_budget
import layout
import repos
import stamps
import taskfile
import tracker
import tw_base
import tw_config
import tw_plan


def cmd_edit(toplevel: str, args: argparse.Namespace) -> None:
    """本文・summary・difficulty・loopable・todo↔hold・依存・種類・エピックを書き換える。"""
    bd_id = tw_base.bd_task_id(args.task_id)
    shown = beads.to_task_id(bd_id)
    sections: list[str] = args.section or []
    body_files: list[str] = args.body_file or []
    _check_body_args(sections, body_files)
    if args.unlock_after is None and not any([body_files,args.summary, args.difficulty, args.loopable, args.importance, args.urgency, args.status, args.add_deps, args.remove_deps, args.kind, args.epic]):
        print("usage: 直すもの（--body-file・--summary・--difficulty・--loopable・--importance・--urgency・--status・--add-deps・--remove-deps・--kind・--epic・--unlock-after）が無い", file=sys.stderr)
        raise SystemExit(2)
    add = _parse_dep_list(args.add_deps, layout.ANY_ID_PATTERN, "--add-deps", "T-999・GH-5・PROJ-123")
    remove = _parse_dep_list(args.remove_deps, layout.ANY_ID_PATTERN, "--remove-deps", "T-999・GH-5・PROJ-123")
    trk = tracker.session(toplevel)
    issue = beads.show(toplevel, bd_id)
    if issue is None:
        print(f"NOT_READY\t{shown}\t存在しない")
        raise SystemExit(4)
    if (
        args.loopable == "N"
        and beads.attribute_values(issue, beads.LOOPABLE_KEY) == ["Y"]
        and issue.status == "in_progress"
        and issue.assignee == tw_base.actor(toplevel)
    ):
        print(
            f"usage: 着手中の loopable: Y を N に直さない。書き換えない。"
            f"判断待ちで外すなら tw hold {shown} --reason-file - --unlock-file <解除の条件を書いたファイル> に論点と解除の条件を渡す",
            file=sys.stderr,
        )
        raise SystemExit(2)
    if args.unlock_after is not None:
        _check_unlock_after(issue, shown, args.unlock_after, args.status)
    epic_edges = _epic_edges(toplevel, issue, shown, args.epic) if args.epic is not None else []
    dep_edges: list[list[str]] = []
    if add or remove:
        snap = tw_base.beads_snapshot(toplevel)
        epics = [d for d in add if d in snap.epics]
        if epics:
            print(f"usage: --add-deps の {','.join(epics)} はエピック（エピックへは --epic で付ける）。書き換えない", file=sys.stderr)
            raise SystemExit(2)
        graph = {k: tuple(beads.to_task_id(d) for d in i.dependencies) for k, i in snap.issues.items()}
        current = tuple(beads.to_task_id(d) for d in issue.dependencies)
        wanted = _apply_dep_edit(shown, current, add, remove, set(snap.issues), graph)
        dep_edges = [["dep", "remove", bd_id, beads.to_bd_id(d)] for d in current if d not in wanted]
        dep_edges += [["dep", "add", bd_id, beads.to_bd_id(d)] for d in wanted if d not in current]
    cmd = ["update", bd_id]
    stdin = None
    state = None
    current = beads.issue_body(issue)
    body = current
    filled: tuple[int, ...] = ()
    difficulties = beads.attribute_values(issue, beads.DIFFICULTY_KEY)
    old_difficulty = difficulties[0] if difficulties else "?"
    difficulty = args.difficulty or old_difficulty
    if args.difficulty and not body_files:
        error = taskfile.validate_edited_body(
            current, current, draft=beads.is_draft(issue), old_difficulty=old_difficulty, difficulty=difficulty
        )
        if error is not None:
            print(f"usage: {error}", file=sys.stderr)
            raise SystemExit(2)
    if body_files:
        for name, path in zip(sections or [None], body_files):
            given = tw_base.read_body(path)
            if not given.strip():
                print("usage: --body-file の中身が空（空白だけ）。書き換えない", file=sys.stderr)
                raise SystemExit(2)
            body = given if name is None else _section_body(name, body, given)
        error = taskfile.validate_edited_body(
            current, body, draft=beads.is_draft(issue), old_difficulty=old_difficulty, difficulty=difficulty
        )
        if error is not None:
            print(f"usage: {error}", file=sys.stderr)
            raise SystemExit(2)
        if any(taskfile.section_changed(current, body, h) for h in (taskfile.PLAN_HEADING, taskfile.ACCEPTANCE_HEADING)):
            body, filled = taskfile.fill_uncovered(body)
        _refuse_frame_change(shown, taskfile.changed_frame_sections(current, body), args.change_frame)
        if taskfile.plan_changed(current, body):
            tw_plan.refuse_unregistered_work_repo(toplevel, body)
        parts = beads.split_body(body)
        cmd += beads.body_update_args(parts)
        stdin = parts.description
        metadata = issue.raw.get("metadata")
        metadata = metadata if isinstance(metadata, dict) else {}
        if taskfile.plan_changed(current, body):
            work_repo = repos.work_repo_mark(toplevel, body)
            if work_repo is not None:
                cmd += ["--set-metadata", f"{beads.WORK_REPO_KEY}={work_repo}"]
            elif metadata.get(beads.WORK_REPO_KEY):
                cmd += ["--unset-metadata", beads.WORK_REPO_KEY]
        if (
            issue.status == "in_progress"
            and issue.assignee == tw_base.actor(toplevel)
            and taskfile.has_plan(body)
            and taskfile.plan_changed(current, body)
            and not metadata.get(beads.PLAN_KEY)
        ):
            state = tw_plan.plan_state(toplevel, metadata.get(beads.CLAIM_HEAD_KEY), body_files)
            _refuse_plan_after_work(shown, state, args.after_work)
            cmd += ["--set-metadata", f"{beads.PLAN_KEY}={state}"]
            rewritten_base = tw_plan.rewritten_plan_base(toplevel, body)
            if rewritten_base is not None:
                cmd += ["--set-metadata", f"{beads.PLAN_BASE_KEY}={rewritten_base}"]
    if args.summary:
        if "\n" in args.summary or not args.summary.strip():
            print("usage: --summary は改行を含まない1行にする", file=sys.stderr)
            raise SystemExit(2)
        cmd += ["--title", args.summary.strip()]
    for value, key in (
        (args.difficulty, beads.DIFFICULTY_KEY),
        (args.loopable, beads.LOOPABLE_KEY),
        (args.importance, beads.IMPORTANCE_KEY),
        (args.urgency, beads.URGENCY_KEY),
    ):
        if value:
            cmd += ["--set-metadata", f"{key}={value}"]
    if args.kind:
        cmd += beads.kind_label_args(issue, args.kind)
    if args.unlock_after == taskfile.UNLOCK_CLEAR:
        if beads.attribute_values(issue, beads.UNLOCK_AFTER_KEY):
            cmd += ["--unset-metadata", beads.UNLOCK_AFTER_KEY]
    elif args.unlock_after is not None:
        cmd += ["--set-metadata", f"{beads.UNLOCK_AFTER_KEY}={args.unlock_after}"]
    if args.status:
        if issue.status not in ("open", *beads.HOLD_STATUSES):
            print(f"NOT_READY\t{shown}\t{issue.status}（todo↔hold は着手前だけ）")
            raise SystemExit(4)
        if args.status == "hold" and not beads.is_draft(issue):
            error = taskfile.unlock_refusal(body)
            if error is not None:
                print(f"usage: {error}。書き換えない", file=sys.stderr)
                raise SystemExit(2)
        cmd += ["--status", "open" if args.status == "todo" else beads.HOLD_STATUS]
        if args.status == "todo" and beads.attribute_values(issue, beads.UNLOCK_AFTER_KEY):
            cmd += ["--unset-metadata", beads.UNLOCK_AFTER_KEY]
        if beads.is_draft(issue):
            cmd += _draft_promotion_args(toplevel, shown, body, args.status, difficulty)
    if len(cmd) > 2:
        r = beads.run(toplevel, cmd, tw_base.actor(toplevel), stdin)
        if r.returncode != 0:
            raise beads.BeadsError(f"bd update が失敗: {(r.stderr or r.stdout).strip()}")
    for edge in dep_edges + epic_edges:
        r = beads.run(toplevel, edge, tw_base.actor(toplevel))
        if r.returncode != 0:
            raise beads.BeadsError(f"bd {' '.join(edge[:2])} が失敗: {(r.stderr or r.stdout).strip()}")
    if (
        body_files
        and issue.status == "in_progress"
        and issue.assignee == tw_base.actor(toplevel)
        and taskfile.plan_changed(current, body)
        and repos.work_repo_mark(toplevel, body) is not None
    ):
        stamps.write_work_repo_mark(shown, cwd=toplevel)
    print(f"EDITED\t{shown}")
    if body_files and any(
        taskfile.section_changed(current, body, heading) for heading in (taskfile.PLAN_HEADING, taskfile.ACCEPTANCE_HEADING)
    ):
        tw_plan.warn_report_names(body)
        tw_plan.warn_id_in_docs(shown, body)
    tw_plan.warn_plan_uncovered(shown, filled)
    plan_edited = bool(body_files) and taskfile.section_changed(current, body, taskfile.PLAN_HEADING)
    if plan_edited or args.loopable:
        loopable_values = beads.attribute_values(issue, beads.LOOPABLE_KEY)
        tw_plan.warn_main_only_tools(shown, body, args.loopable or (loopable_values[0] if loopable_values else "N"))
        tw_plan.warn_red_steps(shown, body)
    if state == tw_plan.PLAN_AFTER_WORK:
        print(f"PLAN_AFTER_WORK\t{shown}\t作業の後に書いた")
    tw_base.print_lines(trk.after([bd_id]))
    # 親子の辺が変わらない打ち直しも送る（届かなかった分の送り直し）。
    if args.epic is not None:
        tw_base.print_lines(trk.push_epic_link(bd_id))


def own_plan(toplevel: str, task_id: str) -> tuple[str, beads.Issue, str, str | None, str | None, tuple[list[str], str] | None]:
    """自分が着手を登録したタスクの `(表示ID, 課題, 計画の本文, 印, 記録した SHA, 変わったファイルと古い理由)`。持ち主でなければ `NOT_OWNER`（終了コード4）。"""
    bd_id = tw_base.bd_task_id(task_id)
    shown = beads.to_task_id(bd_id)
    issue = beads.listed(toplevel, bd_id) if tw_base.owns(toplevel, shown) else None
    if issue is None or issue.status != "in_progress" or issue.assignee != tw_base.actor(toplevel):
        print(f"NOT_OWNER\t{shown}")
        raise SystemExit(4)
    metadata = issue.raw.get("metadata")
    metadata = metadata if isinstance(metadata, dict) else {}
    plan_body = (
        f"{taskfile.PLAN_HEADING}\n{issue.raw.get('notes') or ''}\n\n"
        f"{taskfile.ACCEPTANCE_HEADING}\n{issue.raw.get('acceptance_criteria') or ''}\n"
    )
    plan_base = metadata.get(beads.PLAN_BASE_KEY) or None
    drift = tw_plan.registered_plan_drift(toplevel, plan_base, metadata.get(beads.PLAN_TIP_KEY) or None, plan_body)
    return shown, issue, plan_body, metadata.get(beads.PLAN_KEY) or None, plan_base, drift


def cmd_plan_check(toplevel: str, task_id: str) -> None:
    shown, _issue, plan_body, mark, plan_base, drift = own_plan(toplevel, task_id)
    _print_plan_check(toplevel, shown, plan_body, mark, plan_base, drift)


def cmd_plan_lanes(toplevel: str, raw: str) -> None:
    """レーンの組を並列の群1つにした `work_plan` の引数を `PHASES\\t<ID,ID>\\t<JSON 1行>` で出す。2つ未満・重複・Beads に無い ID は何も出さず終了コード2。"""
    bd_ids = [tw_base.bd_task_id(x.strip()) for x in raw.split(",")]
    ids = [beads.to_task_id(b) for b in bd_ids]
    if len(ids) < 2 or len(set(ids)) != len(ids):
        print(f"usage: --lanes は重複しない2つ以上のタスク ID のコンマ区切り: {raw}", file=sys.stderr)
        raise SystemExit(2)
    by_bd_id = {i.bd_id: i for i in beads.list_issues(toplevel)}
    group = []
    for shown, bd_id in zip(ids, bd_ids, strict=True):
        issue = by_bd_id.get(bd_id)
        if issue is None:
            print(f"usage: {shown} は Beads に無い", file=sys.stderr)
            raise SystemExit(2)
        group.append({"id": shown, "name": issue.title})
    result = {"phases": [group], "current": 0, "finishedInGroup": []}
    print(f"PHASES\t{','.join(ids)}\t{json.dumps(result, ensure_ascii=False, separators=(',', ':'))}")


def cmd_plan_phases(
    toplevel: str, task_id: str, through: str | None, also: str | None, skipped: str | None = None
) -> None:
    """`work_plan` の引数を `PHASES\\tT-xxx\\t<JSON 1行>` で出す。指定が並びに合わなければ `NO_PHASE`（終了コード2）。"""
    shown, issue, plan_body, mark, _base, _stale = own_plan(toplevel, task_id)
    specs, steps_error = taskfile.plan_step_specs(plan_body) if taskfile.has_plan(plan_body) else ((), None)
    if specs and steps_error is None and mark == tw_plan.PLAN_REGISTERED:
        plan_state = taskfile.PLAN_REGISTERED_STATE
    elif specs and steps_error is None and mark in (tw_plan.PLAN_FIRST, tw_plan.PLAN_AFTER_WORK):
        plan_state = taskfile.PLAN_WRITTEN_STATE
    else:
        plan_state = taskfile.PLAN_MISSING_STATE
    config = layout.read_config(toplevel)
    if beads.attribute_values(issue, beads.LOOPABLE_KEY) == ["N"]:
        flow = taskfile.FLOW_MAIN
    else:
        flow = taskfile.FLOW_DELEGATE
    also_numbers: tuple[int, ...] = ()
    if also:
        if not all(x.strip().isdigit() for x in also.split(",")):
            print(f"NO_PHASE\t{shown}\t--also はフェーズの番号のコンマ区切り: {also}")
            raise SystemExit(2)
        also_numbers = tuple(int(x) for x in also.split(","))
    candidates = tw_config.step_candidates(toplevel)
    steps = (*tw_config.script_steps(toplevel, config, candidates), taskfile.STEP_SHIP)
    titles = {c.value: c.title for c in candidates}
    skipped_names = tuple(x.strip() for x in skipped.split(",") if x.strip()) if skipped else ()
    difficulty = next(iter(beads.attribute_values(issue, beads.DIFFICULTY_KEY)), None)
    result, error = taskfile.work_plan_phases(
        specs,
        flow,
        plan_state,
        through,
        also_numbers,
        steps,
        skipped_names,
        widen_range=True,
        titles=titles,
        task_flow=layout.resolve_task_flow(config.flow, difficulty),
    )
    if result is None:
        print(f"NO_PHASE\t{shown}\t{error}")
        raise SystemExit(2)
    print(f"PHASES\t{shown}\t{json.dumps(result, ensure_ascii=False, separators=(',', ':'))}")


def _draft_promotion_args(toplevel: str, shown: str, body: str, status: str, difficulty: str) -> list[str]:
    """ドラフトを `todo`・`hold` へ進める `bd update` の引数。本文が `tw new`（`hold` なら `--hold`）の検査を通らなければ
    何も書かずに `NOT_READY\\t<ID>\\tDRAFT\\t<理由>`（終了コード4）。"""
    error = taskfile.validate_new_body(body, hold=status == "hold", difficulty=difficulty)
    if error is not None:
        print(f"NOT_READY\t{shown}\tDRAFT\t{error}")
        raise SystemExit(4)
    viewpoint = taskfile.draft_viewpoint(body) or beads.FROM_DRAFT_UNKNOWN
    args = ["--unset-metadata", beads.DRAFT_KEY, "--set-metadata", f"{beads.FROM_DRAFT_KEY}={viewpoint}"]
    if taskfile.has_plan(body):
        args += ["--set-metadata", f"{beads.PLAN_BASE_KEY}={tw_plan.registered_plan_base(toplevel, body)}"]
    return args


def _check_unlock_after(issue: beads.Issue, shown: str, value: str, status: str | None) -> None:
    """`--unlock-after` を書けるのは、いま `hold` のタスク（ドラフトを除く）だけ。拒むなら何も書かずに終了コード2。"""
    refusal = None
    if issue.status not in beads.HOLD_STATUSES or beads.is_draft(issue):
        refusal = (
            f"--unlock-after は hold のタスクにだけ付ける。{shown} を hold にしながら付けるなら "
            f"tw hold {shown} --reason-file - --unlock-after <日付>"
        )
    elif value != taskfile.UNLOCK_CLEAR and taskfile.parse_unlock_after(value) is None:
        refusal = f"--unlock-after の {value!r} が YYYY-MM-DD の日付でない"
    elif value != taskfile.UNLOCK_CLEAR and status == "todo":
        refusal = "--status todo は unlock_after を外すので、日付の --unlock-after と同時に指定しない"
    if refusal is not None:
        print(f"usage: {refusal}。書き換えない", file=sys.stderr)
        raise SystemExit(2)


def _epic_edges(toplevel: str, issue: beads.Issue, shown: str, epic: str) -> list[list[str]]:
    """`--epic <ID>|-` を、親子の辺を指定の1つ（`-` なら無し）に収める `bd dep` の引数にする。拒むなら何も書かずに終了コード2。"""
    refusal = None
    wanted = None
    if beads.is_epic(issue):
        refusal = f"{shown} はエピック。--epic はタスクに付ける"
    elif epic != "-":
        refusal = tw_base.epic_refusal(toplevel, epic, shown)
        wanted = beads.to_bd_id(epic)
        if refusal is None and wanted in issue.dependencies:
            refusal = f"--epic の {beads.to_task_id(wanted)} は {shown} の依存の先（--remove-deps で外してから付ける）"
    if refusal is not None:
        print(f"usage: {refusal}。書き換えない", file=sys.stderr)
        raise SystemExit(2)
    edges = [["dep", "remove", issue.bd_id, p] for p in issue.parents if p != wanted]
    if wanted is not None and wanted not in issue.parents:
        edges.append(["dep", "add", issue.bd_id, wanted, "--type", beads.PARENT_CHILD])
    return edges


def _parse_dep_list(raw: str | None, pattern: re.Pattern[str], flag: str, form: str) -> tuple[str, ...]:
    deps = tuple(d for d in (x.strip() for x in raw.split(",")) if d) if raw else ()
    for d in deps:
        if not pattern.match(d):
            print(f"usage: {flag} の {d!r} が {form} の形式でない", file=sys.stderr)
            raise SystemExit(2)
    return deps


def _apply_dep_edit(
    task_id: str,
    current: tuple[str, ...],
    add: tuple[str, ...],
    remove: tuple[str, ...],
    known: Collection[str],
    graph: Mapping[str, tuple[str, ...]],
) -> tuple[str, ...]:
    """削除してから追加した依存の並び。誤りは何も書かずに終了コード2。"""

    def refuse(message: str) -> NoReturn:
        print(f"usage: {message}", file=sys.stderr)
        raise SystemExit(2)

    both = [d for d in add if d in remove]
    if both:
        refuse(f"--add-deps と --remove-deps に同じ {','.join(both)} がある")
    absent = [d for d in remove if d not in current]
    if absent:
        refuse(f"--remove-deps の {','.join(absent)} は {task_id} の依存にない")
    unknown = [d for d in add if d not in known]
    if unknown:
        refuse(f"--add-deps の {','.join(unknown)} が台帳に無い（解決済みなら足さない）")
    # エッジを足す順に調べる。先に足したエッジも道に入るので、追加どうしで閉じる循環も拾う。
    edges = {**graph, task_id: tuple(d for d in current if d not in remove)}
    for d in add:
        if d in edges[task_id]:
            continue
        cycle = _find_cycle(edges, task_id, d)
        if cycle is not None:
            refuse(f"--add-deps の {d} は循環になる（{'→'.join(cycle)}）")
        edges[task_id] = (*edges[task_id], d)
    return edges[task_id]


def _find_cycle(graph: Mapping[str, tuple[str, ...]], task_id: str, new_dep: str) -> list[str] | None:
    """`task_id` が `new_dep` に依存するエッジを足すと閉じる道（`A→B→A`）。閉じなければ None。自分自身は長さ1の循環。"""
    if new_dep == task_id:
        return [task_id, task_id]
    seen = {new_dep}
    stack = [(new_dep, [task_id, new_dep])]
    while stack:
        node, path = stack.pop()
        for nxt in graph.get(node, ()):
            if nxt == task_id:
                return [*path, task_id]
            if nxt not in seen:
                seen.add(nxt)
                stack.append((nxt, [*path, nxt]))
    return None


def _check_body_args(sections: list[str], body_files: list[str]) -> None:
    """`--section`・`--body-file` の並びの誤りは何も書かずに終了コード2。"""
    message = None
    if sections and not body_files:
        message = "--section は --body-file と一緒に使う"
    elif sections and len(sections) != len(body_files):
        message = "--section と --body-file は同じ数だけ、同じ順に並べる"
    elif not sections and len(body_files) > 1:
        message = "--body-file を並べるときは、それぞれに --section を付ける"
    elif body_files.count("-") > 1:
        message = "標準入力（--body-file -）は1回しか読めない"
    elif len({taskfile.section_heading(s) or s for s in sections}) != len(sections):
        message = "同じ節を2回指している"
    if message is not None:
        print(f"usage: {message}", file=sys.stderr)
        raise SystemExit(2)


def _section_body(section: str, current: str, given: str) -> str:
    """`current` の `section` の節だけを `given` にした本文。"""
    heading = taskfile.section_heading(section)
    if heading is None:
        headings = (*taskfile.SECTION_HEADINGS, taskfile.INTERVENTION_HEADING)
        print(f"usage: --section {section!r} は枠の見出しでない: " + "、".join(headings), file=sys.stderr)
        raise SystemExit(2)
    error = taskfile.check_section_content(given)
    replaced = taskfile.put_section(current, heading, given) if error is None else None
    if error is not None or replaced is None:
        print(f"usage: {error or f'いまの本文に {heading} が無い'}", file=sys.stderr)
        raise SystemExit(2)
    return replaced


def _refuse_frame_change(shown: str, changed: list[str], allowed: bool) -> None:
    if changed and not allowed:
        print(
            f"FRAME_CHANGED\t{shown}\t書き込んでいない。{'・'.join(changed)}がいまの本文と違う。"
            f"変えてよいなら --change-frame を付けて打ち直す"
        )
        raise SystemExit(4)


def _refuse_plan_after_work(shown: str, state: str, after_work: bool) -> None:
    if state == tw_plan.PLAN_AFTER_WORK and not after_work:
        print(
            f"WORK_BEFORE_PLAN\t{shown}\t書き込んでいない。作業が始まっている。"
            f"作業の後と承知で書くなら --after-work を付けて打ち直す"
        )
        raise SystemExit(4)


def _budget_root(toplevel: str, body: str) -> str | None:
    """大きさの残りを測るリポジトリ。名前の作業先のパスが引けなければ `None`（測らない）。"""
    try:
        return repos.work_repo_root(toplevel, body) or toplevel
    except repos.RepoPathMissing:
        return None


def _print_doc_budget(toplevel: str, shown: str, body: str) -> None:
    root = _budget_root(toplevel, body)
    if root is None:
        return
    if not doc_budget.same_repo(root):
        return
    for path in taskfile.plan_files(body)[0]:
        left = doc_budget.remaining(root, path)
        if left is not None:
            print(f"DOC_BUDGET\t{shown}\t{path}\t{left[0]}\t{left[1]}")


SIZE_BUDGET_TIMEOUT_SECONDS = 20


def _print_size_budget(toplevel: str, shown: str, body: str) -> None:
    root = _budget_root(toplevel, body)
    if root is None:
        return
    try:
        command = layout.read_config(root).size_budget
    except (layout.ConfigError, OSError):
        return
    if command is None:
        return
    paths = [p for p in taskfile.plan_files(body)[0] if os.path.isfile(os.path.join(root, p))]
    if not paths:
        return
    try:
        r = subprocess.run(
            ["sh", "-c", f'{command} "$@"', "sh", *paths],
            cwd=root, capture_output=True, text=True, timeout=SIZE_BUDGET_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return
    if r.returncode != 0:
        return
    for line in r.stdout.splitlines():
        columns = line.split("\t")
        if len(columns) == 3:
            print(f"SIZE_BUDGET\t{shown}\t{columns[0]}\t{columns[1]}\t{columns[2]}")


def _print_plan_check(
    toplevel: str,
    shown: str, body: str, mark: str | None, plan_base: str | None, drift: tuple[list[str], str] | None
) -> None:
    """`drift` は登録時の計画が名指すファイルの変わりと、古いとみなす理由（`tw_plan.registered_plan_drift`）。

    フェーズ（`taskfile.plan_steps`）の読めない計画は、印によらず書き直しの経路（`PLAN_NOT_FIRST`・`steps`）へ回す。
    """
    has_plan = taskfile.has_plan(body)
    specs, steps_error = taskfile.plan_step_specs(body) if has_plan else ((), None)
    if has_plan and steps_error is not None:
        print(f"PLAN_NOT_FIRST\t{shown}\tsteps")
        return
    if has_plan and mark == tw_plan.PLAN_FIRST:
        print(f"PLAN_FIRST\t{shown}")
    elif has_plan and mark == tw_plan.PLAN_REGISTERED:
        print(f"PLAN_REGISTERED\t{shown}\t{plan_base or '?'}")
    elif has_plan and mark is None and drift is not None:
        print(f"PLAN_STALE\t{shown}\t{','.join(drift[0]) or '?'}\t{drift[1] or '?'}")
    else:
        print(f"PLAN_NOT_FIRST\t{shown}\t{'missing' if not has_plan else (mark or 'unrecorded')}")
    if not specs:
        return
    tw_plan.warn_red_steps(shown, body)
    uncovered, unknown = taskfile.plan_coverage(body)
    if uncovered or unknown:
        listed = [str(n) for n in uncovered] + [f"{n}?" for n in unknown]
        print(f"PLAN_UNCOVERED\t{shown}\t{','.join(listed)}")
    pairs, serial = taskfile.parallel_steps(specs)
    for a, b in pairs:
        print(f"PARALLEL\t{shown}\t{a},{b}")
    for a, b, shared in serial:
        print(f"SERIAL\t{shown}\t{a},{b}\t{','.join(shared)}")
    _print_doc_budget(toplevel, shown, body)
    _print_size_budget(toplevel, shown, body)
    if not pairs:
        return
    for n, waits in enumerate(taskfile.step_waits(specs), start=1):
        print(f"STEP\t{shown}\t{n}\t{','.join(map(str, waits)) or 'なし'}")
