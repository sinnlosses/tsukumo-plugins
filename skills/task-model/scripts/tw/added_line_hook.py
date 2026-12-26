"""`tw added-line-hook`: サブエージェントの `Edit`・`Write` の `PostToolUse` の入力（stdin の JSON）を読み、足した行のうち
コメントの行と、言い切りの語（`CLAIM_WORDS`）を含むコメントか `.md` の行を `additionalContext` で知らせる。

拒否も停止もしない。同じ行（ファイルの絶対パスと、前後の空白を除いた字）は `agent_id` ごとに1回だけ出す。
知らせることが無い・入力やファイルが読めない・印を残せないときは何も出さない。終了コードはいつも0。
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
from typing import IO, NamedTuple

import agent_scope
import comment_lines
import handback_guard
import ledger

EDIT_TOOLS = ("Edit", "Write")
CLAIM_WORDS = ("だけ", "すべて", "全部", "必ず", "常に", "どれも", "以外")
MAX_LINES = 20
MAX_LINE_CHARS = 160
PROSE_EXT = ".md"
RECORD_DIRS = ("/docs/history/", "/docs/research/")

COMMENT_QUESTION = "このコメントを消したとき、コードだけを見て直した人が壊す・誤って使う場面を、具体的に1つ挙げられるか。"
COMMENT_NOTE = f"comment-audit の判定の1問は『{COMMENT_QUESTION}』。挙げられないコメントは消す対象。"
CLAIM_MARK = "（言い切り）"
CLAIM_NOTE = f"{CLAIM_MARK}の行は、その語が及ぶ範囲を実物（コードか実行）で確かめた分だけが裏づけになる。"


class Hit(NamedTuple):
    number: int
    text: str
    is_comment: bool
    is_claim: bool


def added_numbers(tool_response: dict, lines: list[str]) -> set[int]:
    """`lines`（編集後のファイル）のうち、この編集で足した行の番号（1始まり）。

    差分の字と `lines` の同じ番号の行が違えば数えない（同じ編集で走る整形の hook が行をずらした場合）。
    """
    if tool_response.get("type") == "create":
        return set(range(1, len(lines) + 1))
    found: set[int] = set()
    for hunk in tool_response["structuredPatch"]:
        number = hunk["newStart"]
        for raw in hunk["lines"]:
            if raw.startswith(("-", "\\")):
                continue
            if raw.startswith("+") and number <= len(lines) and lines[number - 1].strip() == raw[1:].strip():
                found.add(number)
            number += 1
    return found


def hits(path: str, lines: list[str], added: set[int]) -> list[Hit]:
    """`added` のうち知らせる行。`path` は絶対パス。"""
    if any(record_dir in path for record_dir in RECORD_DIRS):
        return []
    ext = os.path.splitext(path)[1]
    comments = comment_lines.comment_line_numbers(lines, ext)
    found = []
    for number in sorted(added):
        text = lines[number - 1].strip()
        is_comment = number in comments
        is_claim = (is_comment or ext == PROSE_EXT) and any(word in text for word in CLAIM_WORDS)
        if (is_comment or is_claim) and any(c.isalnum() for c in text):
            found.append(Hit(number, text, is_comment, is_claim))
    return found


def notice(shown_path: str, found: list[Hit]) -> str:
    shown = found[:MAX_LINES]
    out = [f"{shown_path} で足した行のうち、コメントの行か、言い切りの語を含む行:"]
    for hit in shown:
        text = hit.text if len(hit.text) <= MAX_LINE_CHARS else f"{hit.text[:MAX_LINE_CHARS]}…"
        out.append(f"{hit.number}\t{CLAIM_MARK if hit.is_claim else ''}{text}")
    if len(found) > MAX_LINES:
        out.append(f"ほか {len(found) - MAX_LINES} 行")
    if any(hit.is_comment for hit in shown):
        out.append(COMMENT_NOTE)
    if any(hit.is_claim for hit in shown):
        out.append(CLAIM_NOTE)
    return "\n".join(out)


def _unshown(path: str, found: list[Hit], agent_id: str, cwd: str) -> list[Hit]:
    """`found` のうち、この `agent_id` にまだ出していない行。同じ字の行は最初の1つだけ残す。"""
    by_key: dict[str, Hit] = {}
    for hit in found:
        by_key.setdefault(hashlib.sha1(f"{path}\0{hit.text}".encode("utf-8")).hexdigest(), hit)
    unshown = ledger.take_unshown_lines(agent_id, list(by_key), cwd=cwd)
    return [hit for key, hit in by_key.items() if key in unshown]


def _context(payload: dict, agent_scoped: bool) -> str | None:
    if payload.get("hook_event_name") != "PostToolUse" or payload.get("tool_name") not in EDIT_TOOLS:
        return None
    agent_id = agent_scope.agent_id(payload)
    if not agent_scope.applies(payload, agent_scoped) or agent_id is None:
        return None
    cwd = payload["cwd"]
    root = pathlib.Path(cwd).resolve()
    target = (root / payload["tool_input"]["file_path"]).resolve()
    lines = target.read_text(encoding="utf-8").split("\n")
    found = hits(str(target), lines, added_numbers(payload["tool_response"], lines))
    if not found or not ledger.open_claims(cwd=cwd) or handback_guard.writes_outside_work(payload, cwd):
        return None
    unshown = _unshown(str(target), found, agent_id, cwd)
    if not unshown:
        return None
    return notice(str(target.relative_to(root) if target.is_relative_to(root) else target), unshown)


def run(stdin: IO[str], stdout: IO[str], agent_scoped: bool = False) -> None:
    try:
        context = _context(json.loads(stdin.read()), agent_scoped)
        if context is not None:
            output = {"hookEventName": "PostToolUse", "additionalContext": context}
            stdout.write(json.dumps({"hookSpecificOutput": output}, ensure_ascii=False) + "\n")
    except Exception:
        return
