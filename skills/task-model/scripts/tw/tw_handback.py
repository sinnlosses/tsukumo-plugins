"""`tw pause`・`step`・`lap` と `handback-guard` の判定（委譲先の返却の欠けと、拒否か知らせの文）。"""

from __future__ import annotations

import contextlib
import io
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from typing import Callable

import beads
import gitinfo
import hook_rules
import layout
import ledger
import metrics
import repos
import stamps
import ship
import taskfile
import tw_base
import tw_brief
import tw_config
import tw_edit
import tw_plan
import tw_verify


HANDBACK_PLAN_OK = ("PLAN_FIRST", "PLAN_REGISTERED")


HANDBACK_VERIFY_OK = ("VERIFIED_SAME", "NOTHING")


def cmd_pause(toplevel: str, task_id: str | None = None, step: str | None = None) -> None:
    """いまの中身の鍵を、着手した作業ツリーと着手中のタスクの作業先の作業ツリーそれぞれに記録する。

    タスクIDだけなら着手の登録と突き合わせて、引数なしと同じに記録する。
    フェーズを名指せば、フェーズの記録（`_write_step_stamps`）を種類 `pause` で残す。
    """
    if task_id is not None:
        if step is None:
            tw_base.require_claimed(toplevel, task_id)
        else:
            shown, specs, n = _owned_step(toplevel, task_id, step)
            key = _write_step_stamps(toplevel, shown, specs, n, "pause")
            tw_base.record(toplevel, "pause", shown, step=n, steps=len(specs))
            print(f"PAUSED\t{key.tree}")
            return
    key = _current_key(toplevel)
    stamps.write_pause_stamp(key, cwd=toplevel)
    others = [tree for task_id in tw_base.claimed_here(toplevel) for tree in task_trees(toplevel, task_id)[1:]]
    for tree in dict.fromkeys(others):
        stamps.write_pause_stamp(_current_key(tree), cwd=tree)
    tw_base.record_claimed(toplevel, "pause")
    print(f"PAUSED\t{key.tree}")


def cmd_step(toplevel: str, task_id: str, step: str) -> None:
    """途中のフェーズ（`## やること` の最後でないフェーズ）を済ませた印を、フェーズの記録（`_write_step_stamps`）で残す。"""
    shown, specs, n = _owned_step(toplevel, task_id, step)
    if n == len(specs):
        print(f"LAST_STEP\t{shown}\t{n}/{len(specs)}\t最後のフェーズは tw verify を通してから返す")
        raise SystemExit(4)
    failed = _failed_step_check(task_trees(toplevel, shown))
    if failed is not None:
        tree, output = failed
        print(f"STEP_CHECK_FAILED\t{shown}\t{n}/{len(specs)}\t{tree}")
        print(output)
        raise SystemExit(4)
    key = _write_step_stamps(toplevel, shown, specs, n, "step")
    tw_base.record(toplevel, "step", shown, step=n, steps=len(specs))
    for touched in tw_plan.main_touched(toplevel, task_trees(toplevel, shown)[-1],_claimed_plan_body(toplevel, shown)):
        print(f"MAIN_TOUCHED\t{shown}\t{touched}")
    print(f"STEPPED\t{shown}\t{n}/{len(specs)}\t{key.tree}")
    elapsed = _elapsed_line(toplevel, shown, n)
    if elapsed is not None:
        print(elapsed)


STEP_CHECK_TAIL_LINES = 20


def _failed_step_check(trees: list[str]) -> tuple[str, str] | None:
    """各作業ツリーの設定の `step_check` を、その木を cwd にして打ち、最初に落ちた `(木, 出力の末尾)`。
    `step_check` が無い木と、設定が読めない木は飛ばす（読めない設定は `tw verify` が `INVALID` にする）。"""
    for tree in trees:
        try:
            command = layout.read_config(tree).step_check
        except layout.ConfigError:
            continue
        if command is None:
            continue
        r = subprocess.run(["sh", "-c", command], cwd=tree, capture_output=True, text=True)
        if r.returncode != 0:
            lines = (r.stdout + r.stderr).splitlines()
            return tree, "\n".join(lines[-STEP_CHECK_TAIL_LINES:])
    return None


def _owned_step(toplevel: str, task_id: str, step: str) -> tuple[str, tuple[taskfile.PlanStep, ...], int]:
    """`(表示のタスクID, フェーズ, フェーズの番号)`。自分の着手でなければ `NOT_OWNER`（終了コード4）、フェーズが読めないか番号がフェーズの外なら終了コード2。"""
    shown = beads.to_task_id(beads.to_bd_id(task_id))
    if not tw_base.owns(toplevel, shown):
        print(f"NOT_OWNER\t{shown}")
        raise SystemExit(4)
    specs, error = taskfile.plan_step_specs(_claimed_plan_body(toplevel, shown))
    if error is not None:
        print(f"usage: {error}", file=sys.stderr)
        raise SystemExit(2)
    if not step.isdigit() or not 1 <= int(step) <= len(specs):
        print(f"usage: フェーズの番号 {step!r} が 1〜{len(specs)} でない", file=sys.stderr)
        raise SystemExit(2)
    return shown, specs, int(step)


def _write_step_stamps(
    toplevel: str, shown: str, specs: tuple[taskfile.PlanStep, ...], n: int, kind: str
) -> stamps.ContentKey:
    """フェーズ `n` の記録を、タスクの作業ツリー（`task_trees`）それぞれに、フェーズ `n` と並列の組になるフェーズの触るファイルを
    外したいまの鍵で書き、着手中でないタスクのフェーズの記録を消す。着手した作業ツリーの鍵を返す。"""
    excluded = taskfile.parallel_files(specs, n)
    claimed = tw_base.claimed_here(toplevel)
    key = _current_key(toplevel, excluded)
    for tree in task_trees(toplevel, shown):
        tree_key = key if tree == toplevel else _current_key(tree, excluded)
        stamps.write_step_stamp(stamps.StepStamp(tree_key, shown, n, kind), cwd=tree)
        stale = [s.task_id for s in stamps.read_step_stamps(cwd=tree) if s.task_id not in claimed]
        stamps.remove_step_stamps(stale, cwd=tree)
    return key


LAP_STAGES = ("delegate", "accept", "review", "retro", "land", "sync")
LAP_EDGES = ("start", "end")


def cmd_lap(toplevel: str, task_id: str, stage: str, edge: str | None = None) -> None:
    if stage not in LAP_STAGES:
        print(f"usage: フェーズ {stage!r} が {'・'.join(LAP_STAGES)} のどれでもない", file=sys.stderr)
        raise SystemExit(2)
    if edge is not None and edge not in LAP_EDGES:
        print(f"usage: 端 {edge!r} が {'・'.join(LAP_EDGES)} のどちらでもない", file=sys.stderr)
        raise SystemExit(2)
    shown = beads.to_task_id(beads.to_bd_id(task_id))
    if shown not in tw_base.claimed_here(toplevel):
        print(f"NOT_CLAIMED\t{shown}")
        return
    if edge is None:
        tw_base.record(toplevel, "lap", shown, stage=stage)
        print(f"LAPPED\t{shown}\t{stage}")
        return
    if edge == "end":
        close_open_lap(toplevel, shown, stage)
        print(f"LAPPED\t{shown}\t{stage}\t{edge}")
        return
    if stage != "delegate" and stage in _open_laps(toplevel, shown):
        print(f"LAPPED\t{shown}\t{stage}\t{edge}")
        return
    tw_base.record(toplevel, "lap", shown, stage=stage, edge=edge)
    if stage in ("accept", "review"):
        close_open_lap(toplevel, shown, "delegate")
    print(f"LAPPED\t{shown}\t{stage}\t{edge}")


def _open_laps(toplevel: str, shown: str) -> list[str]:
    """最後の `claim` 以降で `start` だけのフェーズ。台帳が読めなければ空（開いていないとみなす）。"""
    try:
        events = metrics.read_events(ledger.ledger_root(cwd=toplevel))[0]
    except (OSError, gitinfo.GitCommandError):
        return []
    return metrics.open_stages(events, shown)


def _elapsed_line(toplevel: str, shown: str, n: int) -> str | None:
    """`STEPPED` の後ろに出す経過の行。台帳が読めないか着手の記録が無ければ `None`。"""
    try:
        events = metrics.read_events(ledger.ledger_root(cwd=toplevel))[0]
    except (OSError, gitinfo.GitCommandError):
        return None
    elapsed = metrics.step_elapsed(events, shown, n, datetime.now(timezone.utc))
    if elapsed is None:
        return None
    budget = "" if elapsed.budget is None else f" / 中央値 {elapsed.budget}s"
    return f"ELAPSED\t{shown}\t着手から {elapsed.since_claim}s{budget}\t前の区切りから {elapsed.since_previous}s"


def close_open_lap(toplevel: str, task_id: str, stage: str) -> None:
    """最後の `claim` 以降でフェーズ `stage` が開いていれば、その `end` を `flow/` に書く（何も出さない）。"""
    shown = beads.to_task_id(beads.to_bd_id(task_id))
    if stage in _open_laps(toplevel, shown):
        tw_base.record(toplevel, "lap", shown, stage=stage, edge="end")


def task_trees(toplevel: str, task_id: str) -> list[str]:
    """タスクの作業ツリー。先頭は着手した `toplevel`。

    `## やること` の `### 作業先` が別のリポジトリなら、そのリポジトリの作業ツリーのうち、
    枝の名前がタスクIDを小文字にしたものを続ける。
    """
    work_repo = work_repo_or_none(toplevel, _claimed_plan_body(toplevel, task_id))
    try:
        return _trees_of(toplevel, task_id, work_repo)
    except gitinfo.GitCommandError:
        return [toplevel]


def work_repo_or_none(toplevel: str, body: str) -> str | None:
    """`repos.work_repo_root`。名前のパスが引けない・設定が読めなければ作業先なしとして `None`。"""
    try:
        return repos.work_repo_root(toplevel, body)
    except (repos.RepoPathMissing, layout.ConfigError):
        return None


def _trees_of(toplevel: str, task_id: str, work_repo: str | None) -> list[str]:
    """`task_trees` の本体。作業ツリーの一覧を引けなければ `GitCommandError`。"""
    if work_repo is None or not os.path.isdir(work_repo):
        return [toplevel]
    if gitinfo.git_common_dir(work_repo) == gitinfo.git_common_dir(toplevel):
        return [toplevel]
    worktrees = gitinfo.list_worktrees(cwd=work_repo)
    return [toplevel, *(w.path for w in worktrees if w.branch == task_id.lower())]


def work_roots(toplevel: str, task_id: str) -> list[str] | None:
    """タスクの書き先として数えるディレクトリ: `task_trees` と、`### 作業先` が名指すリポジトリの根。

    タスクが読めない・作業ツリーが引けないときは `None`（`task_trees` のように着手側だけには縮めない）。
    """
    issue = beads.show(toplevel, beads.to_bd_id(task_id))
    if issue is None:
        return None
    work_repo = work_repo_or_none(toplevel, f"{taskfile.PLAN_HEADING}\n{issue.raw.get('notes') or ''}\n")
    try:
        trees = _trees_of(toplevel, task_id, work_repo)
    except gitinfo.GitCommandError:
        return None
    return [*trees, *([work_repo] if work_repo is not None else [])]


def _current_key(tree: str, excluded: tuple[str, ...] = ()) -> stamps.ContentKey:
    """`tree` のいまの中身の鍵（検証コマンドは `tree` の設定ファイルのもの）。`excluded` のパスを木から外す。"""
    return stamps.content_key(ship.read_stamp_command(tree) or "", cwd=tree, excluded=excluded)


def _claimed_plan_body(toplevel: str, task_id: str) -> str:
    """着手中のタスクの `## やること` の節だけの本文。読めなければ空。"""
    issue = beads.show(toplevel, beads.to_bd_id(task_id))
    return f"{taskfile.PLAN_HEADING}\n{issue.raw.get('notes') or ''}\n" if issue is not None else ""


STRUCTURE_HEADING = "## 構造の変更"


FRICTION_LOG_LINE = re.compile(r"^\s*[-*] *(?:friction log|赤|黄) *[:：]", re.MULTILINE)


STRUCTURE_ARROW = re.compile(r"->|-\.>")
STRUCTURE_EDGE_LINE = re.compile(r"[+\-~] .+ (?:->|-\.>) .+")
STRUCTURE_NODE_LINE = re.compile(r"[+\-~] \S.*")
STRUCTURE_GROUP_LINE = re.compile(r"\[[^\]]*\](?: @[a-e])?")
STRUCTURE_MARK = re.compile(r"[+\-~] ")
STRUCTURE_NONE_LINE = re.compile(r"なし: .+")


def _structure_section_lines(body: str) -> list[str] | None:
    """`## 構造の変更` の節の本文の、空でない行（前後の空白は除く）。節が無ければ `None`。"""
    lines = body.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip() == STRUCTURE_HEADING), None)
    if start is None:
        return None
    section: list[str] = []
    for line in lines[start + 1 :]:
        if line.startswith("## "):
            break
        if line.strip():
            section.append(line.strip())
    return section


def _structure_line_ok(line: str) -> bool:
    """graph の記法の1行か。囲み（`[群の名]`・`[]`）、印つきのエッジ（`->`・`-.>`）、矢印の無い印つきのノード。行末の色印 ` @a` は行の中身として見る。"""
    if STRUCTURE_GROUP_LINE.fullmatch(line):
        return True
    if STRUCTURE_ARROW.search(line):
        return STRUCTURE_EDGE_LINE.fullmatch(line) is not None
    return STRUCTURE_NODE_LINE.fullmatch(line) is not None


def _structure_section_problem(body: str) -> tuple[str, str] | None:
    """`## 構造の変更` の節が無い・中身の形が違うときの `(規則のキー, 拒む理由の前半)`。正しければ `None`。"""
    section = _structure_section_lines(body)
    if section is None:
        return hook_rules.STRUCTURE_SECTION_MISSING, f"最後のフェーズの返却の本文に {STRUCTURE_HEADING} の節が無い"
    if not section:
        return hook_rules.STRUCTURE_SECTION_EMPTY, f"{STRUCTURE_HEADING} の節が空"
    if len(section) == 1 and STRUCTURE_NONE_LINE.fullmatch(section[0]):
        return None
    bad = next((n for n, line in enumerate(section, 1) if not _structure_line_ok(line)), None)
    if bad is None:
        return None
    rule = (
        hook_rules.STRUCTURE_SECTION_OTHER
        if STRUCTURE_MARK.match(section[bad - 1])
        else hook_rules.STRUCTURE_SECTION_NO_MARK
    )
    return rule, f"{STRUCTURE_HEADING} の節の{bad}行目が形に合わない"


def handback_notice(
    where: str, body: str | None = None, denying: bool = False, role: str | None = None
) -> tuple[tuple[str, ...], str] | None:
    """`where` の作業ツリーから委譲先が返すときに知らせる `(規則のキーのタプル, 文)`。知らせることが無ければ `None`。

    拒否するかは呼び手の `handback_guard.decide` が決める（`PLAN_OR_VERIFY_MISSING` だけ）。`denying` はその返却を拒否するかで、
    `PLAN_OR_VERIFY_MISSING` の文を拒否と通過で分ける。ほかの規則のキーの文はいつも通過の文。
    `role`（`agent_type` の最後の `:` より後ろ）が `implementer` なら次の一手は実装の手順、ほか（`None` を含む）は
    依頼が書き換えを求めたかで分けた2つの手（役の分からない委譲先の文）。
    複数に当たれば規則のキーはタプルに並べ、文は ` / ` でつなぐ。
    `PLAN_OR_VERIFY_MISSING`（作業のある返却で計画か検証が欠けた。ほかの規則のキーは見ずにこれだけを返す。欠けたまま通れば、止めるのはレビューの `tw accept` の `NOT_VERIFIED` と ship の `verify_before_ship`）と、
    `FRICTION_LOG_MISSING`（作業のある返却の本文、途中のフェーズも含めて `friction log:` で始まる箇条が1行も無い。friction は missing として扱う。
    作業の無い返却と本文が読めない経路は対象外。設定の `steps` に `retrospect` があり、着手中のタスクのどれかが script 流のときだけ）と、構造の節が合わない次の4つ。
    `STRUCTURE_SECTION_MISSING`（節が無い）・`_EMPTY`（空）・`_NO_MARK`（形に合わない最初の行の頭が `+ `・`- `・`~ ` でない）・
    `_OTHER`（印はあるが、矢印の片側が空などエッジの形に合わない）。

    `body`（返却の本文。読める経路でだけ渡る）があり、計画・検証が揃った最後のフェーズの返却（`tw step` の印も
    `tw pause` の記録も使わず `verify-check` が `VERIFIED_SAME`）で、本文に `## 構造の変更` の節が無いか、中身が形（各行が `+|-|~ A -> B`・`+|-|~ A -.> B`・`+|-|~ A`〔ノードだけ〕・`[群の名]`/`[]`〔囲み〕のどれかか、全体が `なし: <理由>` の1行）に合わなければ構造の規則のキーを返す。

    記録のタスクごとに、その作業ツリー（`task_trees`）を1つずつ見る。作業ツリーを通すのは、作業が無い
    （着手した作業ツリーでは `claim` 時の `HEAD` より後のコミットも、変更も無い。
    作業先の作業ツリーでは主ブランチとの分かれ目より後のコミットも、変更も無い）か、`plan-check` が通ったうえで
    その作業ツリーの `verify-check` が通っているか `tw step` の印が最後でないフェーズをいまの中身で指しているか、
    その作業ツリーの `tw pause` の記録がいまの中身と同じとき。フェーズの印のいまの中身は、そのフェーズと並列の組になるフェーズの
    触るファイルを外して取る。
    検証が通る返却でも、計画のフェーズが2つ以上でその作業ツリーにも着手した作業ツリーにもフェーズの記録が1つも無ければ、フェーズを飛ばしたとして `PLAN_OR_VERIFY_MISSING` で知らせる。
    """
    if not os.path.isdir(where):
        return None
    claims = ledger.open_claims(cwd=where)
    if not claims:
        return None
    toplevel = gitinfo.git_toplevel(where)
    last_stage: list[str] = []
    worked: list[str] = []
    gaps = [line for task_id in claims for line in _handback_gaps(toplevel, task_id, last_stage, worked)]
    if not gaps:
        rules: list[str] = []
        notices: list[str] = []
        if body is not None and worked and FRICTION_LOG_LINE.search(body) is None and _retrospects(toplevel, claims):
            rules.append(hook_rules.FRICTION_LOG_MISSING)
            notices.append(
                f"返却の本文に friction log の行が無い（着手の登録 {','.join(claims)}）。"
                "この返却は拒まれずに通った。friction は missing として扱う。"
                "次からは `- friction log: なし`（何も無ければ）か `- <色>: <何が起きたか>（<根拠の場所>）` を1行以上書く"
                "（implementer-brief.md の `## 報告` の friction log の項）"
            )
        found = _structure_section_problem(body) if body is not None and last_stage else None
        if found is not None:
            rule, problem = found
            rules.append(rule)
            notices.append(
                f"{problem}（着手の登録 {','.join(claims)}）。"
                f"この返却は拒まれずに通った。最終レポートの graph の source に写せないので、"
                f"図は figure を none の理由で言う"
            )
        if rules:
            return tuple(rules), " / ".join(notices)
        return None
    shown = ",".join(claims)
    outcome = (
        "この返却は拒否した。次の一手を打って返し直す（拒否は1回だけで、欠けたまま返し直せば通るが、レビューの tw accept が NOT_VERIFIED で止める）。"
        if denying
        else "この返却は拒まれずに通ったが、レビューの tw accept が NOT_VERIFIED で止める。"
    )
    implement_steps = (
        f"## やること が無ければ tw edit <ID> --section 'やること' --body-file - で書き、"
        f"tw verify を通す（作業先が別のリポジトリなら、コミットのあとに作業先の作業ツリーで打つ）。"
        f"最後でないフェーズを済ませたなら tw step <ID> <フェーズの番号>、判断が要って止めたとき・計画を作業の後に書いたときは tw pause を打つ"
        f"（並列のフェーズの担当は tw pause <ID> <フェーズの番号>。tw step・tw pause は着手した作業ツリーで打つ。打ったあとに中身を変えたら打ち直す）"
    )
    if role == tw_brief.ROLE_IMPLEMENTER:
        next_step = f"次の一手は、{implement_steps}"
    else:
        next_step = (
            "依頼が打たないと言ったコマンドは打たない。次の一手は依頼で分かれる。"
            f"依頼が作業ツリーかタスクの作業先の書き換えを求めた（実装・直し）なら、{implement_steps}"
            "求めていない（調べもの・下書き・検証）なら、自分が新しく作ったファイルは作業ツリーの外（/tmp/<名前>/）へ移し、"
            "既存のファイルの書き換えは戻さずにファイル名を、どちらも報告に書いて返し直す（ほかの変更には触れない。消す・git restore で戻すことはしない）"
        )
    return (hook_rules.PLAN_OR_VERIFY_MISSING,), (
        f"着手の登録（{shown}）がある作業ツリー（{toplevel}）のタスクに作業があるのに、計画か検証が欠けたまま返された"
        f"（{' / '.join(gaps)}）。{outcome}{next_step}"
    )


def _retrospects(toplevel: str, claims: list[str]) -> bool:
    """friction log を読む振り返りが走るか。`steps` に `retrospect` があり、`claims` のどれかが script 流のとき真。"""
    config = layout.read_config(toplevel)
    if "retrospect" not in tw_config.script_steps(toplevel, config, []):
        return False
    for task_id in claims:
        issue = beads.show(toplevel, beads.to_bd_id(task_id))
        task = beads.to_task(issue)[0] if issue is not None else None
        difficulty = task.difficulty if task is not None else None
        if layout.resolve_task_flow(config.flow, difficulty) == layout.FLOW_SCRIPT:
            return True
    return False


def _handback_gaps(
    toplevel: str, task_id: str, last_stage: list[str] | None = None, worked: list[str] | None = None
) -> list[str]:
    """作業がある作業ツリーの、通っていない `plan-check`・`verify-check` の行。作業が無ければ空。

    `last_stage` を渡すと、`verify-check` が `VERIFIED_SAME` で通った作業ツリーをそこへ足す。
    `worked` を渡すと、作業がある作業ツリー（計画だけの回・作業なしで早く抜けた作業ツリーは除く）をそこへ足す。

    作業先の作業ツリーの `verify-check` の行には、その作業ツリーのパスを添える。
    """
    plan_line = _first_output_line(lambda: tw_edit.cmd_plan_check(toplevel, task_id))
    issue = beads.show(toplevel, beads.to_bd_id(task_id))
    metadata = issue.raw.get("metadata") if issue is not None else None
    head = metadata.get(beads.CLAIM_HEAD_KEY) if isinstance(metadata, dict) else None
    plan_ok = plan_line.split("\t")[0] in HANDBACK_PLAN_OK
    gaps: list[str] = []
    for tree in task_trees(toplevel, task_id):
        work_head = head if tree == toplevel else _fork_point(tree)
        if tw_plan.plan_state(tree, work_head, ()) == tw_plan.PLAN_FIRST:
            continue
        if worked is not None:
            worked.append(tree)
        stamped = _current_stamp_kinds(toplevel, tree, task_id)
        if "pause" in stamped:
            continue
        if not plan_ok and plan_line not in gaps:
            gaps.append(plan_line)
        if plan_ok and "step" in stamped:
            continue
        verify_line = _tree_verify_line(tree)
        if verify_line.split("\t")[0] not in HANDBACK_VERIFY_OK:
            if verify_line.startswith("NOT_VERIFIED\tscheme"):
                verify_line += "（別の版の tw が記録した。クローンと取り込みの版を揃えてから tw verify を打ち直す）"
            gaps.append(verify_line if tree == toplevel else f"{verify_line}（{tree}）")
        elif plan_ok and verify_line.startswith("VERIFIED_SAME") and _skipped_steps(toplevel, tree, task_id):
            gaps.append(
                f"フェーズの記録が無い。最後でないフェーズを済ませるたびに tw step {task_id} <フェーズの番号> を打つ（済ませたフェーズの分を打ってから返す）"
                + ("" if tree == toplevel else f"（{tree}）")
            )
        elif last_stage is not None and verify_line.startswith("VERIFIED_SAME"):
            last_stage.append(tree)
    return gaps


def _skipped_steps(toplevel: str, tree: str, task_id: str) -> bool:
    """計画のフェーズが2つ以上なのに、`tree` にも着手した作業ツリー `toplevel` にもこのタスクのフェーズの記録が1つも無い。"""
    specs, _ = taskfile.plan_step_specs(_claimed_plan_body(toplevel, task_id))
    if len(specs) < 2:
        return False
    return not any(
        s.task_id == task_id for where in dict.fromkeys((tree, toplevel)) for s in stamps.read_step_stamps(cwd=where)
    )


def _tree_verify_line(tree: str) -> str:
    """`tree` の `verify-check` の行。`tw verify` がそこで形式のために打てない（`tw_base.format_refusal`）なら、記録を書けないので `NOTHING`。"""
    if tw_base.format_refusal(tree, registry=True) is not None:
        return "NOTHING\t(tw verify が打てない形式)"
    return _first_output_line(lambda: tw_verify.cmd_verify_check(tree))


def _fork_point(tree: str) -> str | None:
    """`tree` の `HEAD` と主ブランチの分かれ目。引けなければ `None`。"""
    r = tw_base.run_git(tree, ["merge-base", "HEAD", gitinfo.base_branch(tree)])
    return r.stdout.strip() if r.returncode == 0 else None


def _current_stamp_kinds(toplevel: str, tree: str, task_id: str) -> set[str]:
    """`tree` の記録のうち、いまの中身と同じものの種類（`pause`・`step`）。

    `tw pause` の記録はいまの鍵と、フェーズの記録はそのフェーズと並列の組になるフェーズの触るファイルを外したいまの鍵と照らす。
    フェーズの `step` の記録はフェーズがいまの計画の最後より前のときだけ効く。
    """
    keys: dict[tuple[str, ...], stamps.ContentKey] = {}

    def key(excluded: tuple[str, ...]) -> stamps.ContentKey:
        if excluded not in keys:
            keys[excluded] = _current_key(tree, excluded)
        return keys[excluded]

    kinds: set[str] = set()
    pause = stamps.read_pause_stamp(cwd=tree)
    if pause is not None and pause == key(()):
        kinds.add("pause")
    task_stamps = [s for s in stamps.read_step_stamps(cwd=tree) if s.task_id == task_id]
    if not task_stamps:
        return kinds
    specs, _ = taskfile.plan_step_specs(_claimed_plan_body(toplevel, task_id))
    for stamp in task_stamps:
        if stamp.kind in kinds or stamp.step > len(specs) or (stamp.kind == "step" and stamp.step == len(specs)):
            continue
        if stamp.key == key(taskfile.parallel_files(specs, stamp.step)):
            kinds.add(stamp.kind)
    return kinds


def _first_output_line(command: Callable[[], None]) -> str:
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        try:
            command()
        except SystemExit:
            pass
    lines = buffer.getvalue().splitlines()
    return lines[0] if lines else "?"
