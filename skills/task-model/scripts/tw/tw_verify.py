"""`tw verify`・`verify-check`（検証コマンドが通った中身の記録）。"""

from __future__ import annotations

import os
import subprocess
import time

import beads
import fold
import layout
import gitinfo
import stamps
import ship
import taskfile
import tw_base
import tw_plan


VERIFY_TAIL_LINES = 40
VERIFY_INFRA_EXIT_CODES = (2,)
STAGE_LINE_PREFIX = "STAGE\t"
STAGE_VALUES = ("pass", "fail", "unobserved", "blocked")
FAILED_TEST_LINE_PREFIXES = ("test: ", "test:e2e: ")
FAILED_TEST_MAX = 20
FAILED_TEST_NAME_MAX = 200


def read_stages(log_text: str) -> dict[str, str]:
    """検証コマンドの出力の `STAGE\\t<段名>\\t<pass|fail|unobserved|blocked>` の行から、段名と4値を読む。

    形の違う行は読み飛ばす。同じ段名が複数あれば後の行が勝つ。1行も読めなければ空。
    """
    stages: dict[str, str] = {}
    for line in log_text.splitlines():
        if not line.startswith(STAGE_LINE_PREFIX):
            continue
        parts = line.split("\t")
        if len(parts) == 3 and parts[1] and parts[2] in STAGE_VALUES:
            stages[parts[1]] = parts[2]
    return stages


def read_failed_tests(log_text: str) -> dict[str, str]:
    """検証コマンドの出力の行頭 `test: <ファイル> > <題>`・`test:e2e: <ファイル> > <題>` の行から、落ちたテストの名前を読む。

    名前は段名つきの行そのまま（`test:` と `test:e2e:` は別の名前）。この形の行が無ければ
    （テスト名を出さない検証コマンド）空。出力のほかの行は読まない。多すぎる・長すぎるものは切る。
    """
    names: dict[str, str] = {}
    for line in log_text.splitlines():
        prefix = next((p for p in FAILED_TEST_LINE_PREFIXES if line.startswith(p)), None)
        if prefix is None:
            continue
        name = line.strip()[:FAILED_TEST_NAME_MAX]
        if line[len(prefix) :].strip() and len(names) < FAILED_TEST_MAX:
            names[name] = "fail"
    return names


def _stage_fields(log_text: str) -> dict[str, dict[str, str]]:
    stages = read_stages(log_text)
    return {"stages": stages} if stages else {}


def _read_log(log_path: str) -> str:
    with open(log_path, encoding="utf-8", errors="replace") as f:
        return f.read()


def failed_fields(log_path: str) -> dict[str, dict[str, str]]:
    """検証の出力のログから `stages`・`tests` の欄を読む。ログが読めなければ空。"""
    try:
        log_text = _read_log(log_path)
    except OSError:
        return {}
    tests = read_failed_tests(log_text)
    return {**_stage_fields(log_text), **({"tests": tests} if tests else {})}


def cmd_verify(toplevel: str, task_id: str | None = None) -> None:
    if task_id is not None:
        tw_base.require_claimed(toplevel, task_id)
    verify_command = ship.read_stamp_command(toplevel)
    if verify_command is None:
        print("NOTHING\t(検証コマンドが無い)")
        return
    unplanned = _unplanned_work(toplevel) if beads.is_initialized(toplevel) else []
    if unplanned:
        stamps.clear_verify_stamp(cwd=toplevel)
        for shown in unplanned:
            print(
                f"PLAN_MISSING\t{shown}\t検証コマンドを打っていない。"
                f"先に ## やること を書いて tw edit {shown} --after-work --body-file - で渡し、打ち直す"
            )
        raise SystemExit(10)
    base = gitinfo.base_branch(toplevel)
    if fold.can_fold(toplevel, base):
        stamps.clear_verify_stamp(cwd=toplevel)
        gitinfo.require_git_writable(toplevel)
    folded = fold.fold_base(toplevel, base)
    if folded.kind == "CONFLICT":
        stamps.clear_verify_stamp(cwd=toplevel)
        print("CONFLICT\t" + (",".join(folded.conflict_files) or "?"))
        raise SystemExit(7)
    folded_line = ""
    if folded.kind == "FOLDED":
        folded_line = f"FOLDED\t{folded.old_base}..{folded.new_base}"
        print(folded_line)
    log_path = stamps.verify_log_path(cwd=toplevel)
    format_command = layout.read_config(toplevel).format
    started = time.monotonic()
    open(log_path, "w", encoding="utf-8").close()
    if format_command is not None:
        with open(log_path, "a", encoding="utf-8") as log:
            formatted = subprocess.run(["sh", "-c", format_command], cwd=toplevel, stdout=log, stderr=subprocess.STDOUT)
        if formatted.returncode != 0:
            stamps.clear_verify_stamp(cwd=toplevel)
            with open(log_path, encoding="utf-8", errors="replace") as f:
                format_tail = "\n".join(f.read().splitlines()[-VERIFY_TAIL_LINES:])
            tw_base.record_claimed(
                toplevel, "verify", result="FORMAT_FAILED", seconds=round(time.monotonic() - started), cause="real"
            )
            _print_verify_end(folded_line, f"FORMAT_FAILED\t{log_path}", format_tail)
            raise SystemExit(10)
    before = stamps.content_key(verify_command, cwd=toplevel)
    with open(log_path, "a", encoding="utf-8") as log:
        r = subprocess.run(["sh", "-c", verify_command], cwd=toplevel, stdout=log, stderr=subprocess.STDOUT)
    with open(log_path, encoding="utf-8", errors="replace") as f:
        tail = "\n".join(f.read().splitlines()[-VERIFY_TAIL_LINES:])
    if r.returncode != 0:
        stamps.clear_verify_stamp(cwd=toplevel)
        tw_base.record_claimed(
            toplevel,
            "verify",
            result="VERIFY_NOT_PASSED",
            seconds=round(time.monotonic() - started),
            cause="infra" if r.returncode in VERIFY_INFRA_EXIT_CODES else "real",
            key=before.tree,
            **failed_fields(log_path),
        )
        _print_verify_end(folded_line, f"VERIFY_NOT_PASSED\t{stamps.keep_failed_log(log_path)}", tail)
        raise SystemExit(10)
    if stamps.content_key(verify_command, cwd=toplevel) != before:
        stamps.clear_verify_stamp(cwd=toplevel)
        verdict = f"VERIFIED_UNSTAMPED\t{log_path}"
    else:
        stamps.write_verify_stamp(before, cwd=toplevel)
        verdict = f"VERIFIED\t{before.tree}\t{log_path}"
    tw_base.record_claimed(
        toplevel,
        "verify",
        result=verdict.split("\t")[0],
        seconds=round(time.monotonic() - started),
        key=before.tree,
        **_stage_fields(_read_log(log_path)),
    )
    _print_verify_end(folded_line, verdict, tail)


def cmd_verify_check(toplevel: str) -> None:
    verify_command = ship.read_stamp_command(toplevel)
    if verify_command is None:
        print("NOTHING\t(検証コマンドが無い)")
        return
    stamp = stamps.read_verify_stamp(cwd=toplevel)
    if stamp is None:
        print("NOT_VERIFIED\tnone")
        return
    base = gitinfo.base_branch(toplevel)
    if fold.can_fold(toplevel, base) and not (
        layout.read_config(toplevel).verify_before_ship is not None and fold.folds_cleanly(toplevel, base)
    ):
        print("NOT_VERIFIED\tbase")
        return
    now = stamps.content_key(verify_command, cwd=toplevel)
    if now == stamp:
        print(f"VERIFIED_SAME\t{now.tree}")
        return
    if now.verify_command != stamp.verify_command:
        reason = "command"
    elif now.head != stamp.head:
        reason = "head"
    elif now.scheme != stamp.scheme:
        print(f"NOT_VERIFIED\tscheme\t{os.path.realpath(__file__)}")
        return
    else:
        reason = "content"
    print(f"NOT_VERIFIED\t{reason}")


def _print_verify_end(folded_line: str, verdict: str, tail: str) -> None:
    print(verdict)
    print(tail)
    if folded_line:
        print(folded_line)
    print(verdict)


def _unplanned_work(toplevel: str) -> list[str]:
    """この作業ツリーが印を持つ着手中のタスクのうち、`## やること` が空のまま作業が始まっているもの。"""
    actor = tw_base.actor(toplevel)
    found: list[str] = []
    for issue in beads.list_issues(toplevel):
        if issue.status != "in_progress" or issue.assignee != actor or beads.ship_mark(issue) is not None:
            continue
        if not taskfile.is_blank(str(issue.raw.get("notes") or "")):
            continue
        metadata = issue.raw.get("metadata")
        head = metadata.get(beads.CLAIM_HEAD_KEY) if isinstance(metadata, dict) else None
        if tw_plan.plan_state(toplevel, head, ()) == tw_plan.PLAN_AFTER_WORK:
            found.append(beads.to_task_id(issue.bd_id))
    return found
