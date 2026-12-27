"""`tw new`・`adopt`（タスクを登録する）。"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone

import beads
import layout
import repos
import taskfile
import tracker
import tw_base
import tw_plan


@dataclass(frozen=True)
class _Checked:
    """検査を通した1件分の入力。`deps` は `T-9`・`GH-5` の形のID。"""

    summary: str
    deps: tuple[str, ...]
    fixes: tuple[str, ...]
    reverts: tuple[str, ...]
    body: str
    plan_base: str | None
    work_repo: str | None
    filled: tuple[int, ...] = ()
    epic: str | None = None


def _linked_ids(toplevel: str, flag: str, raw: str) -> tuple[str, ...]:
    """`--fixes`・`--reverts` の値を ID の並びにする。形の違う ID・Beads に無い ID は `usage:` の行と終了コード2。"""
    ids = tuple(dict.fromkeys(x.strip().upper() for x in raw.split(",") if x.strip()))
    for i in ids:
        if not layout.ANY_ID_PATTERN.match(i):
            print(f"usage: {flag} の {i!r} が T-999・GH-5・PROJ-123 の形式でない", file=sys.stderr)
            raise SystemExit(2)
    missing = [i for i in ids if beads.show(toplevel, beads.to_bd_id(i)) is None]
    if missing:
        print(f"usage: {flag} の {','.join(missing)} が Beads に無い", file=sys.stderr)
        raise SystemExit(2)
    return ids


def _checked_summary(raw: str) -> str:
    summary = raw.strip()
    if summary == "" or "\n" in raw:
        print("usage: --summary は改行を含まない1行にする", file=sys.stderr)
        raise SystemExit(2)
    return summary


def _check_one(toplevel: str, args: argparse.Namespace) -> _Checked:
    """1件分の引数と本文を検査する（何も書かない）。誤りは `usage:` の行と終了コード2。"""
    summary = _checked_summary(args.summary)
    deps = tuple(d for d in (x.strip() for x in args.deps.split(",")) if d) if args.deps else ()
    for d in deps:
        if not layout.ANY_ID_PATTERN.match(d):
            print(f"usage: --deps の {d!r} が T-999・GH-5・PROJ-123 の形式でない", file=sys.stderr)
            raise SystemExit(2)
    fixes = _linked_ids(toplevel, "--fixes", args.fixes)
    reverts = _linked_ids(toplevel, "--reverts", args.reverts)
    epic = None
    if args.epic is not None:
        refusal = tw_base.epic_refusal(toplevel, args.epic, None)
        if refusal is not None:
            print(f"usage: {refusal}", file=sys.stderr)
            raise SystemExit(2)
        epic = beads.to_task_id(beads.to_bd_id(args.epic))
    if args.draft and args.hold:
        print("usage: --draft は --hold と一緒に使えない", file=sys.stderr)
        raise SystemExit(2)
    if args.intake_request is not None and not (args.draft and args.intake_request.strip()):
        print("usage: --intake-request は --draft と一緒に、空白だけでない文を渡す", file=sys.stderr)
        raise SystemExit(2)
    body = tw_base.read_body(args.body_file)
    error = taskfile.validate_draft_body(body) if args.draft else taskfile.validate_new_body(body, args.hold, args.difficulty)
    if error is None and args.candidate is not None:
        error = _candidate_refusal(args.draft, body, args.candidate)
    if error is not None:
        print(f"usage: {error}", file=sys.stderr)
        raise SystemExit(2)
    body, filled = taskfile.fill_uncovered(body)
    tw_plan.refuse_unregistered_work_repo(toplevel, body)
    plan_base = tw_plan.registered_plan_base(toplevel, body) if taskfile.has_plan(body) and not args.draft else None
    return _Checked(summary, deps, fixes, reverts, body, plan_base, repos.work_repo_mark(toplevel, body), filled, epic)


def _level_metadata(args: argparse.Namespace) -> dict[str, str]:
    """渡された `--importance`・`--urgency` だけ。省けば書かない（読むときは `normal`）。"""
    pairs = ((beads.IMPORTANCE_KEY, args.importance), (beads.URGENCY_KEY, args.urgency))
    return {key: value for key, value in pairs if value}


def _metadata(args: argparse.Namespace, checked: _Checked, candidate: tuple[str, str, str] | None) -> dict[str, str]:
    metadata = {beads.DIFFICULTY_KEY: args.difficulty, beads.LOOPABLE_KEY: args.loopable}
    metadata.update(_level_metadata(args))
    if checked.plan_base is not None:
        metadata[beads.PLAN_BASE_KEY] = checked.plan_base
    if checked.work_repo is not None:
        metadata[beads.WORK_REPO_KEY] = checked.work_repo
    if args.draft:
        metadata[beads.DRAFT_KEY] = beads.DRAFT_ON
    if args.intake_request is not None:
        metadata[beads.INTAKE_REQUEST_KEY] = args.intake_request
    if candidate is not None:
        metadata[beads.CANDIDATE_SIGNAL_KEY] = candidate[1]
        metadata[beads.CANDIDATE_PLACE_KEY] = candidate[2]
    if checked.fixes:
        metadata[beads.FIXES_KEY] = ",".join(checked.fixes)
    if checked.reverts:
        metadata[beads.REVERTS_KEY] = ",".join(checked.reverts)
    return metadata


def _create_cmd(
    args: argparse.Namespace,
    checked: _Checked,
    parts: beads.BodyParts,
    metadata: dict[str, str],
    candidate: tuple[str, str, str] | None,
    bd_id: str,
    dep_bd_ids: list[str],
) -> list[str]:
    cmd = ["create", "--id", bd_id, "--title", checked.summary, "--body-file", "-", "--metadata", json.dumps(metadata), "--silent"]
    if args.kind:
        cmd += ["-l",f"{beads.KIND_LABEL}{args.kind}"]
    if candidate is not None:
        cmd += ["-l", beads.CANDIDATE_LABEL]
    if parts.acceptance:
        cmd += ["--acceptance", parts.acceptance]
    if parts.notes:
        cmd += ["--notes", parts.notes]
    if args.hold or args.draft:
        cmd += ["-s", beads.HOLD_STATUS]
    deps = dep_bd_ids + ([f"{beads.PARENT_CHILD}:{beads.to_bd_id(checked.epic)}"] if checked.epic else [])
    if deps:
        cmd += ["--deps", ",".join(deps)]
    return cmd


def _record_fixes(toplevel: str, checked: _Checked, bd_id: str) -> None:
    if checked.fixes:
        tw_base.record(toplevel, "new", beads.to_task_id(bd_id), fixes=",".join(checked.fixes))


def _provisional_id(actor: str) -> str:
    # 番号は Issue を立てるまで決まらないので、仮の ID で作ってから `gh-<Issue 番号>` へ付け替える。
    return f"{beads.PROVISIONAL_PREFIX}{re.sub(r'[^0-9a-z]+', '-', actor.lower()).strip('-')}-{time.time_ns()}"


def cmd_new(toplevel: str, args: argparse.Namespace) -> None:
    checked = _check_one(toplevel, args)
    deps, body = checked.deps, checked.body

    trk = tracker.session(toplevel)
    snap = None
    if not trk.numbered_by_github or len(deps) > SHOW_DEPS_LIMIT:
        snap = tw_base.beads_snapshot(toplevel)
        found = {d: snap.issues.get(d) for d in deps}
    else:
        found = {d: beads.show(toplevel, beads.to_bd_id(d)) for d in deps}
    missing = [d for d, issue in found.items() if issue is None]
    if missing:
        print(f"usage: --deps の {','.join(missing)} が Beads に無い（解決済みなら外す）", file=sys.stderr)
        raise SystemExit(2)
    _refuse_epic_deps("--deps", [d for d, issue in found.items() if issue is not None and beads.is_epic(issue)])

    parts = beads.split_body(body)
    actor = tw_base.actor(toplevel)
    candidate = None
    if args.candidate is not None:
        signal, place = args.candidate[0].strip(), beads.candidate_place(args.candidate[1])
        candidate = (taskfile.draft_viewpoint(body) or "", signal, place)
        recurred = beads.recurred_candidate(beads.list_issues(toplevel), candidate, datetime.now(timezone.utc))
        if recurred is not None:
            _promote(toplevel, trk, recurred, actor, parts.description, candidate)
            return
    metadata = _metadata(args, checked, candidate)
    dep_bd_ids = [beads.to_bd_id(d) for d in deps]

    def create_cmd(bd_id: str) -> list[str]:
        return _create_cmd(args, checked, parts, metadata, candidate, bd_id, dep_bd_ids)

    if trk.numbered_by_github:
        provisional = _provisional_id(actor)
        beads.run_ok(toplevel, create_cmd(provisional), actor, parts.description)
        bd_id, lines = trk.register(provisional)
        _record_fixes(toplevel, checked, bd_id)
        print(f"CREATED\t{beads.to_task_id(bd_id)}\tbeads:{bd_id}")
        tw_plan.warn_report_names(body)
        tw_plan.warn_id_in_docs(beads.to_task_id(bd_id), body)
        tw_plan.warn_large_plan(beads.to_task_id(bd_id), body)
        tw_plan.warn_red_steps(beads.to_task_id(bd_id), body)
        tw_plan.warn_plan_uncovered(beads.to_task_id(bd_id), checked.filled)
        tw_plan.warn_main_only_tools(beads.to_task_id(bd_id), body, args.loopable)
        tw_base.print_lines(lines)
        return

    assert snap is not None
    try:
        bd_id, _ = _create_numbered(toplevel, actor, _next_number(toplevel, snap), create_cmd, parts.description)
    except _Locked as e:
        print(f"LOCKED\t{e}")
        raise SystemExit(4)
    _record_fixes(toplevel, checked, bd_id)
    print(f"CREATED\t{beads.to_task_id(bd_id)}\tbeads:{bd_id}")
    tw_plan.warn_report_names(body)
    tw_plan.warn_id_in_docs(beads.to_task_id(bd_id), body)
    tw_plan.warn_large_plan(beads.to_task_id(bd_id), body)
    tw_plan.warn_red_steps(beads.to_task_id(bd_id), body)
    tw_plan.warn_plan_uncovered(beads.to_task_id(bd_id), checked.filled)
    tw_plan.warn_main_only_tools(beads.to_task_id(bd_id), body, args.loopable)
    tw_base.print_lines(trk.push_created([bd_id]))


def cmd_epic_new(toplevel: str, raw_summary: str) -> None:
    """Beads の型 `epic` の課題を作る（本文・`difficulty`・`loopable` を持たず、着手しない）。採番は `new` と同じ。"""
    summary = _checked_summary(raw_summary)
    trk = tracker.session(toplevel)
    actor = tw_base.actor(toplevel)

    def create_cmd(bd_id: str) -> list[str]:
        return ["create", "--id", bd_id, "--type", beads.EPIC_TYPE, "--title", summary, "--silent"]

    if trk.numbered_by_github:
        provisional = _provisional_id(actor)
        beads.run_ok(toplevel, create_cmd(provisional), actor)
        bd_id, lines = trk.register(provisional)
    else:
        try:
            bd_id, _ = _create_numbered(toplevel, actor, _next_number(toplevel, tw_base.beads_snapshot(toplevel)), create_cmd, "")
        except _Locked as e:
            print(f"LOCKED\t{e}")
            raise SystemExit(4)
        lines = trk.push_created([bd_id])
    print(f"CREATED\t{beads.to_task_id(bd_id)}\tbeads:{bd_id}")
    tw_base.print_lines(lines)


class _Locked(Exception):
    pass


def _create_numbered(
    toplevel: str, actor: str, number: int, make_cmd: Callable[[str], list[str]], description: str
) -> tuple[str, int]:
    """番号を取り合う作り方（`bd create --id` は同じ番号を1つしか作らない）。作ったIDと次の番号を返す。"""
    for _ in range(NEW_ATTEMPTS):
        bd_id = beads.format_bd_id(number)
        cmd = make_cmd(bd_id)
        r = beads.run(toplevel, cmd, actor, description)
        if r.returncode == 0:
            beads.write_last_id(toplevel, number)
            return bd_id, number + 1
        if "already exists" not in (r.stderr + r.stdout):
            raise beads.BeadsError(beads.hide_metadata(cmd, f"bd create が失敗: {(r.stderr or r.stdout).strip()}"))
        number += 1
    raise _Locked(f"{NEW_ATTEMPTS}回続けて番号を取られた")


BATCH_FIELDS = {"summary", "difficulty", "loopable", "deps", "body_file", "hold", "kind", "fixes", "epic"}
BATCH_REF = re.compile(r"^@([1-9][0-9]*)$")


def _batch_entries(path: str) -> list[dict]:
    try:
        with open(path, encoding="utf-8") as f:
            entries = json.load(f)
    except (OSError, ValueError) as e:
        print(f"usage: --batch の {path} が読めない: {e}", file=sys.stderr)
        raise SystemExit(2)
    if not isinstance(entries, list) or not entries or not all(isinstance(e, dict) for e in entries):
        print("usage: --batch は要素が1つ以上の、オブジェクトの配列にする", file=sys.stderr)
        raise SystemExit(2)
    return entries


def _batch_refuse(n: int, reason: str) -> None:
    print(f"usage: --batch の{n}件目の{reason}。何も作っていない", file=sys.stderr)
    raise SystemExit(2)


def _batch_args(n: int, entry: dict, base_dir: str) -> tuple[argparse.Namespace, list[int]]:
    """要素 `n`（1始まり）を単件の引数に直す。`deps` の `@k`（前の要素）は外して番号で返す。"""
    unknown = sorted(set(entry) - BATCH_FIELDS)
    if unknown:
        _batch_refuse(n, f"未知の欄 {','.join(unknown)}")
    for key in ("summary", "difficulty", "loopable", "body_file"):
        if not isinstance(entry.get(key), str):
            _batch_refuse(n, f"{key} が文字列でない")
    if entry["difficulty"] not in taskfile.DIFFICULTY_VALUES or entry["loopable"] not in taskfile.LOOPABLE_VALUES:
        _batch_refuse(n, "difficulty か loopable が語彙の外")
    if entry["body_file"] == "-":
        _batch_refuse(n, "body_file に - は使えない（ファイルのパスにする）")
    kind = entry.get("kind")
    if kind is not None and kind not in taskfile.KIND_VALUES:
        _batch_refuse(n, f"kind {kind!r} が語彙の外")
    epic = entry.get("epic")
    if epic is not None and not isinstance(epic, str):
        _batch_refuse(n, "epic が文字列でない")
    if isinstance(epic, str) and BATCH_REF.match(epic.strip()):
        _batch_refuse(n, f"epic の {epic} は既存のエピックの ID だけ（@<n> は受けない）")
    raw_deps, fixes = entry.get("deps", []), entry.get("fixes", [])
    for key, value in (("deps", raw_deps), ("fixes", fixes)):
        if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
            _batch_refuse(n, f"{key} が文字列の配列でない")
    refs: list[int] = []
    external: list[str] = []
    for d in raw_deps:
        m = BATCH_REF.match(d.strip())
        if m is None:
            external.append(d)
        elif int(m.group(1)) >= n:
            _batch_refuse(n, f"deps の {d} が前の要素を指していない")
        else:
            refs.append(int(m.group(1)))
    args = argparse.Namespace(
        summary=entry["summary"], difficulty=entry["difficulty"], loopable=entry["loopable"],
        deps=",".join(external), fixes=",".join(fixes), reverts="", hold=bool(entry.get("hold")), draft=False,
        candidate=None, intake_request=None, kind=kind, importance=None, urgency=None, epic=epic,
        body_file=os.path.join(base_dir, entry["body_file"]),
    )
    return args, refs


def cmd_new_batch(toplevel: str, path: str) -> None:
    """`new --batch <JSON>`: 全件を検査してから順に作り、トラッカーへの反映は最後に1回だけ行う。"""
    entries = _batch_entries(path)
    base_dir = os.path.dirname(os.path.abspath(path))
    prepared: list[tuple[argparse.Namespace, _Checked, list[int]]] = []
    for n, entry in enumerate(entries, 1):
        args, refs = _batch_args(n, entry, base_dir)
        try:
            checked = _check_one(toplevel, args)
        except OSError as e:
            _batch_refuse(n, f"body_file が読めない: {e}")
        except SystemExit:
            print(f"usage: （--batch の{n}件目で止めた。何も作っていない）", file=sys.stderr)
            raise
        prepared.append((args, checked, refs))

    trk = tracker.session(toplevel)
    snap = tw_base.beads_snapshot(toplevel)
    missing = sorted({d for _, c, _ in prepared for d in c.deps if d not in snap.issues})
    if missing:
        print(f"usage: --batch の deps の {','.join(missing)} が Beads に無い（解決済みなら外す）。何も作っていない", file=sys.stderr)
        raise SystemExit(2)
    _refuse_epic_deps("--batch の deps", sorted({d for _, c, _ in prepared for d in c.deps if d in snap.epics}))

    actor = tw_base.actor(toplevel)
    number = None if trk.numbered_by_github else _next_number(toplevel, snap)
    created: list[str] = []
    failure: str | None = None
    for args, checked, refs in prepared:
        parts = beads.split_body(checked.body)
        metadata = _metadata(args, checked, None)
        dep_bd_ids = [beads.to_bd_id(d) for d in checked.deps] + [created[r - 1] for r in refs]

        def make_cmd(bd_id: str) -> list[str]:
            return _create_cmd(args, checked, parts, metadata, None, bd_id, dep_bd_ids)

        try:
            if number is None:
                bd_id = _provisional_id(actor)
                beads.run_ok(toplevel, make_cmd(bd_id), actor, parts.description)
            else:
                bd_id, number = _create_numbered(toplevel, actor, number, make_cmd, parts.description)
        except (beads.BeadsError, _Locked) as e:
            failure = str(e)
            break
        created.append(bd_id)

    lines: list[str] = []
    finals = {b: b for b in created}
    if trk.numbered_by_github:
        finals, lines = trk.register_many(created)
    elif created:
        lines = trk.push_created(created)
    for (entry_args, checked, _refs), bd_id in zip(prepared, created):
        final = finals[bd_id]
        _record_fixes(toplevel, checked, final)
        print(f"CREATED\t{beads.to_task_id(final)}\tbeads:{final}")
        tw_plan.warn_report_names(checked.body)
        tw_plan.warn_id_in_docs(beads.to_task_id(final), checked.body)
        tw_plan.warn_large_plan(beads.to_task_id(final), checked.body)
        tw_plan.warn_red_steps(beads.to_task_id(final), checked.body)
        tw_plan.warn_plan_uncovered(beads.to_task_id(final), checked.filled)
        tw_plan.warn_main_only_tools(beads.to_task_id(final), checked.body, entry_args.loopable)
    tw_base.print_lines(lines)
    if failure is not None:
        for n, (_, checked, _refs) in enumerate(prepared[len(created):], len(created) + 1):
            print(f"NOT_CREATED\t@{n}\t{checked.summary}")
        print(f"usage: --batch の{len(created) + 1}件目を作るのに失敗して止めた: {failure}", file=sys.stderr)
        raise SystemExit(4)


SHOW_DEPS_LIMIT = 3


def _refuse_epic_deps(flag: str, epics: list[str]) -> None:
    """`bd` は同じ組に辺を1本しか持てないので、エピックへの依存（`blocks`）は親子と混ざる。"""
    if epics:
        print(f"usage: {flag} の {','.join(epics)} はエピック（エピックへは --epic で付ける）。何も作っていない", file=sys.stderr)
        raise SystemExit(2)


def _candidate_refusal(draft: bool, body: str, candidate: list[str]) -> str | None:
    """`--candidate <SIGNAL の種類> <場所>` の誤り。黄のドラフトだけが候補になる。"""
    if not draft:
        return "--candidate は --draft と一緒に使う"
    color = taskfile.draft_color(body)
    if color != "黄" or not taskfile.draft_viewpoint(body):
        found = "赤（赤は1件でも承認の列へ登録する。--candidate を外す）" if color == "赤" else "色か観点の無い行"
        return f"--candidate は `- 観点: 黄 <観点>` の行を持つドラフトだけ（{found}）"
    signal, place = candidate[0].strip(), beads.candidate_place(candidate[1])
    if not signal or not place or any(c in s for s in (signal, place) for c in "\t\n"):
        return "--candidate の SIGNAL の種類と場所は、タブ・改行を含まない空でない値"
    return None


def _promote(
    toplevel: str, trk: tracker.Session, issue: beads.Issue, actor: str, description: str, key: tuple[str, str, str]
) -> None:
    """候補の印を外して承認の列（`DRAFT`）へ上げ、2件目の本文を comment に残す。2件目の課題は作らない。"""
    beads.run_ok(toplevel, ["update", issue.bd_id, "--remove-label", beads.CANDIDATE_LABEL], actor)
    beads.run_ok(toplevel, ["comment", issue.bd_id, "--stdin"], actor, f"{RECURRED_HEADING}\n\n{description.strip()}\n")
    print("PROMOTED\t" + "\t".join((beads.to_task_id(issue.bd_id), *key)))
    tw_base.print_lines(trk.after([issue.bd_id]))


RECURRED_HEADING = "## 再発"

# 番号の取り合いに続けて負けたら諦める回数（`bd create --id` は同じ番号を1つしか作らない）。
NEW_ATTEMPTS = 20


def _next_number(toplevel: str, snap: tw_base.BeadsSnapshot) -> int:
    """Beads の番号・`bd kv` の最後の番号・主ブランチの `docs/history/tasks.md` のうち最大の次。"""
    candidates = [0]
    candidates += [n for n in (beads.id_number(i.bd_id) for i in snap.issues.values()) if n is not None]
    last = beads.read_last_id(toplevel)
    if last is not None:
        candidates.append(last)
    candidates += [taskfile.id_number(i) for i in tw_base.history_ids_at_base(toplevel)]
    return max(candidates) + 1


def cmd_adopt(toplevel: str, args: argparse.Namespace) -> None:
    """振り分け前の課題（Jira から取り込んだものなど）に番号・difficulty・loopable を付ける。"""
    old = beads.to_bd_id(args.bd_id)
    body = tw_base.read_body(args.body_file)
    error = taskfile.validate_new_body(body, hold=False, difficulty=args.difficulty)
    if error is not None:
        print(f"usage: {error}", file=sys.stderr)
        raise SystemExit(2)
    body, filled = taskfile.fill_uncovered(body)
    tw_plan.refuse_unregistered_work_repo(toplevel, body)
    plan_base = tw_plan.registered_plan_base(toplevel, body)
    trk = tracker.session(toplevel)
    issue = beads.show(toplevel, old)
    if issue is None:
        print(f"NOT_READY\t{args.bd_id}\t存在しない")
        raise SystemExit(4)
    actor = tw_base.actor(toplevel)
    new_id = old
    key = tracker.jira_key(issue) if trk.tracker.kind == "jira" else None
    if key is not None:
        renamed, lines = tracker.jira_rename(toplevel, [old])
        if key != old and old not in renamed:
            tw_base.print_lines(lines)
            raise SystemExit(3)
        new_id = key
    # github（`issue_prefix` が `gh`）の ID は Issue 番号で振るので、`t` の番号を振らない。
    elif not beads.is_numbered(old) and not trk.numbered_by_github:
        number = _next_number(toplevel, tw_base.beads_snapshot(toplevel))
        for _ in range(NEW_ATTEMPTS):
            new_id = beads.format_bd_id(number)
            r = beads.run(toplevel, ["rename", old, new_id], actor)
            if r.returncode == 0:
                beads.write_last_id(toplevel, number)
                break
            number += 1
        else:
            print(f"LOCKED\t{NEW_ATTEMPTS}回続けて番号を取られた")
            raise SystemExit(4)
    parts = beads.split_body(body)
    cmd = ["update", new_id, *beads.body_update_args(parts)]
    cmd += ["--set-metadata", f"{beads.PLAN_BASE_KEY}={plan_base}"]
    work_repo = repos.work_repo_mark(toplevel, body)
    if work_repo is not None:
        cmd += ["--set-metadata", f"{beads.WORK_REPO_KEY}={work_repo}"]
    cmd += ["--set-metadata", f"{beads.DIFFICULTY_KEY}={args.difficulty}", "--set-metadata", f"{beads.LOOPABLE_KEY}={args.loopable}"]
    for key, value in _level_metadata(args).items():
        cmd += ["--set-metadata", f"{key}={value}"]
    if args.kind:
        cmd += beads.kind_label_args(issue, args.kind)
    if args.summary:
        cmd += ["--title", args.summary.strip()]
    beads.run_ok(toplevel, cmd, actor, parts.description)
    print(f"ADOPTED\t{args.bd_id}\t{beads.to_task_id(new_id)}")
    tw_plan.warn_report_names(body)
    tw_plan.warn_id_in_docs(beads.to_task_id(new_id), body)
    tw_plan.warn_large_plan(beads.to_task_id(new_id), body)
    tw_plan.warn_red_steps(beads.to_task_id(new_id), body)
    tw_plan.warn_plan_uncovered(beads.to_task_id(new_id), filled)
    tw_plan.warn_main_only_tools(beads.to_task_id(new_id), body, args.loopable)
    tw_base.print_lines(trk.after([new_id]))
