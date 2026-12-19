from __future__ import annotations

import os
import subprocess
import sys
import tempfile

from selftest_support import check, git, refuse_direct_run, say, write  # noqa: E402
import beads  # noqa: E402
import taskfile  # noqa: E402
import tw_accept  # noqa: E402
from selftest_body import task_body  # noqa: E402
from selftest_fixtures import PLANNED_BODY, claimed_work_tree, commit_task, flow_rows, make_repo, run_task  # noqa: E402


def _claimed_repo(tmp: str, format_command: str = "`true`", body: str = PLANNED_BODY) -> str:
    main_path, wt1, _wt2 = make_repo(tmp, branch="切らない", verify="`true`", format_command=format_command)
    commit_task(main_path, taskfile.Task("T-100", "レビュー", "todo", "sonnet", "Y", (), body))
    run_task(wt1, "claim", "T-100")
    return wt1


def test_accept_bundles_acceptance_steps() -> None:
    say("task.py accept: 文書だけの差分は判定 → 整形 → verify-check まで通り、コード差分は REVIEW と SNAPSHOT で返る")
    with tempfile.TemporaryDirectory() as tmp:
        wt1 = _claimed_repo(tmp)
        write(os.path.join(wt1, "note.md"), "x\n")
        run_task(wt1, "verify")
        r = run_task(wt1, "accept", "T-100")
        lines = r.stdout.splitlines()
        check(
            "文書だけなら lap・plan-check・SKIP・FORMATTED のあと VERIFIED_SAME で終わる",
            r.returncode == 0
            and lines[0].startswith("LAPPED\t")
            and any(l.startswith("PLAN_") for l in lines)
            and "SKIP\tdocs-only" in lines
            and "FORMATTED" in lines
            and lines[-1].startswith("VERIFIED_SAME\t"),
            r.stdout + r.stderr,
        )
        accepted = [row for row in flow_rows(wt1) if row.get("event") == tw_accept.ACCEPTED_EVENT]
        head, tree = tw_accept.snapshot(wt1)
        check("verify-check が通ったレビューの終わりに、着手した作業ツリーの HEAD と中身の木を accepted に記録する",
              len(accepted) == 1 and accepted[0].get("head") == head and accepted[0].get("tree") == tree, repr(accepted))

        write(os.path.join(wt1, "code.py"), "x = 1\n")
        r = run_task(wt1, "accept", "T-100")
        lines = r.stdout.splitlines()
        check(
            "コード差分なら REVIEW と SNAPSHOT で返り、整形・verify-check は打たない",
            r.returncode == 0
            and "REVIEW\tcode\t1" in lines
            and lines[-1].startswith("SNAPSHOT\t")
            and "FORMATTED" not in lines
            and not any(l.startswith(("VERIFIED_SAME", "NOT_VERIFIED")) for l in lines),
            r.stdout + r.stderr,
        )

        r = run_task(wt1, "accept", "T-100", "--after-review")
        check(
            "--after-review は整形と verify-check だけ",
            r.returncode == 0
            and r.stdout.splitlines()[0] == "FORMATTED"
            and r.stdout.splitlines()[-1].startswith("NOT_VERIFIED\t")
            and "LAPPED" not in r.stdout,
            r.stdout + r.stderr,
        )


def test_accept_stops_on_stop_lines() -> None:
    say("task.py accept: 整形が落ちれば FORMAT_FAILED、着手していなければ NOT_CLAIMED で止まる")
    with tempfile.TemporaryDirectory() as tmp:
        wt1 = _claimed_repo(tmp, format_command="`echo broken; exit 3`")
        r = run_task(wt1, "accept", "T-100", "--after-review")
        check(
            "整形が落ちれば FORMAT_FAILED で終了コード10、verify-check は打たない",
            r.returncode == 10 and "FORMAT_FAILED\t" in r.stdout and "NOT_VERIFIED" not in r.stdout,
            r.stdout + r.stderr,
        )

    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _wt2 = make_repo(tmp, branch="切らない", verify="`true`")
        commit_task(main_path, taskfile.Task("T-100", "レビュー", "todo", "sonnet", "Y", (), PLANNED_BODY))
        r = run_task(wt1, "accept", "T-100")
        check(
            "着手していなければ NOT_CLAIMED のあとを打たない",
            r.returncode != 0 and r.stdout.startswith("NOT_CLAIMED\t") and "PLAN_" not in r.stdout,
            r.stdout + r.stderr,
        )


REVIEW_SNAPSHOT_PY = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core", "review_snapshot.py")
)


def _other_repo_claimed(
    tmp: str,
    difficulty: str = "sonnet",
    before_claim: str | None = None,
    steps: tuple[tuple[str, str], ...] = (("書く", "x"),),
) -> tuple[str, str, str]:
    """着手側の作業ツリー・作業先の本体・作業先の作業ツリー（枝 `t-100`。`claim` が作る）。`before_claim` は着手の前に本体へ置く未追跡のファイル。"""
    own_main, wt1, _ = make_repo(os.path.join(tmp, "own"), branch="切らない", verify="`true`", format_command="`true`")
    work_main, _, _ = make_repo(os.path.join(tmp, "work"), verify="`true`")
    body = task_body(steps, ["shared.txt"], work_main)
    commit_task(own_main, taskfile.Task("T-100", "作業先で直す", "todo", difficulty, "Y", (), body))
    if before_claim is not None:
        write(os.path.join(work_main, before_claim), "before\n")
    run_task(wt1, "claim", "T-100")
    work_tree = claimed_work_tree(work_main, "t-100")
    return wt1, work_main, work_tree


def _commit(tree: str, name: str, text: str) -> None:
    write(os.path.join(tree, name), text)
    git(tree, "add", name)
    git(tree, "commit", "-q", "-m", name)


def test_accept_other_repo_main_dirty() -> None:
    say("task.py accept: 作業先の本体の汚れを、着手の記録・委譲先の枝と比べて3種類の行で出す")
    with tempfile.TemporaryDirectory() as tmp:
        wt1, work_main, work_tree = _other_repo_claimed(tmp, before_claim="pre.txt")
        _commit(work_tree, "note.md", "x\n")
        run_task(work_tree, "verify")
        r = run_task(wt1, "accept", "T-100")
        check(
            "着手の前からの汚れは MAIN_DIRTY_BEFORE を出して続ける",
            r.returncode == 0 and "MAIN_DIRTY_BEFORE\tpre.txt" in r.stdout.splitlines() and r.stdout.splitlines()[-1].startswith("VERIFIED_SAME\t"),
            r.stdout + r.stderr,
        )

        write(os.path.join(work_main, "note.md"), "x\n")
        r = run_task(wt1, "accept", "T-100")
        check(
            "枝と同じ中身を本体に置くと MAIN_DIRTY_FROM_DELEGATE で終了コード4、plan-check を打たない",
            r.returncode == 4 and "MAIN_DIRTY_FROM_DELEGATE\tnote.md" in r.stdout.splitlines() and "PLAN_" not in r.stdout,
            r.stdout + r.stderr,
        )

        write(os.path.join(work_main, "note.md"), "other\n")
        r = run_task(wt1, "accept", "T-100", "--after-review")
        check(
            "中身が違えば MAIN_DIRTY_UNKNOWN で終了コード4（--after-review でも見る）、verify-check を打たない",
            r.returncode == 4 and "MAIN_DIRTY_UNKNOWN\tnote.md" in r.stdout.splitlines() and "VERIFIED" not in r.stdout,
            r.stdout + r.stderr,
        )

        os.remove(os.path.join(work_main, "note.md"))
        os.remove(os.path.join(wt1, ".tw", "local", "task-main-dirty", "T-100"))
        r = run_task(wt1, "accept", "T-100", "--after-review")
        check(
            "記録の無い着手では着手の前からの汚れも MAIN_DIRTY_UNKNOWN で止まる",
            r.returncode == 4 and r.stdout.splitlines() == ["MAIN_DIRTY_UNKNOWN\tpre.txt"],
            r.stdout + r.stderr,
        )


def test_accept_other_repo_lagging_branch() -> None:
    say("task.py accept: 作業先の枝が主ブランチより遅れていて枝に差が無いとき、逆向きの差でレビューを起こさない")
    with tempfile.TemporaryDirectory() as tmp:
        wt1, work_main, work_tree = _other_repo_claimed(tmp)
        run_task(work_tree, "verify")
        _commit(work_main, "later.py", "x = 1\n")
        r = run_task(wt1, "accept", "T-100")
        lines = r.stdout.splitlines()
        check(
            "主ブランチだけに進んだコードは REVIEW・MARK を出さず NOTHING",
            "NOTHING" in lines and not any(l.startswith(("REVIEW", "MARK")) for l in lines),
            r.stdout + r.stderr,
        )


THREE_STEPS = (("書く", "x"), ("試す", "x"), ("直す", "x"))


def test_accept_not_last_step() -> None:
    say("task.py accept: フェーズが2つ以上の計画で 1..N-1 のフェーズの記録が欠ければ NOT_LAST_STEP で止まり、lap も書かない")
    accept_laps = lambda wt: [e for e in flow_rows(wt) if e["event"] == "lap" and e.get("stage") == "accept"]
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _wt2 = make_repo(tmp, branch="切らない", verify="`true`")
        commit_task(main_path, taskfile.Task("T-100", "フェーズが3つ", "todo", "sonnet", "Y", (), task_body(THREE_STEPS, ["shared.txt"])))
        run_task(wt1, "claim", "T-100")
        r = run_task(wt1, "accept", "T-100")
        check("記録が無ければ欠けたフェーズを並べて終了コード4、accept の lap を書かない",
              r.returncode == 4 and r.stdout == "NOT_LAST_STEP\tT-100\t1,2/3\n" and accept_laps(wt1) == [],
              r.stdout + r.stderr)
        run_task(wt1, "step", "T-100", "1")
        r = run_task(wt1, "accept", "T-100")
        check("フェーズ1の記録のあとはフェーズ2だけが欠ける", r.returncode == 4 and r.stdout == "NOT_LAST_STEP\tT-100\t2/3\n", r.stdout + r.stderr)
        run_task(wt1, "pause", "T-100", "2")
        r = run_task(wt1, "accept", "T-100")
        check("pause のフェーズの記録でも揃い、従来の並びに進む",
              r.returncode == 0 and r.stdout.startswith("LAPPED\t") and "NOT_LAST_STEP" not in r.stdout, r.stdout + r.stderr)

    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _wt2 = make_repo(tmp, branch="切らない", verify="`true`")
        commit_task(main_path, taskfile.Task("T-100", "メインで行う", "todo", "sonnet", "N", (), task_body(THREE_STEPS, ["shared.txt"])))
        run_task(wt1, "claim", "T-100")
        r = run_task(wt1, "accept", "T-100")
        check("loopable: N（メインで行う流れ）は記録が無くても進む",
              r.returncode == 0 and "NOT_LAST_STEP" not in r.stdout, r.stdout + r.stderr)

    with tempfile.TemporaryDirectory() as tmp:
        wt1, _work_main, work_tree = _other_repo_claimed(tmp, steps=THREE_STEPS[:2])
        _commit(work_tree, "note.md", "x\n")
        r = run_task(wt1, "accept", "T-100")
        check("別のリポジトリの作業先でも着手側の記録で判定する", r.returncode == 4 and r.stdout == "NOT_LAST_STEP\tT-100\t1/2\n", r.stdout + r.stderr)
        run_task(wt1, "step", "T-100", "1")
        run_task(work_tree, "verify")
        r = run_task(wt1, "accept", "T-100")
        check("フェーズ1の記録のあとは作業先の verify-check まで進む",
              r.returncode == 0 and r.stdout.splitlines()[-1].startswith("VERIFIED_SAME\t"), r.stdout + r.stderr)


def test_accept_does_not_duplicate_open_laps() -> None:
    say("task.py accept: 開いている accept・review の start は、tw accept を重ねて打っても重ねて書かない")
    edges = lambda wt, stage: [e.get("edge") for e in flow_rows(wt) if e["event"] == "lap" and e.get("stage") == stage]
    with tempfile.TemporaryDirectory() as tmp:
        wt1 = _claimed_repo(tmp)
        write(os.path.join(wt1, "code.py"), "x = 1\n")
        run_task(wt1, "accept", "T-100")
        r = run_task(wt1, "accept", "T-100")
        check("REVIEW を2回受けても accept と review の start は1つずつ",
              r.returncode == 0 and "REVIEW\tcode\t1" in r.stdout.splitlines()
              and edges(wt1, "accept") == ["start"] and edges(wt1, "review") == ["start"],
              repr([edges(wt1, "accept"), edges(wt1, "review")]))
        run_task(wt1, "lap", "T-100", "review", "start")
        check("手打ちの review start も開いているあいだは重ねない", edges(wt1, "review") == ["start"], repr(edges(wt1, "review")))
        run_task(wt1, "lap", "T-100", "review", "end")
        run_task(wt1, "lap", "T-100", "review", "start")
        check("review が閉じたあとの2周目の start は書く",
              edges(wt1, "review") == ["start", "end", "start"], repr(edges(wt1, "review")))
        run_task(wt1, "lap", "T-100", "review", "end")
        run_task(wt1, "accept", "T-100", "--after-review")
        check("--after-review が accept を閉じ、start と end が1組になる",
              edges(wt1, "accept") == ["start", "end"], repr(edges(wt1, "accept")))


def test_delegate_closed_by_review_start_and_done() -> None:
    say("task.py lap・done: 開いた delegate は review の start と done（dropped）で閉じ、開いていなければ end を書かない")
    edges = lambda wt, stage: [e.get("edge") for e in flow_rows(wt) if e["event"] == "lap" and e.get("stage") == stage]
    with tempfile.TemporaryDirectory() as tmp:
        wt1 = _claimed_repo(tmp)
        for args in (("accept", "start"), ("accept", "end"), ("delegate", "start")):
            run_task(wt1, "lap", "T-100", *args)
        run_task(wt1, "lap", "T-100", "review", "start")
        check("accept が閉じたあとの delegate は review の start で閉じる",
              edges(wt1, "delegate") == ["start", "end"], repr(edges(wt1, "delegate")))
        run_task(wt1, "lap", "T-100", "review", "end")
        run_task(wt1, "lap", "T-100", "review", "start")
        check("開いていない delegate には end を書かない",
              edges(wt1, "delegate") == ["start", "end"], repr(edges(wt1, "delegate")))
    with tempfile.TemporaryDirectory() as tmp:
        wt1 = _claimed_repo(tmp)
        run_task(wt1, "lap", "T-100", "delegate", "start")
        r = run_task(wt1, "done", "T-100", "--dropped", "--result-file", "-", stdin="- 理由: 見送る\n")
        check("delegate が開いたまま tw done --dropped で閉じると end が書かれる",
              r.returncode == 0 and edges(wt1, "delegate") == ["start", "end"],
              r.stdout + r.stderr + repr(edges(wt1, "delegate")))


def test_brief_acceptor_round_with_images() -> None:
    say("task.py brief acceptor --round: --image・--visual があれば 2回目以降 に続けて 目視 を選ぶ")
    with tempfile.TemporaryDirectory() as tmp:
        wt1 = _claimed_repo(tmp)
        since = "0" * 40
        base = ("brief", "acceptor", "T-100", "--round", "2", "--since", since)
        r = run_task(wt1, *base, "--image", "/abs/a.png")
        head = r.stdout.splitlines()[0] if r.stdout else ""
        check("--round に --image なら節が 2回目以降,目視 で画像のパスが載る",
              r.returncode == 0 and head.startswith("BRIEF\tT-100\tacceptor\t2回目以降,目視\t") and "/abs/a.png" in r.stdout,
              r.stdout + r.stderr)
        r = run_task(wt1, *base, "--visual")
        check("--round に --visual だけなら「報告に画像のパスが無い」が載る",
              r.returncode == 0 and "報告に画像のパスが無い" in r.stdout, r.stdout + r.stderr)
        r = run_task(wt1, *base)
        head = r.stdout.splitlines()[0] if r.stdout else ""
        check("--round だけなら節は 2回目以降 のみ",
              r.returncode == 0 and head.startswith("BRIEF\tT-100\tacceptor\t2回目以降\t"), r.stdout + r.stderr)
        r = run_task(wt1, *base, "--visual-wait", "--image", "/abs/a.png")
        check("--round と --visual-wait の組は終了コード2", r.returncode == 2, r.stdout + r.stderr)


def test_brief_acceptor_visual_criterion_without_images() -> None:
    say("task.py brief acceptor: 完了条件に印 [目視] があれば、画像も --visual も無くても 目視 の節を選ぶ")
    body = task_body([("書く", "x")], ["shared.txt"], acceptance="1. [目視] 狭い幅で崩れない")
    with tempfile.TemporaryDirectory() as tmp:
        wt1 = _claimed_repo(tmp, body=body)
        r = run_task(wt1, "brief", "acceptor", "T-100", "--accept-file", "-", stdin="SKIP\tdocs-only\n")
        head = r.stdout.splitlines()[0] if r.stdout else ""
        check("1周目は節の末尾に 目視 が付き「報告に画像のパスが無い」が載る",
              r.returncode == 0 and head.split("\t")[3].endswith(",目視") and "報告に画像のパスが無い" in r.stdout,
              r.stdout + r.stderr)
        r = run_task(wt1, "brief", "acceptor", "T-100", "--round", "2", "--since", "0" * 40)
        head = r.stdout.splitlines()[0] if r.stdout else ""
        check("2周目以降も節が 2回目以降,目視 になる",
              r.returncode == 0 and head.startswith("BRIEF\tT-100\tacceptor\t2回目以降,目視\t"), r.stdout + r.stderr)


def test_brief_acceptor_docs_section() -> None:
    say("task.py brief acceptor: SKIP docs-only のときだけ 文書 の節と計画の ## やること の本文が出る")
    with tempfile.TemporaryDirectory() as tmp:
        wt1 = _claimed_repo(tmp, body=task_body([("書く", "x")], ["shared.txt"], acceptance="- 一意の完了条件ZZ"))
        r = run_task(wt1, "brief", "acceptor", "T-100", "--accept-file", "-", stdin="SKIP\tdocs-only\n")
        head = r.stdout.splitlines()[0] if r.stdout else ""
        check("SKIP docs-only は節に 文書 が入り、計画のフェーズの本文 書く が載る",
              r.returncode == 0 and "文書" in head.split("\t")[3].split(",") and "### 1. 書く" in r.stdout,
              r.stdout + r.stderr)
        check("文書 の節は完了条件を重ねて載せない（完了条件の本文は依頼文に1回だけ）",
              r.stdout.count("一意の完了条件ZZ") == 1, r.stdout)
        for verdict in ("SKIP\n", "NOTHING\n", "REVIEW\tcode\t1\n"):
            r = run_task(wt1, "brief", "acceptor", "T-100", "--accept-file", "-", stdin=verdict)
            head = r.stdout.splitlines()[0] if r.stdout else ""
            check(f"{verdict.split(chr(10))[0]!r} では 文書 の節が入らない",
                  r.returncode == 0 and "文書" not in head.split("\t")[3].split(","), r.stdout + r.stderr)


def _how_lines(stdout: str) -> list[str]:
    return [line for line in stdout.splitlines() if "確かめ方（" in line]


def test_brief_acceptor_how_reads_relay() -> None:
    say("task.py brief acceptor: 計画の各フェーズの - 確かめ方: の欄があれば、確かめ方の値はその欄を ` / ` でつないだもの")
    body = task_body([("書く", "- 確かめ方: 計画の欄QQ"), ("直す", "- 確かめ方: 計画の欄RR")], ["shared.txt"])
    with tempfile.TemporaryDirectory() as tmp:
        wt1 = _claimed_repo(tmp, body=body)
        r = run_task(wt1, "brief", "acceptor", "T-100", "--accept-file", "-", stdin="NOTHING\n")
        how = _how_lines(r.stdout)
        check("計画の2つの欄がつながって載る",
              r.returncode == 0 and len(how) == 1 and how[0].endswith(": 計画の欄QQ / 計画の欄RR"),
              r.stdout + r.stderr)


def test_brief_acceptor_how_without_relay() -> None:
    say("task.py brief acceptor: 計画の欄が無ければ、確かめ方の値は 無い")
    with tempfile.TemporaryDirectory() as tmp:
        wt1 = _claimed_repo(tmp, body=task_body([("書く", "x")], ["shared.txt"]))
        r = run_task(wt1, "brief", "acceptor", "T-100", "--accept-file", "-", stdin="NOTHING\n")
        how = _how_lines(r.stdout)
        check("確かめ方の値が 無い", r.returncode == 0 and len(how) == 1 and how[0].endswith(": 無い"), r.stdout + r.stderr)


def test_brief_acceptor_friction_missing_without_log_lines() -> None:
    say("task.py brief acceptor: 引き継ぎ 実装 に friction log の行が無ければ、材料の friction は missing")
    with tempfile.TemporaryDirectory() as tmp:
        wt1 = _claimed_repo(tmp)
        run_task(wt1, "relay", "T-100", "実装", "--body-file", "-", stdin="- 画像: /tmp/x.png\n")
        r = run_task(wt1, "brief", "acceptor", "T-100", "--accept-file", "-", stdin="NOTHING\n")
        check("friction の値が missing", r.returncode == 0 and "`friction` の値（`tw brief` が決めた1語）: `missing`" in r.stdout,
              r.stdout + r.stderr)
        run_task(wt1, "relay", "T-100", "実装", "--body-file", "-", stdin="- 実装 フェーズ1: friction log: なし\n")
        r = run_task(wt1, "brief", "acceptor", "T-100", "--accept-file", "-", stdin="NOTHING\n")
        check("friction log の行があれば none", "`friction` の値（`tw brief` が決めた1語）: `none`" in r.stdout, r.stdout)
        run_task(wt1, "relay", "T-100", "実装", "--body-file", "-", stdin="- 委譲なし\n")
        r = run_task(wt1, "brief", "acceptor", "T-100", "--accept-file", "-", stdin="NOTHING\n")
        check("- 委譲なし の行だけでも none", "`friction` の値（`tw brief` が決めた1語）: `none`" in r.stdout, r.stdout)


TESTS = (
    test_brief_acceptor_friction_missing_without_log_lines,
    test_brief_acceptor_how_reads_relay,
    test_brief_acceptor_how_without_relay,
    test_brief_acceptor_docs_section,
    test_brief_acceptor_visual_criterion_without_images,
    test_brief_acceptor_round_with_images,
    test_accept_does_not_duplicate_open_laps,
    test_delegate_closed_by_review_start_and_done,
    test_accept_not_last_step,
    test_accept_bundles_acceptance_steps,
    test_accept_stops_on_stop_lines,
    test_accept_other_repo_main_dirty,
    test_accept_other_repo_lagging_branch,
)


if __name__ == "__main__":
    refuse_direct_run()

