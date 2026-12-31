"""着手の登録の自己テスト（`selftest_beads.py` の部品）。同時の sync で消えないことと、`status --claims` の読みと出力。"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(1, os.path.join(HERE, "..", "core"))
sys.path.insert(1, os.path.join(HERE, "..", "tw"))

import beads  # noqa: E402
from selftest_b_fakegithub import FakeGitHub, github  # noqa: E402
from selftest_b_support import env, make_repo, new, num  # noqa: E402
from selftest_fixtures import run_task, start_task  # noqa: E402
from selftest_support import check, refuse_direct_run, say, write  # noqa: E402


def _claim_and_push(fake: "FakeGitHub", main_path: str, wt: str, summary: str, *extra: str) -> tuple[str, str, int]:
    """`wt` が着手して本体の sync で送り、GitHub の側の更新時刻を先へずらす。`(タスクID, Beads ID, Issue 番号)`。"""
    a = new(main_path, summary, *extra)
    r = run_task(wt, "claim", a)
    if r.returncode != 0:
        raise RuntimeError(f"claim 失敗: {r.stdout}{r.stderr}")
    run_task(main_path, "sync")
    fake.clock_offset = 60
    return a, beads.to_bd_id(a), num(a)


def test_claim_kept_through_concurrent_syncs() -> None:
    say("着手の登録: 2本・3本を同時に打つ sync で消えない")
    with github() as (fake, tmp, main_path, wt1):
        wt2 = os.path.join(tmp, "wt2")
        a, bd_id, n = _claim_and_push(fake, main_path, wt1, "同時の sync")
        marks = beads.mark_values(beads.show(main_path, bd_id))
        for trees in ((main_path, wt2), (main_path, wt1, wt2)):
            fake.edit(n, body=f"{len(trees)}本の前に GitHub で直した")
            procs = [start_task(w, "sync") for w in trees]
            outs = [p.communicate()[0] for p in procs]
            got = beads.show(main_path, bd_id)
            check(f"{len(trees)}本の同時の sync のあとも assignee と MARK_KEYS が残る", got is not None
                  and got.status == "in_progress" and got.assignee == "wt1" and beads.mark_values(got) == marks,
                  repr(outs) + str(got and got.raw))


def _recording_bd(directory: str, log: str, fail_list: bool = False) -> dict[str, str]:
    """引数を `log` に1行ずつ残して本物の `bd` へ渡す `bd` を `directory` に置き、それを先に引く環境を返す。
    `fail_list` が真なら `list` だけ失敗する。"""
    real = shutil.which("bd", path=env().get("PATH"))
    fail = 'case " $* " in *" list "*) exit 1;; esac\n' if fail_list else ""
    path = os.path.join(directory, "bd")
    write(path, f'#!/bin/sh\necho "$*" >> {shlex.quote(log)}\n{fail}exec {shlex.quote(str(real))} "$@"\n')
    os.chmod(path, 0o755)
    return {**env(), "PATH": directory + os.pathsep + env().get("PATH", "")}


def test_status_claims_reads_in_progress_only() -> None:
    say("status --claims: in_progress だけを1回読み、着手なし・自分の着手・ほかの作業ツリーの着手で JSON が決まる")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, wt2 = make_repo(tmp)
        task_id = new(main_path, "着手中の一覧")
        log = os.path.join(tmp, "bd.log")
        recording = _recording_bd(os.path.join(tmp, "bin"), log)

        def claims(wt: str, environment: dict[str, str]) -> tuple[int, object]:
            write(log, "")
            r = run_task(wt, "status", "--claims", env=environment)
            try:
                return r.returncode, json.loads(r.stdout)
            except ValueError:
                return r.returncode, r.stdout + r.stderr

        def lists() -> list[str]:
            with open(log, encoding="utf-8") as f:
                return [l for l in f.read().splitlines() if l.split()[:1] == ["list"]]

        got = claims(wt1, recording)
        check("着手が無ければ空", got == (0, {"claims": []}), repr(got))

        r = run_task(wt1, "claim", task_id)
        if r.returncode != 0:
            raise RuntimeError(f"claim 失敗: {r.stdout}{r.stderr}")
        started_at = beads.show(main_path, beads.to_bd_id(task_id)).started_at
        got = claims(wt1, recording)
        check("自分の着手は task・stage・claim を返す",
              got == (0, {"claims": [{"task": task_id, "stage": None, "claim": started_at}]}), repr(got))
        check("読む一覧は in_progress に絞った1回だけ",
              lists() == ["list --status in_progress -n 0 --flat --json"], repr(lists()))

        got = claims(wt2, recording)
        check("ほかの作業ツリーの着手だけなら空", got == (0, {"claims": []}), repr(got))

        got = claims(wt1, _recording_bd(os.path.join(tmp, "failing-bin"), log, fail_list=True))
        check("一覧の読みが失敗したら空", got == (0, {"claims": []}) and len(lists()) == 1, repr(got))


# 長いものから並列に乗せる（後ろに残ると全体がその分延びる）。
TESTS = (
    test_claim_kept_through_concurrent_syncs,
    test_status_claims_reads_in_progress_only,
)


if __name__ == "__main__":
    refuse_direct_run("selftest_beads.py")
