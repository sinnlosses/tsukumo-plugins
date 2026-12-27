from __future__ import annotations

import dataclasses
import functools
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import date

from selftest_support import RESULT_FULL, RESULT_REQUIRED, check, git, refuse_direct_run, say, write  # noqa: E402
import beads  # noqa: E402
import gitinfo  # noqa: E402
import ledger  # noqa: E402
import lanes  # noqa: E402
import taskfile  # noqa: E402
import tw_base  # noqa: E402
import tw_plan  # noqa: E402
import tw_status  # noqa: E402
from selftest_body import INTERVENTION, UNLOCK, task_body  # noqa: E402
from selftest_fixtures import BODY, FILE_PROTOCOL_ENV, PLANNED_BODY, body_file, commit_task, flow_rows, issue_count, issue_json, make_repo, make_submodule_repo, metadata, run_task, set_metadata, shown, shown_body, start_task, unset_metadata  # noqa: E402


def held(body: str) -> str:
    """`## 解除の条件` を足した本文（`hold` の登録の検査を通す）。"""
    return taskfile.put_section(body, taskfile.UNLOCK_HEADING, UNLOCK) or body


def test_new_and_status_single_worktree() -> None:
    say("task.py new/status（単独の作業ツリー）")
    with tempfile.TemporaryDirectory() as tmp:
        _main_path, wt1, _wt2 = make_repo(tmp)

        r = run_task(
            wt1, "new", "--summary", "1件目", "--difficulty", "sonnet", "--loopable", "Y", "--body-file", body_file(wt1)
        )
        check("CREATEDで返る", r.returncode == 0 and r.stdout.startswith("CREATED\t"), r.stdout + r.stderr)
        task_id = r.stdout.split("\t")[1]
        written = shown(wt1, task_id)
        check(
            "show の閉じる --- の次は空行1行で、末尾は改行1つ",
            "\n---\n\n## " in written and "\n---\n\n\n" not in written and written.endswith("\n") and not written.endswith("\n\n"),
            written,
        )
        date_line = r"\d{4}-\d\d-\d\d \d\d:\d\d"
        check(
            "show の front matter の dependencies の次に created と updated が日時で出る",
            re.search(rf"\ndependencies: \[[^\]]*\]\ncreated: {date_line}\nupdated: {date_line}\n---\n", written) is not None,
            written,
        )
        check(
            "Beads に日時が無ければ created と updated は -",
            "\ncreated: -\nupdated: -\n---\n" in taskfile.render(taskfile.Task("T-1", "題", "todo", "sonnet", "Y", (), ""))
            and beads.local_minute(None) == "-" and beads.local_minute("壊れた値") == "-",
        )

        r = run_task(wt1, "status")
        check(
            "status に READY の行が出る",
            any(l.startswith(f"{task_id}\ttodo\t") and "\tREADY\t" in l for l in r.stdout.splitlines()),
            r.stdout,
        )
        check("long_summary 行は0件", "\nlong_summary\t0\t-" in r.stdout, r.stdout)

        run_task(
            wt1, "new", "--summary", "あ" * 41, "--difficulty", "haiku", "--loopable", "Y", "--body-file", body_file(wt1)
        )
        r = run_task(wt1, "status")
        check("80桁を超える summary を long_summary に出す", "\nlong_summary\t1\t" in r.stdout, r.stdout)

        bad_body = write(os.path.join(wt1, "bad.md"), "## 目的\nx\n")
        r = run_task(
            wt1, "new", "--summary", "本文が足りない", "--difficulty", "haiku", "--loopable", "N", "--body-file", bad_body
        )
        check("必須節が無い本文は終了コード2", r.returncode == 2 and r.stdout == "", r.stdout + r.stderr)


def _batch_file(dirpath: str, entries: list[dict]) -> str:
    return write(os.path.join(dirpath, "batch.json"), json.dumps(entries, ensure_ascii=False))


def _batch_entry(dirpath: str, summary: str, **extra) -> dict:
    name = f"body-{summary}.md"
    body_file(dirpath, name)
    return {"summary": summary, "difficulty": "sonnet", "loopable": "Y", "body_file": name, **extra}


def test_claim_and_release_single_worktree() -> None:
    say("task.py claim/release（単独の作業ツリー）")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _wt2 = make_repo(tmp)
        commit_task(main_path, taskfile.Task("T-100", "既存タスク", "todo", "sonnet", "Y", (), BODY))

        r = run_task(wt1, "claim", "T-100")
        check(
            "CLAIMEDで返り、feature枝を切る",
            r.returncode == 0 and r.stdout.startswith("CLAIMED\tT-100"),
            r.stdout + r.stderr,
        )
        check("feature/T-100に移っている", gitinfo.current_branch(cwd=wt1) == "feature/T-100")

        r = run_task(wt1, "claim", "T-100")
        check("同じ作業ツリーからの2回目はTAKEN", r.returncode == 4 and r.stdout.startswith("TAKEN\t"), r.stdout)

        r = run_task(wt1, "release", "T-100")
        check("releaseでRELEASED", r.returncode == 0 and r.stdout.strip() == "RELEASED\tT-100", r.stdout)
        check("変更が無いreleaseにLEFTOVERは出ない", "LEFTOVER" not in r.stdout, r.stdout)

        run_task(wt1, "claim", "T-100")
        tracked = "leftover.txt"
        tracked_path = write(os.path.join(wt1, tracked), "leftover\n")
        before = git(wt1, "status", "--short").stdout
        r = run_task(wt1, "release", "T-100")
        check(
            "未コミットの変更が残るreleaseはRELEASEDのあとLEFTOVERを出す",
            r.returncode == 0 and r.stdout.splitlines()[:2] == ["RELEASED\tT-100", "LEFTOVER\tT-100\t1"],
            r.stdout,
        )
        check("releaseは作業ツリーを書き換えない", git(wt1, "status", "--short").stdout == before)
        with open(tracked_path, encoding="utf-8") as f:
            check("追跡ファイルの中身が残る", f.read().endswith("leftover\n"))
        os.remove(tracked_path)

        run_task(wt1, "claim", "T-100")
        write(os.path.join(wt1, ".tw", "local", "note.txt"), "x\n")
        os.symlink(tracked, os.path.join(wt1, "link-only"))
        r = run_task(wt1, "release", "T-100")
        check(".tw/local と symlink だけならLEFTOVERは出ない", "LEFTOVER" not in r.stdout, r.stdout)
        os.remove(os.path.join(wt1, "link-only"))

        r = run_task(wt1, "release", "T-100")
        check(
            "2回目のreleaseもNOT_CLAIMEDで0終了",
            r.returncode == 0 and r.stdout.strip() == "NOT_CLAIMED\tT-100",
            r.stdout,
        )

        r = run_task(wt1, "claim", "T-999")
        check("存在しないIDはNOT_READY", r.returncode == 4 and r.stdout.startswith("NOT_READY\t"), r.stdout)


def test_status_priority_order() -> None:
    say("task.py status・find（行が階級→番号の順に並び、列は増えない）")
    rank = tw_status.priority_rank
    levels = taskfile.Task("T-1", "題", "todo", "sonnet", "Y", (), "")
    check(
        "階級は緊急高かつ重要高 0・緊急高 1・重要高 2・それ以外 3（low も 3）",
        [rank(dataclasses.replace(levels, importance=i, urgency=u))
         for i, u in (("high", "high"), ("normal", "high"), ("high", "normal"), ("normal", "normal"), ("low", "low"))]
        == [0, 1, 2, 3, 3],
    )
    with tempfile.TemporaryDirectory() as tmp:
        _main_path, wt1, _wt2 = make_repo(tmp)

        def new(*extra: str) -> str:
            r = run_task(
                wt1, "new", "--summary", "階級試験", "--difficulty", "sonnet", "--loopable", "Y", *extra,
                "--body-file", body_file(wt1),
            )
            return r.stdout.split("\t")[1]

        plain_a = new()
        important = new("--importance", "high")
        urgent = new("--urgency", "high")
        both = new("--importance", "high", "--urgency", "high")
        plain_e = new()
        want = [both, urgent, important, plain_a, plain_e]

        def ids(*args: str) -> list[str]:
            head = run_task(wt1, *args).stdout.split("\n---\n")[0]
            return [l.split("\t")[0] for l in head.splitlines()]

        check("status の行は階級→番号の順", ids("status") == want, str(ids("status")))
        check("status --all も同じ順", ids("status", "--all") == want, str(ids("status", "--all")))
        status_rows = [l.split("\t") for l in run_task(wt1, "status").stdout.split("\n---\n")[0].splitlines()]
        check("行の列は10で、summary は8列目のまま・作業先とエピックの無い末尾2列は `-`",
              all(len(c) == 10 and c[7] == "階級試験" and c[8:] == ["-", "-"] for c in status_rows), str(status_rows))
        found = [l.split("\t")[1] for l in run_task(wt1, "find", "階級試験").stdout.splitlines() if l.startswith("CANDIDATE\t")]
        check("find の候補も階級順（先頭4件）", found == want[:4], str(found))


def _ready_loopable_rows(wt: str) -> list[str]:
    """`tw status` の行のうち、着手可否が `READY` で `loopable` が `Y` の ID。"""
    rows = [l.split("\t") for l in run_task(wt, "status").stdout.split("\n---\n")[0].splitlines()]
    return [row[0] for row in rows if len(row) > 5 and row[3] == "Y" and row[5] == "READY"]


def test_hold() -> None:
    say("task.py hold（着手中・todo・すでに hold で HELD と CONTINUE を出し、## 注意 に論点を足す）")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, wt2 = make_repo(tmp)
        body = task_body(caution="既存の注意", unlock=UNLOCK)
        for tid, status, loopable in (
            ("T-100", "todo", "Y"), ("T-101", "todo", "Y"), ("T-102", "todo", "N"), ("T-103", "todo", "Y"), ("T-104", "done", "Y"),
        ):
            commit_task(main_path, taskfile.Task(tid, tid, status, "sonnet", loopable, (), body))

        def hold(where: str, tid: str, reason: str) -> subprocess.CompletedProcess:
            return run_task(where, "hold", tid, "--reason-file", "-", stdin=reason)

        def caution(tid: str) -> str:
            return taskfile.section_content(shown_body(wt1, tid), taskfile.CAUTION_HEADING)

        run_task(wt1, "claim", "T-100")
        r = hold(wt2, "T-100", "- 論点X\n")
        check("他の作業ツリーの着手中は NOT_OWNER で書かない",
              r.returncode == 4 and r.stdout.startswith("NOT_OWNER\tT-100") and caution("T-100") == "既存の注意",
              r.stdout + r.stderr)

        before = _ready_loopable_rows(wt1)
        r = hold(wt1, "T-100", "- 論点A\n")
        after = _ready_loopable_rows(wt1)
        check("着手中は印を外してから HELD と CONTINUE を出す",
              r.returncode == 0 and r.stdout.splitlines()[:3] == ["RELEASED\tT-100", "HELD\tT-100", f"CONTINUE\tY\t{len(after)}"]
              and after == before == ["T-101", "T-103"], r.stdout + r.stderr + repr((before, after)))
        check("着手中から hold にし、## 注意 の既存の中身の後ろに論点を足す",
              "\nstatus: hold\n" in shown(wt1, "T-100") and caution("T-100") == "既存の注意\n- 論点A", caution("T-100"))
        check("台帳に hold の出来事を1行足す",
              [row["event"] for row in flow_rows(wt1) if row.get("task") == "T-100"] == ["claim", "release", "hold"],
              repr(flow_rows(wt1)))

        r = hold(wt1, "T-100", "- 論点B\n")
        check("すでに hold なら印を外さず、論点を足して HELD と CONTINUE を出す",
              r.returncode == 0 and r.stdout.splitlines() == ["HELD\tT-100", "CONTINUE\tY\t2"]
              and caution("T-100") == "既存の注意\n- 論点A\n- 論点B", r.stdout + caution("T-100"))

        before = _ready_loopable_rows(wt1)
        r = hold(wt1, "T-101", "- 論点C\n")
        after = _ready_loopable_rows(wt1)
        check("todo は印を外さず、CONTINUE は tw status の READY かつ Y から自分を除いた数",
              r.returncode == 0 and r.stdout.splitlines() == ["HELD\tT-101", f"CONTINUE\tY\t{len(after)}"]
              and [t for t in before if t != "T-101"] == after == ["T-103"], r.stdout + repr((before, after)))

        r = hold(wt1, "T-103", "- 論点D\n")
        check("READY かつ Y が残らなければ CONTINUE N 0",
              r.returncode == 0 and r.stdout.splitlines() == ["HELD\tT-103", "CONTINUE\tN\t0"] and _ready_loopable_rows(wt1) == [],
              r.stdout)

        r = run_task(wt1, "new", "--summary", "ドラフト", "--difficulty", "sonnet", "--loopable", "Y", "--draft",
                     "--body-file", "-", stdin=DRAFT_BODY)
        draft = r.stdout.split("\t")[1]
        for tid, label in (("T-104", "閉じたタスク"), (draft, "ドラフト"), ("T-999", "無い ID")):
            r = hold(wt1, tid, "- 論点\n")
            check(f"{label}は NOT_READY で書かない", r.returncode == 4 and r.stdout.startswith(f"NOT_READY\t{tid}"), r.stdout + r.stderr)
        r = hold(wt1, "T-102", " \n")
        check("論点が空なら終了コード2で書かない",
              r.returncode == 2 and r.stdout == "" and "\nstatus: todo\n" in shown(wt1, "T-102"), r.stdout + r.stderr)


def test_edit_refuses_loopable_n_while_claimed() -> None:
    say("task.py edit --loopable N（着手中の Y は拒んで tw hold を案内し、todo の Y は通す）")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, wt2 = make_repo(tmp)
        for tid in ("T-200", "T-201"):
            commit_task(main_path, taskfile.Task(tid, "元の題", "todo", "sonnet", "Y", (), BODY))
        run_task(wt1, "claim", "T-200")

        r = run_task(wt1, "edit", "T-200", "--loopable", "N", "--summary", "変えた題")
        check("着手中の Y→N はほかの旗ごと書かずに終了コード2で、tw hold を案内する",
              r.returncode == 2 and "tw hold T-200 --reason-file -" in r.stderr
              and metadata(wt1, "T-200").get("loopable") == "Y" and "\nsummary: 元の題\n" in shown(wt1, "T-200"),
              r.stdout + r.stderr)
        r = run_task(wt1, "edit", "T-200", "--loopable", "Y")
        check("着手中でも Y のままの --loopable Y は通る", r.returncode == 0 and r.stdout.startswith("EDITED\tT-200"), r.stdout + r.stderr)
        r = run_task(wt2, "edit", "T-200", "--loopable", "N")
        check("他の作業ツリーが持つ着手中への Y→N は通る（人が直す）",
              r.returncode == 0 and metadata(wt1, "T-200").get("loopable") == "N", r.stdout + r.stderr)
        r = run_task(wt1, "edit", "T-201", "--loopable", "N")
        check("todo のままの Y→N は通る",
              r.returncode == 0 and r.stdout.startswith("EDITED\tT-201") and metadata(wt1, "T-201").get("loopable") == "N",
              r.stdout + r.stderr)


#
# **架空のタスクだけを使う**（実際のプロジェクトの tasks.json をフィクスチャにしない）。


def test_new_parallel_no_collision() -> None:
    say("task.py new: 2本の作業ツリーから同時に打っても番号が重ならない")
    with tempfile.TemporaryDirectory() as tmp:
        _main_path, wt1, wt2 = make_repo(tmp)
        b1 = body_file(wt1)
        b2 = body_file(wt2)
        p1 = start_task(wt1, "new", "--summary", "並行1", "--difficulty", "sonnet", "--loopable", "Y", "--body-file", b1)
        p2 = start_task(wt2, "new", "--summary", "並行2", "--difficulty", "sonnet", "--loopable", "Y", "--body-file", b2)
        out1, err1 = p1.communicate(timeout=30)
        out2, err2 = p2.communicate(timeout=30)
        check("wt1側はCREATED", p1.returncode == 0 and out1.startswith("CREATED\t"), out1 + err1)
        check("wt2側はCREATED", p2.returncode == 0 and out2.startswith("CREATED\t"), out2 + err2)
        id1 = out1.split("\t")[1] if out1.startswith("CREATED\t") else "?1"
        id2 = out2.split("\t")[1] if out2.startswith("CREATED\t") else "?2"
        check("番号が重ならない", id1 != id2, f"{id1} {id2}")


def test_done_single_worktree() -> None:
    say("task.py done（単独の作業ツリー）")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _wt2 = make_repo(tmp)
        commit_task(main_path, taskfile.Task("T-100", "完了させる", "todo", "sonnet", "Y", (), BODY))

        # premature.md は wt1 の外に置く（中に置くと未claimの判定の前にDIRTYでclaimが拒まれる）。
        premature = write(os.path.join(tmp, "premature.md"), "早すぎる結果\n")
        r = run_task(wt1, "done", "T-100", "--result-file", premature)
        check("未claimはNOT_OWNER", r.returncode == 4 and r.stdout.strip() == "NOT_OWNER\tT-100", r.stdout)

        r = run_task(wt1, "claim", "T-100")
        check("claimできる", r.returncode == 0, r.stdout + r.stderr)

        empty_result = write(os.path.join(wt1, "empty.md"), "   \n")
        r = run_task(wt1, "done", "T-100", "--result-file", empty_result)
        check("結果が空なら終了コード2", r.returncode == 2 and r.stdout == "", r.stdout + r.stderr)

        result_path = write(os.path.join(wt1, "result.md"), "bun run check: 5 pass\n" + RESULT_FULL)
        r = run_task(wt1, "done", "T-100", "--result-file", result_path)
        check(
            "DONEで返り、ship で閉じると言う",
            r.returncode == 0 and r.stdout.strip() == "DONE\tT-100\tbeads:t-100\tship で閉じる",
            r.stdout,
        )
        check("何も stage しない", git(wt1, "diff", "--cached", "--name-only").stdout == "")
        labels = issue_json(wt1, "T-100").get("labels") or []
        check("送ったら done で閉じる印が付く", beads.SHIP_LABELS["done"] in labels, repr(labels))
        text = shown(wt1, "T-100")
        check("結果節が入る", "## 結果" in text and "bun run check: 5 pass" in text, text)

        r = run_task(wt1, "done", "T-100", "--dropped", "--result-file", result_path)
        check("done 済みへの --dropped は ALREADY_DONE で終了コード4", r.returncode == 4 and r.stdout.startswith("ALREADY_DONE\tT-100\tdone"), r.stdout + r.stderr)
        labels = issue_json(wt1, "T-100").get("labels") or []
        check("印は done のまま替わらない",
              beads.SHIP_LABELS["done"] in labels and beads.SHIP_LABELS["dropped"] not in labels, repr(labels))


def test_done_required_lines() -> None:
    say("task.py done: ## 結果 の必須行の欠けは終了コード2で何も書かず、--dropped・揃った結果は通る")

    def claimed(tmp: str, body: str = BODY, verify: str | None = None) -> str:
        main_path, wt1, _wt2 = make_repo(tmp, verify=verify)
        commit_task(main_path, taskfile.Task("T-100", "必須行", "todo", "sonnet", "Y", (), body))
        run_task(wt1, "claim", "T-100")
        return wt1

    def labels(wt: str) -> list[str]:
        return issue_json(wt, "T-100").get("labels") or []

    def refused(r: subprocess.CompletedProcess, wt: str, line: str) -> bool:
        return (r.returncode == 2 and r.stdout == "" and line in r.stderr
                and beads.SHIP_LABELS["done"] not in labels(wt) and "## 結果" not in shown(wt, "T-100"))

    full = RESULT_FULL.splitlines(keepends=True)
    with tempfile.TemporaryDirectory() as tmp:
        wt1 = claimed(tmp)
        for line in full:
            prefix = line.split(":")[0] + ":"
            r = run_task(wt1, "done", "T-100", "--result-file", "-", stdin="".join(l for l in full if l != line))
            check(f"{prefix} が欠ければ拒み、欠けた行の名前を出して何も書かない", refused(r, wt1, prefix), r.stdout + r.stderr)
        r = run_task(wt1, "done", "T-100", "--result-file", "-", stdin=RESULT_FULL)
        check("全部揃えば、拒まれたあとの打ち直しで通る",
              r.returncode == 0 and beads.SHIP_LABELS["done"] in labels(wt1), r.stdout + r.stderr)

    with tempfile.TemporaryDirectory() as tmp:
        wt1 = claimed(tmp, verify="`true`")
        without_verify = "".join(l for l in full if not l.startswith("- 検証コマンド:"))
        r = run_task(wt1, "done", "T-100", "--result-file", "-", stdin=without_verify)
        check("台帳に verify が無ければ - 検証コマンド: を補わず拒む", refused(r, wt1, "- 検証コマンド:"), r.stdout + r.stderr)
        r = run_task(wt1, "verify")
        check("verify が通る", r.returncode == 0 and r.stdout.startswith("VERIFIED"), r.stdout + r.stderr)
        r = run_task(wt1, "done", "T-100", "--result-file", "-", stdin=without_verify)
        check("台帳の直近の verify が通っていれば - 検証コマンド: を補って通る",
              r.returncode == 0 and "- 検証コマンド: 通過（直近の tw verify が通過）" in shown(wt1, "T-100"),
              r.stdout + r.stderr)

    with tempfile.TemporaryDirectory() as tmp:
        wt1 = claimed(tmp)
        ledger.record_event(wt1, "verify", "T-100", "sonnet", result="VERIFIED_UNSTAMPED", seconds=0)
        r = run_task(wt1, "done", "T-100", "--result-file", "-", stdin=without_verify)
        check("直近の verify が VERIFIED_UNSTAMPED でも同じ文言で補って通る",
              r.returncode == 0 and "- 検証コマンド: 通過（直近の tw verify が通過）" in shown(wt1, "T-100"),
              r.stdout + r.stderr)

    with tempfile.TemporaryDirectory() as tmp:
        wt1 = claimed(tmp)
        ledger.record_event(wt1, "verify", "T-100", "sonnet", result="VERIFY_NOT_PASSED", seconds=0)
        r = run_task(wt1, "done", "T-100", "--result-file", "-", stdin=without_verify)
        check("直近の verify が落ちていれば補わず拒む", refused(r, wt1, "- 検証コマンド:"), r.stdout + r.stderr)

    for section, want in (("- 画面を目視で確かめる", False), ("1. 通る\n2. [目視] 狭い幅で崩れない", True),
                          ("[目視] 画面を確かめる", True), ("1. 文中の [目視] は印でない", False)):
        check(f"visual_required({section!r}) は {want}", taskfile.visual_required(section) is want)

    with tempfile.TemporaryDirectory() as tmp:
        wt1 = claimed(tmp, task_body(acceptance="- 画面を目視で確かめる"))
        r = run_task(wt1, "done", "T-100", "--result-file", "-", stdin=RESULT_FULL)
        check("完了条件に語「目視」があるだけなら - 目視: が無くても通る", r.returncode == 0, r.stdout + r.stderr)

    marked = "1. 通る\n2. [目視] 狭い幅で崩れない"
    with tempfile.TemporaryDirectory() as tmp:
        wt1 = claimed(tmp, task_body(acceptance=marked))
        r = run_task(wt1, "done", "T-100", "--result-file", "-", stdin=RESULT_FULL)
        check("完了条件の項目の頭に印 [目視] があれば - 目視: が欠けると拒む", refused(r, wt1, "- 目視:"), r.stdout + r.stderr)
        r = run_task(wt1, "done", "T-100", "--result-file", "-", stdin=RESULT_FULL + "- 目視: a.png を見比べて可\n")
        check("印があって - 目視: があれば通る", r.returncode == 0, r.stdout + r.stderr)

    with tempfile.TemporaryDirectory() as tmp:
        wt1 = claimed(tmp, task_body(acceptance=marked))
        r = run_task(wt1, "done", "T-100", "--dropped", "--result-file", "-", stdin="- 却下: 要らない\n")
        check("印があっても --dropped は - 目視: を見ない", r.returncode == 0, r.stdout + r.stderr)

    with tempfile.TemporaryDirectory() as tmp:
        wt1 = claimed(tmp)
        run_task(wt1, "lap", "T-100", "direct")
        r = run_task(wt1, "done", "T-100", "--result-file", "-", stdin="- 検証コマンド: 1 pass\n")
        check("近道でも - 振り返り: が欠ければ拒む", refused(r, wt1, "- 振り返り:"), r.stdout + r.stderr)
        r = run_task(wt1, "done", "T-100", "--reflection", "skipped", "--result-file", "-",
                     stdin=RESULT_REQUIRED + "- 振り返り: 近道（省いた）\n")
        check("近道でも揃えば通る", r.returncode == 0, r.stdout + r.stderr)

    with tempfile.TemporaryDirectory() as tmp:
        wt1 = claimed(tmp)
        r = run_task(wt1, "done", "T-100", "--dropped", "--result-file", "-", stdin="- 却下: 別のタスクで足りる\n")
        check("--dropped は必須行が無くても通る（ドラフトの却下は test_draft_dropped）",
              r.returncode == 0 and beads.SHIP_LABELS["dropped"] in labels(wt1), r.stdout + r.stderr)


def test_done_commits_since_claim() -> None:
    say("task.py done: claim 後のコミットを COMMITS_SINCE_CLAIM で知らせる（記録の無い印は出さない）")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, wt2 = make_repo(tmp)
        commit_task(main_path, taskfile.Task("T-100", "コミットを知らせる", "todo", "sonnet", "Y", (), BODY))
        commit_task(main_path, taskfile.Task("T-101", "記録の無い印", "todo", "sonnet", "Y", (), BODY))

        run_task(wt1, "claim", "T-100")
        write(os.path.join(wt1, "illicit.txt"), "x\n")
        git(wt1, "add", "-A")
        git(wt1, "commit", "-q", "-m", "illicit")
        sha = git(wt1, "rev-parse", "--short", "HEAD").stdout.strip()
        result_path = write(os.path.join(wt1, "result.md"), "bun run check: 1 pass\n" + RESULT_FULL)
        r = run_task(wt1, "done", "T-100", "--result-file", result_path)
        lines = r.stdout.splitlines()
        check(
            "claim 後のコミットは COMMITS_SINCE_CLAIM で続けて知らせる",
            r.returncode == 0
            and lines[0] == "DONE\tT-100\tbeads:t-100\tship で閉じる"
            and lines[1:] == [f"COMMITS_SINCE_CLAIM\tT-100\t{sha}"],
            r.stdout,
        )

        run_task(wt2, "claim", "T-101")
        unset_metadata(wt2, "T-101", beads.CLAIM_HEAD_KEY)
        write(os.path.join(wt2, "illicit2.txt"), "x\n")
        git(wt2, "add", "-A")
        git(wt2, "commit", "-q", "-m", "illicit2")
        result_path2 = write(os.path.join(wt2, "result2.md"), "bun run check: 1 pass\n" + RESULT_FULL)
        r2 = run_task(wt2, "done", "T-101", "--result-file", result_path2)
        check(
            "記録（task_claim_head）の無い印はコミットがあっても落ちず、知らせない",
            r2.returncode == 0 and r2.stdout.strip() == "DONE\tT-101\tbeads:t-101\tship で閉じる",
            r2.stdout,
        )


DRAFT_BODY = "## 目的・背景\n\n振り返りで見つけた改善\n"


def test_draft_register_and_refuse_claim() -> None:
    say("task.py new --draft（目的・背景だけで登録し、一覧は DRAFT、着手は拒む）")
    with tempfile.TemporaryDirectory() as tmp:
        _main_path, wt1, _wt2 = make_repo(tmp)

        def new_draft(*extra: str, body: str = DRAFT_BODY) -> subprocess.CompletedProcess:
            return run_task(
                wt1, "new", "--summary", "ドラフト", "--difficulty", "sonnet", "--loopable", "Y", *extra,
                "--body-file", "-", stdin=body,
            )

        r = new_draft("--draft")
        check("目的・背景だけの --draft は CREATED", r.returncode == 0 and r.stdout.startswith("CREATED\t"), r.stdout + r.stderr)
        task_id = r.stdout.split("\t")[1]
        written = shown(wt1, task_id)
        check(
            "show は status: draft で枠の7節を出す",
            "\nstatus: draft\n" in written and all(f"\n{h}" in written for h in taskfile.SECTION_HEADINGS),
            written,
        )

        r = run_task(wt1, "status")
        row = next((l.split("\t") for l in r.stdout.splitlines() if l.startswith(f"{task_id}\t")), [])
        check("status の行は draft・DRAFT", row[1:2] == ["draft"] and row[5:6] == ["DRAFT"], r.stdout)
        check("counts に draft=1、ready に数えない", "\tdraft=1" in r.stdout and "\nready\t0\n" in r.stdout, r.stdout)
        r = run_task(wt1, "status", "--check")
        check("status --check は OK", r.returncode == 0 and r.stdout.strip() == "OK", r.stdout + r.stderr)
        ready = subprocess.run(["bd", "ready", "--json"], cwd=wt1, capture_output=True, text=True)
        check("bd ready に出ない", ready.returncode == 0 and beads.to_bd_id(task_id) not in ready.stdout, ready.stdout + ready.stderr)

        r = run_task(wt1, "claim", task_id)
        check("claim は NOT_READY DRAFT", r.returncode == 4 and r.stdout.strip() == f"NOT_READY\t{task_id}\tDRAFT", r.stdout + r.stderr)

        before = issue_count(wt1)
        for label, extra, body in (
            ("--draft --hold", ("--draft", "--hold"), DRAFT_BODY),
            ("目的・背景が空の --draft", ("--draft",), "## 目的・背景\n\nなし\n"),
            ("枠の順でない --draft", ("--draft",), "## 完了条件\n\nx\n\n## 目的・背景\n\nx\n"),
        ):
            r = new_draft(*extra, body=body)
            check(f"{label} は終了コード2", r.returncode == 2 and r.stdout == "", r.stdout + r.stderr)
        r = new_draft("--draft", body=re.sub(r"\n- 規則のキー:[^\n]*", "", candidate_body("赤")))
        check("出し先の種類が hook で - 規則のキー: の行が無い --draft は終了コード2",
              r.returncode == 2 and "規則のキー" in r.stderr, r.stdout + r.stderr)
        check("拒んだ登録は課題を作らない", issue_count(wt1) == before)

        r = new_draft("--draft", body=candidate_body("", "プロジェクトの集計"))
        check("色なしの観点 プロジェクトの集計 の --draft は CREATED", r.returncode == 0 and r.stdout.startswith("CREATED\t"),
              r.stdout + r.stderr)

        r = new_draft("--draft", "--reverts", task_id.lower())
        reverting = r.stdout.split("\t")[1] if r.stdout.startswith("CREATED\t") else ""
        check("--reverts は戻す元の介入を metadata reverts に残す",
              reverting != "" and metadata(wt1, reverting).get(beads.REVERTS_KEY) == task_id, r.stdout + r.stderr)
        before = issue_count(wt1)
        r = new_draft("--draft", "--reverts", "T-999")
        check("--reverts の ID が Beads に無ければ終了コード2で作らない",
              r.returncode == 2 and "Beads に無い" in r.stderr and issue_count(wt1) == before, r.stdout + r.stderr)


def candidate_body(color: str, viewpoint: str = "道案内") -> str:
    return f"## 目的・背景\n\n- 出どころ: 振り返り: T-001\n- 観点: {color} {viewpoint}\n\n## 介入\n\n{INTERVENTION}\n"


INTAKE_MARK = "intake-mark-3572"
INTAKE_TEXT = f"  架空の依頼です。{INTAKE_MARK} 「一覧に絞り込みを足して」\n$HOME \"quoted\" `tick`  "


def test_draft_intake_request() -> None:
    say("task.py new --draft --intake-request（依頼の文は metadata にだけ残り、出力にも失敗の文にも出ない）")
    with tempfile.TemporaryDirectory() as tmp:
        _main_path, wt1, _wt2 = make_repo(tmp)

        def new(*extra: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
            return run_task(
                wt1, "new", "--summary", "受付", "--difficulty", "sonnet", "--loopable", "Y", *extra,
                "--body-file", "-", stdin=DRAFT_BODY, env=env,
            )

        def silent(r: subprocess.CompletedProcess) -> bool:
            return INTAKE_MARK not in r.stdout + r.stderr

        r = new("--draft", f"--intake-request={INTAKE_TEXT}")
        task_id = r.stdout.split("\t")[1] if r.stdout.startswith("CREATED\t") else ""
        check("--intake-request つきの --draft は CREATED で、出力に文が出ない", task_id != "" and silent(r), r.stdout + r.stderr)
        check("metadata intake_request に文がそのまま入る",
              metadata(wt1, task_id).get(beads.INTAKE_REQUEST_KEY) == INTAKE_TEXT, str(metadata(wt1, task_id)))
        check("tw show の出力に文が出ない", INTAKE_MARK not in shown(wt1, task_id))

        before = issue_count(wt1)
        batch = _batch_file(wt1, [_batch_entry(wt1, "まとめて")])
        for label, r in (
            ("--draft の無い --intake-request", new(f"--intake-request={INTAKE_TEXT}")),
            ("空白だけの --intake-request", new("--draft", "--intake-request= \n\u3000 ")),
            ("--batch との併用", run_task(wt1, "new", "--batch", batch, f"--intake-request={INTAKE_TEXT}")),
        ):
            check(f"{label} は usage: と終了コード2", r.returncode == 2 and r.stdout == "" and "usage:" in r.stderr
                  and silent(r), r.stdout + r.stderr)
        check("拒んだ登録は課題を作らない", issue_count(wt1) == before)

        # 受け取った引数を標準エラーに写して `create` だけ落ちる `bd`。
        fake_dir = os.path.join(tmp, "fake-bd")
        os.makedirs(fake_dir)
        fake = write(os.path.join(fake_dir, "bd"),
                     f'#!/bin/sh\ncase " $* " in *" create "*) printf "boom %s\\n" "$*" >&2; exit 1;; esac\nexec "{shutil.which("bd")}" "$@"\n')
        os.chmod(fake, 0o755)
        r = new("--draft", f"--intake-request={INTAKE_TEXT}",
                env={"PATH": fake_dir + os.pathsep + os.environ.get("PATH", "")})
        check("bd create が失敗しても出力に文が出ない", r.returncode != 0 and "boom" in r.stderr and silent(r), r.stdout + r.stderr)

        args = ["create", "--no-such-flag", "--metadata", json.dumps({beads.INTAKE_REQUEST_KEY: INTAKE_TEXT})]
        try:
            beads.run_ok(wt1, args)
            message = ""
        except beads.BeadsError as e:
            message = str(e)
        check("run_ok の失敗の文は --metadata の値を <metadata> にする",
              "<metadata>" in message and INTAKE_MARK not in message, message)

        written = write(os.path.join(wt1, "promoted.md"), task_body([("直す", "")], ["shared.txt"]))
        r = run_task(wt1, "edit", task_id, "--body-file", written, "--change-frame")
        check("ドラフトの本文の書き換えの出力に文が出ない", r.returncode == 0 and silent(r), r.stdout + r.stderr)
        r = run_task(wt1, "edit", task_id, "--status", "todo")
        check("todo へ進めても出力に文が出ず、metadata intake_request が残る",
              r.returncode == 0 and silent(r) and metadata(wt1, task_id).get(beads.INTAKE_REQUEST_KEY) == INTAKE_TEXT
              and beads.DRAFT_KEY not in metadata(wt1, task_id), r.stdout + r.stderr + str(metadata(wt1, task_id)))


def test_draft_work_repo_only_plan() -> None:
    say("### 作業先 だけの ## やること を持つドラフトは登録・直しができ、todo へ進める検査は緩めない")
    with tempfile.TemporaryDirectory() as tmp:
        _main_path, wt1, _wt2 = make_repo(os.path.join(tmp, "own"), extra='\n[repos.plugins]\nverify = "true"\n')
        work_main = os.path.join(tmp, "own", "plugins")
        os.makedirs(work_main)
        git(work_main, "init", "-q", "-b", "main")

        def plan(name: str = "plugins", before: str = "", after: str = "") -> str:
            return f"## やること\n\n{before}### 作業先\n- `{name}`\n{after}"

        def new_draft(body: str) -> subprocess.CompletedProcess:
            return run_task(
                wt1, "new", "--summary", "別の作業先", "--difficulty", "sonnet", "--loopable", "Y", "--draft",
                "--body-file", "-", stdin=body,
            )

        r = new_draft(f"{DRAFT_BODY}\n{plan()}")
        task_id = r.stdout.split("\t")[1] if r.stdout.startswith("CREATED\t") else ""
        check("登録簿の名前だけの本文は CREATED", task_id != "", r.stdout + r.stderr)
        check("metadata work_repo に名前が入る", metadata(wt1, task_id).get(beads.WORK_REPO_KEY) == "plugins",
              str(metadata(wt1, task_id)))

        r = new_draft(f"{DRAFT_BODY}\n{plan()}\n## 完了条件\n\n1. 直っている\n")
        check("## 完了条件 を加えた本文でも CREATED", r.returncode == 0 and r.stdout.startswith("CREATED\t"), r.stdout + r.stderr)

        before = issue_count(wt1)
        for label, body in (
            ("登録簿に無い名前", plan("nowhere")),
            ("小見出しの前に文がある計画", plan(before="直す\n\n")),
            ("名指すファイルがあってフェーズが無い計画", plan(after=f"\n{taskfile.PLAN_FILES_HEADING}\n- `shared.txt`\n")),
        ):
            r = new_draft(f"{DRAFT_BODY}\n{body}")
            check(f"{label} は終了コード2", r.returncode == 2 and r.stdout == "", r.stdout + r.stderr)
        check("拒んだ登録は課題を作らない", issue_count(wt1) == before)

        r = run_task(wt1, "edit", task_id, "--section", "やること", "--body-file", "-",
                     stdin=f"### 作業先\n- `{work_main}`\n")
        check("ドラフトのまま作業先だけを直せる", r.returncode == 0, r.stdout + r.stderr)
        r = run_task(wt1, "edit", task_id, "--section", "完了条件", "--change-frame", "--body-file", "-", stdin="1. 直っている\n")
        check("ドラフトに ## 完了条件 を足せる", r.returncode == 0, r.stdout + r.stderr)
        r = run_task(wt1, "edit", task_id, "--status", "todo")
        check("フェーズが無いまま todo へ進めると NOT_READY",
              r.returncode == 4 and r.stdout.startswith(f"NOT_READY\t{task_id}\tDRAFT\t") and "フェーズ" in r.stdout,
              r.stdout + r.stderr)


def test_hold_requires_unlock_condition() -> None:
    say("hold にする3つの入口（new --hold・edit --status hold・hold）は ## 解除の条件 が無い・空・「なし」・4行以上なら終了コード2")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _wt2 = make_repo(tmp)
        bad_unlocks = (
            ("節が無い", task_body()),
            ("「なし」", task_body(unlock="なし")),
            ("4行", task_body(unlock="a\nb\nc\nd")),
        )

        def new_hold(body: str) -> subprocess.CompletedProcess:
            return run_task(wt1, "new", "--summary", "保留", "--difficulty", "sonnet", "--loopable", "Y", "--hold",
                            "--body-file", "-", stdin=body)

        before = issue_count(wt1)
        for label, body in bad_unlocks:
            r = new_hold(body)
            check(f"new --hold: {label}は終了コード2で作らない",
                  r.returncode == 2 and "解除の条件" in r.stderr and issue_count(wt1) == before, r.stdout + r.stderr)
        r = new_hold(task_body(unlock="\n\n"))
        check("new --hold: 空の節は終了コード2", r.returncode == 2 and issue_count(wt1) == before, r.stdout + r.stderr)
        r = new_hold(task_body(unlock=UNLOCK, intervention=INTERVENTION))
        created = r.stdout.split("\t")[1] if r.stdout.startswith("CREATED\t") else ""
        check("new --hold: 節があれば通る", created != "", r.stdout + r.stderr)
        text = shown(wt1, created)
        check("tw show は ## 解除の条件 を本文のとおり ## 参考情報 の後・## 介入 の前に出す",
              UNLOCK in text and text.index("## 参考情報") < text.index("## 解除の条件") < text.index("## 介入"), text)

        commit_task(main_path, taskfile.Task("T-300", "節なし", "todo", "sonnet", "Y", (), task_body()))
        r = run_task(wt1, "edit", "T-300", "--status", "hold")
        check("edit --status hold: 節が無ければ終了コード2で todo のまま",
              r.returncode == 2 and "解除の条件" in r.stderr and "\nstatus: todo\n" in shown(wt1, "T-300"), r.stdout + r.stderr)
        r = run_task(wt1, "edit", "T-300", "--status", "hold", "--section", "解除の条件", "--body-file", "-", stdin="なし\n")
        check("edit --status hold: 同じ呼び出しで書く節が「なし」でも終了コード2",
              r.returncode == 2 and "\nstatus: todo\n" in shown(wt1, "T-300"), r.stdout + r.stderr)
        r = run_task(wt1, "edit", "T-300", "--status", "hold", "--section", "解除の条件", "--body-file", "-", stdin=UNLOCK + "\n")
        check("edit --status hold: 同じ呼び出しで節を書けば通る", r.returncode == 0 and "\nstatus: hold\n" in shown(wt1, "T-300"),
              r.stdout + r.stderr)
        r = run_task(wt1, "edit", "T-300", "--status", "todo")
        check("todo に戻しても節は残る", r.returncode == 0 and UNLOCK in shown(wt1, "T-300"), r.stdout + r.stderr)
        r = run_task(wt1, "edit", "T-300", "--status", "hold")
        check("edit --status hold: 節が残っていれば節を渡さなくても通る", r.returncode == 0, r.stdout + r.stderr)

        commit_task(main_path, taskfile.Task("T-301", "節なし2", "todo", "sonnet", "Y", (), task_body()))
        r = run_task(wt1, "claim", "T-301")
        check("着手する", r.returncode == 0, r.stdout + r.stderr)
        r = run_task(wt1, "hold", "T-301", "--reason-file", "-", stdin="- 論点\n")
        check("hold: 節が無く --unlock-file も無ければ終了コード2で、印も外さない",
              r.returncode == 2 and "解除の条件" in r.stderr and "RELEASED" not in r.stdout
              and "\nstatus: todo\n" in shown(wt1, "T-301"), r.stdout + r.stderr)
        empty = write(os.path.join(tmp, "empty.md"), "なし\n")
        r = run_task(wt1, "hold", "T-301", "--reason-file", "-", "--unlock-file", empty, stdin="- 論点\n")
        check("hold: --unlock-file が「なし」なら終了コード2で書かない",
              r.returncode == 2 and "RELEASED" not in r.stdout and "\nstatus: todo\n" in shown(wt1, "T-301"), r.stdout + r.stderr)
        good = write(os.path.join(tmp, "unlock.md"), "- 利用者が A か B かを決める\n- 2026-11-07 以降\n")
        r = run_task(wt1, "hold", "T-301", "--reason-file", "-", "--unlock-file", good, stdin="- 論点\n")
        body = shown_body(wt1, "T-301")
        check("hold: --unlock-file の中身が節になり、論点は ## 注意 に足される",
              r.returncode == 0 and "HELD\tT-301" in r.stdout and "\nstatus: hold\n" in shown(wt1, "T-301")
              and "- 2026-11-07 以降" in taskfile.section_content(body, taskfile.UNLOCK_HEADING)
              and "- 論点" in taskfile.section_content(body, taskfile.CAUTION_HEADING), r.stdout + r.stderr + body)
        r = run_task(wt1, "hold", "T-301", "--reason-file", "-", "--unlock-file", good, stdin="- 論点2\n")
        check("hold: すでに hold に --unlock-file を渡し直しても節は2つにならない",
              r.returncode == 0 and shown(wt1, "T-301").count("## 解除の条件") == 1, r.stdout + r.stderr)


def test_unlock_after_metadata() -> None:
    say("task.py hold・edit --unlock-after（metadata unlock_after を書く・外す。形の違う値と hold 以外は終了コード2で何も書かない）")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _wt2 = make_repo(tmp)
        body = task_body(unlock=UNLOCK)
        for tid, status in (("T-100", "hold"), ("T-101", "todo"), ("T-102", "done"), ("T-103", "todo")):
            commit_task(main_path, taskfile.Task(tid, tid, status, "sonnet", "Y", (), body))

        def edit(tid: str, *args: str) -> subprocess.CompletedProcess:
            return run_task(wt1, "edit", tid, *args)

        def unlock_after(tid: str) -> str | None:
            return metadata(wt1, tid).get("unlock_after")

        r = edit("T-100", "--unlock-after", "-")
        check("metadata の無い hold の - は何も変えず EDITED",
              r.returncode == 0 and r.stdout.startswith("EDITED\tT-100") and unlock_after("T-100") is None, r.stdout + r.stderr)
        r = edit("T-100", "--unlock-after", "2027-02-18")
        check("edit --unlock-after の日付は metadata に書く",
              r.returncode == 0 and unlock_after("T-100") == "2027-02-18", r.stdout + r.stderr)
        for label, value in (("桁が足りない", "2027-2-1"), ("存在しない日", "2027-02-30"), ("区切り無し", "20270218"), ("空文字", "")):
            r = edit("T-100", "--unlock-after", value)
            check(f"edit --unlock-after が{label}なら終了コード2で書かない",
                  r.returncode == 2 and unlock_after("T-100") == "2027-02-18", r.stdout + r.stderr)
        r = edit("T-100", "--status", "todo", "--unlock-after", "2027-03-01")
        check("hold に --status todo と日付は終了コード2で hold のまま",
              r.returncode == 2 and "\nstatus: hold\n" in shown(wt1, "T-100") and unlock_after("T-100") == "2027-02-18",
              r.stdout + r.stderr)
        r = edit("T-100", "--unlock-after", "-")
        check("edit --unlock-after - は外す", r.returncode == 0 and unlock_after("T-100") is None, r.stdout + r.stderr)

        r = run_task(wt1, "new", "--summary", "ドラフト", "--difficulty", "sonnet", "--loopable", "Y", "--draft",
                     "--body-file", "-", stdin=DRAFT_BODY)
        draft = r.stdout.split("\t")[1]
        for tid, label in (("T-101", "todo"), (draft, "ドラフト"), ("T-102", "done")):
            for value in ("2027-02-18", "-"):
                r = edit(tid, "--unlock-after", value)
                check(f"{label} への edit --unlock-after {value} は終了コード2で書かない",
                      r.returncode == 2 and "tw hold" in r.stderr and unlock_after(tid) is None, r.stdout + r.stderr)
        r = edit("T-101", "--status", "hold", "--unlock-after", "2027-02-18")
        check("todo への --status hold と同時でも終了コード2で todo のまま",
              r.returncode == 2 and "tw hold" in r.stderr and "\nstatus: todo\n" in shown(wt1, "T-101")
              and unlock_after("T-101") is None, r.stdout + r.stderr)

        edit("T-100", "--unlock-after", "2027-02-18")
        r = edit("T-100", "--status", "todo")
        check("hold から todo へ進めると unlock_after が外れる",
              r.returncode == 0 and "\nstatus: todo\n" in shown(wt1, "T-100") and unlock_after("T-100") is None,
              r.stdout + r.stderr)

        def hold(tid: str, *args: str) -> subprocess.CompletedProcess:
            return run_task(wt1, "hold", tid, "--reason-file", "-", *args, stdin="- 論点\n")

        r = run_task(wt1, "claim", "T-103")
        check("着手する", r.returncode == 0, r.stdout + r.stderr)
        r = hold("T-103", "--unlock-after", "2027-2-1")
        check("hold --unlock-after の形の違う値は終了コード2で着手の登録も残る",
              r.returncode == 2 and "RELEASED" not in r.stdout and issue_json(wt1, "T-103").get("status") == "in_progress"
              and unlock_after("T-103") is None, r.stdout + r.stderr)
        r = hold("T-103", "--unlock-after", "2027-02-18")
        check("hold --unlock-after は metadata に書く",
              r.returncode == 0 and "HELD\tT-103" in r.stdout and unlock_after("T-103") == "2027-02-18", r.stdout + r.stderr)
        r = hold("T-103")
        check("hold で --unlock-after を省けば残る", r.returncode == 0 and unlock_after("T-103") == "2027-02-18",
              r.stdout + r.stderr)
        r = hold("T-103", "--unlock-after", "-")
        check("hold --unlock-after - は外す", r.returncode == 0 and unlock_after("T-103") is None, r.stdout + r.stderr)
        r = hold("T-103", "--unlock-after", "-")
        check("hold --unlock-after - は無ければ何も変えない", r.returncode == 0 and unlock_after("T-103") is None,
              r.stdout + r.stderr)


def test_status_unlockable() -> None:
    say("task.py status（unlockable の行は依存がすべて解決済みで unlock_after が今日以前の hold。状態と HOLD は変えない）")
    today = date(2027, 2, 18)

    def task(tid: str, status: str = "hold", deps: tuple[str, ...] = ()) -> taskfile.Task:
        return taskfile.Task(tid, tid, status, "sonnet", "Y", deps, "")

    tasks = {t.id: t for t in (
        task("T-001"), task("T-002", deps=("T-090",)), task("T-003", deps=("T-091",)), task("T-004", deps=("T-091",)),
        task("T-005"), task("T-006"), task("T-007", deps=("T-090",)), task("T-008"), task("T-009"),
        task("T-1000", deps=("T-999",)), task("T-011", "todo", ("T-090",)), task("T-090", "done"), task("T-091", "todo"),
        task("T-012", deps=("T-092",)),
    )}
    unlock_after = {
        "T-004": "2027-02-01", "T-005": "2027-02-17", "T-006": "2027-02-18", "T-007": "2027-02-01",
        "T-008": "2027-02-19", "T-009": "2027-2-1",
    }
    # T-092 は tasks に無いが閉じていない（振り分け前・INVALID）。T-999 はどちらにも無い。
    got = tw_status.unlockable_holds(tasks, unlock_after, today, {"T-091", "T-092"})
    check("依存が解決済み（一覧に無い ID を含む）か日付が今日以前の hold だけが番号順に載る",
          got == ["T-002", "T-005", "T-006", "T-007", "T-1000"], str(got))

    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _wt2 = make_repo(tmp)
        body = task_body(unlock=UNLOCK)
        commit_task(main_path, taskfile.Task("T-100", "済み", "done", "sonnet", "Y", (), body))
        for tid, deps in (("T-101", ("T-100",)), ("T-102", ()), ("T-103", ()), ("T-104", ())):
            commit_task(main_path, taskfile.Task(tid, tid, "hold", "sonnet", "Y", deps, body))
        # 依存先が開いたまま振り分け前（T-105）・INVALID（T-107）になる組。
        for dep, held_id in (("T-105", "T-106"), ("T-107", "T-108")):
            commit_task(main_path, taskfile.Task(dep, dep, "todo", "sonnet", "Y", (), body))
            commit_task(main_path, taskfile.Task(held_id, held_id, "hold", "sonnet", "Y", (dep,), body))
        unset_metadata(wt1, "T-105", beads.DIFFICULTY_KEY)
        unset_metadata(wt1, "T-105", beads.LOOPABLE_KEY)
        set_metadata(wt1, "T-107", beads.DIFFICULTY_KEY, "語彙の外")
        run_task(wt1, "edit", "T-102", "--unlock-after", "2000-01-01")
        run_task(wt1, "edit", "T-103", "--unlock-after", "2999-01-01")

        out = run_task(wt1, "status").stdout
        head, _, tail = out.partition("\n---\n")
        lines = tail.splitlines()
        check("unlockable の行は invalid の次で、依存が解決済みの hold と日付を過ぎた hold が載る",
              "unlockable\t2\tT-101,T-102" in lines
              and lines.index("unlockable\t2\tT-101,T-102") == next(i for i, l in enumerate(lines) if l.startswith("invalid\t")) + 1,
              out)
        check("開いた依存が振り分け前と INVALID になっている（依存する hold は上の行に載らない）",
              "triage\t1\tT-105" in lines and "invalid\t1\tT-107" in lines, out)
        ready = {r[0]: (r[1], r[5]) for r in (l.split("\t") for l in head.splitlines())}
        check("載った hold も状態と着手可否は HOLD のまま",
              ready.get("T-101") == ("hold", "HOLD") and ready.get("T-102") == ("hold", "HOLD"), str(ready))

        run_task(wt1, "edit", "T-101", "--status", "todo")
        run_task(wt1, "edit", "T-102", "--status", "todo")
        out = run_task(wt1, "status").stdout
        check("載るものが無ければ 0 と -", "unlockable\t0\t-" in out.splitlines(), out)


def _brief_always_section(role_file: str) -> str:
    path = os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", "workflow-briefs", role_file)
    with open(path, encoding="utf-8") as f:
        text = f.read()
    return text.split("\n## 常に\n", 1)[1].split("\n## ", 1)[0]


def test_brief_head_fixed_lines() -> None:
    say("依頼文の型: `常に` の頭に、書き換えは Edit・Write で検証は tw verify（実装）と判定だけを返す旨（レビュー）が固定の行である。hook が拒む禁止は書かない")
    implementer = _brief_always_section("implementer-request.md")
    acceptor = _brief_always_section("acceptor-request.md")
    check("実装: 書き換えは Edit・Write、検証は tw verify。下書きはスクラッチへ Write して --body-file で渡す",
          all(word in implementer for word in ("`Edit`", "`Write`", "`tw verify`", "スクラッチ", "--body-file")), implementer)
    check("実装: hook が拒む書き込みの列挙（sed -i）を書かない", "`sed -i`" not in implementer, implementer)
    check("レビュー: 判定だけを返す。hook が拒む状態を変える tw の禁止は書かない",
          "判定だけ" in acceptor and "状態を変える" not in acceptor, acceptor)


def _work_home_lines(tree: str) -> list[str]:
    path = os.path.join(tree, ".tw", "local", "work-home")
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return f.read().splitlines()


def test_claim_creates_work_tree() -> None:
    say("task.py claim: ### 作業先 が別のリポジトリなら、印を立てる前に枝の作業ツリーを作って work-home を書き、作れなければ INVALID で印を立てない")
    with tempfile.TemporaryDirectory() as tmp:
        own_main, wt1, _ = make_repo(os.path.join(tmp, "own"), branch="切らない", extra='\n[repos.plugins]\nverify = "true"\n')
        work_main = os.path.join(tmp, "own", "plugins")
        os.makedirs(work_main)
        git(work_main, "init", "-q", "-b", "main")
        git(work_main, "config", "user.email", "test@example.com")
        git(work_main, "config", "user.name", "test")
        write(os.path.join(work_main, "a.txt"), "a\n")
        git(work_main, "add", "a.txt")
        git(work_main, "commit", "-q", "-m", "init")
        commit_task(own_main, taskfile.Task("T-100", "作業先で直す", "todo", "sonnet", "Y", (), task_body((("書く", "x"),), ["a.txt"], "plugins")))
        work_tree = os.path.join(tmp, "plugins", "t-100")

        r = run_task(wt1, "claim", "T-100")
        check("CLAIMED", r.returncode == 0 and r.stdout.startswith("CLAIMED\tT-100\t"), r.stdout + r.stderr)
        check("作業先の作業ツリーを枝 t-100 で主ブランチから作る",
              gitinfo.current_branch(cwd=work_tree) == "t-100"
              and git(work_tree, "rev-parse", "HEAD").stdout == git(work_main, "rev-parse", "main").stdout)
        home = _work_home_lines(work_tree)
        check("work-home にホームの本体の根と登録簿の名前を1行ずつ書く",
              len(home) == 2 and os.path.realpath(home[0]) == os.path.realpath(own_main) and home[1] == "plugins", str(home))
        check("work-home は作業先の作業ツリーの変更に数えない", git(work_tree, "status", "--porcelain").stdout == "")
        r = run_task(wt1, "brief", "implementer", "T-100")
        check("brief は claim の作った木を作業ツリーに出す",
              r.returncode == 0 and "別のリポジトリ" in r.stdout.splitlines()[0] and work_tree in r.stdout, r.stdout + r.stderr)

        run_task(wt1, "release", "T-100")
        os.remove(os.path.join(work_tree, ".tw", "local", "work-home"))
        head = git(work_tree, "rev-parse", "HEAD").stdout
        r = run_task(wt1, "claim", "T-100")
        check("木が在れば作らずに work-home だけ書いて CLAIMED",
              r.returncode == 0 and r.stdout.startswith("CLAIMED\t") and len(_work_home_lines(work_tree)) == 2
              and git(work_tree, "rev-parse", "HEAD").stdout == head, r.stdout + r.stderr)

        run_task(wt1, "release", "T-100")
        git(work_main, "worktree", "remove", work_tree)
        r = run_task(wt1, "claim", "T-100")
        check("枝が在るのに作業ツリーが無ければ INVALID（終了コード3）で印を立てない",
              r.returncode == 3 and r.stdout.startswith("INVALID\t作業先の作業ツリーを作れない（")
              and "status: todo" in run_task(wt1, "show", "T-100").stdout, r.stdout + r.stderr)

        git(work_main, "branch", "-D", "t-100")
        write(os.path.join(work_tree, "occupied.txt"), "x\n")
        r = run_task(wt1, "claim", "T-100")
        check("道に別のものがあれば INVALID（終了コード3）で印を立てない",
              r.returncode == 3 and r.stdout.startswith("INVALID\t作業先の作業ツリーを作れない（")
              and "status: todo" in run_task(wt1, "show", "T-100").stdout, r.stdout + r.stderr)

        shutil.rmtree(os.path.join(tmp, "plugins"))
        git(work_main, "branch", "-m", "main", "dev")
        r = run_task(wt1, "claim", "T-100")
        check("作業先の主ブランチが決まらなければ INVALID（終了コード3）で印を立てない",
              r.returncode == 3 and r.stdout.startswith("INVALID\t作業先の作業ツリーを作れない（")
              and "status: todo" in run_task(wt1, "show", "T-100").stdout
              and not os.path.exists(os.path.join(tmp, "plugins")), r.stdout + r.stderr)


def test_lane_registry_and_path() -> None:
    say("lanes・tw_plan.lane_tree_path: 登録簿の往復と、レーンの作業ツリーの道の決定")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _wt2 = make_repo(tmp)
        check("登録簿が無ければ None", lanes.read_lane("T-1", main_path) is None and lanes.lanes_of_origin(wt1, main_path) == [])
        lanes.write_lane("T-1", "/x/t-1", wt1, "t-1", wt1)
        lanes.write_lane("T-2", "/x/t-2", wt1, "t-2", wt1)
        lanes.write_lane("T-3", "/x/t-3", main_path, "t-3", wt1)
        check("書いたレーンを読める", lanes.read_lane("T-1", main_path) == lanes.Lane("T-1", "/x/t-1", wt1, "t-1"))
        check("起点ごとに一覧できる",
              [l.task_id for l in lanes.lanes_of_origin(wt1, wt1)] == ["T-1", "T-2"]
              and [l.task_id for l in lanes.lanes_of_origin(main_path, wt1)] == ["T-3"])
        lanes.delete_lane("T-1", wt1)
        lanes.delete_lane("T-1", wt1)
        check("削除すると読めず、無い削除も落ちない", lanes.read_lane("T-1", wt1) is None)
        state = os.path.join(tmp, "state")
        os.environ[ledger.STATE_DIR_ENV] = state
        try:
            lanes.write_lane("T-9", "/x/t-9", wt1, "t-9", wt1)
            root = ledger.ledger_root(wt1)
            check("TW_STATE_DIR のときも台帳の根の下に出来る",
                  root.startswith(state) and os.path.isfile(os.path.join(root, "lanes", "T-9.json")))
        finally:
            del os.environ[ledger.STATE_DIR_ENV]

        got = tw_plan.lane_tree_path(wt1, "T-100")
        check("起点が連結した作業ツリーなら <起点の親>/<枝>",
              got.worktree == os.path.join(tmp, "t-100") and got.branch == "t-100" and got.base == "main"
              and os.path.realpath(got.root) == os.path.realpath(main_path) and not got.exists, str(got))
        got = tw_plan.lane_tree_path(main_path, "T-100")
        check("起点が本体なら <本体の親>/<本体の名前>-<枝>", got.worktree == os.path.join(os.path.realpath(tmp), "base-t-100"), str(got))
        write(os.path.join(tmp, "t-100", "x"), "x\n")
        try:
            tw_plan.lane_tree_path(wt1, "T-100")
            check("道に別のものがあれば WorkTreeUnavailable", False)
        except tw_plan.WorkTreeUnavailable:
            check("道に別のものがあれば WorkTreeUnavailable", True)
        git(main_path, "branch", "t-101")
        try:
            tw_plan.lane_tree_path(wt1, "T-101")
            check("同名の枝があれば WorkTreeUnavailable", False)
        except tw_plan.WorkTreeUnavailable:
            check("同名の枝があれば WorkTreeUnavailable", True)


def _lane_leftovers(main: str, lane: str, branch: str, task_id: str, origin: str) -> bool:
    """作業ツリー・枝・登録簿・着手の記録のどれかが残っているか。"""
    return (
        os.path.lexists(lane)
        or any(w.path == lane for w in gitinfo.list_worktrees(cwd=main))
        or git(main, "branch", "--list", branch).stdout.strip() != ""
        or lanes.read_lane(task_id, origin) is not None
        or ledger.open_claims(origin) != []
    )


def test_claim_lane() -> None:
    say("task.py claim --lane: 起点から作業ツリーを作り・用意し、着手をその側に登録する。失敗なら何も残さず INVALID")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _ = make_repo(os.path.join(tmp, "a"), extra='lane_setup = "pwd > lane-marker.txt"\n')
        commit_task(main_path, taskfile.Task("T-100", "並行で進める", "todo", "sonnet", "Y", (), BODY))
        commit_task(main_path, taskfile.Task("T-101", "依存がある", "todo", "sonnet", "Y", ("T-100",), BODY))
        commit_task(main_path, taskfile.Task("T-102", "保留", "hold", "sonnet", "Y", (), BODY))
        lane = os.path.join(os.path.realpath(os.path.join(tmp, "a")), "t-100")

        r = run_task(wt1, "claim", "T-100", "--lane")
        line = r.stdout.splitlines()[0] if r.stdout else ""
        check("CLAIMED の末尾に lane=<道> が付く",
              r.returncode == 0 and line.startswith("CLAIMED\tT-100\t") and line.endswith(f"\tbranch=t-100\tflow=script\tlane={lane}"),
              r.stdout + r.stderr)
        check("レーンは主ブランチの先端から作られる",
              gitinfo.current_branch(cwd=lane) == "t-100"
              and git(lane, "rev-parse", "HEAD").stdout == git(main_path, "rev-parse", "main").stdout)
        check("着手の記録はレーン側だけにある", ledger.open_claims(lane) == ["T-100"] and ledger.open_claims(wt1) == [])
        got = lanes.read_lane("T-100", wt1)
        check("登録簿に1件（レーン・起点・枝）",
              got is not None and got.worktree == lane and os.path.realpath(got.origin) == os.path.realpath(wt1) and got.branch == "t-100"
              and len(lanes.lanes_of_origin(wt1, wt1)) == 1, str(got))
        claims = [row for row in flow_rows(wt1) if row["event"] == "claim" and row["task"] == "T-100"]
        check("台帳の claim にレーンの印（起点の名前）が残る",
              len(claims) == 1 and claims[0].get("lane_origin") == "wt1", str(claims))
        marker = os.path.join(lane, "lane-marker.txt")
        with open(marker, encoding="utf-8") as f:
            check("lane_setup はレーンの作業ツリーを cwd に打たれる", os.path.realpath(f.read().strip()) == lane)
        check("起点の作業ツリーは動かない", git(wt1, "status", "--porcelain").stdout == "" and gitinfo.current_branch(cwd=wt1) == "wt1-branch")

        r = run_task(wt1, "claim", "T-100", "--lane")
        check("同じタスクの2回目は TAKEN で何も作らない", r.returncode == 4 and r.stdout.startswith("TAKEN\t"), r.stdout)
        r = run_task(wt1, "claim", "T-101", "--lane")
        check("依存が未完了なら NOT_READY で作業ツリーを作らない",
              r.returncode == 4 and "BLOCKED:T-100" in r.stdout and not os.path.lexists(os.path.join(os.path.dirname(lane), "t-101")), r.stdout)
        r = run_task(wt1, "claim", "T-102", "--lane")
        check("todo でないなら NOT_READY で作業ツリーを作らない",
              r.returncode == 4 and r.stdout.startswith("NOT_READY\tT-102") and not os.path.lexists(os.path.join(os.path.dirname(lane), "t-102")), r.stdout)

        r = run_task(wt1, "claim", "T-100")
        check("--lane なしの claim は今までの形（feature 枝・lane= なし）",
              r.returncode == 4 and "lane=" not in r.stdout)

    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _ = make_repo(os.path.join(tmp, "b"), extra='lane_setup = "echo boom >&2; exit 7"\n')
        commit_task(main_path, taskfile.Task("T-100", "用意が失敗する", "todo", "sonnet", "Y", (), BODY))
        lane = os.path.join(os.path.realpath(os.path.join(tmp, "b")), "t-100")
        r = run_task(wt1, "claim", "T-100", "--lane")
        check("lane_setup が失敗したら INVALID（終了コード3）",
              r.returncode == 3 and r.stdout.startswith("INVALID\t並行の作業ツリーを用意できない（") and "boom" in r.stdout, r.stdout + r.stderr)
        check("作業ツリー・枝・登録簿・着手の記録が残らない", not _lane_leftovers(main_path, lane, "t-100", "T-100", wt1))
        check("タスクは todo のまま", "status: todo" in run_task(wt1, "show", "T-100").stdout)

    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _, _origin = make_submodule_repo(os.path.join(tmp, "c"))
        commit_task(main_path, taskfile.Task("T-100", "サブモジュールつき", "todo", "sonnet", "Y", (), BODY))
        lane = os.path.join(os.path.realpath(os.path.join(tmp, "c")), "t-100")
        r = run_task(wt1, "claim", "T-100", "--lane", env=FILE_PROTOCOL_ENV)
        check("サブモジュールつきでも CLAIMED", r.returncode == 0 and r.stdout.startswith("CLAIMED\tT-100\t"), r.stdout + r.stderr)
        check("レーン側のサブモジュールが用意される", os.path.isfile(os.path.join(lane, "vendor", "sub", "v.txt")))

    with tempfile.TemporaryDirectory() as tmp:
        own_main, wt1, _ = make_repo(os.path.join(tmp, "own"), extra='\n[repos.plugins]\nverify = "true"\n')
        work_main = os.path.join(tmp, "own", "plugins")
        os.makedirs(work_main)
        git(work_main, "init", "-q", "-b", "main")
        git(work_main, "config", "user.email", "test@example.com")
        git(work_main, "config", "user.name", "test")
        write(os.path.join(work_main, "a.txt"), "a\n")
        git(work_main, "add", "a.txt")
        git(work_main, "commit", "-q", "-m", "init")
        commit_task(own_main, taskfile.Task("T-100", "作業先で直す", "todo", "sonnet", "Y", (), task_body((("書く", "x"),), ["a.txt"], "plugins")))
        before = sorted(os.listdir(os.path.join(tmp, "own")))
        r = run_task(wt1, "claim", "T-100", "--lane")
        check("作業先が別のリポジトリなら INVALID で何も作らない",
              r.returncode == 3 and r.stdout.startswith("INVALID\t--lane は作業先が同じリポジトリのタスクだけ")
              and sorted(os.listdir(os.path.join(tmp, "own"))) == before
              and "status: todo" in run_task(wt1, "show", "T-100").stdout, r.stdout + r.stderr)


def test_lane_reservation() -> None:
    say("lanes の予約・結び付けと、tw claim --lane の予約の置き方・待機")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, wt2 = make_repo(os.path.join(tmp, "a"))
        commit_task(main_path, taskfile.Task("T-100", "1件目", "todo", "sonnet", "Y", (), BODY))
        commit_task(main_path, taskfile.Task("T-101", "2件目", "todo", "sonnet", "Y", (), BODY))
        r = run_task(wt1, "claim", "T-100", "--lane")
        check("--lane の着手のあと起点に予約が1件", r.returncode == 0 and lanes.read_reservation(wt1, wt1) == "T-100", r.stdout + r.stderr)
        res_dir = lanes.sub_dir(lanes.RESERVATIONS_DIR_NAME, wt1)
        check("予約は起点ごとに1ファイル", len(os.listdir(res_dir)) == 1)
        lane2 = os.path.join(os.path.realpath(os.path.join(tmp, "a")), "t-101")
        r = run_task(wt1, "claim", "T-101", "--lane", env={"TW_LANE_RESERVATION_WAIT": "0"})
        check("予約が残ったままの2件目は INVALID（終了コード3）で何も作らない",
              r.returncode == 3 and r.stdout.startswith("INVALID\t") and "T-100" in r.stdout
              and not os.path.lexists(lane2) and lanes.read_lane("T-101", wt1) is None, r.stdout + r.stderr)
        check("別の起点の予約には影響されない", lanes.read_reservation(wt2, wt1) is None)

        check("消費は1回だけ成功", [lanes.consume_reservation(wt1, wt1), lanes.consume_reservation(wt1, wt1)] == ["T-100", None])
        r = run_task(wt1, "claim", "T-101", "--lane", env={"TW_LANE_RESERVATION_WAIT": "0"})
        check("消費のあとは次の --lane が通る", r.returncode == 0 and os.path.isdir(lane2), r.stdout + r.stderr)

        lanes.consume_reservation(wt1, wt1)
        lanes.write_reservation("T-100", wt1, wt1, now=1000.0)
        check("期限切れの予約は無いものとして削除される",
              lanes.read_reservation(wt1, wt1, now=1000.0 + lanes.RESERVATION_TTL_DEFAULT + 1) is None
              and not os.listdir(res_dir))
        lanes.write_reservation("T-999", wt1, wt1)
        check("先のレーンが無い予約は消費されず削除される",
              lanes.consume_reservation(wt1, wt1) is None and not os.listdir(res_dir))

        lanes.write_reservation("T-100", wt1, wt1)
        lanes.bind_run("run1", "T-100", wt1)
        lanes.bind_run("run2", "T-101", wt1)
        got = lanes.lane_of_run("run1", wt1)
        check("実行の ID からレーンを引ける", got is not None and got.task_id == "T-100" and lanes.lane_of_run("none", wt1) is None)
        lanes.delete_lane("T-100", wt1)
        check("delete_lane で予約と結び付けも消える（別タスクのは残る）",
              lanes.read_reservation(wt1, wt1) is None and lanes.lane_of_run("run1", wt1) is None
              and lanes.lane_of_run("run2", wt1) is not None)


def test_lane_redirect() -> None:
    say("task.py: 起点から ID を渡したレーンのタスクは、cwd を変えずレーンの作業ツリーを対象に動く")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, wt2 = make_repo(os.path.join(tmp, "a"))
        commit_task(main_path, taskfile.Task("T-100", "並行", "todo", "sonnet", "Y", (), BODY))
        commit_task(main_path, taskfile.Task("T-101", "並行でない", "todo", "sonnet", "Y", (), BODY))
        lane = os.path.join(os.path.realpath(os.path.join(tmp, "a")), "t-100")
        run_task(wt1, "claim", "T-100", "--lane")
        run_task(wt1, "claim", "T-101")

        def same(label: str, *args: str) -> None:
            from_origin = run_task(wt1, *args)
            from_lane = run_task(lane, *args)
            check(label, from_origin.returncode == from_lane.returncode == 0 and from_origin.stdout == from_lane.stdout
                  and not from_origin.stdout.startswith("NOT_OWNER"), from_origin.stdout + from_origin.stderr + "|" + from_lane.stdout)

        same("起点からの plan-check がレーンからと同じ出力", "plan-check", "T-100")
        same("起点からの plan-phases がレーンからと同じ出力", "plan-phases", "T-100", "--through", "計画")
        same("起点からの relay がレーンからと同じ出力", "relay", "T-100", "再開")
        r = run_task(wt2, "plan-check", "T-100")
        check("起点でもレーンでもない作業ツリーからは今までどおり NOT_OWNER",
              r.returncode == 4 and r.stdout.strip() == "NOT_OWNER\tT-100", r.stdout + r.stderr)
        r = run_task(wt1, "plan-check", "T-101")
        check("レーンでないタスクは起点のままで動く", r.returncode == 0 and not r.stdout.startswith("NOT_OWNER"), r.stdout + r.stderr)
        r = run_task(wt1, "release", "T-100")
        check("起点からの release がレーン側の着手を消し、レーンを片付ける",
              r.returncode == 0 and not os.path.exists(lane) and ledger.open_claims(wt1) == ["T-101"], r.stdout + r.stderr)
        os.makedirs(lane)

        lanes.write_lane("T-7", lane, os.path.join(tmp, "gone"), "t-7", wt1)
        lanes.write_lane("T-8", lane, wt1, "t-8", wt1)
        lanes.write_lane("T-9", os.path.join(tmp, "no-lane"), wt1, "t-9", wt1)
        real = os.path.realpath
        check("redirect_target: 登録なしは今のまま", lanes.redirect_target("T-1", wt1) == wt1)
        check("redirect_target: 起点からはレーンへ", real(lanes.redirect_target("T-8", wt1)) == real(lane))
        check("redirect_target: 起点が消えていれば無関係の作業ツリーからもレーンへ", real(lanes.redirect_target("T-7", wt2)) == real(lane))
        check("redirect_target: 起点が残っていて無関係なら今のまま", lanes.redirect_target("T-8", wt2) == wt2)
        check("redirect_target: レーンの中からは今のまま", lanes.redirect_target("T-8", lane) == lane)
        check("redirect_target: レーンの作業ツリーが無ければ今のまま", lanes.redirect_target("T-9", wt1) == wt1)


def _release_lane_setup(tmp: str, changes: bool = True) -> tuple[str, str, str, str]:
    """`(本体, 起点, レーン, 主ブランチの木をそろえた起点)`。レーンに コミット済み・追跡済みの変更・未追跡 の3つを作る。"""
    main_path, wt1, _ = make_repo(os.path.join(tmp, "a"), branch="切らない")
    commit_task(main_path, taskfile.Task("T-100", "並行で進める", "todo", "sonnet", "Y", (), BODY))
    git(wt1, "merge", "-q", "--ff-only", "main")
    r = run_task(wt1, "claim", "T-100", "--lane")
    lane = r.stdout.splitlines()[0].rsplit("lane=", 1)[1]
    if changes:
        write(os.path.join(lane, "committed.txt"), "c1\n")
        git(lane, "add", "committed.txt")
        git(lane, "commit", "-q", "-m", "レーンのコミット")
        write(os.path.join(lane, "committed.txt"), "c1\nc2\n")
        write(os.path.join(lane, "untracked.txt"), "u\n")
    return main_path, wt1, lane, lane


def _lane_traces_of(main_path: str, lane: str) -> list[str]:
    left = []
    if os.path.exists(lane):
        left.append("dir")
    if lane in git(main_path, "worktree", "list", "--porcelain").stdout:
        left.append("worktree")
    if git(main_path, "branch", "--list", "t-100").stdout.strip():
        left.append("branch")
    if lanes.read_lane("T-100", main_path) is not None:
        left.append("registry")
    return left


def test_release_lane_retires() -> None:
    say("task.py release・hold: レーンの変更を patch に退避し、作業ツリー・枝・登録簿を消す")
    for verb in ("release", "hold"):
        with tempfile.TemporaryDirectory() as tmp:
            main_path, wt1, lane, _ = _release_lane_setup(tmp)
            if verb == "release":
                r = run_task(wt1, "release", "T-100")
            else:
                reason = write(os.path.join(tmp, "reason.md"), "判断待ち\n")
                unlock = write(os.path.join(tmp, "unlock.md"), "人が決めたら外す\n")
                r = run_task(wt1, "hold", "T-100", "--reason-file", reason, "--unlock-file", unlock)
            lines = r.stdout.splitlines()
            patch_lines = [l for l in lines if l.startswith("LANE_PATCH\tT-100\t")]
            check(f"{verb}: LANE_PATCH と LANE_REMOVED が出て、LEFTOVER は出ない",
                  r.returncode == 0 and len(patch_lines) == 1 and f"LANE_REMOVED\tT-100\t{lane}" in lines
                  and "LEFTOVER" not in r.stdout, r.stdout + r.stderr)
            check(f"{verb}: 作業ツリー・枝・登録簿のどれも残らない", _lane_traces_of(main_path, lane) == [],
                  str(_lane_traces_of(main_path, lane)))
            patch = patch_lines[0].split("\t")[2] if patch_lines else ""
            check(f"{verb}: patch は台帳の根の lane-patches の下にある",
                  os.path.isfile(patch) and os.path.dirname(patch) == os.path.join(ledger.ledger_root(wt1), "lane-patches"), patch)
            apply_dir = os.path.join(tmp, "apply")
            git(main_path, "worktree", "add", "-q", "--detach", apply_dir, "main")
            applied = git(apply_dir, "apply", patch)
            got = {}
            for name in ("committed.txt", "untracked.txt"):
                p = os.path.join(apply_dir, name)
                got[name] = open(p, encoding="utf-8").read() if os.path.exists(p) else None
            check(f"{verb}: patch を主ブランチの木へ git apply すると3つの変更が戻る",
                  applied.returncode == 0 and got == {"committed.txt": "c1\nc2\n", "untracked.txt": "u\n"},
                  applied.stderr + str(got))

    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, lane, _ = _release_lane_setup(tmp, changes=False)
        r = run_task(wt1, "release", "T-100")
        check("変更の無いレーンは patch を作らずに消える",
              r.returncode == 0 and "LANE_PATCH" not in r.stdout and f"LANE_REMOVED\tT-100\t{lane}" in r.stdout
              and _lane_traces_of(main_path, lane) == [], r.stdout + r.stderr)

    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, lane, _ = _release_lane_setup(tmp)
        write(os.path.join(ledger.ledger_root(wt1), "lane-patches"), "塞ぐ")
        r = run_task(wt1, "release", "T-100")
        check("patch を保存できなければ LANE_KEPT で作業ツリーを残す",
              r.returncode == 0 and f"LANE_KEPT\tT-100\t{lane}\t" in r.stdout and "LANE_REMOVED" not in r.stdout
              and os.path.exists(os.path.join(lane, "untracked.txt"))
              and _lane_traces_of(main_path, lane) == ["dir", "worktree", "branch", "registry"], r.stdout + r.stderr)

    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _ = make_repo(os.path.join(tmp, "a"))
        commit_task(main_path, taskfile.Task("T-100", "既存タスク", "todo", "sonnet", "Y", (), BODY))
        run_task(wt1, "claim", "T-100")
        write(os.path.join(wt1, "leftover.txt"), "x\n")
        r = run_task(wt1, "release", "T-100")
        check("レーンでないタスクの解放の出力は変わらない",
              r.stdout.splitlines() == ["RELEASED\tT-100", "LEFTOVER\tT-100\t1"], r.stdout)


def _unclaim(wt: str, task_id: str = "T-100") -> None:
    bd_id = tw_base.bd_task_id(task_id)
    beads.run_ok(wt, ["unclaim", bd_id], tw_base.actor(wt))


def test_status_lanes_and_stale_release() -> None:
    say("task.py status --lanes: レーンを ACTIVE・LEFTOVER・GONE で一覧する。着手の記録が無いレーンへの release は片付けて NOT_CLAIMED")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _ = make_repo(os.path.join(tmp, "a"), branch="切らない")
        r = run_task(wt1, "status", "--lanes")
        check("レーンが無ければ出力は空", r.returncode == 0 and r.stdout == "", r.stdout + r.stderr)
        plain = run_task(wt1, "status").stdout
        commit_task(main_path, taskfile.Task("T-100", "並行で進める", "todo", "sonnet", "Y", (), BODY))
        git(wt1, "merge", "-q", "--ff-only", "main")
        lane = run_task(wt1, "claim", "T-100", "--lane").stdout.splitlines()[0].rsplit("lane=", 1)[1]
        row = lambda state: f"LANE\tT-100\t{state}\t{lane}\t{os.path.realpath(wt1)}"
        r = run_task(wt1, "status", "--lanes")
        check("着手中のレーンは ACTIVE", r.returncode == 0 and r.stdout.splitlines() == [row("ACTIVE")], r.stdout + r.stderr)
        _unclaim(lane)
        r = run_task(wt1, "status", "--lanes")
        check("着手の記録だけが無いレーンは LEFTOVER", r.stdout.splitlines() == [row("LEFTOVER")], r.stdout + r.stderr)
        check("--lanes を付けない status に LANE 行は出ない", "LANE\t" not in run_task(wt1, "status").stdout
              and "LANE\t" not in plain)

        write(os.path.join(lane, "committed.txt"), "c\n")
        write(os.path.join(lane, "untracked.txt"), "u\n")
        r = run_task(wt1, "release", "T-100")
        lines = r.stdout.splitlines()
        check("LEFTOVER のレーンへの release は退避・削除してから NOT_CLAIMED（最後の行）",
              r.returncode == 0 and any(l.startswith("LANE_PATCH\tT-100\t") for l in lines) and f"LANE_REMOVED\tT-100\t{lane}" in lines
              and lines[-1] == "NOT_CLAIMED\tT-100" and _lane_traces_of(main_path, lane) == [], r.stdout + r.stderr)
        check("片付けたあとの status --lanes は空", run_task(wt1, "status", "--lanes").stdout == "")

        lane = run_task(wt1, "claim", "T-100", "--lane").stdout.splitlines()[0].rsplit("lane=", 1)[1]
        _unclaim(lane)
        shutil.rmtree(lane)
        r = run_task(wt1, "status", "--lanes")
        check("作業ツリーのディレクトリが無いレーンは GONE", r.stdout.splitlines() == [row("GONE")], r.stdout + r.stderr)
        r = run_task(wt1, "release", "T-100")
        check("GONE のレーンへの release は登録簿を外して NOT_CLAIMED",
              r.returncode == 0 and "LANE_PATCH" not in r.stdout and r.stdout.splitlines()[-1] == "NOT_CLAIMED\tT-100"
              and f"LANE_REMOVED\tT-100\t{lane}" in r.stdout and _lane_traces_of(main_path, lane) == [], r.stdout + r.stderr)

        lane = run_task(wt1, "claim", "T-100", "--lane").stdout.splitlines()[0].rsplit("lane=", 1)[1]
        _unclaim(lane)
        write(os.path.join(lane, "kept.txt"), "k\n")
        git(lane, "add", "kept.txt")
        git(lane, "commit", "-q", "-m", "枝にだけ残るコミット")
        shutil.rmtree(lane)
        r = run_task(wt1, "release", "T-100")
        patches = [l.split("\t")[2] for l in r.stdout.splitlines() if l.startswith("LANE_PATCH\tT-100\t")]
        check("GONE でも枝にだけ残るコミットは patch に退避してから枝を消す",
              r.returncode == 0 and len(patches) == 1 and os.path.isfile(patches[0]) and "kept.txt" in open(patches[0], encoding="utf-8").read()
              and f"LANE_REMOVED\tT-100\t{lane}" in r.stdout and r.stdout.splitlines()[-1] == "NOT_CLAIMED\tT-100", r.stdout + r.stderr)


TESTS = (
    test_status_lanes_and_stale_release,
    test_release_lane_retires,
    test_lane_redirect,
    test_claim_lane,
    test_lane_reservation,
    test_lane_registry_and_path,
    test_claim_creates_work_tree,
    test_brief_head_fixed_lines,
    test_hold_requires_unlock_condition,
    test_done_commits_since_claim,
    test_done_single_worktree,
    test_done_required_lines,
    test_claim_and_release_single_worktree,
    test_hold,
    test_unlock_after_metadata,
    test_edit_refuses_loopable_n_while_claimed,
    test_new_and_status_single_worktree,
    test_status_priority_order,
    test_status_unlockable,
    test_draft_register_and_refuse_claim,
    test_draft_intake_request,
    test_draft_work_repo_only_plan,
    test_new_parallel_no_collision,
)


if __name__ == "__main__":
    refuse_direct_run()

