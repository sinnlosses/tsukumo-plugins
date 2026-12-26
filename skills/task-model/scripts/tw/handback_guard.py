"""`tw handback-guard`: Claude Code の hook の入力（stdin の JSON）を読み、委譲先の返却
（`SubagentHandback`・`StructuredOutput` の `PreToolUse`。口ごとの差は `HANDBACK_MOUTHS`）について、
入力の `cwd` で渡された判定が規則のキーと理由を返したら、`PLAN_OR_VERIFY_MISSING` は `agent_id` ごとに1回だけ
`permissionDecision: "deny"` で拒否して `hook-denials/` へ行を残す。2回目以降とほかの規則のキーは通して
`additionalContext` で知らせ、行は `mode: "log-only"`。
`SubagentStop` には何もしない（ワークフローの agent は `StructuredOutput` のあとの block を受けて終わるので効かない。
未検証の返却は `tw accept` の `NOT_VERIFIED` と ship の `verify_before_ship` が止める）。

拒否か知らせがあるときだけ stdout に JSON を1行出す。無ければ何も出さない。終了コードはいつも0（hook の取り決め。`tw` の「stdout は先頭語の TSV」の例外）。

`--agent-scoped` では、サブエージェントが `Edit`・`Write`・`NotebookEdit` を使う `PreToolUse` で、`cwd` の作業ツリーに
着手の記録があれば `agent_id` ごとの書いた印を残し、返却はその印のあるサブエージェントのものだけを判定する。
書き先が作業ツリーとタスクの作業先の外（`/tmp` など）なら印は残さない。

`Edit`・`Write`・`NotebookEdit` の `PreToolUse` では、`--agent-scoped` の判定より先に `work_repo_guard.deny_output` を
`agent_id` の有無を問わず当て、拒むなら `permissionDecision: "deny"` の JSON を出して印も残さない（別プロセスにしない）。
"""

from __future__ import annotations

import json
import os
import pathlib
from typing import IO, Callable, NamedTuple

import agent_scope
import beads
import gitinfo
import hook_rules
import ledger
import tw_handback
import work_repo_guard

WRITE_TOOLS = ("Edit", "Write", "NotebookEdit")
HANDBACK_TOKEN_LIMIT = 2000

# `(cwd, 返却の本文, 拒否するか, 役)` から `(規則のキー, 文)`。知らせることが無ければ `None`。
# 役は `agent_type` の最後の `:` より後ろ（`agent_type` が無ければ `None`）。
Notice = Callable[[str, "str | None", bool, "str | None"], "tuple[tuple[str, ...], str] | None"]


def _role(payload: dict) -> str | None:
    agent_type = payload.get("agent_type")
    return agent_type.rsplit(":", 1)[-1] if isinstance(agent_type, str) else None


def run(stdin: IO[str], stdout: IO[str], notice: Notice, agent_scoped: bool = False) -> None:
    try:
        payload = json.loads(stdin.read())
    except ValueError:
        return
    if not isinstance(payload, dict):
        return
    if payload.get("hook_event_name") == "PreToolUse" and payload.get("tool_name") in WRITE_TOOLS:
        denied = work_repo_guard.deny_output(payload)
        if denied is not None:
            stdout.write(json.dumps(denied, ensure_ascii=False) + "\n")
            return
    if not agent_scope.applies(payload, agent_scoped):
        return
    if agent_scoped and not _is_writer(payload):
        return
    out = decide(payload, notice)
    if out is not None:
        stdout.write(json.dumps(out, ensure_ascii=False) + "\n")


def _is_writer(payload: dict) -> bool:
    """書き換える道具の `PreToolUse` なら印を残して `False`（判定しない）。ほかは印があるか。"""
    agent_id = agent_scope.agent_id(payload)
    cwd = payload.get("cwd")
    if agent_id is None or not isinstance(cwd, str) or not os.path.isdir(cwd):
        return False
    try:
        if payload.get("hook_event_name") == "PreToolUse" and payload.get("tool_name") in WRITE_TOOLS:
            if ledger.open_claims(cwd=cwd) and not _writes_outside_work(payload, cwd):
                ledger.mark_agent_writer(agent_id, cwd=cwd)
            return False
        return ledger.is_agent_writer(agent_id, cwd=cwd)
    except (gitinfo.GitCommandError, OSError):
        return False


def _writes_outside_work(payload: dict, cwd: str) -> bool:
    """書き先が、作業ツリーと着手中のタスクの作業先のどれの中でもなければ `True`。

    書き先が読めない・作業先が引けないときは `False`（印を残す側）。
    """
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return False
    path = tool_input.get("notebook_path" if payload.get("tool_name") == "NotebookEdit" else "file_path")
    if not isinstance(path, str) or not path:
        return False
    try:
        target = (pathlib.Path(cwd) / path).resolve()
        toplevel = gitinfo.git_toplevel(cwd)
        roots = {pathlib.Path(toplevel).resolve()}
        if target.is_relative_to(next(iter(roots))):
            return False
        for task_id in ledger.open_claims(cwd=cwd):
            task_roots = tw_handback.work_roots(toplevel, task_id)
            if task_roots is None:
                return False
            roots.update(pathlib.Path(root).resolve() for root in task_roots)
    except (beads.BeadsError, gitinfo.GitCommandError, OSError, RuntimeError, ValueError):
        return False
    return not any(target.is_relative_to(root) for root in roots)


def _tool_input(payload: dict) -> dict:
    tool_input = payload.get("tool_input")
    return tool_input if isinstance(tool_input, dict) else {}


def _message_body(payload: dict) -> str | None:
    """`SubagentHandback` の `tool_input.message`。読めなければ `None`。"""
    message = _tool_input(payload).get("message")
    return message if isinstance(message, str) else None


def _stopped_output(payload: dict) -> bool:
    """`StructuredOutput` の値が停止の返却か。"""
    tool_input = _tool_input(payload)
    return tool_input.get("stopped") is True or tool_input.get("outcome") == "stopped"


class Mouth(NamedTuple):
    """返却の口。`body` は返却の本文、`is_stopped` が真の返却は判定しない。"""

    body: Callable[[dict], "str | None"]
    is_stopped: Callable[[dict], bool]


# `SubagentHandback`（`Agent` の委譲）の停止は本文でなく `tw pause` の記録で見分ける（`tw_handback.handback_notice`）。
HANDBACK_MOUTHS = {
    "SubagentHandback": Mouth(_message_body, lambda payload: False),
    "StructuredOutput": Mouth(lambda payload: None, _stopped_output),
}


def _record_count(payload: dict, cwd: str, kind: str, **fields: int) -> None:
    """着手の記録がちょうど1件なら、件数として数える出来事を台帳へ残す（落ちても返却を変えない）。"""
    try:
        claims = ledger.open_claims(cwd=cwd)
        if len(claims) == 1:
            agent = agent_scope.agent_id(payload)
            ledger.record_event(cwd, kind, claims[0], "", **fields, **({"agent": agent} if agent else {}))
    except (gitinfo.GitCommandError, OSError):
        return


def estimated_tokens(text: str) -> int:
    """ASCII 4文字を1トークン、それ以外の1文字を1トークンとみなした近似（トークナイザは使わない）。"""
    ascii_chars = sum(1 for c in text if ord(c) < 128)
    return (len(text) - ascii_chars) + ascii_chars // 4


def _record_long_handback(payload: dict, body: str | None, cwd: str) -> None:
    """返却の本文が `HANDBACK_TOKEN_LIMIT` 相当を超えていたら、`long-handback` を台帳へ件数として残す（記録だけ。落ちても返却を変えない）。"""
    if body is None or not os.path.isdir(cwd):
        return
    tokens = estimated_tokens(body)
    if tokens <= HANDBACK_TOKEN_LIMIT:
        return
    _record_count(payload, cwd, "long-handback", tokens=tokens)


def _deniable_agent(payload: dict, cwd: str) -> str | None:
    """まだ拒否していないサブエージェントの `agent_id`。`agent_id` が無い・拒否済み・印が読めないときは `None`。"""
    agent_id = agent_scope.agent_id(payload)
    if agent_id is None or not os.path.isdir(cwd):
        return None
    try:
        return None if ledger.is_handback_denied(agent_id, cwd=cwd) else agent_id
    except (gitinfo.GitCommandError, OSError):
        return None


def _mark_denied(agent_id: str, cwd: str) -> bool:
    """拒否した印を残せたら `True`。残せなければ拒否しない（拒否が繰り返されるのを避ける）。"""
    try:
        ledger.mark_handback_denied(agent_id, cwd=cwd)
    except (gitinfo.GitCommandError, OSError):
        return False
    return True


def decide(payload: dict, notice: Notice) -> dict | None:
    """出す JSON。知らせることが無ければ `None`。`HANDBACK_MOUTHS` の道具の `PreToolUse` だけを見る。

    `PLAN_OR_VERIFY_MISSING` は `agent_id` ごとに1回だけ拒否し、それ以外は通して知らせる。
    """
    cwd = payload.get("cwd")
    mouth = HANDBACK_MOUTHS.get(payload.get("tool_name"))
    if payload.get("hook_event_name") != "PreToolUse" or mouth is None or not isinstance(cwd, str):
        return None
    if mouth.is_stopped(payload):
        return None
    body = mouth.body(payload)
    agent_id = _deniable_agent(payload, cwd)
    role = _role(payload)
    verdict = notice(cwd, body, agent_id is not None, role)
    deny = agent_id is not None and verdict is not None and hook_rules.PLAN_OR_VERIFY_MISSING in verdict[0]
    if deny and not _mark_denied(agent_id, cwd):
        deny = False
        verdict = notice(cwd, body, False, role)
    if verdict is not None:
        rules, reason = verdict
        for key in rules:
            agent_scope.record_denial(payload, hook_rules.HANDBACK_GUARD, key, None if deny else ledger.DENIAL_LOG_ONLY)
    if not deny:
        _record_long_handback(payload, body, cwd)
    if verdict is None:
        return None
    output = (
        {"permissionDecision": "deny", "permissionDecisionReason": reason} if deny else {"additionalContext": reason}
    )
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", **output}}
