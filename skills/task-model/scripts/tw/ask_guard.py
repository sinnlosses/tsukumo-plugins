"""`tw ask-guard`: Claude Code の PreToolUse hook の入力（stdin の JSON）を読み、`AskUserQuestion` を、
入力の `cwd` の作業ツリーに着手の記録（`ledger.open_claims`）があり、記録のタスクのどれかが `loopable: Y` で、
作業のフェーズの後でないときに拒む。作業のフェーズの後とは、主のセッション（入力に `agent_id` が無い）で、台帳 `flow/` の
そのタスクの最後の `claim` より後の最後の `lap` が `accept` の `end` か、フェーズ `retro`・`land`・`sync` のとき。
サブエージェント（`agent_id` がある）はフェーズによらず拒む。名前（`agent_type`）は見ない。

拒むときだけ stdout に deny の JSON を1行出す。通すときは何も出さない。終了コードはいつも0
（hook の取り決め。`tw` の「stdout は先頭語の TSV」の例外）。
"""

from __future__ import annotations

import json
import os
from typing import IO

import agent_scope
import beads
import gitinfo
import hook_rules
import ledger
import metrics

ASK_TOOL = "AskUserQuestion"
ACCEPT_STAGE = "accept"
AFTER_WORK_STAGES = ("retro", "land", "sync")


def run(stdin: IO[str], stdout: IO[str]) -> None:
    try:
        payload = json.loads(stdin.read())
    except ValueError:
        return
    if not isinstance(payload, dict):
        return
    reason = decide(payload)
    if reason is None:
        return
    agent_scope.record_denial(payload, hook_rules.ASK_GUARD, hook_rules.LOOPABLE_ASK)
    out = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }
    stdout.write(json.dumps(out, ensure_ascii=False) + "\n")


def decide(payload: dict) -> str | None:
    """拒む理由。通すなら `None`。"""
    cwd = payload.get("cwd")
    if payload.get("tool_name") != ASK_TOOL or not isinstance(cwd, str) or not os.path.isdir(cwd):
        return None
    try:
        claims = ledger.open_claims(cwd=cwd)
        if not claims:
            return None
        toplevel = gitinfo.git_toplevel(cwd)
        root = ledger.ledger_root(cwd)
    except gitinfo.GitCommandError:
        return None
    loopable = [task_id for task_id in claims if _is_loopable(toplevel, task_id)]
    if not loopable:
        return None
    after_work = set() if agent_scope.agent_id(payload) is not None else _after_work(root, loopable)
    refused = [task_id for task_id in loopable if task_id not in after_work]
    if not refused:
        return None
    shown = ",".join(refused)
    holds = "・".join(f"tw hold {task_id} --reason-file - --unlock-file <解除の条件を書いたファイル>" for task_id in refused)
    return (
        f"着手を登録したタスク（{shown}）は loopable: Y（利用者に聞かずに進める約束）なので AskUserQuestion を拒む。"
        f"質問せず、判断の論点を1行にして {holds} に渡す（着手を外し、hold にして ## 注意 に足し、何が決まれば todo に戻せるかを ## 解除の条件 に書く）。"
        "作業ツリーに作業が残っておらず、出力が CONTINUE\\tY なら /loop は次の1件へ進み、"
        "CONTINUE\\tN か作業が残っていれば続けずに人に委譲して終える"
    )


def _is_loopable(toplevel: str, task_id: str) -> bool:
    try:
        issue = beads.show(toplevel, beads.to_bd_id(task_id))
    except (beads.BeadsError, OSError):
        return False
    if issue is None:
        return False
    task = beads.to_task(issue)[0]
    return task is not None and task.loopable == "Y"


def _after_work(root: str, task_ids: list[str]) -> set[str]:
    """最後の `claim` より後の最後の `lap` が、作業のフェーズの後（`accept` の `end`、または `AFTER_WORK_STAGES`）のタスク。"""
    try:
        events = metrics.read_events(root)[0]
    except OSError:
        return set()
    done: set[str] = set()
    for event in events:
        if event.task not in task_ids:
            continue
        if event.kind == "claim":
            done.discard(event.task)
        elif event.kind == "lap":
            stage = event.fields.get("stage")
            if stage in AFTER_WORK_STAGES or (stage == ACCEPT_STAGE and event.fields.get("edge") == "end"):
                done.add(event.task)
            else:
                done.discard(event.task)
    return done
