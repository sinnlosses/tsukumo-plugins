from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile

from selftest_support import RESULT_FULL, check, git, refuse_direct_run, say, weight, write  # noqa: E402
import beads  # noqa: E402
import doc_budget  # noqa: E402
import taskfile  # noqa: E402
from selftest_body import INTERVENTION, UNLOCK, task_body  # noqa: E402
from selftest_fixtures import BODY, PLANNED_BODY, _claim_work_and_done, claimed_work_tree, commit_task, issue_count, make_repo, make_submodule_repo, drift_submodule, metadata, run_task, set_metadata, set_acceptance_directly, set_plan_directly, shown, shown_body  # noqa: E402


@weight(21)
def test_edit_and_plan_check() -> None:
    say("task.py edit・plan-check: ## やること を作業より先に書いたかを知らせる")
    planned = task_body([("書く", "")])
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, wt2 = make_repo(tmp)
        for tid in ("T-100", "T-101", "T-102", "T-103", "T-105", "T-106"):
            commit_task(main_path, taskfile.Task(tid, "やることの順", "todo", "sonnet", "Y", (), BODY))

        def reset(tid: str) -> None:
            git(wt1, "checkout", "--", ".")
            git(wt1, "clean", "-fdq")

        run_task(wt1, "claim", "T-100")
        inner_body = write(os.path.join(wt1, "plan-body.md"), planned)
        r = run_task(wt1, "edit", "T-100", "--body-file", inner_body)
        text = shown(wt1, "T-100")
        check("edit が本文を書き換える", r.returncode == 0 and r.stdout.strip() == "EDITED\tT-100"
              and "1. 書く" in text and "\nstatus: todo\n" in text, r.stdout + r.stderr + text)
        write(os.path.join(wt1, "work.txt"), "x\n")
        r = run_task(wt1, "edit", "T-100", "--body-file", "-", stdin=planned.replace("1. 書く", "1. 書き直す"))
        check("一度書いたあとの書き直しは作業の後でも拒まない", r.returncode == 0
              and r.stdout.strip() == "EDITED\tT-100", r.stdout + r.stderr)
        r = run_task(wt1, "plan-check", "T-100")
        check("作業より先に書けば PLAN_FIRST（渡した本文のファイル・後の書き直しは数えない）",
              r.returncode == 0 and r.stdout.strip() == "PLAN_FIRST\tT-100", r.stdout + r.stderr)
        r = run_task(wt2, "plan-check", "T-100")
        check("自分の印が無ければ NOT_OWNER（終了コード4）", r.returncode == 4 and r.stdout.strip() == "NOT_OWNER\tT-100", r.stdout)
        reset("T-100")

        run_task(wt1, "claim", "T-101")
        write(os.path.join(wt1, "work.txt"), "x\n")
        r = run_task(wt1, "plan-check", "T-101")
        check("書かずに作業へ進むと PLAN_NOT_FIRST missing", r.returncode == 0
              and r.stdout.strip() == "PLAN_NOT_FIRST\tT-101\tmissing", r.stdout + r.stderr)
        r = run_task(wt1, "edit", "T-101", "--body-file", "-", stdin=planned)
        check("作業のあとの初回の記入は WORK_BEFORE_PLAN で拒み、書き込まない（終了コード4）", r.returncode == 4
              and r.stdout.startswith("WORK_BEFORE_PLAN\tT-101\t") and "--after-work" in r.stdout
              and "1. 書く" not in shown(wt1, "T-101"), r.stdout + r.stderr)
        r = run_task(wt1, "plan-check", "T-101")
        check("拒んだあとは印を残さない（missing のまま）", r.stdout.strip() == "PLAN_NOT_FIRST\tT-101\tmissing", r.stdout)
        r = run_task(wt1, "edit", "T-101", "--after-work", "--body-file", "-", stdin=planned)
        check("--after-work なら書き込み、EDITED に続けて PLAN_AFTER_WORK を出す（終了コード0）", r.returncode == 0
              and r.stdout.splitlines() == ["EDITED\tT-101", "PLAN_AFTER_WORK\tT-101\t作業の後に書いた"], r.stdout + r.stderr)
        r = run_task(wt1, "plan-check", "T-101")
        check("作業のあとで書くと PLAN_NOT_FIRST after-work", r.returncode == 0
              and r.stdout.strip() == "PLAN_NOT_FIRST\tT-101\tafter-work", r.stdout + r.stderr)
        reset("T-101")

        run_task(wt1, "claim", "T-102")
        set_plan_directly(wt1, "T-102", "### 1. 直に書く\n")
        r = run_task(wt1, "plan-check", "T-102")
        check("edit を通さずに書くと PLAN_NOT_FIRST unrecorded", r.returncode == 0
              and r.stdout.strip() == "PLAN_NOT_FIRST\tT-102\tunrecorded", r.stdout + r.stderr)
        set_plan_directly(wt1, "T-102", "1. フェーズの無い計画\n")
        r = run_task(wt1, "plan-check", "T-102")
        check("フェーズの読めない計画は PLAN_NOT_FIRST steps（書き直しの経路）", r.returncode == 0
              and r.stdout.strip() == "PLAN_NOT_FIRST\tT-102\tsteps", r.stdout + r.stderr)
        reset("T-102")

        run_task(wt1, "claim", "T-105")
        r = run_task(wt1, "edit", "T-105", "--after-work", "--body-file", "-", stdin=planned)
        r2 = run_task(wt1, "plan-check", "T-105")
        check("作業の前なら --after-work を付けても first", r.returncode == 0 and r.stdout.strip() == "EDITED\tT-105"
              and r2.stdout.strip() == "PLAN_FIRST\tT-105", r.stdout + r2.stdout + r.stderr)
        reset("T-105")

        run_task(wt1, "claim", "T-106")
        fielded = task_body([
            ("書く", "- 触るファイル: `src/a.py`"),
            ("文書", "- 前の段: なし\n- 触るファイル: `docs/`"),
            ("試す", "- 前の段: なし\n- 触るファイル: `src/a.py`"),
            ("合わせる", "x"),
        ])
        r = run_task(wt1, "edit", "T-106", "--body-file", "-", stdin=fielded.replace("- 前の段: なし\n- 触るファイル: `docs/`", "- 前の段: 2"))
        check("フェーズの欄の誤った計画は edit が終了コード2で拒む", r.returncode == 2 and "フェーズ 2" in r.stderr, r.stdout + r.stderr)
        run_task(wt1, "edit", "T-106", "--body-file", "-", stdin=fielded)
        r = run_task(wt1, "plan-check", "T-106")
        check("plan-check は1行目のあとに並列の組と、触るファイルの重なりで外した組と、フェーズごとの待つフェーズを出す", r.returncode == 0
              and r.stdout.splitlines() == [
                  "PLAN_FIRST\tT-106", "PARALLEL\tT-106\t1,2", "PARALLEL\tT-106\t2,3", "SERIAL\tT-106\t1,3\tsrc/a.py",
                  "STEP\tT-106\t1\tなし", "STEP\tT-106\t2\tなし", "STEP\tT-106\t3\t1", "STEP\tT-106\t4\t2,3",
              ], r.stdout + r.stderr)
        none_steps = [
            ("書く", "- 触るファイル: `src/a.py`"),
            ("撮る", "- 前の段: なし\n- 触るファイル: なし"),
            ("試す", "- 前の段: なし\n- 触るファイル: `src/a.py`"),
            ("合わせる", "x"),
        ]
        none_plan = task_body(none_steps)
        none_named = task_body(none_steps, ["docs/"])
        r = run_task(wt1, "edit", "T-106", "--body-file", "-", stdin=none_plan)
        check("触るファイルが なし のフェーズを含む計画を edit が受ける", r.returncode == 0
              and r.stdout.strip() == "EDITED\tT-106", r.stdout + r.stderr)
        r = run_task(wt1, "plan-check", "T-106")
        check("なし のフェーズは欄があって何とも重ならず、並列の組に入る", r.returncode == 0
              and r.stdout.splitlines() == [
                  "PLAN_FIRST\tT-106", "PARALLEL\tT-106\t1,2", "PARALLEL\tT-106\t2,3", "SERIAL\tT-106\t1,3\tsrc/a.py",
                  "STEP\tT-106\t1\tなし", "STEP\tT-106\t2\tなし", "STEP\tT-106\t3\t1", "STEP\tT-106\t4\t2,3",
              ], r.stdout + r.stderr)
        r = run_task(wt1, "edit", "T-106", "--body-file", "-", stdin=none_plan.replace("触るファイル: なし", "触るファイル: なしです"))
        check("パスのコンマ区切りでも なし でもない値はこれまでの文言で拒む", r.returncode == 2
              and "フェーズ 2 の `- 触るファイル:` は `` `パス` `` のコンマ区切り: なしです" in r.stderr, r.stdout + r.stderr)
        r = run_task(main_path, "new", "--summary", "触らないフェーズ", "--difficulty", "sonnet", "--loopable", "Y",
                     "--body-file", "-", stdin=none_named)
        check("触るファイルが なし のフェーズを含む計画を new が受ける", r.returncode == 0 and r.stdout.startswith("CREATED\t"),
              r.stdout + r.stderr)
        subprocess.run(["bd", "create", "--id", "t-none", "--title", "取り込み", "--silent"], cwd=main_path,
                       capture_output=True, text=True)
        r = run_task(main_path, "adopt", "T-NONE", "--difficulty", "sonnet", "--loopable", "Y", "--body-file", "-",
                     stdin=none_named)
        check("触るファイルが なし のフェーズを含む計画を adopt が受ける", r.returncode == 0 and r.stdout.startswith("ADOPTED\t"),
              r.stdout + r.stderr)
        reset("T-106")

        run_task(wt1, "claim", "T-103")
        write(os.path.join(wt1, "work.txt"), "x\n")
        git(wt1, "add", "work.txt")
        git(wt1, "commit", "-q", "-m", "作業")
        r = run_task(wt1, "edit", "T-103", "--body-file", "-", stdin=planned)
        check("claim 後にコミットしてからの初回の記入も拒む", r.returncode == 4
              and r.stdout.startswith("WORK_BEFORE_PLAN\tT-103\t"), r.stdout + r.stderr)
        run_task(wt1, "edit", "T-103", "--after-work", "--body-file", "-", stdin=planned)
        r = run_task(wt1, "plan-check", "T-103")
        check("claim 後にコミットしてから書いても after-work", r.stdout.strip() == "PLAN_NOT_FIRST\tT-103\tafter-work", r.stdout)

        other = planned.replace("## 目的・背景\nx", "## 目的・背景\n別のタスクの目的")
        r = run_task(wt1, "edit", "T-103", "--body-file", "-", stdin=other)
        check("別のタスクの本文は FRAME_CHANGED（終了コード4）で拒み、書き込まない", r.returncode == 4
              and r.stdout.startswith("FRAME_CHANGED\tT-103\t") and "--change-frame" in r.stdout
              and "別のタスクの目的" not in shown(wt1, "T-103"), r.stdout + r.stderr)
        r = run_task(wt1, "edit", "T-103", "--change-frame", "--body-file", "-", stdin=other)
        check("--change-frame を付ければ書き込む", r.returncode == 0 and r.stdout.startswith("EDITED\tT-103")
              and "別のタスクの目的" in shown(wt1, "T-103"), r.stdout + r.stderr)
        r = run_task(wt1, "edit", "T-103", "--body-file", "-", stdin=other.replace("1. 書く", "1. 直す"))
        check("## やること だけの書き換えは通る", r.returncode == 0 and r.stdout.startswith("EDITED\tT-103"),
              r.stdout + r.stderr)

        r = run_task(wt1, "edit", "T-103", "--body-file", "-", stdin="---\nid: T-103\n---\n\n" + planned)
        check("edit は front matter 付きを剥がし方つきで拒む（終了コード2）",
              r.returncode == 2 and "front matter" in r.stderr and "## " in r.stderr, r.stdout + r.stderr)
        r = run_task(wt1, "edit", "T-103", "--body-file", "-", stdin=planned + "\n## 結果\n\nx\n")
        check("edit は ## 結果 を拒む（終了コード2）", r.returncode == 2, r.stdout + r.stderr)


@weight(4)
def test_edit_section() -> None:
    say("task.py edit --section: 指した節の中身だけを置き換える")
    purpose = "文中の `## やること` は境目でない\nx"
    mentions = task_body(purpose=purpose)
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _wt2 = make_repo(tmp)
        for tid in ("T-110", "T-111"):
            commit_task(main_path, taskfile.Task(tid, "節だけ", "todo", "sonnet", "Y", (), mentions))

        def read(tid: str) -> str:
            return "".join(l for l in shown(wt1, tid).splitlines(keepends=True) if not l.startswith("updated: "))

        run_task(wt1, "claim", "T-110")
        run_task(wt1, "claim", "T-111")
        before = read("T-110")
        for label, plan in (("フェーズの無い", "- x\n"), ("`### 1.` から始まらない", "### 2. 書く\n")):
            r = run_task(wt1, "edit", "T-110", "--section", "やること", "--body-file", "-", stdin=plan)
            check(f"{label} ## やること は終了コード2と理由で拒み、書き込まない", r.returncode == 2
                  and "### 1." in r.stderr and read("T-110") == before, r.stdout + r.stderr)
        r = run_task(wt1, "edit", "T-110", "--section", "やること", "--body-file", "-", stdin="### 1. 書く\n\n- x\n")
        after = read("T-110")
        want = before.replace("## やること\n\n## 完了条件", "## やること\n\n### 1. 書く\n\n- x\n\n## 完了条件")
        check("節だけが置き換わり、ほかの節は1バイトも変わらない（文中の `## やること` は境目に数えない）",
              r.returncode == 0 and r.stdout.strip() == "EDITED\tT-110" and after == want and after != before,
              r.stdout + r.stderr + after)
        r = run_task(wt1, "plan-check", "T-110")
        check("--section の記入も作業より先なら PLAN_FIRST", r.stdout.strip() == "PLAN_FIRST\tT-110", r.stdout + r.stderr)
        r = run_task(wt1, "edit", "T-110", "--section", "## やること", "--body-file", "-", stdin="### 1. y\n")
        check("節名は `## ` 付きでも受け、2回目の書き直しもできる", r.returncode == 0 and "### 1. y\n\n## 完了条件" in read("T-110"),
              r.stdout + r.stderr)
        mid = read("T-110")
        for name in ("ほげ", "結果"):
            r = run_task(wt1, "edit", "T-110", "--section", name, "--body-file", "-", stdin="x\n")
            check(f"枠に無い見出し {name} は書き込まずに拒む（終了コード2）",
                  r.returncode == 2 and "usage:" in r.stderr and read("T-110") == mid, r.stdout + r.stderr)
        r = run_task(wt1, "edit", "T-110", "--section", "決まっていること", "--body-file", "-", stdin="- 括弧なし\n")
        check("全角括弧を省いた見出し「決まっていること」は「決まっていること（蒸し返さない）」に当たり、書き込む",
              r.returncode == 0 and "- 括弧なし" in read("T-110"), r.stdout + r.stderr)
        mid = read("T-110")
        r = run_task(wt1, "edit", "T-110", "--section", "やること", "--body-file", "-", stdin="a\n## 完了条件\nb\n")
        check("中身に `## ` で始まる行があれば書き込まずに拒む（終了コード2）",
              r.returncode == 2 and "usage:" in r.stderr and read("T-110") == mid, r.stdout + r.stderr)
        r = run_task(wt1, "edit", "T-110", "--section", "完了条件", "--body-file", "-", stdin="別の条件\n")
        check("枠の節を変えれば FRAME_CHANGED（終了コード4）で拒む", r.returncode == 4
              and r.stdout.startswith("FRAME_CHANGED\tT-110\t") and read("T-110") == mid, r.stdout + r.stderr)
        r = run_task(wt1, "edit", "T-110", "--section", "完了条件", "--change-frame", "--body-file", "-", stdin="別の条件\n")
        check("--change-frame を付ければ書き込む", r.returncode == 0 and "別の条件" in read("T-110"), r.stdout + r.stderr)
        r = run_task(wt1, "edit", "T-110", "--section", "やること")
        check("--section だけで --body-file が無ければ拒む（終了コード2）", r.returncode == 2, r.stdout + r.stderr)
        mid = read("T-110")
        for flags in (("--section", "やること"), ()):
            r = run_task(wt1, "edit", "T-110", *flags, "--body-file", "-", stdin="  \n\n")
            check(f"空白だけの --body-file（{' '.join(flags) or '本文全体'}）は書き込まずに拒む（終了コード2）",
                  r.returncode == 2 and "usage:" in r.stderr and read("T-110") == mid, r.stdout + r.stderr)

        write(os.path.join(wt1, "work.txt"), "x\n")
        r = run_task(wt1, "edit", "T-111", "--section", "やること", "--body-file", "-", stdin="### 1. z\n")
        check("作業のあとの初回の記入は WORK_BEFORE_PLAN（終了コード4）で拒み、書き込まない", r.returncode == 4
              and r.stdout.startswith("WORK_BEFORE_PLAN\tT-111\t") and "### 1. z" not in read("T-111"), r.stdout + r.stderr)
        r = run_task(wt1, "edit", "T-111", "--section", "やること", "--after-work", "--body-file", "-", stdin="### 1. z\n")
        r2 = run_task(wt1, "plan-check", "T-111")
        check("--after-work なら書き込み、印は after-work", r.returncode == 0
              and r.stdout.splitlines()[:2] == ["EDITED\tT-111", "PLAN_AFTER_WORK\tT-111\t作業の後に書いた"]
              and r2.stdout.strip() == "PLAN_NOT_FIRST\tT-111\tafter-work", r.stdout + r2.stdout + r.stderr)

        r = run_task(wt1, "edit", "T-110", "--section", "注意", "--body-file", "-", stdin="- 引き継ぎ\n")
        r2 = run_task(wt1, "plan-check", "T-110")
        check("作業のあとでも ## やること を変えない --section 注意 は拒まず、記録も変えない", r.returncode == 0
              and r.stdout.strip() == "EDITED\tT-110" and "- 引き継ぎ" in read("T-110")
              and r2.stdout.strip() == "PLAN_FIRST\tT-110", r.stdout + r2.stdout + r.stderr)
        stdin = shown_body(wt1, "T-110").replace("- 引き継ぎ", "- 別の引き継ぎ")
        r = run_task(wt1, "edit", "T-110", "--body-file", "-", stdin=stdin)
        r2 = run_task(wt1, "plan-check", "T-110")
        check("本文ごと渡しても ## やること が同じなら同じ", r.returncode == 0 and r.stdout.strip() == "EDITED\tT-110"
              and "- 別の引き継ぎ" in read("T-110") and r2.stdout.strip() == "PLAN_FIRST\tT-110", r.stdout + r2.stdout + r.stderr)


@weight(4)
def test_edit_keeps_plan_sections() -> None:
    say("task.py edit: ## やること の書き直しで作業先・名指すファイルの小見出しが落ちるのは終了コード2で拒む")
    other = "/tmp/other-repo"
    step = "### 1. 書く\n\nx\n"
    repo = f"{taskfile.PLAN_WORK_REPO_HEADING}\n- `{other}`\n"
    files = f"{taskfile.PLAN_FILES_HEADING}\n- `a.txt`\n"
    repo_name, files_name = taskfile.PLAN_WORK_REPO_HEADING, taskfile.PLAN_FILES_HEADING
    refused = (
        ("作業先だけ落ちる", step + files, [repo_name]),
        ("名指すファイルだけ落ちる", step + repo, [files_name]),
        ("両方落ちる", step, [repo_name, files_name]),
        ("作業先の見出しに空白が無い", step + f"###作業先\n- `{other}`\n" + files, [repo_name]),
        ("作業先の見出しが全角スペース", step + f"###　作業先\n- `{other}`\n" + files, [repo_name]),
        ("作業先の見出しに : が付く", step + f"### 作業先:\n- `{other}`\n" + files, [repo_name]),
        ("名指すファイルの見出しが割れる", step + repo + "### 名指す ファイル\n- `a.txt`\n", [files_name]),
    )
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _wt2 = make_repo(tmp)
        commit_task(main_path, taskfile.Task("T-120", "別リポジトリ", "todo", "sonnet", "Y", (), task_body([("書く", "x")], ["a.txt"], other)))
        commit_task(main_path, taskfile.Task("T-121", "同じリポジトリ", "todo", "sonnet", "Y", (), task_body([("書く", "x")], ["a.txt"])))
        run_task(wt1, "claim", "T-120")
        run_task(wt1, "claim", "T-121")
        before = shown(wt1, "T-120")
        before_body = shown_body(wt1, "T-120")
        for label, plan, names in refused:
            want = "・".join(names) + " が落ちている"
            r = run_task(wt1, "edit", "T-120", "--section", "やること", "--body-file", "-", stdin=plan)
            check(f"{label} --section やること は終了コード2で、落ちた見出しを理由に出し、書き込まない",
                  r.returncode == 2 and r.stderr.startswith("usage:") and want in r.stderr and shown(wt1, "T-120") == before,
                  r.stdout + r.stderr)
            whole = taskfile.replace_section(before_body, taskfile.PLAN_HEADING, plan)
            r = run_task(wt1, "edit", "T-120", "--body-file", "-", stdin=whole)
            check(f"{label} 本文ごとの --body-file も終了コード2で、落ちた見出しを理由に出し、書き込まない",
                  r.returncode == 2 and r.stderr.startswith("usage:") and want in r.stderr and shown(wt1, "T-120") == before,
                  r.stdout + r.stderr)

        def reason(task_id: str, plan: str) -> str:
            r = run_task(wt1, "edit", task_id, "--section", "やること", "--body-file", "-", stdin=plan)
            return r.stderr if r.returncode == 2 else f"拒まれていない: {r.stdout}{r.stderr}"

        no_range, unreadable = "NO_RANGE", "unreadable"
        text = reason("T-120", step + files)
        check("作業先だけ落ちた理由は NO_RANGE を言い、名指すファイルの影響は言わない", no_range in text and unreadable not in text, text)
        text = reason("T-120", step + repo)
        check("作業先のあるタスクで名指すファイルだけ落ちた理由は unreadable を言い、NO_RANGE・別のリポジトリは言わない",
              unreadable in text and no_range not in text and "別のリポジトリ" not in text, text)
        text = reason("T-120", step)
        check("両方落ちた理由は NO_RANGE と unreadable の両方を言う", no_range in text and unreadable in text, text)
        text = reason("T-121", step)
        check("作業先の無いタスクで名指すファイルが落ちた理由は unreadable を言い、NO_RANGE・別のリポジトリは言わない",
              unreadable in text and no_range not in text and "別のリポジトリ" not in text, text)

        r = run_task(wt1, "edit", "T-120", "--section", "やること", "--body-file", "-", stdin="### 1. 書く\n\ny\n\n" + repo + files)
        check("節を残してフェーズの中身だけ変える書き直しは通る", r.returncode == 0 and r.stdout.startswith("EDITED\tT-120"), r.stdout + r.stderr)
        r = run_task(wt1, "edit", "T-120", "--section", "やること", "--body-file", "-", stdin=files + repo + step)
        check("節をフェーズの前へ動かす書き直しは、見出しが残っていれば通る", r.returncode == 0 and r.stdout.startswith("EDITED\tT-120"), r.stdout + r.stderr)
        moved = f"{taskfile.PLAN_WORK_REPO_HEADING}\n- `/tmp/moved-repo`\n"
        r = run_task(wt1, "edit", "T-120", "--section", "やること", "--body-file", "-", stdin=step + moved + files)
        check("作業先のパスを書き換える書き直しは落ちではないので通る", r.returncode == 0 and "/tmp/moved-repo" in shown(wt1, "T-120"),
              r.stdout + r.stderr)

        r = run_task(wt1, "edit", "T-121", "--section", "やること", "--body-file", "-", stdin="### 1. 書く\n\nz\n\n" + files)
        check("書き直し前に ### 作業先 が無い本文は、無いまま書き直しても通る", r.returncode == 0 and r.stdout.startswith("EDITED\tT-121"),
              r.stdout + r.stderr)
        r = run_task(wt1, "edit", "T-121", "--section", "注意", "--body-file", "-", stdin="- 引き継ぎ\n")
        r2 = run_task(wt1, "edit", "T-121", "--summary", "別の要約")
        check("## やること を変えない tw edit は通る", r.returncode == 0 and r2.returncode == 0, r.stdout + r.stderr + r2.stdout + r2.stderr)


@weight(13)
def test_edit_deps() -> None:
    say("task.py edit --add-deps・--remove-deps: 台帳の依存を後から変える")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _wt2 = make_repo(tmp)

        def new() -> str:
            r = run_task(wt1, "new", "--summary", "x", "--difficulty", "sonnet", "--loopable", "Y",
                         "--body-file", "-", stdin=PLANNED_BODY)
            return r.stdout.split("\t")[1]

        def read(tid: str) -> str:
            return shown(wt1, tid)

        def body_of(text: str) -> str:
            return text.split("\n---\n", 1)[1]

        def ready(tid: str) -> str:
            for line in run_task(wt1, "status").stdout.splitlines():
                cols = line.split("\t")
                if cols[0] == tid:
                    return cols[5]
            return ""

        a, b, c, d = new(), new(), new(), new()
        r = run_task(wt1, "edit", b, "--add-deps", a)
        check("--add-deps で依存が入り、status が BLOCKED になる", r.returncode == 0 and r.stdout.strip() == f"EDITED\t{b}"
              and f"dependencies: [{a}]" in read(b) and ready(b) == f"BLOCKED:{a}", r.stdout + r.stderr + read(b))
        before = read(b)
        r = run_task(wt1, "edit", b, "--add-deps", a)
        check("すでにある依存の追加は通り、重ならない", r.returncode == 0 and read(b) == before, r.stdout + r.stderr)
        r = run_task(wt1, "edit", c, "--add-deps", f"{a},{b}")
        check("2件を一度に足せる", r.returncode == 0 and ready(c) in (f"BLOCKED:{a},{b}", f"BLOCKED:{b},{a}"),
              r.stdout + r.stderr + read(c))
        r = run_task(wt1, "edit", b, "--remove-deps", a)
        check("--remove-deps で外れ、READY に戻る", r.returncode == 0 and ready(b) == "READY", r.stdout + r.stderr)
        check("本文は変わらない", body_of(read(b)) == body_of(before))
        run_task(wt1, "edit", d, "--add-deps", c)

        snapshot = {t: read(t) for t in (a, b, c, d)}
        for label, args in (
            ("自分自身", (a, "--add-deps", a)),
            ("存在しない ID", (a, "--add-deps", "T-999")),
            ("形の違う ID", (a, "--add-deps", "xyz")),
            ("依存にない ID の削除", (a, "--remove-deps", b)),
            ("追加と削除に同じ ID", (a, "--add-deps", b, "--remove-deps", b)),
            ("直接の循環（C は B に依存済み）", (b, "--add-deps", c)),
            ("間接の循環（D→C→A に A→D）", (a, "--add-deps", d)),
        ):
            r = run_task(wt1, "edit", *args)
            check(f"{label}は終了コード2で拒み、何も書かない", r.returncode == 2 and "usage:" in r.stderr
                  and {t: read(t) for t in (a, b, c, d)} == snapshot, r.stdout + r.stderr)
        r = run_task(wt1, "edit", a, "--add-deps", d)
        check("循環の文言に道が出る", f"{a}→{d}→{c}→{a}" in r.stderr, r.stderr)
        r = run_task(wt1, "edit", a, "--add-deps", f"{b},{d}")
        check("追加の一部が循環なら全体を書かない",r.returncode == 2 and read(a) == snapshot[a], r.stdout + r.stderr)

        r = run_task(wt1, "edit", a)
        check("直すものが無ければ終了コード2", r.returncode == 2, r.stdout + r.stderr)
        r = run_task(wt1, "edit", a, "--section", "やること", "--add-deps", b)
        check("--body-file 無しの --section は終了コード2", r.returncode == 2 and read(a) == snapshot[a], r.stdout + r.stderr)
        r = run_task(wt1, "edit", b, "--add-deps", a, "--body-file", "-", stdin=body_of(read(b)).lstrip("\n"))
        check("--body-file と一緒に渡せば両方が反映される", r.returncode == 0 and f"dependencies: [{a}]" in read(b),
              r.stdout + r.stderr)

        commit_task(main_path, taskfile.Task("T-900", "終わり", "done", "sonnet", "Y", (), BODY))
        r = run_task(wt1, "edit", b, "--remove-deps", a, "--add-deps", "T-900")
        check("done のタスクへの依存は足せる（解決済みなので READY のまま）", r.returncode == 0 and ready(b) == "READY",
              r.stdout + r.stderr)


@weight(1)
def test_plan_phases_ids() -> None:
    say("taskfile.work_plan_phases: フェーズの id が impl-1…・accept の順で並び、steps に retrospect があれば続く")
    specs = (
        taskfile.PlanStep("a", (), ("x",)),
        taskfile.PlanStep("b", (1,), ("y",)),
    )
    result, error = taskfile.work_plan_phases(specs, taskfile.FLOW_DELEGATE, taskfile.PLAN_REGISTERED_STATE, None, ())
    ids = [p["id"] for p in result["phases"]] if result else []
    check("既定は実装のフェーズが impl-n、後のフェーズが accept・ship の順", ids == ["impl-1", "impl-2", "accept", "ship"],
          f"{ids} {error}")
    check("名前は {id, name} の name に残る", result is not None and result["phases"][0] == {"id": "impl-1", "name": "a"}, str(result))
    steps = (taskfile.STEP_IMPLEMENT, taskfile.STEP_ACCEPT, taskfile.STEP_RETRO, taskfile.STEP_SHIP)
    result, error = taskfile.work_plan_phases(specs, taskfile.FLOW_DELEGATE, taskfile.PLAN_REGISTERED_STATE, None, (), steps)
    ids = [p["id"] for p in result["phases"]] if result else []
    check("steps に retrospect があれば accept の後ろに出る", ids == ["impl-1", "impl-2", "accept", "retrospect", "ship"],
          f"{ids} {error}")


@weight(1)
def test_plan_phases_pstack() -> None:
    say("taskfile.work_plan_phases: flow=pstack は設計・実装・検証・マージで、範囲は設計から検証まで")
    one = (taskfile.PlanStep("a", (), ("x",)),)
    three = (
        taskfile.PlanStep("a", (), ("x",)),
        taskfile.PlanStep("b", (), ("y",)),
        taskfile.PlanStep("c", (1, 2), ("z",)),
    )
    registered = taskfile.PLAN_REGISTERED_STATE
    delegate = taskfile.FLOW_DELEGATE

    def flat_ids(result):
        return [p["id"] for entry in result["phases"] for p in (entry if isinstance(entry, list) else [entry])]

    for specs, count in ((one, 3), (three, 5)):
        result, error = taskfile.work_plan_phases(specs, delegate, registered, None, (), ("x:lint",), task_flow="pstack")
        check(f"実装のフェーズが{len(specs)}つ: レビュー・振り返りが無く、steps は読まない",
              result is not None and flat_ids(result)[0] == "architect" and flat_ids(result)[-2:] == ["verify", "ship"]
              and "accept" not in flat_ids(result) and "retrospect" not in flat_ids(result), f"{result} {error}")
        check(f"実装のフェーズが{len(specs)}つ: delegatedRange は first 0・count {count}",
              result is not None and result["delegatedRange"] == {"first": 0, "count": count}, str(result))
    written, _ = taskfile.work_plan_phases(one, delegate, taskfile.PLAN_WRITTEN_STATE, None, (), task_flow="pstack")
    check("計画が要るときは plan が設計の前で、first は設計の位置",
          written is not None and flat_ids(written) == ["plan", "architect", "impl-1", "verify", "ship"]
          and written["delegatedRange"] == {"first": 1, "count": 3}, str(written))
    plain, _ = taskfile.work_plan_phases(one, delegate, registered, None, (), widen_range=True)
    check("flow=script の出力は今のまま", plain is not None and flat_ids(plain) == ["impl-1", "accept", "ship"]
          and plain["delegatedRange"] == {"first": 0, "count": 2}, str(plain))


@weight(1)
def test_plan_phases_widen_range() -> None:
    say("taskfile.work_plan_phases: widen_range で実装の直後に続くレビュー・振り返りも delegatedRange の count に数える")
    serial = (
        taskfile.PlanStep("a", (), ("x",)),
        taskfile.PlanStep("b", (1,), ("y",)),
    )
    parallel = (
        taskfile.PlanStep("a", (), ("x",)),
        taskfile.PlanStep("b", (), ("y",)),
        taskfile.PlanStep("c", (1, 2), ("z",)),
    )
    registered = taskfile.PLAN_REGISTERED_STATE
    delegate = taskfile.FLOW_DELEGATE

    def run(specs, flow=delegate, state=registered, steps=(), widen=True, titles=None):
        result, error = taskfile.work_plan_phases(specs, flow, state, None, (), steps, widen_range=widen, titles=titles)
        return result or {"error": error}

    def flat_ids(result):
        return [p["id"] for entry in result["phases"] for p in (entry if isinstance(entry, list) else [entry])]

    narrow = run(serial, widen=False)
    wide = run(serial)
    check("widen_range 無しは実装のフェーズだけ", narrow.get("delegatedRange") == {"first": 0, "count": 2}, str(narrow))
    check("既定の並びはレビューの1つを足す", wide.get("delegatedRange") == {"first": 0, "count": 3}, str(wide))
    with_retro = run(serial, steps=(taskfile.STEP_IMPLEMENT, taskfile.STEP_ACCEPT, taskfile.STEP_RETRO, taskfile.STEP_SHIP))
    check("retrospect を明示した並びはレビュー・振り返りの2つを足す",
          with_retro.get("delegatedRange") == {"first": 0, "count": 4}, str(with_retro))
    check("phases の id の並びは widen_range で変わらない", flat_ids(narrow) == flat_ids(wide), f"{narrow} {wide}")
    written = run(serial, state=taskfile.PLAN_WRITTEN_STATE)
    check("計画のフェーズがある並びは first が 1", written.get("delegatedRange") == {"first": 1, "count": 3}, str(written))
    grouped = run(parallel)
    check("並列の群は平らにした要素の数で数える",
          grouped.get("delegatedRange") == {"first": 0, "count": 4} and isinstance(grouped["phases"][0], list), str(grouped))
    accept_only = run(serial, steps=(taskfile.STEP_IMPLEMENT, taskfile.STEP_ACCEPT, taskfile.STEP_SHIP))
    check("レビューだけの並びは1つ足す", accept_only.get("delegatedRange") == {"first": 0, "count": 3}, str(accept_only))
    retro_only = run(serial, steps=(taskfile.STEP_IMPLEMENT, taskfile.STEP_RETRO, taskfile.STEP_SHIP))
    check("振り返りだけの並びは1つ足す", retro_only.get("delegatedRange") == {"first": 0, "count": 3}, str(retro_only))
    custom_steps = (taskfile.STEP_IMPLEMENT, "x:lint", taskfile.STEP_ACCEPT, "gone", taskfile.STEP_SHIP)
    broken = run(serial, steps=custom_steps, titles={"x:lint": "静的検査"})
    check("間に独自のフェーズが入れば数えない", broken.get("delegatedRange") == {"first": 0, "count": 2}, str(broken))
    check("独自のフェーズは id が全名・名前が title の1フェーズで、titles に無い値はフェーズにならない",
          broken.get("phases", [])[2:] == [{"id": "x:lint", "name": "静的検査"}, {"id": "accept", "name": "レビュー"},
                                           {"id": "ship", "name": "マージ"}], str(broken))
    untitled = run(serial, steps=custom_steps)
    check("titles を渡さなければ独自のフェーズもフェーズにならず、範囲は切れない",
          flat_ids(untitled) == ["impl-1", "impl-2", "accept", "ship"] and untitled.get("delegatedRange") == {"first": 0, "count": 3},
          str(untitled))
    through, error = taskfile.work_plan_phases(serial, delegate, registered, "x:lint", (), custom_steps, widen_range=True,
                                               titles={"x:lint": "静的検査"})
    check("--through は独自のフェーズの全名で指せる", through is not None and through["current"] == 3, f"{through} {error}")
    missing = run((), state=taskfile.PLAN_MISSING_STATE)
    check("計画が未確定なら count を出さない", missing.get("delegatedRange") == {"first": 1}, str(missing))
    other = run(serial, flow=taskfile.FLOW_MAIN)
    check(f"{taskfile.FLOW_MAIN} の流れは範囲を出さない", "delegatedRange" not in other, str(other))


@weight(4)
def test_direct_removed() -> None:
    say("task.py new・edit・adopt・claim・status: 近道（--direct）は引数の誤りで、旧い label direct:Y は INVALID にせず claim も direct= を出さない")
    body = task_body([("書く", "x")], ["shared.txt"])
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _wt2 = make_repo(tmp)
        commit_task(main_path, taskfile.Task("T-100", "旧い近道の印", "todo", "haiku", "Y", (), BODY))
        labeled = subprocess.run(["bd", "update", beads.to_bd_id("T-100"), "--add-label", "direct:Y"],
                                 cwd=main_path, capture_output=True, text=True)
        check("旧い label を足せる", labeled.returncode == 0, labeled.stdout + labeled.stderr)
        r = run_task(wt1, "new", "--summary", "x", "--difficulty", "haiku", "--loopable", "Y", "--direct",
                     "--body-file", "-", stdin=body)
        check("new --direct は引数の誤り", r.returncode == 2 and r.stdout == "" and "--direct" in r.stderr, r.stdout + r.stderr)
        r = run_task(wt1, "edit", "T-100", "--direct", "Y")
        check("edit --direct は引数の誤り", r.returncode == 2 and r.stdout == "" and "--direct" in r.stderr, r.stdout + r.stderr)
        r = run_task(wt1, "adopt", "T-100", "--difficulty", "haiku", "--loopable", "Y", "--direct", "--body-file", "-", stdin=body)
        check("adopt --direct は引数の誤り", r.returncode == 2 and r.stdout == "" and "--direct" in r.stderr, r.stdout + r.stderr)
        r = run_task(wt1, "status", "--check")
        check("旧い label direct:Y があっても status --check は OK", r.returncode == 0 and r.stdout.strip() == "OK", r.stdout + r.stderr)
        r = run_task(wt1, "claim", "T-100")
        check("旧い label があっても claim は direct= の列を出さない",
              r.stdout.startswith("CLAIMED\tT-100\t") and "direct=" not in r.stdout, r.stdout + r.stderr)


@weight(4)
def test_warn_main_only_tool() -> None:
    say("task.py new・edit: loopable Y の計画のフェーズにメインだけの道具の名があれば WARN_MAIN_ONLY_TOOL を出す")
    tool_body = task_body([("確かめる", "`Workflow` と `ScheduleWakeup` と Workflow を使う")], ["shared.txt"])
    plain_body = task_body([("書く", "x")], ["shared.txt"])

    def warned(r: subprocess.CompletedProcess) -> bool:
        return r.returncode == 0 and "WARN_MAIN_ONLY_TOOL\t" in r.stderr

    with tempfile.TemporaryDirectory() as tmp:
        _main_path, wt1, _wt2 = make_repo(tmp)
        base = ("--summary", "x", "--difficulty", "sonnet")
        r = run_task(wt1, "new", *base, "--loopable", "Y", "--body-file", "-", stdin=tool_body)
        task_id = r.stdout.split("\t")[1]
        check("loopable Y の new は名を出た順に重ねず標準エラーへ知らせ、拒まない",
              warned(r) and f"WARN_MAIN_ONLY_TOOL\t{task_id}\tWorkflow,ScheduleWakeup\t" in r.stderr, r.stdout + r.stderr)
        r = run_task(wt1, "new", *base, "--loopable", "N", "--body-file", "-", stdin=tool_body)
        check("loopable N では出ない", r.returncode == 0 and "WARN_MAIN_ONLY_TOOL" not in r.stderr, r.stdout + r.stderr)
        r = run_task(wt1, "new", *base, "--loopable", "N", "--body-file", "-", stdin=plain_body)
        plain_id = r.stdout.split("\t")[1]
        r = run_task(wt1, "edit", plain_id, "--loopable", "Y")
        check("名の無い計画の edit --loopable Y は出ない", r.returncode == 0 and "WARN_MAIN_ONLY_TOOL" not in r.stderr, r.stdout + r.stderr)
        r = run_task(wt1, "edit", plain_id, "--body-file", "-", stdin=tool_body)
        check("loopable Y の課題の ## やること を名のある計画に直す edit は出す", warned(r), r.stdout + r.stderr)
        r = run_task(wt1, "edit", plain_id, "--loopable", "N")
        check("edit --loopable N は出ない", r.returncode == 0 and "WARN_MAIN_ONLY_TOOL" not in r.stderr, r.stdout + r.stderr)
        r = run_task(wt1, "edit", plain_id, "--loopable", "Y")
        check("名のある計画を loopable Y に直す edit は出す", warned(r), r.stdout + r.stderr)

    only_in_files = task_body([("書く", "x")], ["Monitor.md"], "/tmp/Workflow")
    check("名指すファイル・作業先の小見出しの節にだけある名は数えない", taskfile.main_only_tools(only_in_files) == (),
          str(taskfile.main_only_tools(only_in_files)))
    parts = task_body([("書く", "WORKFLOW.md と Workflows と MonitorX と monitor と xWorkflow")], [])
    check("語の一部・大文字小文字違いは数えない", taskfile.main_only_tools(parts) == (), str(taskfile.main_only_tools(parts)))


@weight(2)
def test_warn_red_step() -> None:
    say("task.py new・edit・plan-check: 最後でないフェーズが赤で終わる書き方なら WARN_RED_STEP を出す")
    red = task_body([("検査を足す", "先に検査を足す（この時点では赤になる）"), ("部品を足す", "部品を並べる")], ["shared.txt"])
    same_step = task_body([("検査と部品", "先にテストを書いて赤のままでないか確かめ、緑にする"), ("確かめる", "x")], ["shared.txt"])
    last_only = task_body([("書く", "x"), ("検査", "赤のまま残さない")], ["shared.txt"])
    check("赤で終わる最後でないフェーズの番号を返す", taskfile.red_steps(red) == (1,), str(taskfile.red_steps(red)))
    check("同じフェーズに緑にする語があれば返さない", taskfile.red_steps(same_step) == (), str(taskfile.red_steps(same_step)))
    check("最後のフェーズは数えない", taskfile.red_steps(last_only) == (), str(taskfile.red_steps(last_only)))

    with tempfile.TemporaryDirectory() as tmp:
        _main_path, wt1, _wt2 = make_repo(tmp)
        base = ("--summary", "x", "--difficulty", "sonnet", "--loopable", "N")
        r = run_task(wt1, "new", *base, "--body-file", "-", stdin=red)
        task_id = r.stdout.split("\t")[1]
        check("new は標準エラーに知らせ、拒まない",
              r.returncode == 0 and f"WARN_RED_STEP\t{task_id}\t1\t" in r.stderr, r.stdout + r.stderr)
        r = run_task(wt1, "new", *base, "--body-file", "-", stdin=same_step)
        check("緑にする語のある計画では出ない", r.returncode == 0 and "WARN_RED_STEP" not in r.stderr, r.stdout + r.stderr)

        calm = run_task(wt1, "new", *base, "--body-file", "-", stdin=same_step)
        calm_id = calm.stdout.split("\t")[1]
        run_task(wt1, "claim", calm_id)
        r = run_task(wt1, "edit", calm_id, "--body-file", "-", stdin=red)
        check("edit は ## やること を赤で終わる書き方に変えると知らせ、拒まない",
              r.returncode == 0 and f"WARN_RED_STEP\t{calm_id}\t1\t" in r.stderr, r.stdout + r.stderr)
        r = run_task(wt1, "plan-check", calm_id)
        check("plan-check は標準エラーに知らせ、終了コードは0のまま",
              r.returncode == 0 and f"WARN_RED_STEP\t{calm_id}\t1\t" in r.stderr and "WARN_RED_STEP" not in r.stdout,
              r.stdout + r.stderr)


@weight(2)
def test_warn_plan_uncovered_and_relay_keys() -> None:
    say("task.py new・edit・relay: 引かれていない完了条件は最後のフェーズへ足して警告し、relay は鍵なしで鍵の一覧を出す")
    body = task_body(
        [("書く", "- 満たす完了条件: 1"), ("確かめる", "x")], ["shared.txt"], acceptance="1. a\n2. b\n3. c"
    )
    fixed, filled = taskfile.fill_uncovered(body)
    check("欠けた行を最後のフェーズの欄に足し、足した番号を返す",
          filled == (2, 3) and "### 2. 確かめる\n- 満たす完了条件: 2,3\n" in fixed, fixed)
    check("欠けの無い本文は変えない", taskfile.fill_uncovered(fixed) == (fixed, ()), fixed)
    unknown = body.replace("- 満たす完了条件: 1", "- 満たす完了条件: 1,9")
    check("完了条件に無い行を引けば今までどおり拒む", taskfile.coverage_refusal(unknown) is not None, str(unknown))

    with tempfile.TemporaryDirectory() as tmp:
        _main_path, wt1, _wt2 = make_repo(tmp)
        base = ("--summary", "x", "--difficulty", "sonnet", "--loopable", "N")
        r = run_task(wt1, "new", *base, "--body-file", "-", stdin=body)
        task_id = r.stdout.split("\t")[1]
        check("new は拒まず、標準エラーに足した行を知らせる",
              r.returncode == 0 and f"WARN_PLAN_UNCOVERED\t{task_id}\t2,3\t" in r.stderr, r.stdout + r.stderr)
        check("本文には最後のフェーズへ足した欄が書かれる", "- 満たす完了条件: 2,3" in shown_body(wt1, task_id), shown_body(wt1, task_id))
        r = run_task(wt1, "plan-check", task_id)
        check("足したあとの計画に PLAN_UNCOVERED は出ない", "PLAN_UNCOVERED" not in r.stdout, r.stdout + r.stderr)
        r = run_task(wt1, "edit", task_id, "--body-file", "-", stdin=body)
        check("edit も書き直した ## やること の欠けを足して知らせる",
              r.returncode == 0 and f"WARN_PLAN_UNCOVERED\t{task_id}\t2,3\t" in r.stderr, r.stdout + r.stderr)
        r = run_task(wt1, "new", *base, "--body-file", "-", stdin=unknown)
        check("存在しない行を引く new は拒む", r.returncode == 2, r.stdout + r.stderr)

        r = run_task(wt1, "relay", task_id)
        check("鍵が1つも無ければ NONE", r.returncode == 0 and r.stdout == f"NONE\t{task_id}\n", r.stdout + r.stderr)
        run_task(wt1, "claim", task_id)
        run_task(wt1, "relay", task_id, "実装", "--body-file", "-", stdin="x\n")
        run_task(wt1, "relay", task_id, "確かめ方", "--body-file", "-", stdin="y\n")
        run_task(wt1, "relay", task_id, "直し", "--body-file", "-", stdin="z\n")
        run_task(wt1, "relay", task_id, "直し", "--body-file", "-", stdin="\n")
        r = run_task(wt1, "relay", task_id)
        check("鍵なしは書いた鍵の一覧（消した鍵を除く）を出す",
              r.returncode == 0 and r.stdout == f"KEYS\t{task_id}\t実装,確かめ方\n", r.stdout + r.stderr)


def _git_repo_with(path: str, name: str) -> str:
    os.makedirs(path)
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.email", "test@example.com")
    git(path, "config", "user.name", "test")
    write(os.path.join(path, name), "x\n")
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "init")
    return path


def _name_of(cwd: str, env: dict[str, str], path: str) -> str:
    """`repos.name_of` を子プロセスで引く（`repos.toml` の配置先を環境で差し替えるため）。"""
    core = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core")
    code = f"import sys; sys.path.insert(0, {core!r}); import repos; print(repos.name_of({cwd!r}, {path!r}))"
    return subprocess.run([sys.executable, "-c", code], cwd=cwd, capture_output=True, text=True, env={**os.environ, **env}).stdout.strip()


def _fix_times(cwd: str, env: dict[str, str], task_id: str) -> tuple[str, str]:
    """`material.work_repo_fix_times` を子プロセスで引き、拾った件数と理由を返す。"""
    scripts = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "retrospect", "scripts")
    code = (f"import sys; sys.path.insert(0, {scripts!r}); import material; "
            f"t, e = material.work_repo_fix_times({cwd!r}, {task_id!r}); print(len(t)); print(e)")
    r = subprocess.run([sys.executable, "-c", code], cwd=cwd, capture_output=True, text=True, env={**os.environ, **env})
    lines = r.stdout.splitlines()
    return (lines[0], lines[1]) if len(lines) == 2 else (r.stdout, r.stderr)


def test_work_repo_name() -> None:
    say("task.py new・adopt・edit・claim・brief・finish: ### 作業先 を登録簿の名前で書け、登録簿に無い名前は終了コード2、パスが引けない名前は MISSING・終了コード6")
    with tempfile.TemporaryDirectory() as tmp:
        work_main, _, _ = make_repo(os.path.join(tmp, "work"), verify="`true`")
        registry = "\n[repos.plugins]\nland = \"ff\"\n\n[repos.sib]\n\n[repos.gone]\n"
        own_main, wt1, _ = make_repo(os.path.join(tmp, "own"), branch="切らない", verify="`true`", extra=registry)
        _git_repo_with(os.path.join(tmp, "own", "sib"), "shared.txt")
        xdg = os.path.join(tmp, "xdg")
        if os.environ.get("XDG_CONFIG_HOME") and os.path.isdir(os.environ["XDG_CONFIG_HOME"]):
            shutil.copytree(os.environ["XDG_CONFIG_HOME"], xdg)
        write(os.path.join(xdg, "tw", "repos.toml"), f"# 作業先の配置先\nplugins = \"{work_main}\"\n")
        env = {"XDG_CONFIG_HOME": xdg}

        def new(spec: str, cwd: str = wt1) -> subprocess.CompletedProcess:
            return run_task(cwd, "new", "--summary", f"作業先 {spec}", "--difficulty", "sonnet", "--loopable", "Y",
                            "--body-file", "-", stdin=task_body([("書く", "x")], ["shared.txt"], spec), env=env)

        made = new("plugins")
        check("登録簿の名前で repos.toml にパスがある作業先は new が通る", made.returncode == 0 and made.stdout.startswith("CREATED\t"),
              made.stdout + made.stderr)
        r = new("sib")
        check("repos.toml に無くても、ホームの本体の作業ツリーの親に同じ名前の git の根があれば new が通る",
              r.returncode == 0 and r.stdout.startswith("CREATED\t"), r.stdout + r.stderr)
        sib_id = r.stdout.split("\t")[1].strip()
        made_id = made.stdout.split("\t")[1].strip()
        check("new は登録簿の名前を metadata work_repo に書く",
              metadata(wt1, made_id).get("work_repo") == "plugins" and metadata(wt1, sib_id).get("work_repo") == "sib",
              f"{metadata(wt1, made_id)} {metadata(wt1, sib_id)}")
        r = new("gone")
        check("登録簿にあってパスが引けない名前は new が MISSING・終了コード6",
              r.returncode == 6 and r.stdout == "MISSING\t作業先 gone\n", r.stdout + r.stderr)
        r = new("nope")
        check("登録簿に無い名前は new が終了コード2で拒む", r.returncode == 2 and r.stderr.startswith("usage:") and "nope" in r.stderr,
              r.stdout + r.stderr)
        r = new(work_main)
        check("登録簿の名前のパスと同じ絶対パスは new が通る", r.returncode == 0, r.stdout + r.stderr)
        check("その絶対パスは metadata work_repo に登録簿の名前で書かれる",
              metadata(wt1, r.stdout.split("\t")[1].strip()).get("work_repo") == "plugins", r.stdout)
        check("その絶対パスは repos.name_of がその名前に解く", _name_of(wt1, env, work_main) == "plugins", _name_of(wt1, env, work_main))
        stray = _git_repo_with(os.path.join(tmp, "stray"), "shared.txt")
        r = new(stray)
        check("どの名前にも解けない絶対パスは今までどおり通る", r.returncode == 0 and _name_of(wt1, env, stray) == "None",
              r.stdout + r.stderr)
        check("どの名前にも解けない絶対パスは metadata work_repo に根のディレクトリ名で書かれる",
              metadata(wt1, r.stdout.split("\t")[1].strip()).get("work_repo") == "stray", r.stdout)
        r = run_task(wt1, "new", "--summary", "作業先なし", "--difficulty", "sonnet", "--loopable", "Y",
                     "--body-file", "-", stdin=task_body([("書く", "x")], ["shared.txt"]), env=env)
        bare_id = r.stdout.split("\t")[1].strip()
        check("### 作業先 が無い new は metadata work_repo を書かない", "work_repo" not in metadata(wt1, bare_id), str(metadata(wt1, bare_id)))
        r = run_task(wt1, "new", "--draft", "--summary", "ドラフト", "--difficulty", "sonnet", "--loopable", "Y", "--body-file", "-",
                     stdin=task_body([("書く", "x")], ["shared.txt"], "plugins"), env=env)
        check("new --draft も metadata work_repo を書く",
              r.returncode == 0 and metadata(wt1, r.stdout.split("\t")[1].strip()).get("work_repo") == "plugins", r.stdout + r.stderr)

        table = {l.split("\t")[0]: l.split("\t") for l in run_task(wt1, "status", env=env).stdout.split("\n---\n")[0].splitlines()}
        check("status の行は 9列目が作業先の名前、8列目は summary のまま・無ければ `-`",
              table[made_id][7:9] == ["作業先 plugins", "plugins"] and table[bare_id][7:9] == ["作業先なし", "-"], str(table))
        r = run_task(wt1, "find", "--repo", "plugins", env=env)
        check("find --repo は語も --kind も無くてもその作業先の READY だけを出す",
              r.returncode == 0 and r.stdout.startswith("MANY\t2\n") and "作業先 sib" not in r.stdout, r.stdout + r.stderr)
        r = run_task(wt1, "find", "作業先", "--repo", "sib", env=env)
        check("find <語> --repo は語と作業先の両方に当たるものだけ",
              r.stdout == f"FOUND\t{sib_id}\tY\t作業先 sib\n", r.stdout + r.stderr)
        r = run_task(wt1, "find", "sib", "--repo", "plugins", env=env)
        check("語が当たっても作業先が違えば外れ、find は NONE", r.stdout.startswith("NONE\t"), r.stdout + r.stderr)
        r = run_task(wt1, "find", "--repo", "どこにも無い", env=env)
        check("どれにも無い作業先は NONE", r.stdout.startswith("NONE\t"), r.stdout + r.stderr)
        r = run_task(wt1, "find", env=env)
        check("語・--kind・--repo のどれも無い find は終了コード2", r.returncode == 2, r.stdout + r.stderr)

        r = run_task(wt1, "edit", sib_id, "--body-file", "-", stdin=task_body([("書く", "y")], ["shared.txt"], "plugins"), env=env)
        check("edit が ## やること を別の名前へ書き直すと work_repo が更新される",
              r.returncode == 0 and metadata(wt1, sib_id).get("work_repo") == "plugins", r.stdout + r.stderr)
        r = run_task(wt1, "edit", sib_id, "--summary", "題だけ直す", env=env)
        check("## やること を変えない edit は work_repo に触らない",
              r.returncode == 0 and metadata(wt1, sib_id).get("work_repo") == "plugins", r.stdout + r.stderr)
        set_metadata(wt1, bare_id, "work_repo", "old")
        r = run_task(wt1, "edit", bare_id, "--body-file", "-", stdin=task_body([("書く", "z")], ["shared.txt"]), env=env)
        check("節の無い本文へ ## やること を書き直す edit は残った work_repo を消す",
              r.returncode == 0 and "work_repo" not in metadata(wt1, bare_id), r.stdout + r.stderr + str(metadata(wt1, bare_id)))
        r = run_task(wt1, "edit", made_id, "--body-file", "-", stdin=task_body([("書く", "x")], ["shared.txt"]), env=env)
        check("節を落とす edit は終了コード2で拒み、work_repo はそのまま",
              r.returncode == 2 and metadata(wt1, made_id).get("work_repo") == "plugins", r.stdout + r.stderr)

        subprocess.run(["bd", "create", "--id", "t-adopt", "--title", "取り込み", "--silent"], cwd=own_main, capture_output=True, text=True)
        r = run_task(own_main, "adopt", "T-ADOPT", "--difficulty", "sonnet", "--loopable", "Y", "--body-file", "-",
                     stdin=task_body([("書く", "x")], ["shared.txt"], "nope"), env=env)
        check("登録簿に無い名前は adopt が終了コード2で拒む", r.returncode == 2 and "nope" in r.stderr, r.stdout + r.stderr)
        r = run_task(own_main, "adopt", "T-ADOPT", "--difficulty", "sonnet", "--loopable", "Y", "--body-file", "-",
                     stdin=task_body([("書く", "x")], ["shared.txt"], "gone"), env=env)
        check("パスが引けない名前は adopt が MISSING・終了コード6", r.returncode == 6 and r.stdout == "MISSING\t作業先 gone\n",
              r.stdout + r.stderr)
        r = run_task(own_main, "adopt", "T-ADOPT", "--difficulty", "sonnet", "--loopable", "Y", "--body-file", "-",
                     stdin=task_body([("書く", "x")], ["shared.txt"], "plugins"), env=env)
        check("名前の作業先の adopt は metadata work_repo を書く",
              r.returncode == 0 and metadata(own_main, r.stdout.split("\t")[2].strip()).get("work_repo") == "plugins",
              r.stdout + r.stderr)

        task_id = made.stdout.split("\t")[1].strip()
        plan = task_body([("書く", "x")], ["shared.txt"], "nope")
        r = run_task(wt1, "edit", task_id, "--body-file", "-", stdin=plan, env=env)
        check("登録簿に無い名前へ書き直す edit は終了コード2で拒む", r.returncode == 2 and "nope" in r.stderr, r.stdout + r.stderr)
        r = run_task(wt1, "edit", task_id, "--body-file", "-", stdin=task_body([("書く", "x")], ["shared.txt"], "gone"), env=env)
        check("パスが引けない名前へ書き直す edit は MISSING・終了コード6", r.returncode == 6 and r.stdout == "MISSING\t作業先 gone\n",
              r.stdout + r.stderr)

        commit_task(own_main, taskfile.Task("T-900", "消えた作業先", "todo", "sonnet", "Y", (), task_body([("書く", "x")], ["shared.txt"], "gone")))
        r = run_task(wt1, "claim", "T-900", env=env)
        check("パスが引けない名前の claim は MISSING・終了コード6で、印を立てない",
              r.returncode == 6 and r.stdout == "MISSING\t作業先 gone\n" and "\nstatus: todo\n" in shown(wt1, "T-900"),
              r.stdout + r.stderr)

        r = run_task(wt1, "claim", task_id, env=env)
        check("名前の作業先のタスクを claim できる", r.returncode == 0 and r.stdout.startswith("CLAIMED\t"), r.stdout + r.stderr)
        check("claim は work_repo を変えない", metadata(wt1, task_id).get("work_repo") == "plugins", str(metadata(wt1, task_id)))
        r = run_task(wt1, "brief", "implementer", task_id, env=env)
        check("brief implementer は名前を作業先の根に解いて出す", r.returncode == 0 and work_main in r.stdout, r.stdout + r.stderr)
        branch = task_id.lower()
        work_tree = claimed_work_tree(work_main, branch)
        write(os.path.join(work_tree, "a.txt"), "x")
        git(work_tree, "add", "a.txt")
        git(work_tree, "commit", "-q", "-m", "a")
        r = run_task(wt1, "finish", task_id, "--result-file", "-", "--message", "x", stdin=RESULT_FULL, env=env)
        check("名前の作業先でも、枝が未合流なら finish は WORK_NOT_LANDED",
              r.returncode == 4 and r.stdout == f"WORK_NOT_LANDED\t{task_id}\t{work_main}\t{branch}\n", r.stdout + r.stderr)
        write(os.path.join(work_tree, "b.txt"), "x")
        git(work_tree, "add", "b.txt")
        git(work_tree, "commit", "-q", "-m", f"{task_id}: 直す")
        times, unread = _fix_times(wt1, env, task_id)
        check("material.py の作業先のコミットは名前の作業先でも件名のタスクIDを拾う", times == "1" and unread == "None",
              f"{times} {unread}")
        write(os.path.join(xdg, "tw", "repos.toml"), "")
        times, unread = _fix_times(wt1, env, task_id)
        check("名前のパスが引けなければ material.py の作業先のコミットは数えずに理由を返す",
              times == "0" and unread == "作業先 plugins のパスが引けない", f"{times} {unread}")
        r = run_task(wt1, "brief", "implementer", task_id, env=env)
        check("着手のあとで名前のパスが引けなくなれば brief は MISSING・終了コード6",
              r.returncode == 6 and "MISSING\t作業先 plugins" in r.stdout, r.stdout + r.stderr)

    with tempfile.TemporaryDirectory() as tmp:
        _main, wt1, _ = make_repo(tmp)
        r = run_task(wt1, "new", "--summary", "登録簿なし", "--difficulty", "sonnet", "--loopable", "Y", "--body-file", "-",
                     stdin=task_body([("書く", "x")], ["shared.txt"], "plugins"))
        check("登録簿の無い設定で名前を書いた new は終了コード2", r.returncode == 2 and "plugins" in r.stderr, r.stdout + r.stderr)


def test_lanes_pick() -> None:
    say("tw_lanes.pick_lanes: 名指すファイルが重ならない組を上限まで選び、外した理由を返す")
    import tw_lanes

    def cand(tid: str, files: list[str], work_repo: str | None = None, flow: str = "script") -> tuple:
        return (tid, f"題 {tid}", task_body([("書く", "x")], files, work_repo), flow)

    class _Pick:
        @staticmethod
        def pick_lanes(
            cands: list, limit: int, active: list, is_resumed=lambda tid: False, plan_skip=lambda tid: None
        ) -> tuple:
            return real.pick_lanes(cands, limit, active, is_resumed, plan_skip)

    real = tw_lanes
    tw_lanes = _Pick  # type: ignore[assignment]

    picked, skipped = tw_lanes.pick_lanes([cand("T-1", ["a.py"]), cand("T-2", ["b.py"])], 2, [])
    check("重ならない2件は上限 2 で2件とも選ぶ", [p[0] for p in picked] == ["T-1", "T-2"] and not skipped, f"{picked} {skipped}")
    _, skipped = tw_lanes.pick_lanes([cand("T-1", ["a.py"]), cand("T-2", ["a.py"])], 2, [])
    check("同じファイルは後ろが overlap:<先の ID>", skipped == [("T-2", "overlap:T-1")], str(skipped))
    _, skipped = tw_lanes.pick_lanes([cand("T-1", ["a/"]), cand("T-2", ["a/b.py"])], 2, [])
    check("ディレクトリの中のファイルは重なり", skipped == [("T-2", "overlap:T-1")], str(skipped))
    _, skipped = tw_lanes.pick_lanes([cand("T-1", ["a.py"], work_repo="/x")], 2, [])
    check("### 作業先 があれば work-repo", skipped == [("T-1", "work-repo")], str(skipped))
    _, skipped = tw_lanes.pick_lanes([cand("T-1", [])], 2, [])
    check("名指すファイルが無ければ no-files", skipped == [("T-1", "no-files")], str(skipped))
    _, skipped = tw_lanes.pick_lanes([cand("T-1", ["a.py"])], 2, [], lambda tid: True)
    check("再開があれば resume", skipped == [("T-1", "resume")], str(skipped))
    asked: list[str] = []
    tw_lanes.pick_lanes(
        [cand("T-1", ["a.py"], flow="pstack"), cand("T-2", []), cand("T-3", ["b.py"]), cand("T-4", ["c.py"])],
        1,
        [],
        lambda tid: asked.append(tid) or False,
    )
    check("再開の有無は手前の条件を通った候補だけ引く（外れた候補・上限の後ろは引かない）", asked == ["T-3"], str(asked))
    _, skipped = tw_lanes.pick_lanes([cand("T-1", ["a.py"], flow="pstack")], 2, [])
    check("着手の流れが pstack なら flow", skipped == [("T-1", "flow")], str(skipped))
    picked, skipped = tw_lanes.pick_lanes([cand("T-1", ["b.py"]), cand("T-2", ["a.py"]), cand("T-3", ["c.py"])], 1, [("T-9", ("a.py",))])
    check("進行中のレーンが1件・上限 1 は選べず、進行中のレーンとの重なりは出ない", not picked and not skipped, f"{picked} {skipped}")
    picked, skipped = tw_lanes.pick_lanes([cand("T-1", ["a.py"]), cand("T-2", ["b.py"]), cand("T-3", ["c.py"])], 2, [("T-9", ("a.py",))])
    check("進行中のレーンと重なるタスクは overlap:<そのレーンの ID>、次を選ぶ",
          [p[0] for p in picked] == ["T-2"] and skipped == [("T-1", "overlap:T-9")], f"{picked} {skipped}")
    picked, skipped = tw_lanes.pick_lanes([cand("T-1", ["a.py"]), cand("T-2", ["b.py"]), cand("T-3", ["c.py"])], 1, [])
    check("上限 1 は1件を選んだところで終える（残りは SKIP にも出ない）", [p[0] for p in picked] == ["T-1"] and not skipped, f"{picked} {skipped}")
    reasons = {"T-1": "plan-stale", "T-2": "plan-not-first", "T-3": "plan-uncovered"}
    picked, skipped = tw_lanes.pick_lanes(
        [cand("T-1", ["a.py"]), cand("T-2", ["b.py"]), cand("T-3", ["c.py"]), cand("T-4", ["a.py"])],
        2,
        [],
        plan_skip=reasons.get,
    )
    check("計画で外す理由がそのまま SKIP の理由になる",
          skipped == [("T-1", "plan-stale"), ("T-2", "plan-not-first"), ("T-3", "plan-uncovered")], str(skipped))
    check("計画で外した候補の名指すファイルは後ろの候補の overlap に数えない", [p[0] for p in picked] == ["T-4"], str(picked))
    asked = []
    tw_lanes.pick_lanes(
        [cand("T-1", ["a.py"], flow="pstack"), cand("T-2", []), cand("T-3", ["b.py"]), cand("T-4", ["c.py"]),
         cand("T-5", ["d.py"])],
        1,
        [],
        lambda tid: tid == "T-3",
        lambda tid: asked.append(tid),
    )
    check("計画で外す理由は手前の条件を通った候補でだけ引く", asked == ["T-4"], str(asked))


def _set_plan_base(main_path: str, task_id: str) -> None:
    """登録時の記録（`task_plan_base`）を主ブランチの先端で置く（`commit_task` は書かない）。"""
    set_metadata(main_path, task_id, beads.PLAN_BASE_KEY, git(main_path, "rev-parse", "main").stdout.strip())


def test_lanes_command() -> None:
    say("task.py lanes: PICK・SKIP・LANES を出し、設定の lanes が 1 なら LANES_OFF だけ。進行中のレーンの数だけ選ぶ数が減る")

    def add(main_path: str, count: int) -> None:
        for n in range(1, count + 1):
            body = task_body([("書く", "x")], [f"f{n}.py"])
            commit_task(main_path, taskfile.Task(f"T-10{n}", f"並行 {n}", "todo", "sonnet", "Y", (), body))
            _set_plan_base(main_path, f"T-10{n}")

    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, wt2 = make_repo(os.path.join(tmp, "p"), extra='lanes = "5"\n')

        def add_planned(tid: str, path: str, *, covers: str = "1", acceptance: str = "1. x", base: bool = True) -> None:
            body = task_body([("書く", f"`target_word` を直す\n- 満たす完了条件: {covers}")], [path], acceptance=acceptance)
            commit_task(main_path, taskfile.Task(tid, f"計画 {tid}", "todo", "sonnet", "Y", (), body))
            if base:
                _set_plan_base(main_path, tid)

        add_planned("T-101", "shared.txt")
        add_planned("T-102", "f2.py")
        add_planned("T-103", "f3.py", base=False)
        add_planned("T-104", "f4.py", base=False)
        set_metadata(main_path, "T-104", "task_plan", "first")
        add_planned("T-105", "f5.py", acceptance="1. x\n2. y")
        write(os.path.join(main_path, "shared.txt"), "line1\ntarget_word\n")
        git(main_path, "commit", "-q", "-am", "touch shared.txt")

        r = run_task(wt1, "lanes")
        check("計画の古い・未記録・覆いの欠けたタスクは理由つきの SKIP、残りが PICK",
              r.returncode == 0 and r.stdout.splitlines() == [
                  "PICK\tT-102\t計画 T-102", "PICK\tT-104\t計画 T-104",
                  "SKIP\tT-101\tplan-stale", "SKIP\tT-103\tplan-not-first", "SKIP\tT-105\tplan-uncovered",
                  "LANES\t2\t0\t5"], r.stdout + r.stderr)
        for origin, tid, word in ((wt1, "T-102", "PLAN_REGISTERED"), (wt2, "T-104", "PLAN_FIRST")):
            r = run_task(origin, "claim", tid, "--lane")
            lane = r.stdout.splitlines()[0].rsplit("lane=", 1)[1] if "lane=" in r.stdout else ""
            check(f"PICK の {tid} は --lane で着手できる", r.returncode == 0 and os.path.isdir(lane), r.stdout + r.stderr)
            r = run_task(lane or origin, "plan-check", tid)
            check(f"着手のあとの plan-check は {word}", r.stdout.startswith(f"{word}\t{tid}"), r.stdout + r.stderr)

    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _ = make_repo(os.path.join(tmp, "a"), extra='lanes = "2"\n')
        add(main_path, 3)
        r = run_task(wt1, "lanes")
        lines = r.stdout.splitlines()
        check("lanes 2・着手できる3件は PICK が2行で、3件目は出さず LANES 2 0 2",
              r.returncode == 0 and lines == ["PICK\tT-101\t並行 1", "PICK\tT-102\t並行 2", "LANES\t2\t0\t2"], r.stdout + r.stderr)
        r = run_task(wt1, "claim", "T-101", "--lane")
        check("起点から1件に着手できる", r.returncode == 0, r.stdout + r.stderr)
        r = run_task(wt1, "lanes")
        check("進行中のレーンが1件なら PICK は1行で LANES 1 1 2",
              r.returncode == 0 and r.stdout.splitlines() == ["PICK\tT-102\t並行 2", "LANES\t1\t1\t2"], r.stdout + r.stderr)

    for extra in ("", 'lanes = "1"\n'):
        with tempfile.TemporaryDirectory() as tmp:
            main_path, wt1, _ = make_repo(os.path.join(tmp, "b"), extra=extra)
            add(main_path, 2)
            r = run_task(wt1, "lanes")
            check(f"lanes が既定か 1（{extra.strip() or '設定なし'}）なら LANES_OFF だけ",
                  r.returncode == 0 and r.stdout == "LANES_OFF\n", r.stdout + r.stderr)

    with tempfile.TemporaryDirectory() as tmp:
        _, wt1, _ = make_repo(os.path.join(tmp, "c"), extra='lanes = "2"\n')
        r = run_task(wt1, "lanes")
        check("候補が無ければ LANES 0 0 2・終了コード0", r.returncode == 0 and r.stdout == "LANES\t0\t0\t2\n", r.stdout + r.stderr)


def test_lanes_epic() -> None:
    say("task.py lanes --epic: そのエピックの子だけを候補にし、エピックでない ID は終了コード2")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _ = make_repo(tmp, extra='lanes = "2"\n')
        for n in range(1, 4):
            body = task_body([("書く", "x")], [f"f{n}.py"])
            commit_task(main_path, taskfile.Task(f"T-10{n}", f"並行 {n}", "todo", "sonnet", "Y", (), body))
            _set_plan_base(main_path, f"T-10{n}")
        made = [run_task(wt1, "epic", "new", "--summary", title).stdout.split("\t") for title in ("束ね", "空の束")]
        epic, empty = (fields[1].strip() for fields in made)
        for task_id in ("T-102", "T-103"):
            r = run_task(wt1, "edit", task_id, "--epic", epic)
            check(f"足場の edit --epic が通る（{task_id}）", r.returncode == 0, r.stdout + r.stderr)

        r = run_task(wt1, "lanes", "--epic", epic)
        check("--epic の PICK は子だけで、子でないタスクは SKIP にも出ない", r.returncode == 0
              and r.stdout.splitlines() == ["PICK\tT-102\t並行 2", "PICK\tT-103\t並行 3", "LANES\t2\t0\t2"],
              r.stdout + r.stderr)
        r = run_task(wt1, "lanes")
        check("--epic の無い lanes はエピックによらず一覧の順", r.returncode == 0
              and r.stdout.splitlines() == ["PICK\tT-101\t並行 1", "PICK\tT-102\t並行 2", "LANES\t2\t0\t2"],
              r.stdout + r.stderr)
        r = run_task(wt1, "lanes", "--epic", "T-101")
        check("--epic にタスクの ID は終了コード2", r.returncode == 2 and r.stdout == "", r.stdout + r.stderr)
        r = run_task(wt1, "lanes", "--epic", empty)
        check("子の無いエピックは LANES 0 0 2", r.returncode == 0 and r.stdout == "LANES\t0\t0\t2\n", r.stdout + r.stderr)


TESTS = (
    test_lanes_command,
    test_lanes_epic,
    test_lanes_pick,
    test_work_repo_name,
    test_warn_red_step,
    test_warn_plan_uncovered_and_relay_keys,
    test_direct_removed,
    test_warn_main_only_tool,
    test_plan_phases_ids,
    test_plan_phases_widen_range,
    test_plan_phases_pstack,
    test_edit_and_plan_check,
    test_edit_deps,
    test_edit_section,
    test_edit_keeps_plan_sections,
)


if __name__ == "__main__":
    refuse_direct_run()

