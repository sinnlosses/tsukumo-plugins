"""`tw ship`（作業ブランチの変更を主ブランチへ送り、送り終えたタスクの印を消す）と
`tw land`（作業先が別のリポジトリのタスクの枝を、登録簿の `land` の方針で扱う。`ff` は主ブランチへ合流して作業ツリーと枝を消し、
`branch`・`pr` は合流せず枝を残して先端を `work_landed` に書く）。"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from typing import Literal, NoReturn

import beads
import fold
import layout
import gitinfo
import lanes
import ledger
import repos
import stamps
import ship
import tracker
import tw_base
import tw_verify


def cmd_ship(toplevel: str) -> None:
    if not gitinfo.is_clean(cwd=toplevel):
        print("DIRTY")
        raise SystemExit(4)

    branch_setting = layout.read_config(toplevel).branch
    base = gitinfo.base_branch(toplevel)
    branch = gitinfo.current_branch(cwd=toplevel)

    if branch == base:
        # 4.4: 主ブランチを出している作業ツリーで起こしたときは送る段が無い。
        stamps.clear_verify_owed(cwd=toplevel)
        released, not_closed = _close_shipped(toplevel, from_claim_head=True)
        epics = _close_epics(toplevel, released)
        after = _after_send(toplevel, released, "SHIPPED")
        print(f"SHIPPED\t{base}\t(送る段なし)\treleased={','.join(released) or '-'}")
        tw_base.print_lines(not_closed + epics + after)
        return

    ahead = tw_base.run_git(toplevel, ["rev-list", "--count", f"{base}..HEAD"])
    ahead_count = int(ahead.stdout.strip()) if ahead.returncode == 0 and ahead.stdout.strip().isdigit() else 0
    if ahead_count == 0:
        stamps.clear_verify_owed(cwd=toplevel)
        released, not_closed = _close_shipped(toplevel)
        epics = _close_epics(toplevel, released)
        after = _after_send(toplevel, released, "NOTHING")
        print(f"NOTHING\t({base} に無いコミットが無い)")
        tw_base.print_lines(not_closed + epics + after + _retire_lanes(toplevel, base, released))
        return

    worktrees = gitinfo.list_worktrees(cwd=toplevel)
    base_worktree = ship.find_base_worktree(worktrees, toplevel, base)
    blocker = _merge_blocker(base_worktree.path if base_worktree else None, base, [], toplevel, need_base=False)
    if blocker is not None:
        print(f"MAIN_DIRTY\t{blocker.detail}")
        raise SystemExit(4)

    old_base = tw_base.run_git(toplevel, ["rev-parse", base]).stdout.strip()
    config = layout.read_config(toplevel)
    verify_command = config.verify
    verify_owed = stamps.is_verify_owed(cwd=toplevel)
    preship_command = config.verify_before_ship
    stamp = stamps.read_verify_stamp(cwd=toplevel)
    preship_stamped = (
        preship_command is not None
        and stamp is not None
        and stamp.verify_command == preship_command
        and stamp.tree == stamps.content_tree(toplevel)
    )
    outcome = ship.attempt(
        toplevel,
        base_worktree,
        verify_command,
        base,
        verify_owed=verify_owed,
        preship_command=preship_command,
        preship_stamped=preship_stamped,
    )

    if outcome.kind == "VERIFY_FAILED":
        failed = tw_verify.failed_fields(outcome.verify_log)
        rc_field = {} if outcome.verify_rc is None else {"rc": outcome.verify_rc}
        tw_base.record_claimed(toplevel, "ship", result=outcome.kind, **rc_field, **failed)
    elif outcome.kind in ("CONFLICT", "RACE"):
        tw_base.record_claimed(toplevel, "ship", result=outcome.kind)
    if outcome.kind == "CONFLICT":
        print("CONFLICT\t" + (",".join(outcome.conflict_files) or "?"))
        raise SystemExit(7)
    if outcome.kind == "VERIFY_FAILED":
        # 付け替え済みのまま送っていない。次の `ship` は打ち直しでも検証を飛ばさない（T-777）。
        stamps.mark_verify_owed(outcome.verify_command or "", cwd=toplevel)
        print(f"VERIFY_FAILED\t{outcome.verify_command}\t{outcome.verify_log}")
        if outcome.verify_tail:
            print(outcome.verify_tail)
        raise SystemExit(8)
    if outcome.kind == "RACE":
        print("RACE\t3")
        raise SystemExit(9)

    # ここに来るのは `SENT` だけ（`attempt` は借りがあれば検証を通してからでないと
    # `SENT` を返さない）。送れたので借りは無い。
    stamps.clear_verify_owed(cwd=toplevel)

    branch_note = f"branch={branch}"
    if branch_setting in ("既定", "作業ブランチを切る") and FEATURE_BRANCH.fullmatch(branch):
        # 印を消す前に読む（戻り先は印にある）。
        branch_note = _leave_feature_branch(toplevel, branch)

    released, not_closed = _close_shipped(toplevel, sent=(outcome.sent_from, outcome.sent_to))
    epics = _close_epics(toplevel, released)
    after = _after_send(toplevel, released, "SHIPPED")
    submodule_lines = _sync_submodules(base_worktree.path) if base_worktree is not None else []
    new_base = tw_base.run_git(toplevel, ["rev-parse", base]).stdout.strip()
    preship_note = ""
    if preship_command is not None:
        preship_note = "\tpreship=ran" if outcome.preship_ran else "\tpreship=skipped"
    print(
        f"SHIPPED\t{old_base}..{new_base}\trebased={'yes' if outcome.rebased else 'no'}"
        f"\tverify={outcome.verify_state}{preship_note}\ttries={outcome.tries}\treleased={','.join(released) or '-'}"
        f"\t{branch_note}"
    )
    tw_base.print_lines(submodule_lines + not_closed + epics + after + _retire_lanes(toplevel, base, released))


def _retire_lanes(toplevel: str, base: str, released: list[str]) -> list[str]:
    """閉じたタスクのレーンの作業ツリー・枝・登録簿を消し、`LANE_REMOVED`・`LANE_KEPT` の行を返す。
    消せない理由（cwd がレーンの中・未コミットか未追跡が残る・枝が主ブランチに入っていない・git の拒否）は、マージが済んでいるので失敗にせず残す。"""
    lines: list[str] = []
    for task_id in released:
        lane = lanes.read_lane(task_id, toplevel)
        if lane is None:
            continue
        kept = _retire_one(lane, base)
        lines.append(kept if kept is not None else f"LANE_REMOVED\t{task_id}\t{lane.worktree}")
    return lines


def _retire_one(lane: lanes.Lane, base: str) -> str | None:
    """消せたら `None`、残したら `LANE_KEPT` の行。"""

    def kept(reason: str) -> str:
        return f"LANE_KEPT\t{lane.task_id}\t{lane.worktree}\t{reason}"

    tree = os.path.realpath(lane.worktree)
    try:
        here = os.path.realpath(os.getcwd())
    except OSError:
        here = tree
    if here == tree or here.startswith(tree + os.sep):
        return kept("cwd がレーンの作業ツリーの中にある")
    if not os.path.isdir(lane.worktree):
        return kept("作業ツリーのディレクトリが無い")
    own = tw_base.run_git(lane.worktree, ["status", "--porcelain"])
    nested = tw_base.run_git(lane.worktree, ["submodule", "foreach", "--recursive", "--quiet", "git status --porcelain"])
    if own.returncode != 0 or nested.returncode != 0:
        return kept("作業ツリーの状態を読めない")
    if own.stdout.strip() or nested.stdout.strip():
        return kept("未コミットか未追跡のファイルが残っている")
    base_tree = _lane_base_tree(lane)
    if base_tree is None:
        return kept("git を打てる作業ツリーが無い")
    if tw_base.run_git(base_tree, ["merge-base", "--is-ancestor", lane.branch, base]).returncode != 0:
        return kept(f"枝 {lane.branch} が {base} に入っていない")
    reason = _remove_worktree(base_tree, lane.worktree)
    if reason is not None:
        return kept(reason)
    # `-d` は git を打つ作業ツリーの HEAD への合流で判定するので、主ブランチを出している作業ツリーで打つ。
    on_base = ship.find_base_worktree(gitinfo.list_worktrees(cwd=base_tree), os.path.realpath(lane.worktree), base)
    deleted = tw_base.run_git(on_base.path if on_base is not None else base_tree, ["branch", "-d", lane.branch])
    if deleted.returncode != 0:
        return kept(f"枝を残す:{_first_line(deleted.stderr)}")
    lanes.delete_lane(lane.task_id, base_tree)
    return None


def _lane_base_tree(lane: lanes.Lane) -> str | None:
    """git を打つ共有の作業ツリー。起点が在ればそれ、無ければ `git worktree list` の先頭（どちらもレーンの作業ツリー以外）。"""
    lane_real = os.path.realpath(lane.worktree)
    if os.path.isdir(lane.origin) and os.path.realpath(lane.origin) != lane_real:
        return lane.origin
    for tree in gitinfo.list_worktrees(cwd=lane.worktree):
        if os.path.realpath(tree.path) != lane_real and os.path.isdir(tree.path):
            return tree.path
    return None


def _sync_submodules(base_tree: str) -> list[str]:
    """主ブランチを出している作業ツリーのサブモジュールを、合流で進んだ記録の版へ揃える。

    `.gitmodules` が無ければ何もしない。揃えられないときは合流を取り消さず
    `SUBMODULE_NOT_SYNCED`（作業ツリーと理由の1行をタブで区切る）の行を返す。
    """
    if not os.path.isfile(os.path.join(base_tree, ".gitmodules")):
        return []
    updated = tw_base.run_git(base_tree, ["submodule", "update", "--init"])
    if updated.returncode == 0:
        return []
    lines = [line.strip() for line in (updated.stderr or updated.stdout).splitlines() if line.strip()]
    reason = next((line for line in lines if line.startswith(("fatal:", "error:"))), lines[-1] if lines else "")
    return [f"SUBMODULE_NOT_SYNCED\t{base_tree}\t{reason}"]


def _close_shipped(
    toplevel: str, sent: tuple[str, str] | None = None, from_claim_head: bool = False
) -> tuple[list[str], list[str]]:
    """送り終えたあと、この作業ツリーが着手した `done` を打ったタスクを閉じる。

    閉じる前に、送った範囲を metadata `task_shipped` へ書く。範囲は `sent`（送る前の主ブランチの先端と送ったコミット）、
    `from_claim_head` なら課題の `task_claim_head` から `HEAD`。どちらも無ければ書かない。
    `(閉じたタスクID, 閉じられなかったものの NOT_CLOSED の行)` を返す。
    """
    actor = tw_base.actor(toplevel)
    closed: list[str] = []
    not_closed: list[str] = []
    head = gitinfo.head_sha_or_none(cwd=toplevel) if from_claim_head else None
    for issue in beads.list_issues(toplevel):
        mark = beads.ship_mark(issue)
        if issue.status != "in_progress" or issue.assignee != actor or mark is None:
            continue
        shipped = sent
        if from_claim_head:
            metadata = issue.raw.get("metadata")
            claim_head = metadata.get(beads.CLAIM_HEAD_KEY) if isinstance(metadata, dict) else None
            shipped = (str(claim_head), head) if claim_head and head and claim_head != head else None
        if shipped is not None and beads.SHIPPED_RANGE_PATTERN.fullmatch("..".join(shipped)):
            beads.run(toplevel, ["update", issue.bd_id, "--set-metadata", f"{beads.SHIPPED_KEY}={'..'.join(shipped)}"], actor)
        reason = "cancelled" if mark == "dropped" else "done"
        # 取り下げは未完了の依存が残っていても閉じる（bd は依存の残る課題の close を --force なしでは拒む）。
        force = ["--force"] if mark == "dropped" else []
        r = beads.run(toplevel, ["close", issue.bd_id, "--reason", reason, *force], actor)
        if r.returncode != 0:
            not_closed.append(f"NOT_CLOSED\t{beads.to_task_id(issue.bd_id)}\t{(r.stderr or r.stdout).strip()}")
            continue
        update = ["update", issue.bd_id, "--remove-label", beads.SHIP_LABELS[mark]]
        if mark == "dropped":
            update += ["--add-label", beads.CANCELLED_LABEL]
        if issue.external_ref and tracker.read_tracker(toplevel).kind == "jira":
            update += ["--add-label", beads.JIRA_CLOSE_LABEL]
        beads.run_ok(toplevel, update, actor)
        ledger.clear_open_claim(beads.to_task_id(issue.bd_id), cwd=toplevel)
        closed.append(beads.to_task_id(issue.bd_id))
    return closed, not_closed


def _close_epics(toplevel: str, released: list[str]) -> list[str]:
    """閉じたタスクの親のエピックを、開いた子が無ければ閉じる。`EPIC_CLOSED`・`EPIC_OPEN`・`NOT_CLOSED` の行を返す。

    ドラフトの子も開いた子に数える。`_after_send` より前に呼び、閉じたことを同じ回でトラッカーへ送る。
    """
    if not released:
        return []
    issues = {issue.bd_id: issue for issue in beads.list_issues(toplevel)}
    parents = dict.fromkeys(
        parent for task_id in released if (child := issues.get(beads.to_bd_id(task_id))) for parent in child.parents
    )
    lines: list[str] = []
    for bd_id in parents:
        epic = issues.get(bd_id)
        if epic is None or not beads.is_epic(epic) or epic.status == "closed":
            continue
        epic_id = beads.to_task_id(bd_id)
        children = [issue for issue in issues.values() if bd_id in issue.parents]
        rest = sum(issue.status != "closed" for issue in children)
        if rest:
            lines.append(f"EPIC_OPEN\t{epic_id}\t{rest}/{len(children)}")
            continue
        r = beads.run(toplevel, ["close", bd_id, "--reason", "done"], tw_base.actor(toplevel))
        if r.returncode != 0:
            lines.append(f"NOT_CLOSED\t{epic_id}\t{(r.stderr or r.stdout).strip()}")
            continue
        lines.append(f"EPIC_CLOSED\t{epic_id}\t{epic.title.strip()}")
    return lines


def _after_send(toplevel: str, released: list[str], result: str) -> list[str]:
    """`SHIPPED`・`NOTHING` の行のあとに足す行（トラッカー・バックアップ）。

    `sync` の start・end のあとに `ship` を記録する（`tw metrics --stages` は `ship` までの出来事で区間を切る）。
    """
    issues = {task_id: _shown(toplevel, task_id) for task_id in released}
    for task_id in released:
        tw_base.record(toplevel, "lap", task_id, issues[task_id], stage="sync", edge="start")
    lines = tracker.session(toplevel).sync_all(pull=False) + beads.backup(toplevel)
    for task_id in released:
        tw_base.record(toplevel, "lap", task_id, issues[task_id], stage="sync", edge="end")
    _record_shipped(toplevel, released, issues, result)
    return lines


def _shown(toplevel: str, task_id: str) -> beads.Issue | None:
    try:
        return beads.show(toplevel, beads.to_bd_id(task_id))
    except Exception:
        return None


def _record_shipped(
    toplevel: str, released: list[str], issues: dict[str, beads.Issue | None], result: str = "SHIPPED"
) -> None:
    for task_id in released:
        tw_base.record(toplevel, "ship", task_id, issues[task_id], result=result)


def cmd_land(toplevel: str, branch: str, with_fold: bool = False) -> None:
    """`branch` を主ブランチへ ff-only で合流し、主ブランチに入ったことを確かめてから、その枝の作業ツリーと枝を消す。

    作業先の登録簿の `land` が `branch`・`pr` なら合流せず枝を残す（`_keep_branch`）。以下は `ff`。
    合流は主ブランチを出している作業ツリーで打つ。合流できない・入っていない・どちらかの作業ツリーが汚れているか無いときは
    何も消さずに `NOT_LANDED`。合流のあとに消せなかったものは `NOT_REMOVED` の行で残りを知らせる。
    `with_fold` なら、合流の前に枝の作業ツリーで主ブランチを取り込み、検証を多くて1回通す（`_fold_and_verify`）。
    """
    base = gitinfo.base_branch(toplevel)
    known = tw_base.run_git(toplevel, ["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"]).returncode == 0
    if branch == base or not known:
        print(f"usage: land <枝>（主ブランチ {base} 以外の、在る枝を渡す）: {branch}", file=sys.stderr)
        raise SystemExit(2)
    worktrees = gitinfo.list_worktrees(toplevel)
    base_tree = next((w.path for w in worktrees if w.branch == base), None)
    branch_trees = [w.path for w in worktrees if w.branch == branch]
    policy, home_root, name = _land_policy(toplevel)
    if policy != layout.LAND_FF:
        assert home_root is not None and name is not None
        _keep_branch(toplevel, worktrees[0].path, branch, base, branch_trees, policy, home_root, name, with_fold)
        return
    blocker = _merge_blocker(base_tree, base, branch_trees, base_tree or "", need_base=True)
    if blocker is not None:
        _refuse_land(branch, _LAND_REASON[blocker.kind].format(base=base, detail=blocker.detail))
    assert base_tree is not None
    if with_fold:
        _fold_and_verify(base, branch, branch_trees)
    merged = tw_base.run_git(base_tree, ["merge", "--ff-only", "--quiet", branch])
    if merged.returncode != 0:
        _refuse_land(branch, f"{base} へ ff-only で合流できない: {_first_line(merged.stderr)}")
    if tw_base.run_git(base_tree, ["merge-base", "--is-ancestor", branch, base]).returncode != 0:
        _refuse_land(branch, f"{base} に入っていない")
    print(f"LANDED\t{branch}\t{base}\t{tw_base.run_git(base_tree, ['rev-parse', base]).stdout.strip()}")
    tw_base.print_lines(_sync_submodules(base_tree))

    leftovers: list[tuple[str, str]] = []
    for path in branch_trees:
        reason = _remove_worktree(base_tree, path)
        if reason is None:
            print(f"REMOVED\t{path}")
        else:
            leftovers.append((path, reason))
    deleted = tw_base.run_git(base_tree, ["branch", "-d", branch])
    if deleted.returncode == 0:
        print(f"DELETED\t{branch}")
    else:
        leftovers.append((branch, _first_line(deleted.stderr)))
    for name, reason in leftovers:
        print(f"NOT_REMOVED\t{name}\t{reason}")
    if leftovers:
        raise SystemExit(4)


def _land_policy(tree: str) -> tuple[str, str | None, str | None]:
    """`tree` の `work-home` が指すホームの登録簿の件の `land`（方針、ホームの根、名前）。

    `work-home` が無い・名前が空・設定が読めない・件が無い・`land` を書いていないときは `ff`（根と名前は `None`）。
    """
    home = repos.work_home(tree)
    if home is None or not home[1]:
        return layout.LAND_FF, None, None
    try:
        entry = layout.read_config(home[0]).repo(home[1])
    except (layout.ConfigError, OSError):
        return layout.LAND_FF, None, None
    if entry is None or entry.land in (None, layout.LAND_FF):
        return layout.LAND_FF, None, None
    return entry.land, home[0], home[1]


def _keep_branch(
    toplevel: str,
    work_root: str,
    branch: str,
    base: str,
    branch_trees: list[str],
    policy: str,
    home_root: str,
    name: str,
    with_fold: bool,
) -> None:
    """方針 `branch`・`pr` の合流。主ブランチへは入れず、検証を通した枝の先端をホームのタスクの `work_landed` に書いて残す。

    枝の作業ツリーの汚れと `.git` の書き込みだけ前提にする。`work_landed` を書けないときは何も変えずに `NOT_LANDED`。
    `pr` は続けて `PR_READY` を出す（push も PR の作成もしない）。
    """
    blocker = _merge_blocker(None, base, branch_trees, toplevel, need_base=False)
    if blocker is not None:
        _refuse_land(branch, _LAND_REASON[blocker.kind].format(base=base, detail=blocker.detail))
    bd_id = beads.to_bd_id(branch)
    try:
        known = beads.show(home_root, bd_id) is not None
    except beads.BeadsError as e:
        _refuse_land(branch, f"work_landed を書けない: {e}")
    if not known:
        _refuse_land(branch, f"work_landed を書けない: ホームにタスク {beads.to_task_id(bd_id)} が無い")
    if with_fold:
        _fold_and_verify(base, branch, branch_trees)
    sha = tw_base.run_git(toplevel, ["rev-parse", f"refs/heads/{branch}"]).stdout.strip()
    value = repos.format_work_landed(name, branch, sha)
    try:
        written = beads.run(home_root, ["update", bd_id, "--set-metadata", f"{beads.WORK_LANDED_KEY}={value}"], tw_base.actor(home_root))
    except beads.BeadsError as e:
        _refuse_land(branch, f"work_landed を書けない: {e}")
    if written.returncode != 0:
        _refuse_land(branch, f"work_landed を書けない: {_first_line(written.stderr or written.stdout)}")
    print(f"KEPT\t{work_root}\t{branch}\t{sha}")
    if policy == "pr":
        print(f"PR_READY\t{work_root}\t{branch}\t{base}")


def _fold_and_verify(base: str, branch: str, branch_trees: list[str]) -> None:
    """枝の作業ツリーへ主ブランチを取り込み（`FOLDED`）、検証を多くて1回通す。止めるときは `NOT_LANDED` で終わる。

    取り込んだら、検証の前にサブモジュールを取り込んだ記録の版へ揃える（検証する中身を合流する中身に合わせる）。
    取り込みが要らず、記録が今の中身と同じなら検証を打たずに `VERIFIED_SAME\\t<木>\\tverify=skipped` を出す。
    """
    if len(branch_trees) != 1:
        _refuse_land(branch, "--fold は枝の作業ツリーが1つのときだけ打てる")
    tree = branch_trees[0]
    verify_command = ship.read_stamp_command(tree)
    if verify_command is None:
        _refuse_land(
            branch, "検証コマンドが決まらない（枝の作業ツリーの設定にも、ホームの登録簿の verify にも無い）。検証を打ってから --fold なしで打つ"
        )
    folded = fold.fold_committed(tree, base)
    if folded.kind == "CONFLICT":
        print("CONFLICT\t" + (",".join(folded.conflict_files) or "?"))
        _refuse_land(
            branch, f"取り込みが衝突した。{tree} で git merge {base} を打って解き、コミットしてから tw land {branch} --fold を打ち直す"
        )
    if folded.kind == "FOLDED":
        print(f"FOLDED\t{branch}\t{folded.old_base}..{folded.new_base}")
        unsynced = _sync_submodules(tree)
        if unsynced:
            tw_base.print_lines(unsynced)
            _refuse_land(
                branch,
                f"取り込んだサブモジュールを揃えられない（取り込んだマージコミットは枝に残る）。"
                f"{tree} で git submodule update --init を通してから tw land {branch} --fold を打ち直す",
            )
    else:
        now = stamps.content_key(verify_command, cwd=tree)
        if stamps.read_verify_stamp(cwd=tree) == now:
            print(f"VERIFIED_SAME\t{now.tree}\tverify=skipped")
            return
    try:
        tw_verify.cmd_verify(tree)
    except SystemExit as e:
        if e.code not in (None, 0):
            kept = "（取り込んだマージコミットは枝に残る）" if folded.kind == "FOLDED" else ""
            _refuse_land(branch, f"検証が通らない{kept}。{tree} で直してコミットし、tw land {branch} --fold を打ち直す")


def _remove_worktree(base_tree: str, path: str) -> str | None:
    """作業ツリーを消す。消せたら `None`、消せなかったら git の理由の1行を返す。

    git はサブモジュールを持つ作業ツリーを `--force` なしでは消さない。
    `.gitmodules` があって断られたときだけ、作業ツリーと各サブモジュールの
    `git status --porcelain` が空なのを確かめて `--force` で消す。
    """
    removed = tw_base.run_git(base_tree, ["worktree", "remove", path])
    if removed.returncode == 0:
        return None
    reason = _first_line(removed.stderr)
    if not os.path.isfile(os.path.join(path, ".gitmodules")):
        return reason
    own = tw_base.run_git(path, ["status", "--porcelain"])
    nested = tw_base.run_git(path, ["submodule", "foreach", "--recursive", "--quiet", "git status --porcelain"])
    if own.returncode != 0 or nested.returncode != 0 or own.stdout.strip() or nested.stdout.strip():
        return reason
    forced = tw_base.run_git(base_tree, ["worktree", "remove", "--force", path])
    return None if forced.returncode == 0 else _first_line(forced.stderr)


BlockerKind = Literal["NO_BASE", "MISSING_DIR", "MAIN_DIRTY", "BRANCH_DIRTY"]


@dataclass(frozen=True)
class MergeBlocker:
    kind: BlockerKind
    detail: str


_LAND_REASON: dict[BlockerKind, str] = {
    "NO_BASE": "{base} を出している作業ツリーが無い",
    "MISSING_DIR": "作業ツリーのディレクトリが無い: {detail}",
    "MAIN_DIRTY": "{base} を出している作業ツリーに未コミットの変更がある: {detail}",
    "BRANCH_DIRTY": "作業ツリーに未コミットの変更がある: {detail}",
}


def _merge_blocker(
    base_tree: str | None, base: str, branch_trees: list[str], writable_in: str, need_base: bool
) -> MergeBlocker | None:
    """合流の前提（主ブランチを出している作業ツリーが在る・汚れていない・`.git` に書ける）で欠けたものを返す。

    `need_base` が偽のとき、主ブランチの作業ツリーが無くても欠けとしない（ディレクトリの実在も見ない）。
    書けないときは `gitinfo.GitReadOnly` を投げる。
    """
    if need_base:
        if base_tree is None:
            return MergeBlocker("NO_BASE", base)
        missing = [path for path in [base_tree, *branch_trees] if not os.path.isdir(path)]
        if missing:
            return MergeBlocker("MISSING_DIR", ",".join(missing))
    if base_tree is not None and not gitinfo.is_clean(base_tree):
        return MergeBlocker("MAIN_DIRTY", base_tree)
    dirty = [path for path in branch_trees if not gitinfo.is_clean(path)]
    if dirty:
        return MergeBlocker("BRANCH_DIRTY", ",".join(dirty))
    gitinfo.require_git_writable(writable_in)
    return None


def _refuse_land(branch: str, reason: str) -> NoReturn:
    print(f"NOT_LANDED\t{branch}\t{reason}")
    raise SystemExit(4)


def _first_line(text: str) -> str:
    return next((line.strip() for line in text.splitlines() if line.strip()), "")


FEATURE_BRANCH = layout.FEATURE_BRANCH_PATTERN


def _leave_feature_branch(toplevel: str, branch: str) -> str:
    """送り終えた `feature/T-xxx` から降りて枝を消す（6.2手順7）。出力の `branch=…` 欄を返す。

    戻り先は `claim` した時点の枝（`_claimed_branch`）→ 主ブランチの順に試す。主ブランチを
    別の作業ツリー（本体）が出していると `checkout` は通らないので、作業ツリー固有の枝が
    あればそこへ戻して主ブランチまで追い付かせる。どちらにも移れなければ主ブランチの位置で
    detached HEAD にする（枝を黙って残さない。detached のままでも次の `claim` は主ブランチから切る）。
    消せなかったときは `kept=<枝>` を添えて知らせる。
    """
    base = gitinfo.base_branch(toplevel)
    m = FEATURE_BRANCH.fullmatch(branch)
    back = _claimed_branch(toplevel, m.group(1)) if m else None
    targets = [b for b in dict.fromkeys([back, base]) if b and b not in (branch, "HEAD")]

    landed = None
    for target in targets:
        if tw_base.run_git(toplevel, ["checkout", "-q", target]).returncode == 0:
            if target != base:
                tw_base.run_git(toplevel, ["merge", "--ff-only", "-q", base])
            landed = target
            break
    if landed is None:
        if tw_base.run_git(toplevel, ["checkout", "-q", "--detach", base]).returncode != 0:
            return f"branch={branch}\tkept={branch}"
        landed = "detached"

    if tw_base.run_git(toplevel, ["branch", "-d", branch]).returncode != 0:
        return f"branch={landed}\tkept={branch}"
    return f"branch={landed}"


def _claimed_branch(toplevel: str, task_id: str) -> str | None:
    """`claim` した時点の枝（metadata の `beads.CLAIM_BRANCH_KEY`）。引けなければ `None`。"""
    issue = beads.show(toplevel, beads.to_bd_id(task_id))
    metadata = issue.raw.get("metadata") if issue is not None else None
    return metadata.get(beads.CLAIM_BRANCH_KEY) if isinstance(metadata, dict) else None
