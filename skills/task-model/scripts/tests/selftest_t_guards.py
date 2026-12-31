from __future__ import annotations

import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))

from selftest_support import RESULT_FULL, RESULT_REQUIRED, check, git, git_env, refuse_direct_run, say, weight, write  # noqa: E402
from selftest_body import task_body  # noqa: E402
import accept_hook  # noqa: E402
import added_line_hook  # noqa: E402
import beads # noqa: E402
import commit_guard  # noqa: E402
import gitinfo  # noqa: E402
import handback_guard  # noqa: E402
import hook_rules  # noqa: E402
import lap_hook  # noqa: E402
import lanes  # noqa: E402
import ledger  # noqa: E402
import metrics  # noqa: E402
import ref_guard  # noqa: E402
import stamps  # noqa: E402
import taskfile  # noqa: E402
import tw_handback  # noqa: E402
import tw_plan  # noqa: E402
from selftest_t_finish import _named_claimed  # noqa: E402
from selftest_fixtures import BODY, claimed_work_tree, commit_task, disarm_ref_guard, flow_rows, hook_env, make_repo, metadata, readonly_git, run_guard, run_handback_guard, run_task, snapshot  # noqa: E402


@weight(9)
def test_commit_guard() -> None:
    say("task.py commit-guard: ref-guard が効かない作業ツリーでは、印が立って done 前のコミットを拒む")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, wt2 = make_repo(tmp)
        commit_task(main_path, taskfile.Task("T-100", "拒む", "todo", "sonnet", "Y", (), BODY))
        commit_task(main_path, taskfile.Task("T-101", "release で外す", "todo", "sonnet", "Y", (), BODY))
        disarm_ref_guard(main_path)

        check("claim の前は通る", run_guard(tmp, wt1, "git commit -m x") is None)
        run_task(wt1, "claim", "T-100")
        check("claim で記録が残る（作業ツリーごと）",
              ledger.open_claims(cwd=wt1) == ["T-100"] and ledger.open_claims(cwd=wt2) == [])

        reason = run_guard(tmp, wt1, "git commit -m x")
        check("印の作業ツリーの git commit は理由つきで拒む",
              reason is not None and "T-100" in reason and "コミットせず" in reason and "報告で返す" in reason,
              str(reason))
        for command, where in (
            ("git -c user.name=x commit -am y", wt1),
            (f"cd {wt1} && git add -A && git commit -m z", tmp),
            (f"git -C {wt1} commit -m z", tmp),
            ("git cherry-pick HEAD", wt1),
            ("FOO=1 git commit -m z", os.path.join(wt1, ".tw")),
        ):
            check(f"拒む: {command}", run_guard(tmp, where, command) is not None)
        for command, where in (
            ("git status && git log -1", wt1),
            ("tw verify", wt1),
            ("git commit -m x", wt2),
            (f"git -C {wt2} commit -m x", wt1),
            (f"cd {wt2} && git commit -m x", wt1),
            ('git commit -m "閉じない', wt1),
        ):
            check(f"通す: {command}", run_guard(tmp, where, command) is None)
        r = run_task(tmp, "commit-guard", stdin="not json")
        check("読めない入力は何も出さずに通す", r.returncode == 0 and r.stdout == "", r.stdout + r.stderr)

        write(os.path.join(wt1, "work.txt"), "x\n")
        git(wt1, "add", "work.txt")
        git(wt1, "commit", "-q", "-m", "メインの手直し")
        check("hook を通らないメインのコミットは印があっても通る",
              git(wt1, "log", "-1", "--format=%s").stdout.strip() == "メインの手直し")

        result_path = write(os.path.join(tmp, "result.md"), RESULT_FULL)
        run_task(wt1, "done", "T-100", "--result-file", result_path)
        check("done で記録が消える", ledger.open_claims(cwd=wt1) == [])
        check("done のあとの git commit は通る", run_guard(tmp, wt1, "git commit -m x") is None)

        run_task(wt2, "claim", "T-101")
        check("release の前は拒む", run_guard(tmp, wt2, "git commit -m x") is not None)
        run_task(wt2, "release", "T-101")
        check("release のあとは通る", run_guard(tmp, wt2, "git commit -m x") is None)

        run_task(wt2, "claim", "T-101")
        run_task(wt1, "release", "T-101", "--force")
        check("人が --force で外すと持ち主の作業ツリーの記録も消え、コミットは通る",
              ledger.open_claims(cwd=wt2) == [] and run_guard(tmp, wt2, "git commit -m x") is None)


def run_ask_guard(tmp: str, where: str, tool: str = "AskUserQuestion", extra: dict | None = None) -> str | None:
    """`tw ask-guard` を git の外（`tmp`）から打つ。拒んだら理由、通したら `None`（落ちたら例外）。"""
    payload = json.dumps({"tool_name": tool, "tool_input": {}, "cwd": where, **(extra or {})})
    r = run_task(tmp, "ask-guard", stdin=payload)
    if r.returncode != 0:
        raise RuntimeError(f"ask-guard が {r.returncode} で終わった: {r.stderr}")
    if r.stdout == "":
        return None
    out = json.loads(r.stdout)["hookSpecificOutput"]
    assert out["permissionDecision"] == "deny"
    return out["permissionDecisionReason"]


def run_lap_hook(tmp: str, where: str, payload: dict) -> None:
    """`tw lap-hook` を git の外（`tmp`）から打つ。終了コード0で stdout が空でなければ例外。"""
    r = run_task(tmp, "lap-hook", stdin=json.dumps({"cwd": where, **payload}))
    if r.returncode != 0 or r.stdout != "":
        raise RuntimeError(f"lap-hook が {r.returncode} で {r.stdout!r} を出した: {r.stderr}")


def _subagent_start(agent_type: str) -> dict:
    return {"hook_event_name": "SubagentStart", "session_id": "s-1", "agent_id": "a-start", "agent_type": agent_type}


def _subagent_stop(agent_type: object) -> dict:
    stop = {"hook_event_name": "SubagentStop", "session_id": "s-1", "agent_id": "a-stop", "stop_hook_active": False}
    return stop if agent_type is None else {**stop, "agent_type": agent_type}


def run_accept_hook(tmp: str, where: str, payload: dict) -> dict | None:
    """`tw accept-hook` を git の外（`tmp`）から打つ。出した JSON（何も出さなければ `None`）。終了コードが0でなければ例外。"""
    r = run_task(tmp, "accept-hook", stdin=json.dumps({"cwd": where, **payload}))
    if r.returncode != 0:
        raise RuntimeError(f"accept-hook が {r.returncode} で終わった: {r.stdout}{r.stderr}")
    return json.loads(r.stdout) if r.stdout.strip() else None


def _accept_context(out: dict | None) -> str:
    return out["hookSpecificOutput"]["additionalContext"] if out is not None else ""


def _accept_rounds(wt: str) -> list[tuple[object, object]]:
    return [(e.get("round"), e.get("tree")) for e in flow_rows(wt) if e["event"] == accept_hook.ROUND_EVENT]


def _accept_hook_repo(tmp: str, steps: tuple = (("書く", "x"),)) -> tuple[str, str]:
    main_path, wt1, wt2 = make_repo(tmp, branch="切らない", verify="`true`", format_command="`true`")
    commit_task(main_path, taskfile.Task("T-100", "レビュー", "todo", "sonnet", "Y", (), task_body(steps, ["shared.txt"])))
    run_task(wt1, "claim", "T-100")
    return wt1, wt2


@weight(6)
def test_accept_hook_prepare() -> None:
    say("task.py accept-hook: レビュー役の起動で tw accept と tw brief acceptor を打ち、additionalContext で渡す")
    start = _subagent_start("tsukumo-workflow:acceptor")
    with tempfile.TemporaryDirectory() as tmp:
        wt1, wt2 = _accept_hook_repo(tmp)
        check("着手の記録が無い作業ツリーでは何も出さない", run_accept_hook(tmp, wt2, start) is None)
        check("型が acceptor でなければ何も出さない",
              all(run_accept_hook(tmp, wt1, _subagent_start(f"tsukumo-workflow:{name}")) is None
                  for name in ("implementer", "no-delegate"))
              and _accept_rounds(wt1) == [])

        write(os.path.join(wt1, "note.md"), "x\n")
        run_task(wt1, "verify")
        context = _accept_context(run_accept_hook(tmp, wt1, start))
        check("1周目の SKIP は判定の行と依頼文を渡し、周回を書かない",
              context.startswith("SKIP\t") and "BRIEF\tT-100\tacceptor\t" in context and "SNAPSHOT" not in context
              and _accept_rounds(wt1) == [],
              context + repr(_accept_rounds(wt1)))

        run_task(wt1, "relay", "T-100", "実装", "--body-file", "-", stdin="- 実装 フェーズ1: friction log: なし\n- 画像: /abs/shot.png\n")
        write(os.path.join(wt1, "code.py"), "x = 1\n")
        context = _accept_context(run_accept_hook(tmp, wt1, start))
        rounds = _accept_rounds(wt1)
        tree = rounds[0][1] if rounds else ""
        check("1周目の REVIEW は判定の行・木・依頼文を渡し、round 1 と SNAPSHOT の木を書く",
              context.startswith("REVIEW\t") and f"\nSNAPSHOT\t{tree}\n" in context and "BRIEF\tT-100\tacceptor\t" in context
              and len(rounds) == 1 and rounds[0][0] == 1 and isinstance(tree, str) and len(tree) == 40,
              context + repr(rounds))
        check("実装の引き継ぎの - 画像: の行が依頼文の画像の欄に出る", "/abs/shot.png" in context, context)

        context = _accept_context(run_accept_hook(tmp, wt1, start))
        rounds = _accept_rounds(wt1)
        review_edges = [e.get("edge") for e in flow_rows(wt1) if e["event"] == "lap" and e.get("stage") == "review"]
        check("開いた round 1 のあとは 2周目として --round 2 --since <前の木> の依頼文を渡し、round 2 を書く",
              context.startswith("REVIEW\tround\t2\n") and "BRIEF\tT-100\tacceptor\t2回目以降" in context
              and tree in context and [r[0] for r in rounds] == [1, 2] and review_edges.count("start") >= 1,
              context + repr(rounds))

        accept_hook_close = run_task(wt1, "flow-result", "T-100", "--json-file", "-", stdin=json.dumps({"stopped": False}))
        check("flow-result は開いた周回を round 0 で閉じる",
              accept_hook_close.returncode == 0 and _accept_rounds(wt1)[-1] == (0, ""), repr(_accept_rounds(wt1)))
        context = _accept_context(run_accept_hook(tmp, wt1, start))
        check("閉じた周回のあとに起こすと1周目として tw accept を打つ",
              context.startswith("REVIEW\tcode") and [r[0] for r in _accept_rounds(wt1)] == [1, 2, 0, 1], context)

    with tempfile.TemporaryDirectory() as tmp:
        wt1, _wt2 = _accept_hook_repo(tmp, (("書く", "x"), ("試す", "x"), ("直す", "x")))
        context = _accept_context(run_accept_hook(tmp, wt1, start))
        check("1周目で NOT_LAST_STEP なら additionalContext が STOP\\t<行> で始まり、周回を書かない",
              context.startswith("STOP\tNOT_LAST_STEP\tT-100\t1,2/3") and _accept_rounds(wt1) == [], context)


def _acceptor_transcript(tmp: str, name: str, verdict: str | None) -> str:
    """レビュー役の transcript を模した jsonl（`verdict` が `None` なら `StructuredOutput` の行を置かない）。"""
    tool = {"type": "tool_use", "name": "StructuredOutput", "input": {"verdict": verdict, "findings": []}}
    rows = [{"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "x"}]}}]
    if verdict is not None:
        rows.append({"type": "assistant", "message": {"role": "assistant", "content": [tool]}})
    rows.append({"type": "attachment", "attachment": {"type": "hook_success", "hookEvent": "SubagentStop"}})
    return write(os.path.join(tmp, f"{name}.jsonl"), "".join(json.dumps(r) + "\n" for r in rows))


@weight(6)
def test_accept_hook_close() -> None:
    say("task.py accept-hook: レビュー役の停止で判定 accept を読み、開いた周回なら tw accept --after-review を打って閉じる")
    with tempfile.TemporaryDirectory() as tmp:
        wt1, _wt2 = _accept_hook_repo(tmp)
        accept_edges = lambda: [e.get("edge") for e in flow_rows(wt1) if e["event"] == "lap" and e.get("stage") == "accept"]

        def stop(verdict: str | None) -> dict | None:
            path = _acceptor_transcript(tmp, f"agent-{verdict}", verdict)
            payload = {**_subagent_stop("tsukumo-workflow:acceptor"), "agent_transcript_path": path}
            return run_accept_hook(tmp, wt1, payload)

        write(os.path.join(wt1, "code.py"), "x = 1\n")
        run_task(wt1, "verify")
        run_accept_hook(tmp, wt1, _subagent_start("tsukumo-workflow:acceptor"))
        opened = _accept_rounds(wt1)
        check("reject は何も打たず、周回も accept も開いたまま",
              stop("reject") is None and _accept_rounds(wt1) == opened and accept_edges() == ["start"], repr(accept_edges()))
        check("verdict が読めない transcript は何も打たず、周回を閉じない",
              stop(None) is None and _accept_rounds(wt1) == opened and accept_edges() == ["start"], repr(accept_edges()))

        write(os.path.join(wt1, "code2.py"), "y = 1\n")
        check("--after-review が NOT_VERIFIED なら何も出さず、周回を閉じない",
              stop("accept") is None and _accept_rounds(wt1) == opened, repr(_accept_rounds(wt1)))

        run_task(wt1, "verify")
        check("accept で --after-review が通れば周回を round 0 で閉じ、accept も閉じる",
              stop("accept") is None and _accept_rounds(wt1)[-1] == (0, "") and accept_edges()[-1] == "end",
              repr([_accept_rounds(wt1), accept_edges()]))

    with tempfile.TemporaryDirectory() as tmp:
        wt1, _wt2 = _accept_hook_repo(tmp)
        write(os.path.join(wt1, "note.md"), "x\n")
        run_task(wt1, "verify")
        run_accept_hook(tmp, wt1, _subagent_start("tsukumo-workflow:acceptor"))
        before = flow_rows(wt1)
        payload = {**_subagent_stop("acceptor"), "agent_transcript_path": _acceptor_transcript(tmp, "skip", "accept")}
        check("SKIP の周の accept は --after-review を打たない（台帳に何も足さない）",
              run_accept_hook(tmp, wt1, payload) is None and flow_rows(wt1) == before, repr(flow_rows(wt1)[len(before):]))


@weight(6)
def test_ask_guard() -> None:
    say("task.py ask-guard: loopable: Y の着手の記録がある作業ツリーで AskUserQuestion を拒む")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, wt2 = make_repo(tmp)
        commit_task(main_path, taskfile.Task("T-100", "聞かない", "todo", "sonnet", "Y", (), BODY))
        commit_task(main_path, taskfile.Task("T-101", "聞いてよい", "todo", "sonnet", "N", (), BODY))

        check("claim の前は通る", run_ask_guard(tmp, wt1) is None)
        run_task(wt1, "claim", "T-100")
        reason = run_ask_guard(tmp, wt1)
        check("loopable: Y の記録の作業ツリーは tw hold 1つを案内して拒む",
              reason is not None and "tw hold T-100 --reason-file -" in reason and "CONTINUE" in reason
              and "tw release" not in reason and "--status hold" not in reason and "--section 注意" not in reason,
              str(reason))
        subagent = {"agent_id": "a-implementer", "agent_type": "my-implementer"}
        check("サブエージェント（agent_id）は名前を問わず拒む", run_ask_guard(tmp, wt1, extra=subagent) is not None)
        for tool in ("Bash", "mcp__tsukumo__speak"):
            check(f"ほかのツール（{tool}）は通す", run_ask_guard(tmp, wt1, tool) is None)
        check("記録の無い作業ツリーは通す", run_ask_guard(tmp, wt2) is None)
        r = run_task(tmp, "ask-guard", stdin="not json")
        check("読めない入力は何も出さずに通す", r.returncode == 0 and r.stdout == "", r.stdout + r.stderr)

        for lap, refused in (
            (("delegate", "start"), True),
            (("accept", "start"), True),
            (("review", "start"), True),
            (("review", "end"), True),
            (("accept", "end"), False),
            (("delegate", "start"), True),
            (("direct",), True),
            (("accept", "start"), True),
            (("accept", "end"), False),
            (("retro", "start"), False),
            (("retro", "end"), False),
            (("land", "start"), False),
            (("sync", "start"), False),
        ):
            run_task(wt1, "lap", "T-100", *lap)
            check(f"主のセッションは最後の lap が {' '.join(lap)} なら{'拒む' if refused else '通す'}",
                  (run_ask_guard(tmp, wt1) is not None) == refused)
        check("作業のフェーズの後でもサブエージェントは拒む", run_ask_guard(tmp, wt1, extra=subagent) is not None)
        run_task(wt1, "release", "T-100")
        check("release のあとは通す", run_ask_guard(tmp, wt1) is None)
        run_task(wt1, "claim", "T-100")
        check("claim し直すと前の accept end より後の lap が無いので拒む", run_ask_guard(tmp, wt1) is not None)
        for label, act, refused in (
            ("hook の delegate", lambda: run_lap_hook(tmp, wt1, _subagent_start("implementer")), True),
            ("手打ちの delegate start", lambda: run_task(wt1, "lap", "T-100", "delegate", "start"), True),
            ("tw accept", lambda: run_task(wt1, "accept", "T-100"), False),
            ("レビューの後の hook の delegate（委譲し直し）", lambda: run_lap_hook(tmp, wt1, _subagent_start("no-delegate")), True),
            ("hook の retro", lambda: run_lap_hook(tmp, wt1, _subagent_start("tsukumo-workflow:retrospector")), False),
        ):
            act()
            check(f"hook と手打ちを混ぜた並びでも、{label} のあとは{'拒む' if refused else '通す'}",
                  (run_ask_guard(tmp, wt1) is not None) == refused, repr([(e.get("stage"), e.get("edge")) for e in flow_rows(wt1)[-6:]]))
        run_task(wt1, "release", "T-100")

        run_task(wt2, "claim", "T-101")
        check("loopable: N の記録は通す", run_ask_guard(tmp, wt2) is None)


@weight(6)
def test_commit_guard_shell_edit() -> None:
    say("task.py commit-guard: 印が立って done 前の作業ツリーで、シェルからのファイルの書き換えを拒む")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, wt2 = make_repo(tmp)
        disarm_ref_guard(main_path)
        commit_task(main_path, taskfile.Task("T-100", "拒む", "todo", "sonnet", "Y", (), BODY))
        run_task(wt1, "claim", "T-100")
        write(os.path.join(wt1, ".gitignore"), "*.log\n")
        outside = os.path.join(tmp, "outside")
        os.makedirs(outside)
        py_write = "open(p, 'w').write('x')"
        py_read = "print(open(p).read())"

        reason = run_guard(tmp, wt1, "sed -i s/a/b/ f.txt")
        check("理由にタスクIDと Edit・Write が入る",
              reason is not None and "T-100" in reason and "Edit" in reason and "Write" in reason, str(reason))
        for command, where in (
            ("sed -i s/a/b/ f.txt", wt1),
            ("sed -i '' s/a/b/ f.txt", wt1),
            ("sed -ni 1p f.txt", wt1),
            ("sed -i.bak s/a/b/ f.txt", wt1),
            (f'cd "$X" && git -C {wt1} commit -m x', tmp),
            (f'cd "$X" && echo x > {wt1}/f.txt', tmp),
            ("perl -pi.bak -e s/a/b/ f.txt", wt1),
            ("# it's done\ngit commit -m x", wt1),
            ("sed --in-place -e s/a/b/ f.txt", wt1),
            ("sed -i s/a/b/ f.txt 2>&1", wt1),
            ("perl -pi -e s/a/b/ f.txt", wt1),
            ("echo x > f.txt", wt1),
            ("echo x >f.txt", wt1),
            ("echo x >> sub/f.txt", wt1),
            ("> f.txt", wt1),
            ("echo x &> f.txt", wt1),
            ("cat > f.txt <<'EOF'\nhi > there\nEOF", wt1),
            ("echo x | tee f.txt", wt1),
            ("tee -a f.txt", wt1),
            ("for f in a; do sed -i s/a/b/ f.txt; done", wt1),
            (f"cd {wt1} && echo x > f.txt", tmp),
            ("cd sub && echo x > ../f.txt", wt1),
            (f"echo x > {wt1}/f.txt", tmp),
            (f"python3 - <<'EOF'\n{py_write}\nEOF", wt1),
            ("python3 -c \"Path(p).write_text('x')\"", wt1),
            ("python3 -c 'open(p, \"a\")'", wt1),
        ):
            check(f"拒む: {command.splitlines()[0]}", run_guard(tmp, where, command) is not None)
        for command, where in (
            ("tw edit T-100 --section 'やること' --body-file - <<'EOF'\na > b\nEOF", wt1),
            ("tw done T-100 --result-file - <<'EOF'\nx > y\nEOF", wt1),
            ("ls 2>&1", wt1),
            ("./check.sh >/dev/null 2>&1", wt1),
            ("echo x >&2", wt1),
            ("echo hi # note > out", wt1),
            ("(( n > 3 ))", wt1),
            ("if (( $# > 0 )); then echo y; fi", wt1),
            ('cd "$TMPDIR" && echo x > f', wt1),
            ('cd "$TMPDIR" && git commit -m x', wt1),
            ("echo x > ignored.log", wt1),
            (f"echo x > {outside}/log.txt", wt1),
            ("echo x > /tmp/gh536-log.txt", wt1),
            (f"git diff > {outside}/p.diff", wt1),
            (f"sed -i s/a/b/ {outside}/o.txt 2>&1", wt1),
            (f"echo x | tee {outside}/o.txt", wt1),
            (f"cd {outside} && echo x > f.txt", wt1),
            ("grep \">\" f.txt", wt1),
            ("sed -n 1,5p f.txt", wt1),
            ("git status && git log -1", wt1),
            (f"python3 - <<'EOF'\n{py_read}\nEOF", wt1),
            ("python3 -c \"open(p, 'r')\"", wt1),
            ("python3 - <<'EOF'\nopen('/tmp/x', 'w')\nEOF", wt1),
            ("python3 script.py", wt1),
            ("echo x > $F", wt1),
            ("echo x > \"$(pwd)/f.txt\"", wt1),
            ("eval 'echo x > f.txt'", wt1),
            ("bash -c 'echo x > f.txt'", wt1),
            ("echo \"x", wt1),
            ("sed -i s/a/b/ f.txt", wt2),
            ("echo x > f.txt", wt2),
            (f"python3 - <<'EOF'\n{py_write}\nEOF", wt2),
            (f"cd {wt2} && sed -i s/a/b/ f.txt", wt1),
        ):
            check(f"通す: {command.splitlines()[0]}", run_guard(tmp, where, command) is None)

        for agent_id, refused in ((None, False), ("a-implementer", True)):
            payload = {"tool_name": "Bash", "tool_input": {"command": "echo x > f.txt"}, "cwd": wt1}
            if agent_id is not None:
                payload["agent_id"] = agent_id
            r = run_task(tmp, "commit-guard", "--agent-scoped", stdin=json.dumps(payload))
            check(f"--agent-scoped の書き換えの拒否は agent_id={agent_id} で{'拒む' if refused else '通す'}",
                  r.returncode == 0 and (r.stdout != "") == refused, r.stdout + r.stderr)

        result_path = write(os.path.join(tmp, "result.md"), RESULT_FULL)
        run_task(wt1, "done", "T-100", "--result-file", result_path)
        check("done のあとの書き換えは通る", run_guard(tmp, wt1, "echo x > f.txt") is None)


@weight(6)
def test_commit_guard_verify() -> None:
    say("task.py commit-guard: 印が立って done 前の作業ツリーで、設定の検証コマンドの直打ちを拒む")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, wt2 = make_repo(tmp, verify="`./check.sh`", preship="`./ship-check.sh`")
        commit_task(main_path, taskfile.Task("T-100", "拒む", "todo", "sonnet", "Y", (), BODY))
        os.makedirs(os.path.join(wt1, "sub"), exist_ok=True)
        run_task(wt1, "claim", "T-100")

        reason = run_guard(tmp, wt1, "./check.sh")
        check("理由にタスクIDと tw verify が入る",
              reason is not None and "T-100" in reason and "tw verify" in reason, str(reason))
        for command, where in (
            ("./check.sh", wt1),
            ("./check.sh --full", wt1),
            ("FOO=1 ./check.sh", wt1),
            ("command ./check.sh", wt1),
            (f"cd {wt1} && ./check.sh", tmp),
            (f"{wt1}/check.sh", os.path.join(wt1, "sub")),
            ("../check.sh", os.path.join(wt1, "sub")),
            ("./check.sh 2>&1 | tail", wt1),
            ("./check.sh >/dev/null 2>&1", wt1),
            ("git status && ./check.sh", wt1),
            ("( ./check.sh )", wt1),
            ("# note\n./check.sh", wt1),
            ("if (( 1 )); then ./check.sh; fi", wt1),
            ("./ship-check.sh", wt1),
            ("./check.sh --plan=x", wt1),
        ):
            check(f"拒む: {command.splitlines()[-1]}", run_guard(tmp, where, command) is not None)
        for command, where in (
            ("tw verify", wt1),
            ("tw verify T-100", wt1),
            ("./check.sh path/to/one.test.ts", wt1),
            ("./check.sh --plan", wt1),
            ("./check.sh --full --plan", wt1),
            ("./check.sh --help", wt1),
            ("./check.sh -h", wt1),
            ("FOO=1 ./check.sh --plan", wt1),
            ("python3 skills/task-model/scripts/tests/selftest_task.py test_x", wt1),
            ("bash ./check.sh", wt1),
            ("echo ./check.sh", wt1),
            ("git log -- ./check.sh", wt1),
            ("ls ./check.sh", wt1),
            ("./check-other.sh", wt1),
            ("./check.sh", os.path.join(wt1, "sub")),
            ("echo hi # ./check.sh", wt1),
            ("(( n > 3 )) && echo ./check.sh", wt1),
            ("if (( $# > 0 )); then echo y; fi", wt1),
            ('cd "$TMPDIR" && ./check.sh', wt1),
            ("./check.sh", wt2),
            (f"cd {wt2} && ./check.sh", wt1),
            ("./check.sh '閉じない", wt1),
        ):
            check(f"通す: {command.splitlines()[-1]}", run_guard(tmp, where, command) is None)

        for text, command, refused in (
            ('verify = "a && b"\n', "a", False),
            ('verify = "なし"\n', "./check.sh", False),
            ('verify = "pnpm run check"\n', "pnpm run check --full", True),
            ('verify = "pnpm run check"\n', "pnpm run test", False),
            ('verify = "pnpm run check"\n', "pnpm run check --plan", False),
            ("verify = 壊れた\n", "./check.sh", False),
        ):
            write(os.path.join(wt1, ".tw", "config.toml"), text)
            check(f"設定 {text.strip()} のとき {command} は{'拒む' if refused else '通す'}",
                  (run_guard(tmp, wt1, command) is not None) == refused)

        write(os.path.join(wt1, ".tw", "config.toml"), 'verify = "./check.sh"\n')
        for agent_id, refused in ((None, False), ("a-implementer", True)):
            payload = {"tool_name": "Bash", "tool_input": {"command": "./check.sh"}, "cwd": wt1}
            if agent_id is not None:
                payload["agent_id"] = agent_id
            r = run_task(tmp, "commit-guard", "--agent-scoped", stdin=json.dumps(payload))
            check(f"--agent-scoped の検証コマンドの拒否は agent_id={agent_id} で{'拒む' if refused else '通す'}",
                  r.returncode == 0 and (r.stdout != "") == refused, r.stdout + r.stderr)

        result_path = write(os.path.join(tmp, "result.md"), RESULT_FULL)
        run_task(wt1, "done", "T-100", "--result-file", result_path)
        check("done のあとの検証コマンドは通る", run_guard(tmp, wt1, "./check.sh") is None)


@weight(9)
def test_commit_guard_other_repo() -> None:
    say("task.py commit-guard: 作業先が別のリポジトリなら、作業先の作業ツリーの書き換えと検証コマンドの直打ちも拒み、コミットは通す")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, wt2 = make_repo(os.path.join(tmp, "own"), verify="`./check.sh`")
        work_repo, _, _ = make_repo(os.path.join(tmp, "work"), verify="`./check.sh`")
        commit_task(main_path, taskfile.Task("T-100", "作業先で直す", "todo", "sonnet", "Y", (), BODY))
        run_task(wt1, "claim", "T-100")
        run_task(wt1, "edit", "T-100", "--section", "やること", "--body-file", "-",
                 stdin=f"### 1. 書く\n\n### 作業先\n- `{work_repo}`\n")
        work_tree = os.path.join(tmp, "work-t-100")
        git(work_repo, "worktree", "add", "-q", "-b", "t-100", work_tree, "main")
        other_tree = os.path.join(tmp, "work-other")
        git(work_repo, "worktree", "add", "-q", "-b", "other", other_tree, "main")
        write(os.path.join(work_tree, ".gitignore"), "*.log\n")

        reason = run_guard(tmp, wt1, f"echo x > {work_tree}/f.txt")
        check("作業先の作業ツリーへの書き換えは理由にタスクIDを入れて拒む",
              reason is not None and "T-100" in reason and "Edit" in reason, str(reason))
        for command in (
            f"cd {work_tree} && sed -i s/a/b/ f.txt",
            f"cd {work_tree} && echo x | tee f.txt",
            f"cd {work_tree} && ./check.sh",
            f"cd {work_tree} && ./check.sh --full",
        ):
            check(f"拒む: {command}", run_guard(tmp, wt1, command) is not None)
        for command, where in (
            (f"cd {work_tree} && tw verify", wt1),
            (f"cd {work_tree} && python3 skills/task-model/scripts/tw/task.py verify", wt1),
            (f"git -C {work_tree} status", wt1),
            (f"cd {work_tree} && git log -1 && git diff", wt1),
            (f"git -C {work_tree} commit -m x", wt1),
            (f"cd {work_tree} && git add f.txt && git commit -m x", wt1),
            (f"echo x > {work_tree}/ignored.log", wt1),
            (f"echo x > {other_tree}/f.txt", wt1),
            (f"cd {other_tree} && ./check.sh", wt1),
            (f"echo x > {work_tree}/f.txt", wt2),
        ):
            check(f"通す: {command}（cwd {os.path.basename(where)}）", run_guard(tmp, where, command) is None)

        run_task(wt1, "release", "T-100")
        check("release のあとは作業先の作業ツリーの書き換えも直打ちも通す",
              run_guard(tmp, wt1, f"echo x > {work_tree}/f.txt") is None
              and run_guard(tmp, wt1, f"cd {work_tree} && ./check.sh") is None)


def run_work_repo_guard(
    tmp: str, where: str, path: str, tool: str = "Write", extra: dict | None = None, env: dict[str, str] | None = None
) -> str | None:
    """hooks.json が呼ぶ `tw handback-guard --agent-scoped`（work-repo-guard の判定を含む）を git の外（`tmp`）から打つ。拒んだら理由、通したら `None`（落ちたら例外）。"""
    key = "notebook_path" if tool == "NotebookEdit" else "file_path"
    payload = json.dumps({"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": {key: path}, "cwd": where, **(extra or {})})
    r = run_task(tmp, "handback-guard", "--agent-scoped", stdin=payload, env=env)
    if r.returncode != 0:
        raise RuntimeError(f"handback-guard が {r.returncode} で終わった: {r.stderr}")
    if r.stdout == "":
        return None
    out = json.loads(r.stdout)["hookSpecificOutput"]
    assert out["permissionDecision"] == "deny"
    return out["permissionDecisionReason"]


@weight(9)
def test_work_repo_guard() -> None:
    say("task.py work-repo-guard: 作業先が別のリポジトリなら、作業先の本体の作業ツリーへの Edit・Write・NotebookEdit を拒み、枝の作業ツリーなどは通す")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, wt2 = make_repo(os.path.join(tmp, "own"))
        work_repo, _, _ = make_repo(os.path.join(tmp, "work"))
        commit_task(main_path, taskfile.Task("T-100", "作業先で直す", "todo", "sonnet", "Y", (), task_body((("書く", "x"),), ["shared.txt"], work_repo)))
        commit_task(main_path, taskfile.Task("T-101", "作業先の無いタスク", "todo", "sonnet", "Y", (), BODY))
        run_task(wt1, "claim", "T-100")
        run_task(wt2, "claim", "T-101")
        run_task(wt2, "edit", "T-101", "--section", "やること", "--body-file", "-", stdin="### 1. 書く\n")
        work_tree = claimed_work_tree(work_repo, "t-100")
        elsewhere = os.path.join(tmp, "elsewhere")
        os.makedirs(elsewhere)

        reason = run_work_repo_guard(tmp, wt1, os.path.join(work_repo, "f.txt"))
        check("作業先の本体の作業ツリーへの Write は、枝の名前と git worktree add の1行を添えて拒む",
              reason is not None and "WORK_REPO_MAIN_TREE" in reason and "t-100" in reason
              and f"git -C {os.path.realpath(work_repo)} worktree add" in reason, str(reason))
        check("NotebookEdit も拒む", run_work_repo_guard(tmp, wt1, os.path.join(work_repo, "n.ipynb"), "NotebookEdit") is not None)
        check("Edit も拒む", run_work_repo_guard(tmp, wt1, os.path.join(work_repo, "f.txt"), "Edit") is not None)
        check("サブエージェント（agent_id あり）にも掛かる",
              run_work_repo_guard(tmp, wt1, os.path.join(work_repo, "f.txt"), extra={"agent_id": "a-1"}) is not None)
        check("相対パスは cwd から解いて拒む",
              run_work_repo_guard(tmp, wt1, os.path.relpath(os.path.join(work_repo, "f.txt"), wt1)) is not None)
        denials = [
            line for name in os.listdir(os.path.join(gitinfo.git_common_dir(wt1), "hook-denials"))
            for line in open(os.path.join(gitinfo.git_common_dir(wt1), "hook-denials", name), encoding="utf-8")
        ]
        check("拒否の記録にルール名 WORK_REPO_MAIN_TREE が残る",
              any('"WORK_REPO_MAIN_TREE"' in line and '"tw-work-repo-guard"' in line for line in denials), str(denials))

        for label, where, path in (
            ("作業先の枝の作業ツリーの中", wt1, os.path.join(work_tree, "f.txt")),
            ("着手した作業ツリーの中", wt1, os.path.join(wt1, "f.txt")),
            ("どちらでもない場所", wt1, os.path.join(elsewhere, "f.txt")),
            ("作業先が無い（同じリポジトリの）タスクの作業ツリーから作業先への書き込み", wt2, os.path.join(work_repo, "f.txt")),
        ):
            check(f"通す: {label}", run_work_repo_guard(tmp, where, path) is None)
        spy_bin = os.path.join(tmp, "bd-spy-bin")
        os.makedirs(spy_bin)
        spy_log = os.path.join(tmp, "bd-spy.log")
        real_bd = shutil.which("bd")
        spy = write(os.path.join(spy_bin, "bd"), f'#!/bin/sh\necho "$*" >> "{spy_log}"\nexec "{real_bd}" "$@"\n')
        os.chmod(spy, 0o755)
        spied = {"PATH": f"{spy_bin}:{os.environ['PATH']}"}
        check("作業先の無い着手は Beads（bd）を引かずに通す",
              run_work_repo_guard(tmp, wt2, os.path.join(work_repo, "f.txt"), env=spied) is None and not os.path.exists(spy_log))
        check("作業先のある着手は Beads を引いて拒む（spy が効いている）",
              run_work_repo_guard(tmp, wt1, os.path.join(work_repo, "f.txt"), env=spied) is not None and os.path.exists(spy_log))
        run_task(wt2, "edit", "T-101", "--section", "やること", "--body-file", "-",
                 stdin=f"### 1. 書く\n\n### 作業先\n- `{work_repo}`\n")
        check("claim のあとに tw edit で ### 作業先 を足した着手も、Beads の引き直しなしの印で見分けて拒む",
              run_work_repo_guard(tmp, wt2, os.path.join(work_repo, "f.txt")) is not None)
        run_task(wt2, "release", "T-101")
        check("通す: 着手の登録が無い作業ツリー", run_work_repo_guard(tmp, wt2, os.path.join(work_repo, "f.txt")) is None)
        check("通す: 読めない入力は何も出さない", run_task(tmp, "handback-guard", "--agent-scoped", stdin="not json").stdout == "")
        check("通す: Bash など書き込みの道具でない入力",
              run_work_repo_guard(tmp, wt1, os.path.join(work_repo, "f.txt"), "Read") is None)

        broken_bin = os.path.join(tmp, "broken-git-bin")
        os.makedirs(broken_bin)
        fake_git = write(os.path.join(broken_bin, "git"), '#!/bin/sh\ncase "$*" in *"worktree list"*) echo boom >&2; exit 1;; esac\nexec /usr/bin/git "$@"\n')
        os.chmod(fake_git, 0o755)
        broken = {"PATH": f"{broken_bin}:{os.environ['PATH']}"}
        check("作業先の作業ツリーの一覧が取れなければ、枝の作業ツリーの中も本体の中も通す",
              run_work_repo_guard(tmp, wt1, os.path.join(work_tree, "f.txt"), env=broken) is None
              and run_work_repo_guard(tmp, wt1, os.path.join(work_repo, "f.txt"), env=broken) is None)

        run_task(wt1, "release", "T-100")
        check("release のあとは作業先の本体の作業ツリーへも通す",
              run_work_repo_guard(tmp, wt1, os.path.join(work_repo, "f.txt")) is None)


HOOKS_JSON = os.path.join(HERE, "..", "..", "..", "..", "hooks", "hooks.json")


PLUGIN_ROOT = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))


def _plugin_hooks_expected() -> tuple:
    """hook の件数の正典 `scripts/check_repo.py` の PLUGIN_HOOKS（読み込むだけでは検査は走らない）。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location("check_repo", os.path.join(PLUGIN_ROOT, "scripts", "check_repo.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.PLUGIN_HOOKS


def _plugin_hooks() -> list[tuple[str, str | None, list[str]]]:
    """hooks.json の hook ごとの（イベント, matcher, exec 形の argv）。argv の `${CLAUDE_PLUGIN_ROOT}` は置き換えない。"""
    with open(HOOKS_JSON, encoding="utf-8") as f:
        hooks = json.load(f)["hooks"]
    return [(event, group.get("matcher"), [h["command"], *h.get("args", [])])
            for event, groups in hooks.items() for group in groups for h in group["hooks"]]


def _run_hook(argv: list[str], payload: dict | str, env: dict, root: str = PLUGIN_ROOT,
              cwd: str | None = None) -> subprocess.CompletedProcess[str]:
    resolved = [a.replace("${CLAUDE_PLUGIN_ROOT}", root) for a in argv]
    stdin = payload if isinstance(payload, str) else json.dumps(payload)
    return subprocess.run(resolved, input=stdin, capture_output=True, text=True, env=env, cwd=cwd)


@weight(6)
def test_agent_scoped_guard() -> None:
    say("task.py commit-guard・handback-guard --agent-scoped: 名前を問わずサブエージェント（agent_id）に関門を掛ける")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _wt2 = make_repo(tmp, verify="`true`")
        disarm_ref_guard(main_path)
        commit_task(main_path, taskfile.Task("T-100", "拒む", "todo", "sonnet", "Y", (), BODY))
        run_task(wt1, "claim", "T-100")
        write(os.path.join(wt1, "work.txt"), "x\n")
        commit = {"tool_name": "Bash", "tool_input": {"command": "git commit -m x"}, "cwd": wt1}
        stop = {"hook_event_name": "PreToolUse", "tool_name": "SubagentHandback", "tool_input": {"message": "終わった"}, "cwd": wt1}
        for agent_id in ("a-writer-1", "a-writer-2", "a-writer-3", "a-writer-4"):
            _send_edit(tmp, wt1, agent_id)
        for subcommand, fields in (("commit-guard", commit), ("handback-guard", stop)):
            for flags, agent_id, agent_type, refused in (
                ((), None, None, True),
                ((), None, "general-purpose", True),
                (("--agent-scoped",), None, None, False),
                (("--agent-scoped",), None, "implementer", False),
                (("--agent-scoped",), "a-writer-1", "general-purpose", True),
                (("--agent-scoped",), "a-writer-2", "my-implementer", True),
                (("--agent-scoped",), "a-writer-3", "tsukumo-workflow:no-delegate", True),
                (("--agent-scoped",), "a-writer-4", "tsukumo-workflow:implementer", True),
                (("--agent-scoped",), "../escape", "no-delegate", False),
            ):
                ids = {"agent_id": agent_id} if agent_id is not None else {}
                payload = {**fields, **ids, **({} if agent_type is None else {"agent_type": agent_type})}
                r = run_task(tmp, subcommand, *flags, stdin=json.dumps(payload))
                check(f"{subcommand} {' '.join(flags)} agent_id={agent_id} agent_type={agent_type} は"
                      f"{('知らせる' if subcommand == 'handback-guard' else '拒む') if refused else '通す'}",
                      r.returncode == 0 and (r.stdout != "") == refused, r.stdout + r.stderr)
        r = run_task(tmp, "commit-guard", "--agent-scoped",
                     stdin=json.dumps({**commit, "agent_id": "a-reader", "agent_type": "acceptor"}))
        check("commit-guard --agent-scoped は書いた印の無いサブエージェントも拒む",
              r.returncode == 0 and r.stdout != "", r.stdout + r.stderr)

        all_hooks = _plugin_hooks()
        expected_hooks = _plugin_hooks_expected()
        check("hooks/hooks.json の hook はすべて exec 形で ${CLAUDE_PLUGIN_ROOT}/bin/tw-hook を呼ぶ",
              len(all_hooks) == len(expected_hooks) and all(argv[0] == "${CLAUDE_PLUGIN_ROOT}/bin/tw-hook" and len(argv) > 1 for _, _, argv in all_hooks),
              str(all_hooks))
        hooks = [argv for _, _, argv in all_hooks if "--agent-scoped" in argv]
        ask_hooks = [argv for _, _, argv in all_hooks if "ask-guard" in argv]
        lap_hooks = {(event, matcher): argv for event, matcher, argv in all_hooks if "lap-hook" in argv}
        check("hooks/hooks.json は SubagentStart・SubagentStop で --agent-scoped なしの lap-hook を1つずつ呼ぶ",
              sorted(e for e, _ in lap_hooks) == ["SubagentStart", "SubagentStop"]
              and all(argv[1:] == ["lap-hook"] for argv in lap_hooks.values()),
              str(lap_hooks))
        start_matcher = next((m for e, m in lap_hooks if e == "SubagentStart"), None) or ""
        stop_matchers = [m for e, m in lap_hooks if e == "SubagentStop"]
        check("lap-hook の SubagentStart の matcher は lap_hook の実装役・振り返り役の名前（裸と plugin 付き）に当たり、ほかに当たらない",
              {"implementer", "no-delegate"} <= set(lap_hook.IMPLEMENTER_TYPES)
              and all(re.search(start_matcher, f"{p}{t}")
                      for t in (*lap_hook.IMPLEMENTER_TYPES, lap_hook.RETROSPECTOR_TYPE) for p in ("", "tsukumo-workflow:"))
              and not any(re.search(start_matcher, n)
                          for n in ("Explore", "", "tsukumo-workflow:acceptor-x", "no-delegate-x", "implementer-x",
                                    "my-implementer", "retrospector-x")),
              repr(start_matcher))
        check("lap-hook の SubagentStop には matcher が無い（pstack 流の agent の停止の歩数も数えるため）",
              stop_matchers == [None], repr(stop_matchers))
        accept_hooks = [(e, m) for e, m, argv in all_hooks if argv[1:] == ["accept-hook"]]
        stop_events = [(e, argv[1:]) for e, _, argv in all_hooks if e == "SubagentStop"]
        check("hooks/hooks.json は SubagentStart・SubagentStop でレビュー役（裸と plugin 付き）にだけ当たる accept-hook を呼び、"
              "SubagentStop では lap-hook より前に置く",
              sorted(e for e, _ in accept_hooks) == ["SubagentStart", "SubagentStop"]
              and stop_events.index(("SubagentStop", ["accept-hook"])) < stop_events.index(("SubagentStop", ["lap-hook"]))
              and all(re.search(m or "", f"{p}{lap_hook.ACCEPTOR_TYPE}") for _, m in accept_hooks for p in ("", "tsukumo-workflow:"))
              and not any(re.search(m or "", n) for _, m in accept_hooks
                          for n in ("tsukumo-workflow:implementer", "tsukumo-workflow:no-delegate", "tsukumo-workflow:acceptor-x",
                                    "retrospector", "")),
              str(accept_hooks))
        scoped_payloads = {
            "commit-guard": commit,
            "handback-guard": stop,
            "added-line-hook": _post_edit(wt1, os.path.join(wt1, "commented.py"), ["x = 1"], ["# 理由", "x = 1"]),
        }
        check("hooks/hooks.json は --agent-scoped 付きで commit-guard・handback-guard・added-line-hook を呼ぶ hook を PLUGIN_HOOKS の数だけ持つ",
              len(hooks) == sum("--agent-scoped" in args for _, _, args in expected_hooks) and all(argv[-2] in scoped_payloads for argv in hooks),
              str(all_hooks))
        check("hooks/hooks.json は Edit・Write・NotebookEdit の PreToolUse で handback-guard を呼ぶ",
              any(e == "PreToolUse" and m == "Edit|Write|NotebookEdit" and "handback-guard" in argv and "--agent-scoped" in argv
                  for e, m, argv in all_hooks),
              str(all_hooks))
        check("hooks/hooks.json は Edit・Write・NotebookEdit の PreToolUse で tw の hook を handback-guard の1つだけ呼ぶ（work-repo-guard は別に起動しない）",
              [(e, m, argv[1:]) for e, m, argv in all_hooks if m == "Edit|Write|NotebookEdit"]
              == [("PreToolUse", "Edit|Write|NotebookEdit", ["--fail-closed", "handback-guard", "--agent-scoped"])]
              and not any("work-repo-guard" in argv for _, _, argv in all_hooks),
              str(all_hooks))
        check("hooks/hooks.json は --agent-scoped なしで ask-guard を呼ぶ hook を1つ持つ",
              len(ask_hooks) == 1 and "--agent-scoped" not in ask_hooks[0],
              str(all_hooks))
        env = hook_env(tmp, f"{os.path.dirname(sys.executable)}:/usr/bin:/bin")
        for hook in ask_hooks:
            payload = {"tool_name": "AskUserQuestion", "tool_input": {}, "cwd": wt1}
            r = _run_hook(hook, payload, env)
            check(f"hooks.json の {hook} は agent_type が無くても loopable: Y の記録で拒む",
                  r.returncode == 0 and '"deny"' in r.stdout, r.stdout + r.stderr)
        for hook in hooks:
            for agent_id, speaks in (("a-writer-1", True), (None, False)):
                payload = {**scoped_payloads[hook[-2]], **({} if agent_id is None else {"agent_id": agent_id, "agent_type": "my-implementer"})}
                r = _run_hook(hook, payload, env)
                check(f"hooks.json の {hook} は agent_id={agent_id} で{'拒むか知らせる' if speaks else '何も出さない'}",
                      r.returncode == 0 and (r.stdout != "") == speaks, r.stdout + r.stderr)
        start_hook = next((argv for (e, _), argv in lap_hooks.items() if e == "SubagentStart"), ["/bin/false"])
        payload = {"hook_event_name": "SubagentStart", "cwd": wt1, "agent_id": "a-new", "agent_type": "tsukumo-workflow:implementer"}
        r = _run_hook(start_hook, payload, env)
        delegate_laps = [e for e in flow_rows(wt1) if e["event"] == "lap" and e.get("stage") == "delegate"]
        check("hooks.json の SubagentStart の lap-hook は記録1件の作業ツリーに delegate の start を書き、stdout は空",
              r.returncode == 0 and r.stdout == "" and [(e["task"], e.get("edge")) for e in delegate_laps] == [("T-100", "start")],
              repr(delegate_laps) + r.stdout + r.stderr)
        run_task(wt1, "lap", "T-100", "accept", "start")
        run_lap_hook(tmp, wt1, _subagent_start("tsukumo-workflow:retrospector"))
        check("accept が開いているあいだの retrospector の起動は retro を書かない",
              not [e for e in flow_rows(wt1) if e["event"] == "lap" and e.get("stage") == "retro"])
        run_lap_hook(tmp, wt1, _subagent_start("tsukumo-workflow:no-delegate"))
        run_task(wt1, "lap", "T-100", "accept", "end")
        run_lap_hook(tmp, wt1, _subagent_start("tsukumo-workflow:retrospector"))
        run_lap_hook(tmp, wt1, _subagent_start("tsukumo-workflow:retrospector"))
        retro_laps = [e for e in flow_rows(wt1) if e["event"] == "lap" and e.get("stage") == "retro"]
        check("accept の end のあとの retrospector の起動は retro の start を1つだけ書き、delegate を足さない",
              [(e["task"], e.get("edge")) for e in retro_laps] == [("T-100", "start")]
              and [e.get("edge") for e in flow_rows(wt1) if e["event"] == "lap" and e.get("stage") == "delegate"] == ["start", "end"],
              repr(flow_rows(wt1)[-6:]))
        run_task(wt1, "lap", "T-100", "retro", "end")
        run_task(wt1, "lap", "T-100", "review", "start")
        stop_hook = next((argv for (e, _), argv in lap_hooks.items() if e == "SubagentStop"), ["/bin/false"])
        payload = {"hook_event_name": "SubagentStop", "cwd": wt1, "agent_id": "a-acc", "agent_type": "tsukumo-workflow:acceptor"}
        r = _run_hook(stop_hook, payload, env)
        review_laps = [e for e in flow_rows(wt1) if e["event"] == "lap" and e.get("stage") == "review"]
        check("hooks.json の SubagentStop の lap-hook は開いている review の end を書き、stdout は空",
              r.returncode == 0 and r.stdout == "" and [(e["task"], e.get("edge")) for e in review_laps] == [("T-100", "start"), ("T-100", "end")],
              repr(review_laps) + r.stdout + r.stderr)

        def retro_edges() -> list[object]:
            return [e.get("edge") for e in flow_rows(wt1) if e["event"] == "lap" and e.get("stage") == "retro"]

        before = retro_edges()
        run_lap_hook(tmp, wt1, _subagent_stop("tsukumo-workflow:retrospector"))
        check("retro が開いていないときの retrospector の停止は何も書かない", retro_edges() == before, repr(before))
        run_lap_hook(tmp, wt1, _subagent_start("tsukumo-workflow:retrospector"))
        opened = retro_edges()
        for other in ("tsukumo-workflow:acceptor", "tsukumo-workflow:implementer", "tsukumo-workflow:no-delegate", "acceptor"):
            run_lap_hook(tmp, wt1, _subagent_stop(other))
        check("acceptor・implementer・no-delegate の停止は開いている retro の end を書かない", retro_edges() == opened, repr(opened))
        run_lap_hook(tmp, wt1, _subagent_stop("tsukumo-workflow:retrospector"))
        run_lap_hook(tmp, wt1, _subagent_stop("retrospector"))
        check("開いている retro は retrospector の停止で end を1つだけ書いて閉じる",
              retro_edges() == [*opened, "end"], repr(retro_edges()))
        fake_root = tempfile.mkdtemp(dir=tmp)
        os.makedirs(os.path.join(fake_root, "bin"))
        shutil.copy2(os.path.join(PLUGIN_ROOT, "bin", "tw-hook"), os.path.join(fake_root, "bin", "tw-hook"))
        fake_tw = os.path.join(fake_root, "bin", "tw")
        write(fake_tw, "#!/bin/sh\necho boom >&2\nexit 1\n")
        os.chmod(fake_tw, 0o755)
        crashed = {"hook_event_name": "PreToolUse", "cwd": wt1, "agent_id": "a-writer-1"}
        for event, matcher, hook in all_hooks:
            blocks = event == "PreToolUse" and "--fail-closed" in hook
            r = _run_hook(hook, crashed, env, root=fake_root)
            check(f"hooks.json の {event}（matcher {matcher}）の {hook[1:]} は、サブエージェントで tw が落ちると"
                  f"終了コード {2 if blocks else 1}（{'止める' if blocks else '通す'}）",
                  r.returncode == (2 if blocks else 1) and r.stdout == "" and "boom" in r.stderr, r.stdout + r.stderr)


@weight(3)
def test_lap_hook_long_delegation() -> None:
    say("task.py lap-hook: 書いた印のある委譲の停止で歩数が100を超えたら long-delegation を1行書く")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _wt2 = make_repo(tmp)
        disarm_ref_guard(main_path)
        commit_task(main_path, taskfile.Task("T-100", "歩数", "todo", "sonnet", "Y", (), BODY))
        run_task(wt1, "claim", "T-100")
        write(os.path.join(wt1, "work.txt"), "x\n")
        _send_edit(tmp, wt1, "a-long")

        def transcript(name: str, steps: int) -> str:
            lines = [{"type": "assistant", "uuid": f"u{i}", "message": {"id": f"m{i}", "usage": {"output_tokens": 1}}} for i in range(steps)]
            return write(os.path.join(tmp, name), "".join(json.dumps(line) + "\n" for line in lines))

        def longs() -> list[dict]:
            return [e for e in flow_rows(wt1) if e["event"] == "long-delegation"]

        def stop(agent_id: str, path: str, agent_type: str = "tsukumo-pstack:poteto-agent") -> None:
            run_lap_hook(tmp, wt1, {"hook_event_name": "SubagentStop", "agent_id": agent_id, "agent_type": agent_type,
                                    "agent_transcript_path": path})

        stop("a-long", transcript("t100.jsonl", 100))
        check("歩数100の停止は long-delegation を書かない", longs() == [], repr(longs()))
        stop("a-other", transcript("t101.jsonl", 101))
        check("書いた印の無い agent の停止は歩数が多くても書かない", longs() == [], repr(longs()))
        stop("a-long", transcript("t101b.jsonl", 101))
        check("印のある agent の歩数101の停止は long-delegation を steps つきで1行書く（agent の種類は問わない）",
              [(e["task"], e["steps"], e["agent"]) for e in longs()] == [("T-100", 101, "a-long")], repr(longs()))
        extra = os.path.join(stamps.worktree_state_dir(wt1), stamps.OPEN_CLAIMS_DIR_NAME, "T-999")
        write(extra, "")
        stop("a-long", transcript("t102.jsonl", 102))
        check("着手の記録が2件なら書かない", len(longs()) == 1, repr(longs()))


def _send_edit(tmp: str, where: str, agent_id: str, file_path: str | None = None, tool_input: dict | None = None) -> None:
    """サブエージェントの `Edit` の `PreToolUse` を `handback-guard --agent-scoped` に渡す（書いた印を残させる）。

    書き先 `file_path` の既定は `where` の中。`tool_input` を渡すとそのまま使う。
    """
    if tool_input is None:
        tool_input = {"file_path": file_path or os.path.join(where, "work.txt")}
    payload = {"hook_event_name": "PreToolUse", "tool_name": "Edit", "tool_input": tool_input, "cwd": where, "agent_id": agent_id}
    r = run_task(tmp, "handback-guard", "--agent-scoped", stdin=json.dumps(payload))
    if r.returncode != 0 or r.stdout != "":
        raise RuntimeError(f"handback-guard の Edit が {r.returncode} で {r.stdout!r} を出した: {r.stderr}")


def _send_bash(tmp: str, where: str, **ids: str) -> None:
    """サブエージェントの `Bash` の `PreToolUse` を `commit-guard --agent-scoped` に渡す（`agent` の出来事を残させる）。

    `agent_id`・`session_id` の入り方は Agent SDK の `BaseHookInput` の型定義に従う（実機の hook 入力のダンプではない）。
    """
    payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "tw show T-100"}, "cwd": where, **ids}
    r = run_task(tmp, "commit-guard", "--agent-scoped", stdin=json.dumps(payload))
    if r.returncode != 0 or r.stdout != "":
        raise RuntimeError(f"commit-guard の Bash が {r.returncode} で {r.stdout!r} を出した: {r.stderr}")


def _notice(out: dict | None) -> str:
    """`handback-guard` が出した JSON の `additionalContext`（deny を出していたら空）。"""
    specific = out.get("hookSpecificOutput", {}) if out is not None else {}
    return str(specific.get("additionalContext", "")) if "permissionDecision" not in specific and "decision" not in (out or {}) else ""


def _log_only_rows(where: str, rule: str) -> list[str]:
    """`hook-denials/` の、規則のキー `rule` を `mode: log-only` で記録した行。"""
    d = os.path.join(gitinfo.git_common_dir(where), "hook-denials")
    if not os.path.isdir(d):
        return []
    return [
        line for name in os.listdir(d) for line in open(os.path.join(d, name), encoding="utf-8")
        if f'"{rule}"' in line and '"log-only"' in line
    ]


@weight(20)
def test_handback_guard() -> None:
    say("task.py handback-guard・pause: 作業があるのに計画か検証が欠けた返却を拒まず知らせ、log-only で記録する")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, wt2 = make_repo(tmp, verify="`true`")
        commit_task(main_path, taskfile.Task("T-100", "先に計画", "todo", "sonnet", "Y", (), BODY))
        commit_task(main_path, taskfile.Task("T-101", "計画なしで作業", "todo", "sonnet", "Y", (), BODY))

        check("着手の登録が無い委譲は通す", run_handback_guard(tmp, wt1) is None)
        run_task(wt1, "claim", "T-100")
        check("印があっても作業が無ければ通す（前提が誤り・dropped）", run_handback_guard(tmp, wt1) is None)
        r = run_task(wt1, "edit", "T-100", "--section", "やること", "--body-file", "-", stdin="### 1. 書く\n")
        check("計画だけの回は通す（タスクのファイルの変更は作業に数えない）",
              r.returncode == 0 and run_handback_guard(tmp, wt1) is None, r.stdout + r.stderr)

        write(os.path.join(wt1, "work.txt"), "x\n")
        reason = _notice(run_handback_guard(tmp, wt1))
        check("計画があっても検証が無ければ SubagentHandback の PreToolUse は additionalContext で知らせ、文に verify-check の行と次の一手",
              "NOT_VERIFIED\tnone" in reason and "PLAN_NOT_FIRST" not in reason and "tw verify" in reason
              and "tw pause" in reason and "T-100" in reason, reason)
        logged = len(_log_only_rows(wt1, "PLAN_OR_VERIFY_MISSING"))
        out = run_handback_guard(tmp, wt1)
        check("知らせは deny を出さず（拒まず）、知らせるたびに PLAN_OR_VERIFY_MISSING を mode log-only で1行記録する",
              out is not None and "permissionDecision" not in out["hookSpecificOutput"] and "decision" not in out
              and logged >= 1 and len(_log_only_rows(wt1, "PLAN_OR_VERIFY_MISSING")) == logged + 1, str(out))
        check("SubagentStop には何も出さない", run_handback_guard(tmp, wt1, "SubagentStop", None) is None)
        check("ほかのツールの PreToolUse には何も出さない", run_handback_guard(tmp, wt1, "PreToolUse", "Bash") is None)
        check("ほかのイベントには何も出さない", run_handback_guard(tmp, wt1, "PostToolUse", "SubagentHandback") is None)

        r = run_task(wt1, "verify")
        check("plan-check が PLAN_FIRST で tw verify が通れば通す",
              r.returncode == 0 and run_handback_guard(tmp, wt1) is None, r.stdout + r.stderr)
        stamp_path = os.path.join(stamps.worktree_state_dir(wt1), stamps.VERIFY_STAMP_FILE_NAME)
        with open(stamp_path, encoding="utf-8") as f:
            stamp_lines = f.read().splitlines()
        write(stamp_path, "\n".join([*stamp_lines[:-1], "scheme:other"]) + "\n")
        reason = _notice(run_handback_guard(tmp, wt1))
        check("別の版の tw が記録していれば知らせ、文に scheme", "NOT_VERIFIED\tscheme" in reason, reason)
        write(stamp_path, "\n".join(stamp_lines) + "\n")
        write(os.path.join(wt1, "work.txt"), "y\n")
        check("検証のあとに中身を変えると知らせる（NOT_VERIFIED content）",
              "NOT_VERIFIED\tcontent" in _notice(run_handback_guard(tmp, wt1)))
        r = run_task(wt1, "pause")
        check("tw pause で PAUSED を出し、いまの中身なら通す（止めて返す）",
              r.returncode == 0 and r.stdout.startswith("PAUSED\t") and run_handback_guard(tmp, wt1) is None,
              r.stdout + r.stderr)
        write(os.path.join(wt1, "work.txt"), "z\n")
        check("pause のあとに中身を変えると知らせる", _notice(run_handback_guard(tmp, wt1)) != "")

        run_task(wt2, "claim", "T-101")
        git(wt2, "commit", "-q", "--allow-empty", "-m", "claim のあとのコミット")
        reason = _notice(run_handback_guard(tmp, wt2))
        check("claim のあとのコミットも作業に数え、計画も検証も無ければ両方の行を理由に書く",
              "PLAN_NOT_FIRST\tT-101\tmissing" in reason and "NOT_VERIFIED\tnone" in reason, reason)
        r = run_task(wt2, "edit", "T-101", "--section", "やること", "--after-work", "--body-file", "-", stdin="### 1. 書く\n")
        run_task(wt2, "verify")
        check("作業の後に書いた計画は検証が通っても知らせる（PLAN_NOT_FIRST after-work）",
              "PLAN_NOT_FIRST\tT-101\tafter-work" in _notice(run_handback_guard(tmp, wt2)), r.stdout)
        run_task(wt2, "pause")
        check("pause を打てば通す", run_handback_guard(tmp, wt2) is None)
        run_task(wt2, "release", "T-101")
        check("release のあとは印が無いので通す", run_handback_guard(tmp, wt2) is None)

        r = run_task(tmp, "handback-guard", stdin="not json")
        check("読めない入力は何も出さずに通す", r.returncode == 0 and r.stdout == "", r.stdout + r.stderr)


@weight(6)
def test_handback_guard_deny_once() -> None:
    say("task.py handback-guard: 検証の欠けた返却は agent ごとに1回だけ拒否し、停止の返却と書いていない agent は判定しない")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _wt2 = make_repo(tmp, verify="`true`")
        commit_task(main_path, taskfile.Task("T-100", "拒否", "todo", "sonnet", "Y", (), BODY))
        run_task(wt1, "claim", "T-100")
        write(os.path.join(wt1, "work.txt"), "x\n")

        def handback(agent_id: str, tool_input: dict) -> dict | None:
            return run_handback_guard(tmp, wt1, "PreToolUse", "StructuredOutput", agent_id=agent_id, tool_input=tool_input)

        def denials() -> list[dict]:
            d = os.path.join(gitinfo.git_common_dir(wt1), "hook-denials")
            if not os.path.isdir(d):
                return []
            return [
                json.loads(line) for name in os.listdir(d) for line in open(os.path.join(d, name), encoding="utf-8")
                if '"PLAN_OR_VERIFY_MISSING"' in line
            ]

        for agent_id in ("a-writer", "a-stopper"):
            _send_edit(tmp, wt1, agent_id)
        check("書いた印の無い agent は判定しない", handback("a-reader", {"stopped": False}) is None and denials() == [])
        check("stopped: true・outcome: stopped の返却は判定しない",
              handback("a-stopper", {"stopped": True}) is None and handback("a-stopper", {"outcome": "stopped"}) is None
              and denials() == [])
        out = handback("a-writer", {"stopped": False})
        specific = out["hookSpecificOutput"] if out is not None else {}
        check("未拒否の agent は deny し、mode の無い行を残す",
              specific.get("permissionDecision") == "deny" and "拒否した" in specific.get("permissionDecisionReason", "")
              and [r.get("mode") for r in denials()] == [None], str(out))
        out = handback("a-writer", {"stopped": False})
        check("2回目は通して log-only の行を足す",
              "拒まれずに通った" in _notice(out) and [r.get("mode") for r in denials()].count("log-only") == 1
              and len(denials()) == 2, str(out))
        out = run_handback_guard(tmp, wt1, "PreToolUse", "SubagentHandback", body="終わった", agent_id="a-stopper")
        check("SubagentHandback の口も未拒否なら deny する",
              out is not None and out["hookSpecificOutput"].get("permissionDecision") == "deny", str(out))

        def reason(agent_id: str, agent_type: str | None) -> str:
            _send_edit(tmp, wt1, agent_id)
            out = run_handback_guard(
                tmp, wt1, "PreToolUse", "SubagentHandback", body="終わった", agent_id=agent_id, agent_type=agent_type
            )
            specific = out["hookSpecificOutput"] if out is not None else {}
            assert specific.get("permissionDecision") == "deny", str(out)
            return specific["permissionDecisionReason"]

        moved_out = "作業ツリーの外"
        implementer = reason("a-impl", "tsukumo-workflow:implementer")
        check("implementer の拒否文は実装の手だけを言う",
              all(w in implementer for w in ("tw verify", "tw step", "tw pause")) and moved_out not in implementer,
              implementer)
        for agent_id, agent_type in (("a-gp", "general-purpose"), ("a-poteto", "pstack:poteto-agent"), ("a-none", None)):
            unknown = reason(agent_id, agent_type)
            check(f"役の分からない拒否文は実装の手と移す手の両方を言う（{agent_type}）",
                  "tw verify" in unknown and "tw pause" in unknown and moved_out in unknown, unknown)

        def long_handbacks() -> int:
            return sum(row["event"] == "long-handback" for row in flow_rows(wt1))

        _send_edit(tmp, wt1, "a-long")
        long_body = "長" * 2001
        first = run_handback_guard(tmp, wt1, "PreToolUse", "SubagentHandback", body=long_body, agent_id="a-long")
        denied_count = long_handbacks()
        second = run_handback_guard(tmp, wt1, "PreToolUse", "SubagentHandback", body=long_body, agent_id="a-long")
        check("長い本文は拒否した回を数えず、返し直して通った回に long-handback を1行だけ残す",
              first is not None and first["hookSpecificOutput"].get("permissionDecision") == "deny"
              and "拒まれずに通った" in _notice(second) and denied_count == 0 and long_handbacks() == 1,
              f"{denied_count} {long_handbacks()} {first} {second}")


@weight(11)
def test_handback_guard_step() -> None:
    say("task.py step・handback-guard: 途中のフェーズの返却は tw step で通し、最後のフェーズは検証を求める")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, wt2 = make_repo(tmp, verify="`true`")
        commit_task(main_path, taskfile.Task("T-100", "フェーズごと", "todo", "sonnet", "Y", (), BODY))
        commit_task(main_path, taskfile.Task("T-101", "後から書く", "todo", "sonnet", "Y", (), BODY))
        run_task(wt1, "claim", "T-100")
        run_task(wt1, "edit", "T-100", "--section", "やること", "--body-file", "-", stdin="### 1. 書く\n\n### 2. 試す\n")

        write(os.path.join(wt1, "work.txt"), "x\n")
        check("フェーズの印も検証も無ければ知らせる", "NOT_VERIFIED" in _notice(run_handback_guard(tmp, wt1)))
        r = run_task(wt1, "step", "T-100", "1")
        check("途中のフェーズは STEPPED（n/N）を出し、いまの中身なら返却を通す", r.returncode == 0
              and r.stdout.startswith("STEPPED\tT-100\t1/2\t") and run_handback_guard(tmp, wt1) is None,
              r.stdout + r.stderr)
        write(os.path.join(wt1, "work.txt"), "y\n")
        check("フェーズの印のあとに中身を変えると知らせる", "NOT_VERIFIED" in _notice(run_handback_guard(tmp, wt1)))
        r = run_task(wt1, "step", "T-100", "2")
        check("最後のフェーズは LAST_STEP（終了コード4）で印を残さず、返却は検証が無ければ知らせる", r.returncode == 4
              and r.stdout.startswith("LAST_STEP\tT-100\t2/2\t")
              and "NOT_VERIFIED" in _notice(run_handback_guard(tmp, wt1)), r.stdout + r.stderr)
        r = run_task(wt1, "verify")
        check("最後のフェーズは tw verify が通れば通す", r.returncode == 0 and run_handback_guard(tmp, wt1) is None,
              r.stdout + r.stderr)
        for label, args in (("フェーズの外の番号", ("T-100", "3")), ("数でない番号", ("T-100", "x"))):
            r = run_task(wt1, "step", *args)
            check(f"{label}は終了コード2", r.returncode == 2 and "usage:" in r.stderr, r.stdout + r.stderr)
        r = run_task(wt1, "step", "T-101", "1")
        check("自分が着手していないタスクは NOT_OWNER（終了コード4）", r.returncode == 4
              and r.stdout.strip() == "NOT_OWNER\tT-101", r.stdout + r.stderr)

        run_task(wt2, "claim", "T-101")
        write(os.path.join(wt2, "work.txt"), "x\n")
        run_task(wt2, "edit", "T-101", "--section", "やること", "--after-work", "--body-file", "-",
                 stdin="### 1. 書く\n\n### 2. 試す\n")
        r = run_task(wt2, "step", "T-101", "1")
        check("フェーズの印があっても計画を作業の後に書いたなら知らせる（PLAN_NOT_FIRST after-work）", r.returncode == 0
              and "PLAN_NOT_FIRST\tT-101\tafter-work" in _notice(run_handback_guard(tmp, wt2)), r.stdout + r.stderr)


@weight(3)
def test_step_elapsed_values() -> None:
    say("metrics.step_elapsed: 着手・前の区切りからの経過と、直近28日の中央値を出来事の時刻から出す")
    now = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)

    def ev(ago: int, kind: str, task: str = "T-1", difficulty: str = "sonnet", **fields) -> metrics.Event:
        return metrics.Event(now - timedelta(seconds=ago), kind, task, {"difficulty": difficulty, **fields})

    def shipped(ago: int, lead: int, task: str, difficulty: str = "sonnet", result: str = "SHIPPED") -> list:
        return [ev(ago + lead, "claim", task, difficulty), ev(ago, "ship", task, difficulty, result=result)]

    def elapsed(events: list, step: int = 1) -> metrics.StepElapsed | None:
        return metrics.step_elapsed(sorted(events, key=lambda e: e.at), "T-1", step, now)

    claim = ev(1000, "claim")
    lap = ev(600, "lap", stage="delegate", edge="start")
    check("claim が無ければ None", elapsed([ev(100, "claim", "T-2")]) is None)
    check("claim だけのフェーズ1はどちらも claim から", elapsed([claim]) == metrics.StepElapsed(1000, 1000, None))
    check("前の区切りは委譲の開始から", elapsed([claim, lap]) == metrics.StepElapsed(1000, 600, None))
    check("フェーズ2の前の区切りは番号1の step から",
          elapsed([claim, lap, ev(200, "step", step=1)], 2) == metrics.StepElapsed(1000, 200, None))
    check("同じ番号の step は起点にしない",
          elapsed([claim, lap, ev(200, "step", step=1)], 1) == metrics.StepElapsed(1000, 600, None))
    check("release 前の claim でなく後の claim から",
          elapsed([ev(5000, "claim"), ev(4000, "release"), claim]) == metrics.StepElapsed(1000, 1000, None))

    five = [e for i, lead in enumerate((100, 200, 300, 400, 900)) for e in shipped(3000, lead, f"T-{10 + i}")]
    check("同じ difficulty の SHIPPED が5件ならその中央値",
          elapsed([claim, *five]) == metrics.StepElapsed(1000, 1000, 300))
    day = 24 * 60 * 60
    short = [
        *five[:8],
        *shipped(29 * day, 500, "T-20"),
        *shipped(3000, 500, "T-21", "opus"),
        *shipped(3000, 500, "T-22", result="NOTHING"),
    ]
    check("4件だけ・28日より前・別の difficulty・NOTHING は数えず分母なし",
          elapsed([claim, *short]) == metrics.StepElapsed(1000, 1000, None))


@weight(3)
def test_step_elapsed_output() -> None:
    say("task.py step: STEPPED の後ろに経過の行を出し、台帳が引けなくても STEPPED と印は残す")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _wt2 = make_repo(tmp, verify="`true`")
        commit_task(main_path, taskfile.Task("T-100", "経過", "todo", "sonnet", "Y", (), BODY))
        run_task(wt1, "claim", "T-100")
        run_task(wt1, "edit", "T-100", "--section", "やること", "--body-file", "-",
                 stdin="### 1. 書く\n\n### 2. 試す\n\n### 3. 直す\n")
        flow = ledger.flow_dir(ledger.ledger_root(cwd=wt1))
        past = (datetime.now(timezone.utc) - timedelta(seconds=1000)).isoformat(timespec="seconds")
        for name in os.listdir(flow):
            path = os.path.join(flow, name)
            with open(path, encoding="utf-8") as f:
                rows = [json.loads(line) for line in f if line.strip()]
            write(path, "".join(json.dumps({**r, "t": past} if r["event"] == "claim" else r) + "\n" for r in rows))

        write(os.path.join(wt1, "work.txt"), "x\n")
        r = run_task(wt1, "step", "T-100", "1")
        lines = r.stdout.splitlines()
        found = re.fullmatch(r"ELAPSED\tT-100\t着手から (\d+)s\t前の区切りから (\d+)s", lines[1] if len(lines) > 1 else "")
        check("STEPPED の次の行に ELAPSED を出す（ship の記録が無いので中央値は無い）",
              r.returncode == 0 and lines[0].startswith("STEPPED\tT-100\t1/3\t")
              and found is not None and int(found.group(1)) >= 1000, r.stdout + r.stderr)

        shutil.rmtree(flow)
        r = run_task(wt1, "step", "T-100", "2")
        check("着手の記録が引けないときは ELAPSED を出さず、STEPPED と印は残す",
              r.returncode == 0 and r.stdout.startswith("STEPPED\tT-100\t2/3\t") and "ELAPSED" not in r.stdout
              and os.path.isfile(os.path.join(wt1, ".tw", "local", "task-step-stamps", "T-100.2")),
              r.stdout + r.stderr)


def _commit_files(repo: str, **files: str) -> None:
    for name, text in files.items():
        write(os.path.join(repo, name), text)
        git(repo, "add", name)
    git(repo, "commit", "-q", "-m", "主ブランチが進む")


@weight(15)
def test_handback_guard_skipped_steps() -> None:
    say("task.py handback-guard: フェーズが2つ以上の計画で tw step の記録が無いまま verify を通した返却は知らせる")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, wt2 = make_repo(tmp, verify="`true`")
        commit_task(main_path, taskfile.Task("T-100", "三フェーズ", "todo", "sonnet", "Y", (), BODY))
        commit_task(main_path, taskfile.Task("T-101", "一段", "todo", "sonnet", "Y", (), BODY))
        run_task(wt1, "claim", "T-100")
        run_task(wt1, "edit", "T-100", "--section", "やること", "--body-file", "-",
                 stdin="### 1. 書く\n\n### 2. 試す\n\n### 3. 直す\n")
        write(os.path.join(wt1, "work.txt"), "x\n")
        r = run_task(wt1, "verify")
        reason = _notice(run_handback_guard(tmp, wt1))
        check("step の記録が無いまま verify を通すと、tw step を打って返す旨を知らせる",
              r.returncode == 0 and "フェーズの記録が無い" in reason and "tw step T-100" in reason, r.stdout + r.stderr + reason)
        r = run_task(wt1, "step", "T-100", "1")
        run_task(wt1, "verify")
        check("step の記録が1つあれば通る", r.returncode == 0 and run_handback_guard(tmp, wt1) is None,
              r.stdout + r.stderr)

        run_task(wt2, "claim", "T-101")
        run_task(wt2, "edit", "T-101", "--section", "やること", "--body-file", "-", stdin="### 1. 書く\n")
        write(os.path.join(wt2, "work.txt"), "x\n")
        run_task(wt2, "verify")
        check("フェーズが1つの計画は記録無しで通る", run_handback_guard(tmp, wt2) is None)


@weight(15)
def test_handback_guard_parallel_steps() -> None:
    say("task.py step・pause・handback-guard: 同じ作業ツリーで並列のフェーズの担当どうしが互いの記録を崩さない")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _wt2 = make_repo(tmp, verify="`true`")
        commit_task(main_path, taskfile.Task("T-100", "並列のフェーズ", "todo", "sonnet", "Y", (), BODY))
        run_task(wt1, "claim", "T-100")
        plan = (
            "### 1. 書く\n- 触るファイル: `a.txt`\n"
            "### 2. 文書\n- 前の段: なし\n- 触るファイル: `b.txt`\n"
            "### 3. 合わせる\n"
        )
        run_task(wt1, "edit", "T-100", "--section", "やること", "--body-file", "-", stdin=plan)
        write(os.path.join(wt1, "a.txt"), "1\n")
        write(os.path.join(wt1, "b.txt"), "1\n")
        r = run_task(wt1, "step", "T-100", "1")
        check("フェーズ1の担当の tw step は通る", r.returncode == 0 and r.stdout.startswith("STEPPED\tT-100\t1/3\t"),
              r.stdout + r.stderr)
        write(os.path.join(wt1, "b.txt"), "2\n")
        check("フェーズ2の担当がフェーズ2の触るファイルを書き換えても、フェーズ1の返却は通る", run_handback_guard(tmp, wt1) is None)
        write(os.path.join(wt1, "a.txt"), "2\n")
        check("フェーズ1の触るファイルを書き換えればフェーズ1の記録は崩れる",
              "NOT_VERIFIED" in _notice(run_handback_guard(tmp, wt1)))
        run_task(wt1, "step", "T-100", "1")
        r = run_task(wt1, "step", "T-100", "2")
        steps = sorted(s.step for s in stamps.read_step_stamps(cwd=wt1) if s.task_id == "T-100")
        check("フェーズ2の担当の tw step はフェーズ1の記録を上書きせず、フェーズごとに残る", r.returncode == 0 and steps == [1, 2]
              and run_handback_guard(tmp, wt1) is None, r.stdout + r.stderr + repr(steps))
        write(os.path.join(wt1, "c.txt"), "1\n")
        check("どの並列のフェーズの触るファイルでもない書き換えは、どちらの記録も崩す",
              "NOT_VERIFIED" in _notice(run_handback_guard(tmp, wt1)))
        r = run_task(wt1, "pause", "T-100", "2")
        write(os.path.join(wt1, "a.txt"), "3\n")
        check("tw pause <ID> 2 はフェーズ1の触るファイルの書き換えで崩れない", r.returncode == 0
              and r.stdout.startswith("PAUSED\t") and run_handback_guard(tmp, wt1) is None, r.stdout + r.stderr)
        write(os.path.join(wt1, "b.txt"), "3\n")
        check("tw pause <ID> 2 はフェーズ2の触るファイルの書き換えで崩れる",
              "NOT_VERIFIED" in _notice(run_handback_guard(tmp, wt1)))
        r = run_task(wt1, "pause", "T-100", "3")
        check("最後のフェーズも tw pause <ID> <n> で記録できる",r.returncode == 0 and run_handback_guard(tmp, wt1) is None,
              r.stdout + r.stderr)
        r = run_task(wt1, "pause", "T-100", "4")
        check("tw pause のフェーズの外の番号は終了コード2", r.returncode == 2 and "usage:" in r.stderr, r.stdout + r.stderr)
        r = run_task(wt1, "pause", "T-100")
        check("tw pause <ID>（着手中）は引数なしと同じに PAUSED を出して記録する",r.returncode == 0
              and r.stdout.startswith("PAUSED\t") and run_handback_guard(tmp, wt1) is None, r.stdout + r.stderr)
        r = run_task(wt1, "pause", "T-999")
        check("tw pause <ID>（着手していない）は NOT_OWNER（終了コード4）", r.returncode == 4
              and r.stdout.strip() == "NOT_OWNER\tT-999", r.stdout + r.stderr)
        stamps.write_step_stamp(stamps.StepStamp(stamps.content_key("", cwd=wt1), "T-999", 1), cwd=wt1)
        run_task(wt1, "step", "T-100", "1")
        check("着手中でないタスクのフェーズの記録は tw step が消す",
              all(s.task_id == "T-100" for s in stamps.read_step_stamps(cwd=wt1)))


@weight(6)
def test_handback_guard_friction_log() -> None:
    say("task.py handback-guard: 作業のある返却の本文に friction log の行が無くても拒まず、log-only で記録する")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _wt2 = make_repo(tmp, verify="`true`", extra='steps = ["implement", "accept", "retrospect"]\n')
        commit_task(main_path, taskfile.Task("T-100", "友の記録", "todo", "sonnet", "Y", (), BODY))
        run_task(wt1, "claim", "T-100")
        run_task(wt1, "edit", "T-100", "--section", "やること", "--body-file", "-", stdin="### 1. 書く\n")

        def handback(body: str) -> dict | None:
            return run_handback_guard(tmp, wt1, "PreToolUse", "SubagentHandback", body=body)

        def passed(out: dict | None) -> bool:
            return out is None or "permissionDecision" not in out.get("hookSpecificOutput", {})

        check("作業の無い返却（計画だけの回）は本文に行が無くても通す", passed(handback("終わった\n")))

        write(os.path.join(wt1, "work.txt"), "x\n")
        r = run_task(wt1, "verify")
        def friction_rows() -> list[str]:
            d = os.path.join(gitinfo.git_common_dir(wt1), "hook-denials")
            if not os.path.isdir(d):
                return []
            return [
                line for name in os.listdir(d) for line in open(os.path.join(d, name), encoding="utf-8")
                if '"FRICTION_LOG_MISSING"' in line and '"log-only"' in line
            ]

        out = handback("終わった\n")
        context = out["hookSpecificOutput"].get("additionalContext", "") if out is not None else ""
        check("作業があり friction log の行が無い本文は拒まず通し、missing として扱う知らせを添え、log-only で1行記録する",
              r.returncode == 0 and passed(out) and "missing" in context and len(friction_rows()) == 1,
              r.stdout + r.stderr + str(out) + str(friction_rows()))
        check("`- friction log: なし` がある本文は通す", passed(handback("終わった\n- friction log: なし\n")))
        out = handback("終わった\nfriction log: なし\n")
        check("箇条の無い `friction log: なし` の本文も拒まず通し、log-only で1行足す",
              passed(out) and "friction log" in out["hookSpecificOutput"].get("additionalContext", "") and len(friction_rows()) == 2,
              str(out))
        check("色つきの行がある本文も通す", passed(handback("終わった\n- 黄: 検証が1回落ちた（tw verify）\n")))
        check("SubagentStop には何も出さない", run_handback_guard(tmp, wt1, "SubagentStop", None) is None)


def _friction_recorded(extra: str, difficulty: str) -> tuple[bool, str]:
    """設定の続き `extra` と `difficulty` の足場で、friction log の行の無い返却が記録か知らせになったかと、その証拠。"""
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _wt2 = make_repo(tmp, verify="`true`", extra=extra)
        commit_task(main_path, taskfile.Task("T-100", "友の記録", "todo", difficulty, "Y", (), BODY))
        run_task(wt1, "claim", "T-100")
        run_task(wt1, "edit", "T-100", "--section", "やること", "--body-file", "-", stdin="### 1. 書く\n")
        write(os.path.join(wt1, "work.txt"), "x\n")
        r = run_task(wt1, "verify")
        out = run_handback_guard(tmp, wt1, "PreToolUse", "SubagentHandback", body="終わった\n")
        d = os.path.join(gitinfo.git_common_dir(wt1), "hook-denials")
        rows = [
            line for name in (os.listdir(d) if os.path.isdir(d) else [])
            for line in open(os.path.join(d, name), encoding="utf-8") if '"FRICTION_LOG_MISSING"' in line
        ]
        return bool(rows) or "friction" in str(out), f"verify={r.returncode} {r.stdout}{r.stderr} {out} {rows}"


@weight(6)
def test_handback_guard_friction_default_steps() -> None:
    say("task.py handback-guard: steps を省いた設定では friction log の欠けを記録も知らせもしない")
    recorded, detail = _friction_recorded("", "sonnet")
    check("既定の並びは記録しない", not recorded, detail)


@weight(6)
def test_handback_guard_friction_pstack_flow() -> None:
    say("task.py handback-guard: retrospect があっても pstack 流のタスクは friction log の欠けを記録しない")
    retrospect = 'steps = ["implement", "accept", "retrospect"]\n'
    recorded, detail = _friction_recorded(retrospect + 'flow = "pstack"\n', "sonnet")
    check("flow = pstack は記録しない", not recorded, detail)


@weight(6)
def test_handback_guard_friction_by_difficulty() -> None:
    say("task.py handback-guard: flow = by-difficulty は script 流になる difficulty のタスクだけ friction log の欠けを記録する")
    extra = 'steps = ["implement", "accept", "retrospect"]\nflow = "by-difficulty"\n'
    recorded, detail = _friction_recorded(extra, "opus")
    check("opus は pstack 流で記録しない", not recorded, detail)
    recorded, detail = _friction_recorded(extra, "sonnet")
    check("sonnet は script 流で記録する", recorded, detail)


@weight(18)
def test_handback_guard_other_repo() -> None:
    say("task.py step・pause・handback-guard: 作業先が別のリポジトリなら、枝の名前がタスクIDの作業ツリーも見る")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, wt2 = make_repo(os.path.join(tmp, "own"), verify="`true`")
        work_repo, _, _ = make_repo(os.path.join(tmp, "work"), verify="`true`")
        commit_task(main_path, taskfile.Task("T-100", "作業先で直す", "todo", "sonnet", "Y", (), BODY))
        run_task(wt1, "claim", "T-100")
        plan = f"### 1. 書く\n\n### 2. 試す\n\n### 作業先\n- `{work_repo}`\n"
        r = run_task(wt1, "edit", "T-100", "--section", "やること", "--body-file", "-", stdin=plan)
        check("作業先の作業ツリーがまだ無ければ通す（計画だけの回）",
              r.returncode == 0 and run_handback_guard(tmp, wt1) is None, r.stdout + r.stderr)

        work_tree = os.path.join(tmp, "work-t-100")
        git(work_repo, "worktree", "add", "-q", "-b", "t-100", work_tree, "main")
        write(os.path.join(work_tree, "work.txt"), "x\n")
        git(work_tree, "add", "work.txt")
        git(work_tree, "commit", "-q", "-m", "作業先で直す")
        reason = _notice(run_handback_guard(tmp, wt1))
        check("作業先の作業ツリーにコミットがあり検証が無ければ、最後のフェーズの返却を知らせ、文に作業ツリーのパス",
              "NOT_VERIFIED\tnone" in reason and work_tree in reason, reason)

        r = run_task(wt1, "step", "T-100", "1")
        check("着手した作業ツリーで tw step を打てば、途中のフェーズの返却を通す",
              r.returncode == 0 and r.stdout.startswith("STEPPED\tT-100\t1/2\t") and run_handback_guard(tmp, wt1) is None,
              r.stdout + r.stderr)
        write(os.path.join(work_tree, "work.txt"), "y\n")
        check("フェーズの印のあとに作業先の中身を変えると知らせる",
              "NOT_VERIFIED" in _notice(run_handback_guard(tmp, wt1)))

        r = run_task(wt1, "pause")
        check("着手した作業ツリーで tw pause を打てば、作業先の中身が同じあいだ通す",
              r.returncode == 0 and run_handback_guard(tmp, wt1) is None, r.stdout + r.stderr)
        write(os.path.join(work_tree, "work.txt"), "z\n")
        git(work_tree, "commit", "-q", "-am", "直し直す")
        check("pause のあとに作業先の中身を変えると知らせる", _notice(run_handback_guard(tmp, wt1)) != "")

        r = run_task(work_tree, "verify")
        check("作業先の作業ツリーで tw verify が通れば（VERIFIED_SAME）最後のフェーズの返却を通す",
              r.returncode == 0 and run_handback_guard(tmp, wt1) is None, r.stdout + r.stderr)

        bare_repo = os.path.join(tmp, "bare")
        os.makedirs(bare_repo)
        git(bare_repo, "init", "-q", "-b", "main")
        git(bare_repo, "config", "user.email", "test@example.com")
        git(bare_repo, "config", "user.name", "test")
        write(os.path.join(bare_repo, "CLAUDE.md"), "# x\n\n## タスク運用\n\n- 検証コマンド: `true`\n")
        git(bare_repo, "add", "-A")
        git(bare_repo, "commit", "-q", "-m", "init")
        bare_tree = os.path.join(tmp, "bare-t-101")
        git(bare_repo, "worktree", "add", "-q", "-b", "t-101", bare_tree, "main")
        write(os.path.join(bare_tree, "work.txt"), "x\n")
        git(bare_tree, "add", "work.txt")
        git(bare_tree, "commit", "-q", "-m", "作業先で直す")
        commit_task(main_path, taskfile.Task("T-101", "台帳の無い作業先", "todo", "sonnet", "Y", (), BODY))
        run_task(wt2, "claim", "T-101")
        run_task(wt2, "edit", "T-101", "--section", "やること", "--body-file", "-",
                 stdin=f"### 1. 書く\n\n### 作業先\n- `{bare_repo}`\n")
        r = run_task(bare_tree, "verify")
        check(".tw/config.toml が無い作業先では、tw verify が MISSING で、最後のフェーズの返却を通す",
              r.returncode == 6 and r.stdout.strip() == "MISSING" and run_handback_guard(tmp, wt2) is None,
              r.stdout + r.stderr)

        ledgerless = os.path.join(tmp, "ledgerless")
        os.makedirs(ledgerless)
        git(ledgerless, "init", "-q", "-b", "main")
        git(ledgerless, "config", "user.email", "test@example.com")
        git(ledgerless, "config", "user.name", "test")
        write(os.path.join(ledgerless, ".tw", "config.toml"), 'verify = "true"\n')
        write(os.path.join(ledgerless, ".tw", ".gitignore"), "local/\n")
        git(ledgerless, "add", "-A")
        git(ledgerless, "commit", "-q", "-m", "init")
        ledgerless_tree = os.path.join(tmp, "ledgerless-t-102")
        git(ledgerless, "worktree", "add", "-q", "-b", "t-102", ledgerless_tree, "main")
        write(os.path.join(ledgerless_tree, "work.txt"), "x\n")
        git(ledgerless_tree, "add", "work.txt")
        git(ledgerless_tree, "commit", "-q", "-m", "作業先で直す")
        main_wt3 = os.path.join(tmp, "wt3")
        git(main_path, "worktree", "add", "-q", "-b", "wt3", main_wt3, "main")
        commit_task(main_path, taskfile.Task("T-102", "台帳は無いが設定がある作業先", "todo", "sonnet", "Y", (), BODY))
        run_task(main_wt3, "claim", "T-102")
        run_task(main_wt3, "edit", "T-102", "--section", "やること", "--body-file", "-",
                 stdin=f"### 1. 書く\n\n### 作業先\n- `{ledgerless}`\n")
        reason = _notice(run_handback_guard(tmp, main_wt3))
        check(".tw/config.toml が在る作業先では、記録が無ければ最後のフェーズの返却を知らせ、文に作業ツリーのパス",
              "NOT_VERIFIED\tnone" in reason and ledgerless_tree in reason, reason)
        r = run_task(ledgerless_tree, "verify")
        check(".beads の無い作業先でも tw verify が通れば最後のフェーズの返却を通す",
              r.returncode == 0 and r.stdout.startswith("VERIFIED\t") and run_handback_guard(tmp, main_wt3) is None,
              r.stdout + r.stderr)
        write(os.path.join(ledgerless_tree, "work.txt"), "y\n")
        check("記録のあとに中身を変えると知らせる", "NOT_VERIFIED" in _notice(run_handback_guard(tmp, main_wt3)))


def _main_touched_step(tmp: str, spec: str, advance: bool, forget: bool = False) -> subprocess.CompletedProcess:
    """`### 作業先` が `spec`（"name"・"absolute"）の2フェーズの計画で、着手した側から `tw step` 1 を打った結果。
    `advance` は作業先の主ブランチが名指すファイルを変える。`forget` は着手のあとに `repos.toml` を空にする。"""
    wt1, work_main, _work_tree, env = _named_claimed(tmp, "ff", absolute=spec == "absolute")
    work = work_main if spec == "absolute" else "plugins"
    plan = f"### 1. 書く\n\n### 2. 試す\n\n### 名指すファイル\n- `a.txt`\n\n### 作業先\n- `{work}`\n"
    r = run_task(wt1, "edit", "T-100", "--section", "やること", "--body-file", "-", stdin=plan, env=env)
    if r.returncode != 0:
        raise RuntimeError(r.stdout + r.stderr)
    if advance:
        _commit_files(work_main, **{"a.txt": "y\n"})
    if forget:
        write(os.path.join(env["XDG_CONFIG_HOME"], "tw", "repos.toml"), "")
    return run_task(wt1, "step", "T-100", "1", env=env)


@weight(16)
def test_step_main_touched() -> None:
    say("task.py step: 作業先を名前で書いても止まらず、作業先の主ブランチが名指すファイルを変えていれば MAIN_TOUCHED")
    stepped = "STEPPED\tT-100\t1/2\t"
    touched = "MAIN_TOUCHED\tT-100\ta.txt\n" + stepped
    cases = (
        ("名前・主ブランチは変わりなし", "name", False, False, stepped),
        ("名前・主ブランチが名指すファイルを変えた", "name", True, False, touched),
        ("絶対パス・主ブランチが名指すファイルを変えた", "absolute", True, False, touched),
        ("名前のパスが引けない", "name", True, True, stepped),
    )
    for label, spec, advance, forget, expected in cases:
        with tempfile.TemporaryDirectory() as tmp:
            r = _main_touched_step(tmp, spec, advance, forget)
            check(f"{label}: 終了コード0で、出力の先頭が {expected.split()[0]}",
                  r.returncode == 0 and r.stdout.startswith(expected) and "MISSING" not in r.stdout,
                  r.stdout + r.stderr)

    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _ = make_repo(tmp, verify="`true`")
        commit_task(main_path, taskfile.Task("T-100", "着手した側で直す", "todo", "sonnet", "Y", (), BODY))
        run_task(wt1, "claim", "T-100")
        run_task(wt1, "edit", "T-100", "--section", "やること", "--body-file", "-",
                 stdin="### 1. 書く\n\n### 2. 試す\n\n### 名指すファイル\n- `a.txt`\n")
        _commit_files(main_path, **{"a.txt": "y\n"})
        r = run_task(wt1, "step", "T-100", "1")
        check("作業先なし・主ブランチが名指すファイルを変えた: MAIN_TOUCHED のあとに STEPPED",
              r.returncode == 0 and r.stdout.startswith(touched), r.stdout + r.stderr)


def test_readonly_git() -> None:
    say("task.py: .git が読み取り専用でも claim・verify・verify-check・step が通り、git に書く claim・verify は GIT_READ_ONLY")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _ = make_repo(tmp, branch="切らない", verify="`true`")
        commit_task(main_path, taskfile.Task("T-100", "読み取り専用", "todo", "sonnet", "Y", (), BODY))
        git(wt1, "merge", "-q", "--ff-only", "main")
        state = os.path.join(tmp, "state")
        env = {ledger.STATE_DIR_ENV: state}
        with readonly_git(main_path):
            r = run_task(wt1, "claim", "T-100", env=env)
            check("claim が CLAIMED", r.returncode == 0 and r.stdout.startswith("CLAIMED\tT-100\t"), r.stdout + r.stderr)
            r = run_task(wt1, "edit", "T-100", "--section", "やること", "--body-file", "-",
                         stdin="### 1. 書く\n\n### 2. 試す\n", env=env)
            check("edit が EDITED", r.returncode == 0, r.stdout + r.stderr)
            write(os.path.join(wt1, "work.txt"), "x\n")
            r = run_task(wt1, "step", "T-100", "1", env=env)
            check("step が STEPPED", r.returncode == 0 and r.stdout.startswith("STEPPED\tT-100\t1/2\t"),
                  r.stdout + r.stderr)
            r = run_task(wt1, "verify", env=env)
            verified = r.stdout.splitlines()[0] if r.stdout else ""
            check("verify が VERIFIED", r.returncode == 0 and verified.startswith("VERIFIED\t"), r.stdout + r.stderr)
            r = run_task(wt1, "verify-check", env=env)
            check("verify-check が VERIFIED_SAME", r.stdout.startswith("VERIFIED_SAME\t"), r.stdout + r.stderr)
        tree = verified.split("\t")[1] if verified.count("\t") >= 1 else ""
        check("読み取り専用で取った鍵の木の SHA が、書ける .git で取った木と同じ",
              tree != "" and tree == stamps.content_tree(wt1), tree)

        write(os.path.join(main_path, "shared.txt"), "line2\n")
        git(main_path, "commit", "-q", "-am", "主ブランチを進める")
        head = git(wt1, "rev-parse", "HEAD").stdout
        before = snapshot(wt1, state)
        with readonly_git(main_path):
            r = run_task(wt1, "verify", env=env)
            check("取り込みが要る verify は GIT_READ_ONLY（終了コード11）で、検証コマンドを打たない",
                  r.returncode == 11 and r.stdout.startswith("GIT_READ_ONLY\t") and "sandbox" in r.stdout,
                  r.stdout + r.stderr)
            check("止まった verify は HEAD と作業ツリーを変えない",
                  git(wt1, "rev-parse", "HEAD").stdout == head
                  and {p: c for p, c in snapshot(wt1).items() if "/.tw/" not in p}
                  == {p: c for p, c in before.items() if p.startswith(wt1 + os.sep) and "/.tw/" not in p})

    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _ = make_repo(tmp, branch="既定", verify="`true`")
        commit_task(main_path, taskfile.Task("T-100", "枝を切る", "todo", "sonnet", "Y", (), BODY))
        state = os.path.join(tmp, "state")
        branch = git(wt1, "rev-parse", "--abbrev-ref", "HEAD").stdout
        with readonly_git(main_path):
            r = run_task(wt1, "claim", "T-100", env={ledger.STATE_DIR_ENV: state})
        check("枝を切る claim は印を立てる前に GIT_READ_ONLY（終了コード11）で止まる",
              r.returncode == 11 and r.stdout.startswith("GIT_READ_ONLY\t")
              and beads.CLAIM_HEAD_KEY not in metadata(main_path, "T-100")
              and not os.path.exists(os.path.join(wt1, ".tw", "local", "task-open-claims"))
              and git(wt1, "rev-parse", "--abbrev-ref", "HEAD").stdout == branch, r.stdout + r.stderr)


def _raw_git(cwd: str, *args: str) -> subprocess.CompletedProcess:
    """`ref-guard` を外す変数を付けない git（委譲先やメインが手で打つ git）。失敗しても例外にしない。"""
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=git_env(allow_ref_update=False))


def _raw_sh(cwd: str, command: str) -> subprocess.CompletedProcess:
    return subprocess.run(["sh", "-c", command], cwd=cwd, capture_output=True, text=True, env=git_env(allow_ref_update=False))


def _ref_hook(main_path: str) -> str:
    return os.path.join(gitinfo.git_common_dir(main_path), "hooks", ref_guard.HOOK_NAME)


def _read_bytes(path: str) -> bytes:
    with open(path, "rb") as f:
        return f.read()


@weight(6)
def test_ref_guard_blocks_commits() -> None:
    say("task.py ref-guard: 印が立って done 前の作業ツリーで、書き方と呼び手を問わずコミットを拒み、tw の git は通す")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, wt2 = make_repo(tmp, branch="切らない")
        commit_task(main_path, taskfile.Task("T-100", "拒む", "todo", "sonnet", "Y", (), BODY))
        commit_task(main_path, taskfile.Task("T-101", "done のあと", "todo", "sonnet", "Y", (), BODY))
        r = run_task(wt1, "claim", "T-100")
        hook = _ref_hook(main_path)
        check("claim で印付きの reference-transaction が置かれ、実行できる",
              r.returncode == 0 and os.access(hook, os.X_OK) and ref_guard.MARKER in _read_bytes(hook).decode(),
              r.stdout + r.stderr)

        write(os.path.join(wt1, "work.txt"), "x\n")
        _raw_git(wt1, "add", "work.txt")
        head = _raw_git(wt1, "rev-parse", "HEAD").stdout.strip()
        for label, run in (
            ("git commit -m x", lambda: _raw_git(wt1, "commit", "-q", "-m", "x")),
            ("sh -c 'git commit --no-verify -m x'", lambda: _raw_sh(wt1, "git commit -q --no-verify -m x")),
            ("git commit --amend", lambda: _raw_git(wt1, "commit", "-q", "--amend", "-m", "x")),
        ):
            done = run()
            check(f"呼び手を問わず（メインが手で打っても）拒む: {label}",
                  done.returncode != 0 and "が登録されていて" in done.stderr
                  and _raw_git(wt1, "rev-parse", "HEAD").stdout.strip() == head, done.stdout + done.stderr)
            if label == "git commit -m x":
                check("拒否文は委譲先の手（報告で返す）とメインの手（tw finish）を両方言う",
                      "報告で返す" in done.stderr and "tw finish" in done.stderr, done.stderr)
                moves = [r for r in _denial_rows(main_path) if r["rule"] == "MOVE_REF"]
                check("MOVE_REF の記録の actor は呼び手を見分けられないので 不明",
                      bool(moves) and all(r["actor"] == "不明" for r in moves), str(moves))

        write(os.path.join(main_path, "advance.txt"), "m\n")
        _raw_git(main_path, "add", "advance.txt")
        advanced = _raw_git(main_path, "commit", "-q", "-m", "main を進める")
        check("記録の無い作業ツリーのコミットは通る（本体）", advanced.returncode == 0, advanced.stderr)
        ff = _raw_git(wt1, "merge", "-q", "--ff-only", "main")
        check("主ブランチへの早送りは通る", ff.returncode == 0, ff.stderr)
        stash_name = f"gh908-selftest-{os.getpid()}"
        stashed = _raw_git(wt1, "stash", "push", "-q", "-u", "-m", stash_name)
        sha = next((l.split()[0] for l in _raw_git(wt1, "stash", "list", "--format=%H %gs").stdout.splitlines()
                    if l.endswith(stash_name)), None)
        check("git stash は通る", stashed.returncode == 0 and sha is not None, stashed.stderr)
        if sha is not None:
            _raw_git(wt1, "stash", "apply", "-q", sha)
            _raw_git(wt1, "stash", "drop", "-q")

        write(os.path.join(wt2, "other.txt"), "o\n")
        _raw_git(wt2, "add", "other.txt")
        other = _raw_git(wt2, "commit", "-q", "-m", "別の作業ツリー")
        check("記録の無い別の作業ツリーのコミットは通る", other.returncode == 0, other.stderr)
        _raw_git(wt2, "reset", "-q", "--hard", "main")

        r = run_task(wt1, "finish", "T-100", "--result-file", "-", "--message", "T-100: 完了", "--add", "work.txt",
                     stdin=RESULT_FULL)
        kinds = [l.split("\t", 1)[0] for l in r.stdout.splitlines()]
        check("tw finish は DONE・COMMITTED・SHIPPED まで進む",
              r.returncode == 0 and [k for k in kinds if k in ("DONE", "COMMITTED", "SHIPPED")] == ["DONE", "COMMITTED", "SHIPPED"],
              r.stdout + r.stderr)

        run_task(wt2, "claim", "T-101")
        write(os.path.join(wt2, "after.txt"), "a\n")
        _raw_git(wt2, "add", "after.txt")
        before = _raw_git(wt2, "commit", "-q", "-m", "done の前")
        check("done の前は素の git commit を拒む", before.returncode != 0 and "T-101" in before.stderr, before.stderr)
        run_task(wt2, "done", "T-101", "--result-file", "-", stdin=RESULT_FULL)
        after = _raw_git(wt2, "commit", "-q", "-m", "done のあと")
        check("tw done のあとの素の git commit は通る", after.returncode == 0, after.stderr)


def test_commit_guard_with_ref_guard() -> None:
    say("task.py commit-guard: ref-guard が効く作業ツリーではコミットを git の hook に任せ、外す変数は拒む")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _wt2 = make_repo(tmp, branch="切らない")
        commit_task(main_path, taskfile.Task("T-100", "任せる", "todo", "sonnet", "Y", (), BODY))
        run_task(wt1, "claim", "T-100")
        check("git commit の入力は通す（hook に任せる）", run_guard(tmp, wt1, "git commit -m x") is None)
        for command, refused in (
            ("git commit -m x", True), ("git cherry-pick main", True), ("git revert HEAD", True), ("git am x.patch", True),
            ("git merge --ff-only main", False), ("git rebase main", False),
        ):
            payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": wt1,
                                  "agent_id": "a-implementer", "session_id": "s-1"})
            r = run_task(tmp, "commit-guard", stdin=payload)
            check(f"委譲先（agent_id あり）の {command} は{'先に拒む' if refused else '通す（hook に任せる）'}",
                  r.returncode == 0 and (r.stdout != "") == refused, r.stdout + r.stderr)
        rows = [r for r in _denial_rows(main_path) if r["rule"] == "GIT_COMMIT"]
        check("委譲先のコミットの拒否は actor subagent・agent つきで残る",
              len(rows) == 4 and all(r["actor"] == "subagent" and r.get("agent") == "a-implementer" for r in rows),
              str(rows))
        reason = run_guard(tmp, wt1, "TW_REF_GUARD_ALLOW=1 git commit -m x")
        check("TW_REF_GUARD_ALLOW を付けたコマンドは拒む",
              reason is not None and "TW_REF_GUARD_ALLOW" in reason and "T-100" in reason, str(reason))
        check("export TW_REF_GUARD_ALLOW も拒む", run_guard(tmp, wt1, "export TW_REF_GUARD_ALLOW; git commit -m x") is not None)
        check("名前を読むだけのコマンドは通す", run_guard(tmp, wt1, "grep -rn TW_REF_GUARD_ALLOW .") is None)
        for command in (
            "git -c core.hooksPath=/dev/null commit -m x",
            "sh -c 'git -c core.hooksPath=/dev/null commit -m x'",
            "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.hooksPath GIT_CONFIG_VALUE_0=/dev/null sh ./c.sh",
            "GIT_CONFIG_PARAMETERS=\"'core.hooksPath'='/dev/null'\" git commit -m x",
            "git --config-env=core.hooksPath=HOOKS commit -m x",
            "git config core.hooksPath /dev/null",
            "git config --global core.hooksPath /tmp/hooks",
            "git config set core.hooksPath /tmp/hooks",
            "sh -c 'git config core.hooksPath /tmp/hooks'",
        ):
            reason = run_guard(tmp, wt1, command)
            check(f"core.hooksPath を指し直すコマンドは拒む: {command}",
                  reason is not None and "core.hooksPath" in reason, str(reason))
        for command in (
            "grep -rn hooksPath .",
            "rg -n core.hooksPath skills",
            "git config --get core.hooksPath",
            "git config get core.hooksPath",
            "git config core.hooksPath",
            "git config core.hooksPath 2>/dev/null",
            "git config --list | grep -i hookspath",
            "git log --grep hooksPath",
            "git config --unset core.hooksPath",
        ):
            check(f"hooksPath を読むだけ（か外して既定に戻す）のコマンドは通す: {command}", run_guard(tmp, wt1, command) is None)


def _guard_in_env(tmp: str, where: str, command: str, env: dict[str, str]) -> str | None:
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": where})
    r = run_task(tmp, "commit-guard", stdin=payload, env=env)
    if r.returncode != 0:
        raise RuntimeError(f"commit-guard が {r.returncode} で終わった: {r.stderr}")
    return None if r.stdout == "" else json.loads(r.stdout)["hookSpecificOutput"]["permissionDecisionReason"]


def _bin_with(tmp: str, name: str, links: dict[str, str]) -> str:
    """`links` の `{名前: 実体のパス}` だけを置いたディレクトリ。"""
    d = os.path.join(tmp, name)
    os.makedirs(d)
    for link, target in links.items():
        os.symlink(target, os.path.join(d, link))
    return d


@weight(5)
def test_commit_guard_covers_inactive_ref_guard() -> None:
    say("task.py commit-guard: 記録があり ref-guard が効かないどの場面でも、commit-guard が git commit を拒む")
    real_git = shutil.which("git") or "git"
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _wt2 = make_repo(tmp, branch="切らない")
        commit_task(main_path, taskfile.Task("T-100", "効かない場面", "todo", "sonnet", "Y", (), BODY))
        run_task(wt1, "claim", "T-100")
        hook = _ref_hook(main_path)
        body = _read_bytes(hook).decode()
        check("効いているあいだは commit-guard は通す", run_guard(tmp, wt1, "git commit -m x") is None)

        old_git = write(os.path.join(tmp, "old-git", "git"),
                        f'#!/bin/sh\n[ "$1" = --version ] && {{ echo "git version 2.27.0"; exit 0; }}\nexec {real_git} "$@"\n')
        os.chmod(old_git, 0o755)
        no_python = _bin_with(tmp, "no-python", {"git": real_git})
        for label, env in (
            ("git が 2.28 より古い", {"PATH": os.path.dirname(old_git) + os.pathsep + os.environ.get("PATH", "")}),
            ("python3 が PATH に無い", {"PATH": no_python}),
            ("環境に TW_REF_GUARD_ALLOW がある", {"TW_REF_GUARD_ALLOW": "1"}),
        ):
            check(f"{label}: commit-guard が git commit を拒む", _guard_in_env(tmp, wt1, "git commit -m x", env) is not None)

        for label, prepare in (
            ("殻の指す task.py が無い", lambda: write(hook, ref_guard.hook_body("/nonexistent/task.py"))),
            ("殻が実行できない", lambda: os.chmod(hook, 0o644)),
            ("殻が消えた", lambda: os.remove(hook)),
            ("利用者の hook に置き換わった", lambda: disarm_ref_guard(main_path)),
            ("core.hooksPath が設定された", lambda: git(main_path, "config", "core.hooksPath", os.path.join(tmp, "elsewhere"))),
        ):
            prepare()
            check(f"{label}: ref_guard.active は偽", not ref_guard.active(wt1), str(ref_guard.inactive_reason(wt1)))
            check(f"{label}: commit-guard が git commit を拒む", run_guard(tmp, wt1, "git commit -m x") is not None)
            _raw_git(main_path, "config", "--unset-all", "core.hooksPath")
            write(hook, body)
            os.chmod(hook, 0o755)
        check("殻を戻せば commit-guard はまた hook に任せる", run_guard(tmp, wt1, "git commit -m x") is None)


def _denial_rows(main_path: str) -> list[dict]:
    d = os.path.join(main_path, ".git", ledger.DENIALS_DIR_NAME)
    rows: list[dict] = []
    for name in sorted(os.listdir(d)) if os.path.isdir(d) else ():
        with open(os.path.join(d, name), encoding="utf-8") as f:
            rows += [json.loads(line) for line in f if line.strip()]
    return rows


@weight(9)
def test_commit_guard_git_operations() -> None:
    say("task.py commit-guard: 印が立った作業ツリーで git stash・add -A・push・worktree remove・branch -d を拒み、読む形は通す")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, wt2 = make_repo(tmp)
        commit_task(main_path, taskfile.Task("T-100", "拒む", "todo", "sonnet", "Y", (), BODY))
        disarm_ref_guard(main_path)
        run_task(wt1, "claim", "T-100")

        refused = (
            ("git stash", "GIT_STASH"),
            ("git stash push -u -m x", "GIT_STASH"),
            ("git stash -u", "GIT_STASH"),
            ("git stash pop", "GIT_STASH"),
            ("git stash apply stash@{0}", "GIT_STASH"),
            ("git stash drop", "GIT_STASH"),
            ("git -c core.pager=cat stash save x", "GIT_STASH"),
            ("git add -A", "GIT_ADD_ALL"),
            ("git add --all", "GIT_ADD_ALL"),
            ("git add -Av", "GIT_ADD_ALL"),
            ("git add .", "GIT_ADD_ALL"),
            ("git add ./", "GIT_ADD_ALL"),
            ("git add -- .", "GIT_ADD_ALL"),
            ("git add a.txt -A", "GIT_ADD_ALL"),
            ("git push", "GIT_PUSH"),
            ("git push origin main", "GIT_PUSH"),
            ("git push --force-with-lease", "GIT_PUSH"),
            ("/usr/bin/git push", "GIT_PUSH"),
            ("env FOO=1 git push", "GIT_PUSH"),
            ("git status && git push 2>&1", "GIT_PUSH"),
            (f"git -C {wt1} push", "GIT_PUSH"),
            ("git worktree remove ../x", "GIT_WORKTREE_REMOVE"),
            ("git worktree remove --force ../x", "GIT_WORKTREE_REMOVE"),
            ("git worktree prune", "GIT_WORKTREE_REMOVE"),
            ("git branch -d x", "GIT_BRANCH_DELETE"),
            ("git branch -D x", "GIT_BRANCH_DELETE"),
            ("git branch --delete x", "GIT_BRANCH_DELETE"),
            ("git branch -vd x", "GIT_BRANCH_DELETE"),
        )
        for command, rule in refused:
            check(f"拒む: {command}", run_guard(tmp, wt1, command) is not None)
            invocations = commit_guard._git_invocations(command, wt1)
            keys = [hit[0] for _w, sub, rest in invocations if (hit := commit_guard._dangerous_git(sub, rest))]
            check(f"規則 {rule}: {command}", keys == [rule], str(keys))
        reason = run_guard(tmp, wt1, "git push")
        check("理由にタスクIDと次の一手が入る", reason is not None and "T-100" in reason and "git push" in reason, str(reason))

        for command in (
            "git stash list",
            "git stash show",
            "git stash show -p stash@{0}",
            "git stash --help",
            "git add a.txt",
            "git add -- -A",
            "git add -- -A b.txt",
            "git add .gitignore",
            "git add src/.x",
            "git add -n -A",
            "git add --dry-run .",
            "git push -n",
            "git push --dry-run origin main",
            "git worktree list",
            "git worktree add ../y -b y",
            "git branch",
            "git branch -a",
            "git branch -v",
            "git branch --list",
            "git branch --show-current",
            "git branch -m a b",
            "git status",
            "git log --grep=stash",
            "git log --oneline -- push",
            "git config alias.push x",
            "git config --get remote.origin.url",
            "git diff -- .",
            "git show HEAD:push",
            'echo "git push"',
            "echo git add -A",
            'grep -n "git stash" README.md',
            "gh pr create",
            "gh pr push",
            "tw verify",
            "tw ship",
            "tw land gh-950",
            "tw finish T-100 --add a.txt",
            "git stash 'unclosed",
            f"git -C {wt2} push",
            f"cd {wt2} && git push",
            f"cd {wt2} && git add -A",
            "sh -c 'git push'",
        ):
            check(f"通す: {command}", run_guard(tmp, wt1, command) is None)
        check("記録の無い作業ツリーでは通す", run_guard(tmp, wt2, "git push") is None)

        payload = {"tool_name": "Bash", "tool_input": {"command": "git push"}, "cwd": wt1}
        for agent_id, expect in ((None, False), ("a-implementer", True)):
            fields = dict(payload, **({"agent_id": agent_id} if agent_id else {}))
            r = run_task(tmp, "commit-guard", "--agent-scoped", stdin=json.dumps(fields))
            check(f"--agent-scoped の git の拒否は agent_id={agent_id} で{'拒む' if expect else '通す'}",
                  r.returncode == 0 and (r.stdout != "") == expect, r.stdout + r.stderr)

        result_path = write(os.path.join(tmp, "result.md"), RESULT_FULL)
        run_task(wt1, "done", "T-100", "--result-file", result_path)
        for command in ("git push", "git stash", "git add -A", "git branch -d x", "git worktree remove ../x"):
            check(f"done のあとは通る: {command}", run_guard(tmp, wt1, command) is None)


@weight(9)
def test_commit_guard_acceptor() -> None:
    say("task.py commit-guard: レビュー役（--acceptor か agent_type）は書き込みの tw と検証コマンドの直打ちを拒み、読む形（tw show など）は通す")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, wt2 = make_repo(tmp, verify="`./check.sh`")
        commit_task(main_path, taskfile.Task("T-100", "拒む", "todo", "sonnet", "Y", (), BODY))
        disarm_ref_guard(main_path)
        run_task(wt1, "claim", "T-100")

        def denied(command: str, where: str = wt1, *flags: str, **fields: str) -> str | None:
            payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": where, "agent_id": "a-1", **fields}
            r = run_task(tmp, "commit-guard", *flags, stdin=json.dumps(payload))
            check(f"終了コード0: {command}", r.returncode == 0, r.stdout + r.stderr)
            return json.loads(r.stdout)["hookSpecificOutput"]["permissionDecisionReason"] if r.stdout else None

        refused = (
            "tw edit GH-1 --summary x",
            "tw verify",
            "tw accept T-100",
            "/usr/local/bin/tw accept T-100",
            "env X=1 tw edit GH-1 --summary x",
            "X=1 tw edit GH-1 --summary x",
            "command tw edit GH-1 --summary x",
            "tw relay T-100 確かめ方 --body-file -",
            "tw config set verify true",
            "tw show GH-1 && tw edit GH-1 --summary x",
            "git status && tw verify",
            f"cd {wt1} && tw verify",
            "./check.sh",
        )
        passed = (
            "git diff main..HEAD",
            "git log --oneline -3",
            "cat README.md",
            "python3 skills/task-model/scripts/tests/selftest_task.py test_x",
            "echo tw",
            'grep -n "tw verify" README.md',
            "twine upload",
            "ls tw",
            "tw 'unclosed",
            f"cd {wt2} && tw edit GH-1 --summary x",
            "tw show GH-1",
            "env X=1 tw status",
            "/usr/local/bin/tw show GH-1",
            "tw verify-check",
            "tw relay T-100 確かめ方",
            "tw config",
        )
        for label, flags, fields in (
            ("--acceptor", ("--acceptor",), {}),
            ("--agent-scoped・agent_type=acceptor", ("--agent-scoped",), {"agent_type": "acceptor"}),
            ("--agent-scoped・agent_type=tsukumo-workflow:acceptor", ("--agent-scoped",), {"agent_type": "tsukumo-workflow:acceptor"}),
        ):
            for command in refused:
                check(f"拒む（{label}）: {command}", denied(command, wt1, *flags, **fields) is not None)
            for command in passed:
                check(f"通す（{label}）: {command}", denied(command, wt1, *flags, **fields) is None)
            check(f"記録の無い木では通す（{label}）", denied("tw verify", wt2, *flags, **fields) is None)
            check(f"拒む（{label}）: レビュー役の tw edit", denied("tw edit T-100 --summary x", wt1, *flags, **fields) is not None)
            check(f"通す（{label}）: レビュー役の tw show", denied("tw show T-100", wt1, *flags, **fields) is None)
            reason = denied("tw verify", wt1, *flags, **fields)
            check(f"tw の理由はレビュー役向け（{label}）", reason is not None and "レビュー役" in reason, str(reason))
            reason = denied("./check.sh", wt1, *flags, **fields)
            check(f"検証コマンドの理由は tw verify を案内しない（{label}）",
                  reason is not None and "tw verify" not in reason and "メイン" in reason, str(reason))

        for agent_type in ("implementer", "tsukumo-workflow:implementer", "no-delegate", "tsukumo-workflow:no-delegate", "general-purpose"):
            check(f"agent_type={agent_type} の tw verify は通す", denied("tw verify", wt1, "--agent-scoped", agent_type=agent_type) is None)
        check("旗も agent_type も無い tw verify は通す", denied("tw verify", wt1) is None)
        reason = denied("./check.sh", wt1, "--agent-scoped", agent_type="implementer")
        check("委譲先の検証コマンドの理由は tw verify を案内する", reason is not None and "tw verify" in reason, str(reason))
        check("レビュー役でも git commit は拒む", denied("git commit -m x", wt1, "--acceptor") is not None)


@weight(9)
def test_commit_guard_implementer() -> None:
    say("task.py commit-guard: 実装役（agent_type が implementer）は一覧の外の tw を拒み、一覧の tw・記録の無い木・ほかの役は通す")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, wt2 = make_repo(tmp, verify="`./check.sh`")
        commit_task(main_path, taskfile.Task("T-100", "拒む", "todo", "sonnet", "Y", (), BODY))
        disarm_ref_guard(main_path)
        run_task(wt1, "claim", "T-100")

        def denied(command: str, where: str = wt1, **fields: str) -> str | None:
            payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": where, "agent_id": "a-1", **fields}
            r = run_task(tmp, "commit-guard", "--agent-scoped", stdin=json.dumps(payload))
            check(f"終了コード0: {command}", r.returncode == 0, r.stdout + r.stderr)
            return json.loads(r.stdout)["hookSpecificOutput"]["permissionDecisionReason"] if r.stdout else None

        refused = (
            *(f"tw {sub} T-100" for sub in "claim release done finish ship new adopt hold accept flow-result lap land sync".split()),
            "tw config set verify true",
            "env X=1 tw done T-100",
            "tw show T-100 && tw done T-100",
            "tw",
        )
        passed = (
            "tw show T-100",
            "tw edit T-100 --summary x",
            "tw verify",
            "tw step T-100 1",
            "tw pause",
            "tw relay T-100 実装",
            "tw relay T-100 実装 --body-file -",
            "tw brief implementer T-100",
            "tw plan-phases T-100 --through 計画",
            "tw plan-check T-100",
            "tw verify-check",
        )
        for agent_type in ("implementer", "tsukumo-workflow:implementer"):
            for command in refused:
                reason = denied(command, agent_type=agent_type)
                check(f"拒む（{agent_type}）: {command}",
                      reason is not None and "着手・マージ・登録はメインが行う" in reason and "報告に書いて返す" in reason, str(reason))
            for command in passed:
                check(f"通す（{agent_type}）: {command}", denied(command, agent_type=agent_type) is None)
            check(f"記録の無い木では通す（{agent_type}）", denied("tw claim T-100", wt2, agent_type=agent_type) is None)
        for agent_type in ("general-purpose", "fork", "pstack:poteto-agent", "my-implementer"):
            check(f"agent_type={agent_type} の tw done は通す", denied("tw done T-100", agent_type=agent_type) is None)
        check("agent_type の無い tw done は通す", denied("tw done T-100") is None)
        rules = {row["rule"] for row in hook_rules.denial_rows(main_path)}
        check("拒否の記録の rule は IMPLEMENTER_TW だけ", rules == {"IMPLEMENTER_TW"}, str(rules))



@weight(9)
def test_commit_guard_bd_writes() -> None:
    say("task.py commit-guard: 印が立った作業ツリーで書き込みの bd を拒み（メインにも）、読む形と tw 経由は通す")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, wt2 = make_repo(tmp)
        commit_task(main_path, taskfile.Task("T-100", "拒む", "todo", "sonnet", "Y", (), BODY))
        disarm_ref_guard(main_path)
        run_task(wt1, "claim", "T-100")

        def verdict(command: str, where: str, *flags: str, agent_id: str | None = None) -> bool:
            payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": where}
            if agent_id:
                payload["agent_id"] = agent_id
            r = run_task(tmp, "commit-guard", *flags, stdin=json.dumps(payload))
            check(f"終了コード0: {command}", r.returncode == 0, r.stdout + r.stderr)
            return r.stdout != ""

        refused = (
            "bd update GH-1 --claim",
            "bd close x",
            "bd reclaim",
            "bd create x",
            "bd unclaim x",
            "bd reopen x",
            "bd delete x",
            "bd label add x y",
            "bd --actor a update x",
            "bd --json -q close x",
            "bd -C /x close y",
            "bd dep add a b",
            "bd dep remove a b",
            "bd kv set k v",
            "bd kv clear k",
            "bd config set k v",
            "bd github sync",
            "bd jira push",
            "/usr/local/bin/bd create x",
            "env BEADS_ACTOR=a bd update x",
            "BEADS_ACTOR=a bd close x",
            "bd show GH-1 && bd close GH-1",
            f"cd {wt1} && bd close x",
        )
        passed = (
            "bd show GH-1",
            "bd show GH-1 --json",
            "bd list --json",
            "bd ready",
            "bd kv get k",
            "bd kv list",
            "bd dep list x",
            "bd dep tree x",
            "bd dep cycles",
            "bd config get k",
            "bd --readonly update x",
            "bd search update",
            "bd where",
            "bd doctor",
            "echo bd update",
            'grep "bd close" README.md',
            "git log --grep='bd update'",
            "bdx update",
            "bd",
            "tw edit GH-950 --section x --body-file -",
            "tw claim GH-1",
            "tw done GH-1",
            "tw ship",
            "bd 'close",
            f"cd {wt2} && bd close x",
        )
        for flags, agent_id in (((), None), (("--agent-scoped",), None), (("--agent-scoped",), "a-implementer")):
            label = f"{' '.join(flags) or '指定なし'}・agent_id={agent_id}"
            for command in refused:
                check(f"拒む（{label}）: {command}", verdict(command, wt1, *flags, agent_id=agent_id))
            for command in passed:
                check(f"通す（{label}）: {command}", not verdict(command, wt1, *flags, agent_id=agent_id))
            check(f"記録の無い木では通す（{label}）", not verdict("bd close x", wt2, *flags, agent_id=agent_id))

        reason = run_guard(tmp, wt1, "bd close x")
        check("理由にタスクIDと tw を案内する", reason is not None and "T-100" in reason and "tw" in reason, str(reason))

        calls = []
        original = commit_guard._bd_verdict
        commit_guard._bd_verdict = lambda command, start: calls.append(command) or None
        try:
            payload = {"tool_name": "Bash", "tool_input": {"command": "ls -la && git status"}, "cwd": wt1}
            check("bd の語が無い主の Bash は bd の判定（解析）に入らない",
                  commit_guard.decide_main(payload) is None and calls == [], str(calls))
            commit_guard.decide_main(dict(payload, tool_input={"command": "bd show x"}))
            check("bd の語がある主の Bash は bd の判定に入る", calls == ["bd show x"], str(calls))
            check("Bash 以外は判定しない", commit_guard.decide_main(dict(payload, tool_name="Edit")) is None)
        finally:
            commit_guard._bd_verdict = original

        result_path = write(os.path.join(tmp, "result.md"), RESULT_FULL)
        run_task(wt1, "done", "T-100", "--result-file", result_path)
        check("done のあとの bd close は通る", run_guard(tmp, wt1, "bd close x") is None)


def _exit_with_output(fn, *args) -> tuple[int | None, str]:
    import contextlib
    import io

    out = io.StringIO()
    code = None
    with contextlib.redirect_stdout(out):
        try:
            fn(*args)
        except SystemExit as e:
            code = e.code
    return code, out.getvalue()


def run_lane_hook(where: str, event: str, name: str | None = None, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    """`tw lane-hook` に入力を渡す。`where` は入力の cwd で、打つ cwd もそこ。"""
    payload = {"hook_event_name": event, "cwd": where, "session_id": "s-1"}
    if name is not None:
        payload["name"] = name
    return run_task(where, "lane-hook", stdin=json.dumps(payload), env=env)


def _lane_hook_repo(tmp: str, tasks: tuple[str, ...]) -> tuple[str, str, dict[str, str]]:
    """`(本体, 起点, 各タスクのレーンの作業ツリー)`。`tasks` は順に `--lane` で着手する（最後の予約だけが残る）。"""
    main_path, wt1, _ = make_repo(tmp)
    lane_paths: dict[str, str] = {}
    for task in tasks:
        commit_task(main_path, taskfile.Task(task, "並行", "todo", "sonnet", "Y", (), BODY))
    for task in tasks:
        r = run_task(wt1, "claim", task, "--lane", env={"TW_LANE_RESERVATION_WAIT": "0"})
        lane_paths[task] = r.stdout.splitlines()[0].rsplit("lane=", 1)[1]
        if task != tasks[-1]:
            lanes.consume_reservation(wt1, wt1)
    return main_path, wt1, lane_paths


def test_lane_hook_create() -> None:
    say("task.py lane-hook (WorktreeCreate): 実行の結び付け・予約の消費・代行の作成の3規則")
    with tempfile.TemporaryDirectory() as tmp:
        _main, wt1, paths = _lane_hook_repo(tmp, ("T-100",))
        lane = paths["T-100"]
        r = run_lane_hook(wt1, "WorktreeCreate", "wf_run1-1")
        check("予約のある起点の wf_<ID>-1 はレーンのパスを1行だけ返す",
              r.returncode == 0 and r.stdout == lane + "\n", repr((r.returncode, r.stdout, r.stderr)))
        check("予約を消費して実行の ID を結び付ける",
              lanes.read_reservation(wt1, wt1) is None and lanes.lane_of_run("run1", wt1) is not None)
        for n in (2, 3):
            r = run_lane_hook(wt1, "WorktreeCreate", f"wf_run1-{n}")
            check(f"同じ実行の ID の -{n} は同じパス", r.returncode == 0 and r.stdout == lane + "\n", r.stdout + r.stderr)

        r = run_lane_hook(wt1, "WorktreeCreate", "wf_run2-1")
        delegated = os.path.join(os.path.realpath(wt1), ".claude", "worktrees", "wf_run2-1")
        check("別の実行の ID で予約が無ければ規則3の作業ツリー（枝 worktree-<name>）",
              r.returncode == 0 and os.path.realpath(r.stdout.strip()) == delegated and r.stdout.count("\n") == 1
              and os.path.isdir(delegated) and gitinfo.current_branch(cwd=delegated) == "worktree-wf_run2-1"
              and git(delegated, "rev-parse", "HEAD").stdout == git(wt1, "rev-parse", "HEAD").stdout, r.stdout + r.stderr)
        check("作成の記録が登録簿に残る", lanes.delegated_of_worktree(delegated, wt1) is not None)

    with tempfile.TemporaryDirectory() as tmp:
        _main, wt1, paths = _lane_hook_repo(tmp, ("T-100",))
        r = run_lane_hook(wt1, "WorktreeCreate", "agent-abc123")
        check("agent-<ID> は予約があっても消費せず規則3",
              r.returncode == 0 and r.stdout.strip().endswith(os.path.join(".claude", "worktrees", "agent-abc123"))
              and lanes.read_reservation(wt1, wt1) == "T-100", r.stdout + r.stderr)

    with tempfile.TemporaryDirectory() as tmp:
        _main, wt1, paths = _lane_hook_repo(tmp, ("T-100",))
        r = run_lane_hook(wt1, "WorktreeCreate", "wf_run3-1", env={"TW_LANE_RESERVATION_TTL": "0"})
        check("期限切れの予約は消費されず規則3",
              r.returncode == 0 and os.path.realpath(r.stdout.strip()) != os.path.realpath(paths["T-100"])
              and lanes.lane_of_run("run3", wt1) is None, r.stdout + r.stderr)
        r = run_lane_hook(wt1, "WorktreeCreate", "wf_run3-1")
        check("同じ name を作り直せなければ stderr に1行・終了コード1・stdout 空",
              r.returncode == 1 and r.stdout == "" and len(r.stderr.strip().splitlines()) == 1, repr((r.returncode, r.stdout, r.stderr)))

    with tempfile.TemporaryDirectory() as tmp:
        r = run_task(tmp, "lane-hook", stdin=json.dumps({"hook_event_name": "WorktreeCreate", "cwd": tmp, "name": "wf_x-1"}))
        check("git の外の cwd は終了コード1・stdout 空", r.returncode == 1 and r.stdout == "" and r.stderr.strip() != "", repr((r.returncode, r.stdout, r.stderr)))


def test_lane_hook_stop() -> None:
    say("task.py lane-hook (SubagentStop): 代行で作成した作業ツリーは、変更が無ければ削除し、あれば残す")
    with tempfile.TemporaryDirectory() as tmp:
        _main, wt1, paths = _lane_hook_repo(tmp, ("T-100",))
        lane = paths["T-100"]

        def made(name: str) -> str:
            return run_lane_hook(wt1, "WorktreeCreate", name).stdout.strip()

        def branch_exists(branch: str) -> bool:
            return git(wt1, "branch", "--list", branch).stdout.strip() != ""

        lanes.consume_reservation(wt1, wt1)
        clean, dirty, committed = made("wf_a-1"), made("wf_b-1"), made("wf_c-1")
        write(os.path.join(dirty, "new.txt"), "x\n")
        write(os.path.join(committed, "c.txt"), "c\n")
        git(committed, "add", "c.txt")
        git(committed, "commit", "-q", "-m", "work")

        r = run_lane_hook(clean, "SubagentStop")
        check("変更の無い代行の作業ツリーは作業ツリーと枝ごと削除される",
              r.returncode == 0 and r.stdout == "" and not os.path.lexists(clean) and not branch_exists("worktree-wf_a-1")
              and lanes.delegated_of_worktree(clean, wt1) is None, repr((r.returncode, r.stdout, r.stderr)))
        for label, wt, branch in (("未追跡のファイルがある", dirty, "worktree-wf_b-1"), ("新しいコミットがある", committed, "worktree-wf_c-1")):
            r = run_lane_hook(wt, "SubagentStop")
            check(f"{label}代行の作業ツリーは残る", r.returncode == 0 and os.path.isdir(wt) and branch_exists(branch), r.stdout + r.stderr)
        r = run_lane_hook(lane, "SubagentStop")
        check("レーンの作業ツリーには何もしない", r.returncode == 0 and r.stdout == "" and os.path.isdir(lane))
        r = run_lane_hook(wt1, "SubagentStop")
        check("起点の作業ツリーにも何もしない", r.returncode == 0 and r.stdout == "" and os.path.isdir(wt1))
        stray = os.path.join(wt1, ".claude", "worktrees", "stray")
        git(wt1, "worktree", "add", "-q", "-b", "worktree-stray", stray)
        r = run_lane_hook(stray, "SubagentStop")
        check("記録に無い作業ツリーには何もしない", r.returncode == 0 and r.stdout == "" and os.path.isdir(stray) and branch_exists("worktree-stray"))


def _structured_patch(before: list[str], after: list[str]) -> list[dict]:
    """`Edit`・上書きの `Write` の `tool_response.structuredPatch` と同じ形（前後3行つき）。"""
    hunks = []
    for group in difflib.SequenceMatcher(None, before, after, autojunk=False).get_grouped_opcodes(3):
        body: list[str] = []
        for tag, old_start, old_end, new_start, new_end in group:
            if tag == "equal":
                body += [f" {line}" for line in before[old_start:old_end]]
            else:
                body += [f"-{line}" for line in before[old_start:old_end]]
                body += [f"+{line}" for line in after[new_start:new_end]]
        (_, old_start, _, new_start, _), (_, _, old_end, _, new_end) = group[0], group[-1]
        hunks.append({"oldStart": old_start + 1, "oldLines": old_end - old_start,
                      "newStart": new_start + 1, "newLines": new_end - new_start, "lines": body})
    return hunks


def _tool_response(before: list[str] | None, after: list[str]) -> dict:
    """`before` が `None` なら新規の `Write`、あれば編集の `tool_response`。"""
    if before is None:
        return {"type": "create", "originalFile": None, "structuredPatch": []}
    return {"type": "update", "structuredPatch": _structured_patch(before, after)}


def _post_edit(cwd: str, path: str, before: list[str] | None, after: list[str]) -> dict:
    """`path` に `after` を書き、その編集の `PostToolUse` の入力（`agent_id` なし）を返す。"""
    write(path, "\n".join(after) + "\n")
    return {"hook_event_name": "PostToolUse", "tool_name": "Write" if before is None else "Edit", "cwd": cwd,
            "tool_input": {"file_path": path}, "tool_response": _tool_response(before, after)}


def _added_hits(path: str, before: list[str] | None, after: list[str]) -> list[added_line_hook.Hit]:
    return added_line_hook.hits(path, after, added_line_hook.added_numbers(_tool_response(before, after), after))


def test_added_line_hook_extract() -> None:
    say("task.py added-line-hook: 足した行からコメントの行と言い切りの行を取り出し、知らせの文にする")
    code = ["const a = 1;", "const b = 2;"]
    doc = ["/**", " * 元の説明", " */", *code]
    many = [f"// 理由 {i}" for i in range(added_line_hook.MAX_LINES + 3)]
    for label, path, before, after, expected in (
        (".ts に // の行を足す", "/w/a.ts", code, [code[0], "// 理由", code[1]], [(2, "// 理由")]),
        (".ts の /** */ の中に行を足す", "/w/a.ts", doc, [*doc[:2], " * 足した説明", *doc[2:]], [(3, "* 足した説明")]),
        ("新規の .py の # の行", "/w/a.py", None, ["x = 1", "# 理由", "y = 2"], [(2, "# 理由")]),
        ("コードの行だけを足す", "/w/a.ts", code, [*code, "const c = 3;"], []),
        ("コメントの行を消すだけ", "/w/a.ts", ["// 理由", *code], code, []),
        ("上書きで、前からあるコメントは出さない", "/w/a.ts", ["// 前から", *code], ["// 前から", *code, "// 足した"], [(4, "// 足した")]),
        ("記号だけの行", "/w/a.ts", code, ["/**", " * 説明", " */", *code], [(2, "* 説明")]),
        ("記号だけの # の行", "/w/a.py", None, ["#", "# 理由"], [(2, "# 理由")]),
        (".md は言い切りの語を含む行だけ", "/w/a.md", ["# 題"], ["# 題", "必ず通る。", "通ることがある。"], [(2, "必ず通る。")]),
        ("docs/history/ の下", "/w/docs/history/a.md", None, ["必ず通る。"], []),
        ("docs/research/ の下", "/w/docs/research/a.ts", None, ["// 理由"], []),
        ("拡張子が表に無い", "/w/a.css", None, ["/* 必ず効く */", "# 必ず"], []),
    ):
        found = [(hit.number, hit.text) for hit in _added_hits(path, before, after)]
        check(f"{label} → {expected}", found == expected, repr(found))

    before, after = code, [code[0], "// 理由", code[1]]
    shifted = ["import x;", "// 前からある行", *after]
    check("差分の字が編集後のファイルの同じ番号の行と違えば出さない",
          added_line_hook.added_numbers(_tool_response(before, after), shifted) == set())

    text = added_line_hook.notice("src/a.ts", _added_hits("/w/a.ts", code, ["// すべて消す", "// どれも残す", "// 理由", *code]))
    check("言い切りの語があるコメントの行には印を付け、及ぶ範囲の1文と判定の1問を1回ずつ添える",
          text.splitlines()[1:4] == ["1\t（言い切り）// すべて消す", "2\t（言い切り）// どれも残す", "3\t// 理由"]
          and text.count(added_line_hook.CLAIM_NOTE) == 1 and text.count(added_line_hook.COMMENT_NOTE) == 1
          and text.count("src/a.ts") == 1, text)
    text = added_line_hook.notice("a.ts", _added_hits("/w/a.ts", code, ["// 理由", *code]))
    check("言い切りの語が無ければ、及ぶ範囲の1文を付けない", added_line_hook.CLAIM_NOTE not in text, text)
    text = added_line_hook.notice("a.md", _added_hits("/w/a.md", None, ["必ず通る。"]))
    check(".md だけの知らせには判定の1問を付けない",
          added_line_hook.CLAIM_NOTE in text and added_line_hook.COMMENT_QUESTION not in text, text)
    text = added_line_hook.notice("a.ts", _added_hits("/w/a.ts", None, many))
    check("上限を超えた行は「ほか n 行」にまとめる",
          many[added_line_hook.MAX_LINES - 1] in text and many[added_line_hook.MAX_LINES] not in text and "ほか 3 行" in text, text)
    long_line = "// " + "あ" * added_line_hook.MAX_LINE_CHARS
    text = added_line_hook.notice("a.ts", _added_hits("/w/a.ts", None, [long_line]))
    check("長い行は上限の字数で切って … を付ける",
          f"1\t{long_line[:added_line_hook.MAX_LINE_CHARS]}…" in text.splitlines(), text)
    with open(os.path.join(PLUGIN_ROOT, "skills", "comment-audit", "SKILL.md"), encoding="utf-8") as f:
        question_source = re.sub(r"\n|\*\*", "", f.read())
    check("判定の1問の字は comment-audit の SKILL.md の字と同じ", added_line_hook.COMMENT_QUESTION in question_source)


def test_added_line_hook_gone() -> None:
    say("task.py added-line-hook: コードから消えた識別子と、それを指すコメント・文書の行を取り出し、知らせの文にする")
    with tempfile.TemporaryDirectory() as tmp:

        def repo(name: str, files: dict[str, str]) -> str:
            root = os.path.realpath(os.path.join(tmp, name))
            os.makedirs(root)
            git(root, "init", "-q")
            for rel, content in files.items():
                write(os.path.join(root, rel), content)
            git(root, "add", "-A")
            return root

        def report(root: str, before: list[str], after: list[str], rel: str = "src/a.ts") -> list[str]:
            """`rel` を `before` から `after` へ編集したときの知らせの行（見出しを含む）。候補の指し先が無ければ空。"""
            edited = os.path.join(root, rel)
            write(edited, "\n".join(after) + "\n")
            lines = "\n".join([*after, ""]).split("\n")
            response = _tool_response(before, after)
            names = added_line_hook.gone_names(response, lines, os.path.splitext(rel)[1])
            added = added_line_hook.added_numbers(response, lines)
            found = added_line_hook.pointers(root, names, edited, added) if names else []
            return added_line_hook.gone_notice(found).splitlines() if found else []

        before = ["const oldName = 1;", "const keep = 2;"]
        after = ["const keep = 2;"]
        pointing = {"src/b.ts": "// oldName を使う\nexport {};\n", "docs/a.md": "`oldName` の説明\n"}
        root = repo("remain", {"src/a.ts": "\n".join(before) + "\n", **pointing})
        out = report(root, before, after)
        check("名前がコードの行から消え、別ファイルのコメントと .md に残れば、両方を path:行 で出す",
              out[1:] == [f"{os.path.join(root, 'docs/a.md')}:1\toldName", f"{os.path.join(root, 'src/b.ts')}:1\toldName"],
              repr(out))

        root = repo("kept", {**pointing, "src/c.ts": "use(oldName);\n"})
        check("同じ名前が別のコードの行に残れば出さない", report(root, before, after) == [])
        root = repo("untracked", pointing)
        write(os.path.join(root, "src", "new.ts"), "use(oldName);\n")
        check("未追跡の新規ファイルのコードの行に残っても出さない", report(root, before, after) == [])

        root = repo("records", {"docs/history/a.md": "oldName\n", "docs/research/b.ts": "// oldName\n", "c.json": '{"oldName": 1}\n'})
        check("残りが docs/history/・docs/research/・.json の行だけなら出さない", report(root, before, after) == [])

        root = repo("candidates", {"docs/a.md": "onlyComment と plain と oldName と deepName の説明\n"})
        block = ["/*", " a", " b", " c", " d", " deepName", " */", "const keep = 2;"]
        for label, old, new, rel in (
            ("消えたのがコメントの行の中の名前だけ", ["// onlyComment", *after], after, "src/a.ts"),
            ("差分の外で始まる複数行コメントの中の名前だけ", block, [*block[:5], *block[6:]], "src/a.ts"),
            ("形が当たらない1語", ["const plain = 1;", *after], after, "src/a.ts"),
            ("行を書き換えて名前は残る", before, ["const oldName = 3;", *after], "src/a.ts"),
            ("拡張子が表に無いファイルの編集", before, after, "src/a.md"),
        ):
            out = report(root, old, new, rel)
            check(f"{label}なら出さない", out == [], repr(out))
        check("新規の Write は候補を持たない",
              added_line_hook.gone_names(_tool_response(None, after), after, ".ts") == set())

        many = "".join(f"- {i} 本目の manyName\n" for i in range(5))
        root = repo("limit", {"docs/a.md": many, "docs/z.md": "rareName の説明\nrareName と manyName\n"})
        out = report(root, ["const manyName = rareName;"], ["const x = 1;"])
        a_md, z_md = os.path.join(root, "docs/a.md"), os.path.join(root, "docs/z.md")
        check("指す行の少ない名前から並べ、同じ行は1回で5行まで出し、残りを「ほか n 行」にする",
              out[1:] == [f"{z_md}:1\trareName", f"{z_md}:2\trareName",
                          *(f"{a_md}:{i}\tmanyName" for i in (1, 2, 3)), "ほか 2 行"],
              repr(out))


@weight(6)
def test_added_line_hook() -> None:
    say("task.py added-line-hook: 着手中の作業ツリーでサブエージェントが足した行を、拒まずに1回だけ知らせる")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, wt2 = make_repo(tmp)
        commit_task(main_path, taskfile.Task("T-100", "知らせる", "todo", "sonnet", "Y", (), BODY))
        source = os.path.join(wt1, "a.ts")
        code = ["const a = 1;"]

        def output(payload: dict | str, agent_id: str | None = "a-1") -> str:
            """hook の stdout。終了コードが0でなければ例外。"""
            if isinstance(payload, dict):
                payload = json.dumps({**payload, **({} if agent_id is None else {"agent_id": agent_id})})
            r = run_task(tmp, "added-line-hook", "--agent-scoped", stdin=payload)
            if r.returncode != 0 or r.stderr != "":
                raise RuntimeError(f"added-line-hook が {r.returncode} で終わった: {r.stderr}")
            return r.stdout

        def numbered(stdout: str) -> list[str]:
            """知らせの `<行>\\t<字>` の行。"""
            context = json.loads(stdout)["hookSpecificOutput"]["additionalContext"] if stdout else ""
            return [line for line in context.splitlines() if "\t" in line]

        run_task(wt1, "claim", "T-100")
        added = _post_edit(wt1, source, code, ["// 理由", *code])
        check("メインの会話の編集（agent_id なし）では出さない", output(added, None) == "")
        out = json.loads(output(added))
        specific = out["hookSpecificOutput"]
        check("着手中の作業ツリーで足したコメントの行と判定の1問を additionalContext で知らせ、許可の判定を返さない",
              list(out) == ["hookSpecificOutput"] and sorted(specific) == ["additionalContext", "hookEventName"]
              and specific["hookEventName"] == "PostToolUse"
              and specific["additionalContext"].splitlines()[0].startswith("a.ts ")
              and "1\t// 理由" in specific["additionalContext"].splitlines()
              and added_line_hook.COMMENT_QUESTION in specific["additionalContext"], repr(out))
        moved = _post_edit(wt1, source, code, ["const z = 0;", "// 理由", *code])
        check("同じ agent が同じ行をもう1度足しても、行番号によらず出さない", output(moved) == "")
        check("別の agent には出す", numbered(output(moved, "a-2")) == ["2\t// 理由"])
        twice = _post_edit(wt1, source, code, ["// 同じ字", *code, "// 同じ字"])
        found = numbered(output(twice))
        check("1回の編集の中の同じ字の行は1行だけ出す", found == ["1\t// 同じ字"], repr(found))
        created = _post_edit(wt1, os.path.join(wt1, "b.md"), None, ["# 題", "必ず通る。"])
        found = numbered(output(created))
        check("新規の .md の言い切りの行を印つきで出す", found == ["2\t（言い切り）必ず通る。"], repr(found))
        check("コードの行だけの編集では出さない", output(_post_edit(wt1, source, code, [*code, "const b = 2;"])) == "")
        check("着手の無い作業ツリーでは出さない",
              output(_post_edit(wt2, os.path.join(wt2, "a.ts"), None, ["// 理由"])) == "")
        outside = os.path.join(tmp, "outside", "a.ts")
        check("書き先が作業ツリーの外なら出さない", output(_post_edit(wt1, outside, None, ["// 理由"])) == "")
        check("cwd が git の外なら出さない", output(_post_edit(os.path.join(tmp, "outside"), outside, None, ["// 理由"])) == "")

        fresh = _post_edit(wt1, os.path.join(wt1, "c.ts"), None, ["// 未出"])
        binary = os.path.join(wt1, "d.ts")
        with open(binary, "wb") as f:
            f.write(b"// \xff\xfe\n")
        for label, payload in (
            ("JSON でない", "not json"),
            ("JSON だがオブジェクトでない", "[]"),
            ("tool_response が無い", {k: v for k, v in fresh.items() if k != "tool_response"}),
            ("tool_response の形が違う", {**fresh, "tool_response": {"structuredPatch": [{}]}}),
            ("ファイルが在らない", {**fresh, "tool_input": {"file_path": os.path.join(wt1, "none.ts")}}),
            ("ファイルが UTF-8 でない", {**fresh, "tool_input": {"file_path": binary}}),
            ("cwd が無い", {k: v for k, v in fresh.items() if k != "cwd"}),
            ("ほかの道具", {**fresh, "tool_name": "NotebookEdit"}),
            ("ほかのイベント", {**fresh, "hook_event_name": "PreToolUse"}),
        ):
            check(f"{label}入力は、何も出さず終了コード0", output(payload) == "")
        check("崩していない同じ入力なら出す", numbered(output(fresh)) == ["1\t// 未出"])
        write(os.path.join(wt1, "ref.md"), "`goneName` の説明\n")
        renamed = _post_edit(wt1, source, ["const goneName = 1;", *code], code)
        found = numbered(output(renamed))
        check("名前を消した Edit は、指す行を path:行 で知らせる", found == ["ref.md:1\tgoneName"], repr(found))
        check("同じ agent の2回目は、消えた名前の指す行を出さない", output(renamed) == "")
        both = _post_edit(wt1, source, ["const goneName = 1;", *code], ["// 両方", *code])
        found = numbered(output(both, "a-2"))
        check("足した行の知らせと消えた名前の知らせを1回で出す", found == ["1\t// 両方", "ref.md:1\tgoneName"], repr(found))
        write(os.path.join(wt2, "ref.md"), "`goneName` の説明\n")
        check("着手の無い作業ツリーでは、名前を消しても出さない",
              output(_post_edit(wt2, os.path.join(wt2, "a.ts"), ["const goneName = 1;", *code], code)) == "")
        shown_dir = os.path.join(stamps.worktree_state_dir(wt1), ledger.AGENT_SHOWN_DIR_NAME)
        marks ="".join(open(os.path.join(shown_dir, name), encoding="utf-8").read() for name in sorted(os.listdir(shown_dir)))
        check("印に行の字を残さない", sorted(os.listdir(shown_dir)) == ["a-1", "a-2"] and re.fullmatch(r"([0-9a-f]{40}\n)+", marks) is not None, marks)
        run_task(wt1, "release", "T-100")
        check("release で着手の記録が消えると、出した印も消える", not os.path.exists(shown_dir))


TESTS = (
    test_added_line_hook,
    test_added_line_hook_extract,
    test_added_line_hook_gone,
    test_lane_hook_create,
    test_lane_hook_stop,
    test_commit_guard_acceptor,
    test_commit_guard_implementer,
    test_commit_guard_bd_writes,
    test_commit_guard_git_operations,
    test_ref_guard_blocks_commits,
    test_commit_guard_with_ref_guard,
    test_commit_guard_covers_inactive_ref_guard,
    test_handback_guard,
    test_handback_guard_other_repo,
    test_handback_guard_parallel_steps,
    test_handback_guard_deny_once,
    test_handback_guard_step,
    test_step_elapsed_values,
    test_step_elapsed_output,
    test_step_main_touched,
    test_handback_guard_skipped_steps,
    test_handback_guard_friction_log,
    test_handback_guard_friction_default_steps,
    test_handback_guard_friction_pstack_flow,
    test_handback_guard_friction_by_difficulty,
    test_commit_guard,
    test_ask_guard,
    test_commit_guard_shell_edit,
    test_commit_guard_verify,
    test_commit_guard_other_repo,
    test_work_repo_guard,
    test_agent_scoped_guard,
    test_lap_hook_long_delegation,
    test_accept_hook_prepare,
    test_accept_hook_close,
    test_readonly_git,
)


if __name__ == "__main__":
    refuse_direct_run()

