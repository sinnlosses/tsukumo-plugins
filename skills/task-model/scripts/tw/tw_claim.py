"""`tw claim`・`release`・`done`（着手を登録する・登録を解除する・閉じる）。"""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime

import beads
import layout
import gitinfo
import lanes
import ledger
import metrics
import ref_guard
import repos
import stamps
import taskfile
import tracker
import tw_base
import tw_handback
import tw_lane_release
import tw_plan


RESERVATION_WAIT_ENV = "TW_LANE_RESERVATION_WAIT"
RESERVATION_WAIT_SECONDS = 15.0
RESERVATION_WAIT_INTERVAL = 0.5
STUCK_LIMIT = 2
STUCK_UNLOCK = "止まった理由を人が読み、計画を直すか分けたら `todo` に戻す"
REFLECTION_VALUES = ("none", "some", "skipped")
REFLECTION_SKIPPED_LINE ="- 振り返り: 近道（省いた）"
REFLECTION_OFF_LINE = "- 振り返り: 設定で外した"
REQUIRED_RESULT_LINES = ("- 検証コマンド:", "- 振り返り:")
VISUAL_RESULT_LINE = "- 目視:"
VERIFY_FILLED_LINE = "- 検証コマンド: 通過（直近の tw verify が通過）"


def cmd_claim(toplevel: str, task_id: str, lane: bool = False) -> None:
    bd_id = tw_base.bd_task_id(task_id)
    shown = beads.to_task_id(bd_id)
    if lane:
        _claim_in_lane(toplevel, bd_id, shown)
        return
    branch_setting, base = _claim_preflight(toplevel)
    trk, issue, task = _check_claimable(toplevel, bd_id, shown)
    branch_after_sync, flow = _register_claim(toplevel, bd_id, shown, issue, task)
    _claim_branch_out(
        toplevel, shown, branch_setting, base, branch_after_sync, f"beads:{bd_id}", flow,
    )
    tw_base.print_lines(trk.after([bd_id]))


def _check_claimable(toplevel: str, bd_id: str, shown: str) -> tuple[tracker.Session, beads.Issue, taskfile.Task]:
    """着手できるか（存在・`TRIAGE`・`TAKEN`・状態・依存・止まりの回数）。できなければ出力して `SystemExit`。"""
    trk = tracker.session(toplevel)
    issue = beads.show(toplevel, bd_id)
    if issue is None:
        print(f"NOT_READY\t{shown}\t存在しない")
        raise SystemExit(4)
    task, err = beads.to_task(issue)
    if err is not None:
        print(f"INVALID\t{err}")
        raise SystemExit(3)
    if task is None:
        print(f"NOT_READY\t{shown}\tTRIAGE")
        raise SystemExit(4)
    if issue.status == "in_progress":
        _print_taken(shown, issue)
    if task.status != "todo":
        print(f"NOT_READY\t{shown}\t{'DRAFT' if task.status == 'draft' else task.status}")
        raise SystemExit(4)
    blocked = [beads.to_task_id(d) for d in issue.dependencies if not _resolved(toplevel, d)]
    if blocked:
        print(f"NOT_READY\t{shown}\tBLOCKED:{','.join(blocked)}")
        raise SystemExit(4)
    stuck = _stuck_count(toplevel, shown)
    if stuck >= STUCK_LIMIT:
        _hold_stuck(toplevel, bd_id, shown, stuck)
        raise SystemExit(4)
    return trk, issue, task


def _plan_body_of(issue: beads.Issue) -> str:
    return (
        f"{taskfile.PLAN_HEADING}\n{issue.raw.get('notes') or ''}\n\n"
        f"{taskfile.ACCEPTANCE_HEADING}\n{issue.raw.get('acceptance_criteria') or ''}\n"
    )


def _register_claim(
    toplevel: str, bd_id: str, shown: str, issue: beads.Issue, task: taskfile.Task, **record_fields: str
) -> tuple[str, str]:
    """印を立てて着手の記録を置く（`bd update --claim`・`task-open-claims`・`ref-guard`・台帳の `claim`）。`(いまの枝, flow)` を返す。

    `bd update --claim` は依存を見ないので、呼ぶ前に `_check_claimable` で確かめておく。取り合いの勝ち負けは Beads が決める。
    """
    actor = tw_base.actor(toplevel)
    branch_after_sync = gitinfo.current_branch(cwd=toplevel)
    claim_args = ["update", bd_id, "--claim", "--set-metadata", f"{beads.CLAIM_BRANCH_KEY}={branch_after_sync}"]
    head = gitinfo.head_sha_or_none(cwd=toplevel)
    if head is not None:
        claim_args += ["--set-metadata", f"{beads.CLAIM_HEAD_KEY}={head}"]
    claim_args += ["--unset-metadata", beads.SHIPPED_KEY]
    metadata = issue.raw.get("metadata")
    plan_base = metadata.get(beads.PLAN_BASE_KEY) if isinstance(metadata, dict) else None
    plan = str(issue.raw.get("notes") or "")
    plan_body = _plan_body_of(issue)
    tw_plan.work_repo_root(toplevel, plan_body)  # 名前の作業先のパスが引けなければ、印を立てる前に MISSING で止める
    _prepare_work_tree(toplevel, shown, plan_body)
    if plan_base and not taskfile.is_blank(plan):
        tip = tw_plan.plan_tip(toplevel, plan_body)
        if tip is not None:
            claim_args += ["--set-metadata", f"{beads.PLAN_TIP_KEY}={tip}"]
        drift = tw_plan.registered_plan_drift(toplevel, plan_base, tip, plan_body)
        if drift is not None and not drift[0]:
            claim_args += ["--set-metadata", f"{beads.PLAN_KEY}={tw_plan.PLAN_REGISTERED}"]
        else:
            claim_args += ["--unset-metadata", beads.PLAN_KEY]
    r = beads.run(toplevel, claim_args, actor)
    if r.returncode != 0:
        again = beads.show(toplevel, bd_id)
        if again is not None and again.status == "in_progress":
            _print_taken(shown, again)
        raise beads.BeadsError(f"bd update --claim が失敗: {(r.stderr or r.stdout).strip()}")
    ledger.mark_open_claim(shown, cwd=toplevel)
    _snapshot_work_main_dirty(toplevel, shown, plan_body)
    _install_ref_guard(toplevel)
    flow = layout.resolve_task_flow(layout.read_config(toplevel).flow, task.difficulty)
    tw_base.record(toplevel, "claim", shown, issue, flow=flow, **record_fields)
    return branch_after_sync, flow


class _LaneFailed(RuntimeError):
    """レーンの作業ツリーを作れない・用意できない（呼ぶ側が後始末して `INVALID`・終了コード3にする）。"""


def _claim_in_lane(origin: str, bd_id: str, shown: str) -> None:
    """起点 `origin` から、タスク用の作業ツリーを主ブランチの先端で作り、用意し、着手をその側に登録する。"""
    _trk, issue, task = _check_claimable(origin, bd_id, shown)
    try:
        if tw_plan.other_repo_root(origin, _plan_body_of(issue)) is not None:
            print("INVALID\t--lane は作業先が同じリポジトリのタスクだけ")
            raise SystemExit(3)
        pending = _wait_reservation(origin)
        if pending is not None:
            _lane_invalid(f"{pending} の予約が未消費")
        tree = tw_plan.lane_tree_path(origin, shown)
    except (tw_plan.WorkTreeUnavailable, gitinfo.GitCommandError) as e:
        _lane_invalid(e)
    main = tree.root
    try:
        r = tw_base.run_git(main, ["worktree", "add", "-b", tree.branch, tree.worktree, tree.base])
        if r.returncode != 0:
            raise _LaneFailed(_first_line(r.stderr or r.stdout) or "git worktree add が失敗")
        _prepare_lane(tree.worktree)
        _, flow = _register_claim(
            tree.worktree, bd_id, shown, issue, task, lane_origin=os.path.basename(os.path.normpath(origin))
        )
        lanes.write_lane(shown, tree.worktree, origin, tree.branch, origin)
        lanes.write_reservation(shown, origin, origin)
    except _LaneFailed as e:
        _discard_lane(main, tree.worktree, tree.branch, shown, origin)
        _lane_invalid(e)
    except BaseException:
        _discard_lane(main, tree.worktree, tree.branch, shown, origin)
        raise
    print(f"CLAIMED\t{shown}\tbeads:{bd_id}\tbranch={tree.branch}\tflow={flow}\tlane={tree.worktree}")
    tw_base.print_lines(tracker.session(tree.worktree).after([bd_id]))


def _wait_reservation(origin: str) -> str | None:
    """起点の有効な予約が消費されるまで待つ。消費されなければ、その予約のタスクID。"""
    try:
        limit = float(os.environ.get(RESERVATION_WAIT_ENV, RESERVATION_WAIT_SECONDS))
    except ValueError:
        limit = RESERVATION_WAIT_SECONDS
    deadline = time.monotonic() + limit
    while True:
        pending = lanes.read_reservation(origin, origin)
        if pending is None or time.monotonic() >= deadline:
            return pending
        time.sleep(RESERVATION_WAIT_INTERVAL)


def _lane_invalid(reason: object) -> None:
    print(f"INVALID\t並行の作業ツリーを用意できない（{reason}）")
    raise SystemExit(3)


def _first_line(text: str) -> str:
    return next((l.strip() for l in reversed(text.splitlines()) if l.strip()), "")


def _prepare_lane(lane: str) -> None:
    """サブモジュールの更新（`.gitmodules` があるとき）、続けて設定 `lane_setup` を、レーンの作業ツリーで打つ。"""
    if os.path.isfile(os.path.join(lane, tw_base.GITMODULES)):
        r = tw_base.run_git(lane, ["submodule", "update", "--init"])
        if r.returncode != 0:
            raise _LaneFailed(f"サブモジュールの更新が失敗: {_first_line(r.stderr or r.stdout)}")
    setup = layout.read_config(lane).lane_setup
    if setup is None or setup == layout.NO_COMMAND:
        return
    r = subprocess.run(["sh", "-c", setup], cwd=lane, capture_output=True, text=True)
    if r.returncode != 0:
        raise _LaneFailed(f"lane_setup が終了コード {r.returncode}: {_first_line(r.stderr or r.stdout)}")


def _discard_lane(main: str, lane: str, branch: str, shown: str, origin: str) -> None:
    """作った作業ツリー・枝・登録簿を消す（`tw` の中の後始末）。"""
    tw_base.run_git(main, ["worktree", "remove", "--force", lane])
    if os.path.lexists(lane):
        shutil.rmtree(lane, ignore_errors=True)
    tw_base.run_git(main, ["worktree", "prune"])
    tw_base.run_git(main, ["branch", "-D", branch])
    with contextlib.suppress(OSError, gitinfo.GitCommandError):
        lanes.delete_lane(shown, origin)


def cmd_release(toplevel: str, task_id: str, force: bool, retire: bool = True) -> None:
    """`retire=False` は、レーンの退避と削除（`tw_lane_release.release_lane`）を呼び出し元に任せる。"""
    bd_id = tw_base.bd_task_id(task_id)
    shown = beads.to_task_id(bd_id)
    trk = tracker.session(toplevel)
    issue = beads.show(toplevel, bd_id)
    if issue is None or issue.status != "in_progress":
        if retire:
            tw_base.print_lines(tw_lane_release.release_lane(toplevel, shown))
        print(f"NOT_CLAIMED\t{shown}")
        return
    actor = tw_base.actor(toplevel)
    if not force and issue.assignee != actor:
        print(f"NOT_OWNER\t{shown}")
        raise SystemExit(4)
    if force and not issue.assignee:
        beads.run_ok(toplevel, ["update", bd_id, "--status", "open"], actor)
    else:
        beads.run_ok(toplevel, ["unclaim", bd_id] + (["--force"] if force else []), actor)
    marks = [v for v in beads.SHIP_LABELS.values() if v in issue.labels]
    if marks:
        beads.run_ok(toplevel, ["update", bd_id] + [x for m in marks for x in ("--remove-label", m)], actor)
    owner_paths = [w.path for w in gitinfo.list_worktrees(cwd=toplevel) if os.path.basename(w.path) == issue.assignee]
    for path in owner_paths:
        _clear_open_claim_in(path, shown)
    print(f"RELEASED\t{shown}")
    is_lane = lanes.read_lane(shown, toplevel) is not None
    leftover = [] if is_lane else tw_base.leftover_paths(toplevel)
    if leftover:
        print(f"LEFTOVER\t{shown}\t{len(leftover)}")
    stuck = {"stuck": True} if _stuck_release(toplevel, bd_id, issue) else {}
    tw_base.record(toplevel, "release", shown, issue, **stuck)
    tw_base.print_lines(trk.after([bd_id]))
    if retire:
        tw_base.print_lines(tw_lane_release.release_lane(toplevel, shown))


def _stuck_count(toplevel: str, shown: str) -> int:
    """最後の `done`・`hold` より後ろの、止まった `release`（台帳で `stuck` が付いたもの）の数。"""
    events, _ = metrics.read_events(ledger.ledger_root(toplevel))
    count = 0
    for e in events:
        if e.task != shown:
            continue
        if e.kind in ("done", "hold"):
            count = 0
        elif e.kind == "release" and e.fields.get("stuck"):
            count += 1
    return count


def _hold_stuck(toplevel: str, bd_id: str, shown: str, stuck: int) -> None:
    import tw_hold

    relay = beads.last_relay(beads.comments(toplevel, bd_id), "再開") or "止まりの引き継ぎが読めなかった"
    reason = "\n".join(f" {l}" if l.startswith("## ") else l for l in relay.split("\n"))
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        tw_hold.hold_task(toplevel, shown, reason, STUCK_UNLOCK)
    print(f"HELD_STUCK\t{shown}\t{stuck}")
    print(out.getvalue(), end="")


def _stuck_release(toplevel: str, bd_id: str, issue: beads.Issue) -> bool:
    """いまの着手の始まり以後に、`再開` の引き継ぎが書かれているか（止まった release か）。"""
    heading = f"{beads.RELAY_HEADING_PREFIX}再開"
    started = _parse_iso(issue.started_at)
    try:
        found = beads.comments(toplevel, bd_id)
    except beads.BeadsError:
        return False
    for c in found:
        if str(c.get("text") or "").partition("\n")[0] != heading:
            continue
        at = _parse_iso(c.get("created_at"))
        if started is None or at is None or at >= started:
            return True
    return False


def _parse_iso(iso: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None


def cmd_done(
    toplevel: str, task_id: str, dropped: bool, result_path: str, reflection: str | None = None
) -> None:
    bd_id = tw_base.bd_task_id(task_id)
    shown = beads.to_task_id(bd_id)
    actor = tw_base.actor(toplevel)
    result = tw_base.read_body(result_path).strip()
    if result == "":
        print("usage: --result-file の中身が空", file=sys.stderr)
        raise SystemExit(2)
    trk = tracker.session(toplevel)
    issue = beads.show(toplevel, bd_id)
    if issue is not None and beads.is_draft(issue):
        if not dropped:
            print(f"NOT_READY\t{shown}\tDRAFT")
            raise SystemExit(4)
        _close_draft(toplevel, shown, issue, result)
        tw_base.print_lines(trk.after([bd_id]))
        return
    if issue is None or issue.status != "in_progress" or issue.assignee != actor:
        print(f"NOT_OWNER\t{shown}")
        raise SystemExit(4)
    marked = beads.ship_mark(issue)
    if marked is not None:
        print(f"ALREADY_DONE\t{shown}\t{marked}")
        raise SystemExit(4)
    if not dropped:
        result = _checked_result(toplevel, shown, issue, result)
    kind = "dropped" if dropped else "done"
    beads.run_ok(toplevel, ["comment", bd_id, "--stdin"], actor, f"{beads.RESULT_HEADING}\n\n{result}\n")
    other = beads.SHIP_LABELS["done" if dropped else "dropped"]
    beads.run_ok(
        toplevel, ["update", bd_id, "--add-label", beads.SHIP_LABELS[kind], "--remove-label", other], actor
    )
    print(f"DONE\t{shown}\tbeads:{bd_id}\tship で閉じる")
    notice = None if dropped else taskfile.replay_diff_notice(beads.issue_body(issue))
    if notice is not None:
        print(f"REPLAY_DIFF_MISSING\t{shown}\t{notice}")
    tw_handback.close_open_lap(toplevel, shown, "delegate")
    tw_base.record(
        toplevel, "done", shown, issue, dropped=dropped, reflection=reflection or _reflection_of(result)
    )
    ledger.clear_open_claim(shown, cwd=toplevel)
    metadata = issue.raw.get("metadata")
    head = metadata.get(beads.CLAIM_HEAD_KEY) if isinstance(metadata, dict) else None
    _print_commits_since_claim(toplevel, shown, head)
    tw_base.print_lines(trk.after([bd_id]))


def _checked_result(toplevel: str, shown: str, issue: beads.Issue, result: str) -> str:
    """必須行の欠けを `SystemExit(2)` で拒む。`- 検証コマンド:` だけは、台帳の直近の `verify` が通っていれば補った結果を返す。"""
    heads = [line.strip() for line in result.splitlines()]

    def has(prefix: str) -> bool:
        return any(h.startswith(prefix) for h in heads)

    needed = list(REQUIRED_RESULT_LINES)
    if taskfile.visual_required(str(issue.raw.get("acceptance_criteria") or "")):
        needed.append(VISUAL_RESULT_LINE)
    missing = [p for p in needed if not has(p)]
    if REQUIRED_RESULT_LINES[0] in missing and _last_verify_passed(toplevel, shown):
        missing.remove(REQUIRED_RESULT_LINES[0])
        result = f"{VERIFY_FILLED_LINE}\n{result}"
    if missing:
        print(f"usage: --result-file に必須の行が無い: {','.join(missing)}", file=sys.stderr)
        raise SystemExit(2)
    return result


def _last_verify_passed(toplevel: str, shown: str) -> bool:
    events, _ = metrics.read_events(ledger.ledger_root(cwd=toplevel))
    verifies = [e for e in events if e.kind == "verify" and e.task == shown]
    return bool(verifies) and verifies[-1].fields.get("result") in ("VERIFIED", "VERIFIED_UNSTAMPED")


def _close_draft(toplevel: str, shown: str, issue: beads.Issue, result: str) -> None:
    """却下したドラフトを、着手を登録せずにその場で閉じる（`## 結果` の comment・label `cancelled`・`bd close`）。"""
    actor = tw_base.actor(toplevel)
    bd_id = issue.bd_id
    beads.run_ok(toplevel, ["comment", bd_id, "--stdin"], actor, f"{beads.RESULT_HEADING}\n\n{result}\n")
    beads.run_ok(toplevel, ["update", bd_id, "--add-label", beads.CANCELLED_LABEL], actor)
    # 却下したドラフトは未完了の依存が残っていても閉じる（bd は依存の残る課題の close を --force なしでは拒む）。
    beads.run_ok(toplevel, ["close", bd_id, "--force"], actor)
    print(f"DONE\t{shown}\tbeads:{bd_id}\tドラフトを閉じた")


def _claim_preflight(toplevel: str) -> tuple[str, str]:
    """`claim` の git の前提（`- ブランチ:` が読める・clean・未送りなし・主ブランチへ追い付く）。

    `(ブランチの設定の先頭語, 主ブランチ)` を返す。前提を欠けば出力して `SystemExit`。
    追い付くか枝を切るのに `.git` へ書けなければ、印を立てる前に `gitinfo.GitReadOnly`。
    """
    branch_setting = layout.read_config(toplevel).branch
    if branch_setting not in layout.BRANCH_VALUES:
        print(f"INVALID\t- ブランチ: の値 {branch_setting!r} を機械が読めない")
        raise SystemExit(3)

    if not gitinfo.is_clean(cwd=toplevel):
        print("DIRTY")
        raise SystemExit(4)

    base = gitinfo.base_branch(toplevel)
    branch = gitinfo.current_branch(cwd=toplevel)
    if branch != base:
        ahead = tw_base.run_git(toplevel, ["rev-list", "--count", f"{base}..HEAD"])
        if ahead.returncode == 0 and ahead.stdout.strip() not in ("0", ""):
            print(f"UNSHIPPED\t{ahead.stdout.strip()}")
            raise SystemExit(4)
        # 追い付き済みでも `merge` は ORIG_HEAD を書くので、要るときだけ打つ。
        if tw_base.run_git(toplevel, ["merge-base", "--is-ancestor", base, "HEAD"]).returncode != 0:
            gitinfo.require_git_writable(toplevel)
            r = tw_base.run_git(toplevel, ["merge", "--ff-only", base])
            if r.returncode != 0:
                print(f"INVALID\t{base} へ追い付けない（{r.stderr.strip()}）")
                raise SystemExit(3)
    if branch_setting in ("既定", "作業ブランチを切る"):
        gitinfo.require_git_writable(toplevel)
    return branch_setting, base


def _claim_branch_out(
    toplevel: str, task_id: str, branch_setting: str, base: str, branch_after_sync: str, where: str, flow: str
) -> None:
    """印を立てたあと、設定なら作業ブランチを切って `CLAIMED` を1行で出す（`where` は3列目、`flow` は末尾の列）。"""
    if branch_setting in ("既定", "作業ブランチを切る"):
        feature_branch = f"{layout.FEATURE_BRANCH_PREFIX}{task_id}"
        r = tw_base.run_git(toplevel, ["checkout", "-b", feature_branch, base])
        if r.returncode != 0:
            reason = (r.stderr.strip().splitlines() or [""])[0]
            print(f"CLAIMED\t{task_id}\t{where}\tbranch=(切れない: {reason})\tflow={flow}")
            return
        print(f"CLAIMED\t{task_id}\t{where}\tbranch={feature_branch}\tflow={flow}")
    else:
        print(f"CLAIMED\t{task_id}\t{where}\tbranch={branch_after_sync}\tflow={flow}")


def _prepare_work_tree(toplevel: str, shown: str, plan_body: str) -> None:
    """`### 作業先` が別のリポジトリなら、枝の作業ツリーを作り（在れば作らない）、その `work-home` を書く。

    印を立てる前に打つ。作れなければ `INVALID\\t作業先の作業ツリーを作れない（<理由>）`・終了コード3で止め、印も記録も書かない。
    印の取り合いに負けても作った木は消さない（勝った側の `claim` も同じ木を受ける）。
    """
    try:
        work = tw_plan.work_tree_path(toplevel, shown, plan_body)
        if work is None:
            return
        if not work.exists:
            main = gitinfo.list_worktrees(cwd=work.root)[0].path
            r = tw_base.run_git(main, ["worktree", "add", "-b", work.branch, work.worktree, work.base])
            if r.returncode != 0:
                said = (r.stderr or r.stdout).strip().splitlines()
                raise tw_plan.WorkTreeUnavailable(said[0] if said else "git worktree add が失敗")
        spec, _ = taskfile.plan_work_repo(plan_body)
        name = spec if spec is not None and not spec.startswith("/") else repos.name_of(toplevel, work.root)
        repos.write_work_home(work.worktree, gitinfo.list_worktrees(cwd=toplevel)[0].path, name)
    except (tw_plan.WorkTreeUnavailable, gitinfo.GitCommandError, OSError) as e:
        print(f"INVALID\t作業先の作業ツリーを作れない（{e}）")
        raise SystemExit(3)


def other_repo_main(toplevel: str, plan_body: str) -> str | None:
    """`## やること` の `### 作業先` が別のリポジトリなら、その本体の作業ツリー（`git worktree list` の先頭）。
    同じリポジトリ・作業先が無い・読めないときは `None`。"""
    root = tw_plan.work_repo_root(toplevel, plan_body)
    if root is None or not os.path.isdir(root):
        return None
    try:
        if gitinfo.git_common_dir(root) == gitinfo.git_common_dir(toplevel):
            return None
        worktrees = gitinfo.list_worktrees(cwd=root)
    except gitinfo.GitCommandError:
        return None
    return worktrees[0].path if worktrees else None


def _snapshot_work_main_dirty(toplevel: str, shown: str, plan_body: str) -> None:
    """作業先が別のリポジトリなら、その本体の汚れたパスを記録する。読めなければ標準エラーに1行出すだけ。"""
    main = other_repo_main(toplevel, plan_body)
    if main is None:
        return
    try:
        stamps.write_work_repo_mark(shown, cwd=toplevel)
        stamps.write_main_dirty(shown, gitinfo.dirty_paths(cwd=main), cwd=toplevel)
    except (OSError, gitinfo.GitCommandError) as e:
        print(f"main-dirty: 作業先の本体 {main} の汚れを記録できない（{type(e).__name__}: {e}）", file=sys.stderr)


def _install_ref_guard(toplevel: str) -> None:
    """置けなければ標準エラーに1行出すだけで、`claim` の出力と終了コードは変えない。"""
    try:
        reason = ref_guard.install(toplevel)
    except (OSError, gitinfo.GitCommandError) as e:
        reason = f"hook を置けない（{type(e).__name__}: {e}）"
    if reason is not None:
        print(f"ref-guard: {reason}（コミットの拒否は commit-guard の文字列の判定だけになる）", file=sys.stderr)


def _print_taken(shown: str, issue: beads.Issue) -> None:
    age = tw_base.age_seconds(issue.started_at)
    print(f"TAKEN\t{shown}\t{issue.assignee or '?'}\t{tw_base.format_elapsed(age) if age is not None else '?'}")
    raise SystemExit(4)


def _resolved(toplevel: str, bd_id: str) -> bool:
    dep = beads.show(toplevel, bd_id)
    return dep is None or dep.status == "closed"


def _clear_open_claim_in(worktree: str, task_id: str) -> None:
    """`worktree` の作業ツリー固有の記録を消す。作業ツリーが消えていれば何もしない。"""
    if not os.path.isdir(worktree):
        return
    try:
        ledger.clear_open_claim(task_id, cwd=worktree)
    except gitinfo.GitCommandError:
        return


def _reflection_of(result: str) -> str:
    """`--reflection` が無いときだけ使う。`## 結果` の `- 振り返り:` の行が `none`（兆候なし）・`skipped`（近道か設定で省いた）・`some`・`unknown`（行が無い）。"""
    for line in result.splitlines():
        if line.startswith("- 振り返り:"):
            if line.strip() in (REFLECTION_SKIPPED_LINE, REFLECTION_OFF_LINE):
                return "skipped"
            return "none" if "兆候なし" in line else "some"
    return "unknown"


def _print_commits_since_claim(toplevel: str, shown_id: str, head: str | None) -> None:
    """claim から今までに委譲先が作ったコミットがあれば `COMMITS_SINCE_CLAIM` の行で知らせる。

    レビューのフェーズ向けの通知で、`DONE` の判定・終了コードは変えない。
    """
    commits = tw_plan.commits_since_claim(toplevel, head)
    if commits:
        print(f"COMMITS_SINCE_CLAIM\t{shown_id}\t{','.join(commits)}")
