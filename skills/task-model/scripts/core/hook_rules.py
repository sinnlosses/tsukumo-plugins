"""tw の関門の規則のキーの表と、共有の git dir の hook の拒否の記録（`hook-denials/`）の読み手。"""

from __future__ import annotations

import json
import os
from datetime import datetime

import beads
import gitinfo
import ledger

COMMIT_GUARD = "tw-commit-guard"
HANDBACK_GUARD = "tw-handback-guard"
ASK_GUARD = "tw-ask-guard"
REF_GUARD = "tw-ref-guard"
WORK_REPO_GUARD = "tw-work-repo-guard"

BD_WRITE = "BD_WRITE"
ACCEPTOR_TW = "ACCEPTOR_TW"
IMPLEMENTER_TW = "IMPLEMENTER_TW"
DISARM_REF_GUARD = "DISARM_REF_GUARD"
GIT_COMMIT = "GIT_COMMIT"
SHELL_WRITE = "SHELL_WRITE"
DIRECT_VERIFY = "DIRECT_VERIFY"
GIT_STASH = "GIT_STASH"
GIT_ADD_ALL = "GIT_ADD_ALL"
GIT_PUSH = "GIT_PUSH"
GIT_WORKTREE_REMOVE = "GIT_WORKTREE_REMOVE"
GIT_BRANCH_DELETE = "GIT_BRANCH_DELETE"
PLAN_OR_VERIFY_MISSING = "PLAN_OR_VERIFY_MISSING"
FRICTION_LOG_MISSING = "FRICTION_LOG_MISSING"
STRUCTURE_SECTION_MISSING = "STRUCTURE_SECTION_MISSING"
STRUCTURE_SECTION_EMPTY = "STRUCTURE_SECTION_EMPTY"
STRUCTURE_SECTION_NO_MARK = "STRUCTURE_SECTION_NO_MARK"
STRUCTURE_SECTION_OTHER = "STRUCTURE_SECTION_OTHER"
LOOPABLE_ASK = "LOOPABLE_ASK"
MOVE_REF = "MOVE_REF"
WORK_REPO_MAIN_TREE = "WORK_REPO_MAIN_TREE"

RULES: dict[str, tuple[str, ...]] = {
    COMMIT_GUARD: (
        BD_WRITE,
        ACCEPTOR_TW,
        IMPLEMENTER_TW,
        DISARM_REF_GUARD,
        GIT_COMMIT,
        SHELL_WRITE,
        DIRECT_VERIFY,
        GIT_STASH,
        GIT_ADD_ALL,
        GIT_PUSH,
        GIT_WORKTREE_REMOVE,
        GIT_BRANCH_DELETE,
    ),
    HANDBACK_GUARD: (
        PLAN_OR_VERIFY_MISSING,
        FRICTION_LOG_MISSING,
        STRUCTURE_SECTION_MISSING,
        STRUCTURE_SECTION_EMPTY,
        STRUCTURE_SECTION_NO_MARK,
        STRUCTURE_SECTION_OTHER,
    ),
    ASK_GUARD: (LOOPABLE_ASK,),
    REF_GUARD: (MOVE_REF,),
    WORK_REPO_GUARD: (WORK_REPO_MAIN_TREE,),
}


def denial_rows(root: str) -> list[dict]:
    """共有の git dir の hook の拒否の記録の行（JSON の辞書）。読めない行・ファイルは飛ばし、読めなければ空。"""
    try:
        d = os.path.join(gitinfo.git_common_dir(root), ledger.DENIALS_DIR_NAME)
        names = sorted(n for n in os.listdir(d) if n.endswith(".jsonl"))
    except (gitinfo.GitCommandError, OSError):
        return []
    rows: list[dict] = []
    for name in names:
        try:
            with open(os.path.join(d, name), encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
        except OSError:
            continue
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    return rows


def rule_lines(rows: list[dict], start: datetime, end: datetime) -> list[str]:
    """`RULES` の全行の `RULE\\t<hook>\\t<rule>\\t<拒否の件数>\\t<log-only の件数>`（`at` が `[start, end)` の行を数える。0件も出す）。"""
    denied: dict[tuple[str, str], int] = {}
    logged: dict[tuple[str, str], int] = {}
    for row in rows:
        at = beads.parse_time(row.get("at"))
        if at is None or not start <= at < end:
            continue
        key = (str(row.get("hook")), str(row.get("rule")))
        counts = logged if row.get(ledger.DENIAL_MODE_KEY) == ledger.DENIAL_LOG_ONLY else denied
        counts[key] = counts.get(key, 0) + 1
    return [
        f"RULE\t{hook}\t{rule}\t{denied.get((hook, rule), 0)}\t{logged.get((hook, rule), 0)}"
        for hook, rules in RULES.items()
        for rule in rules
    ]
