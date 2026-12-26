"""`tw added-line-hook`: サブエージェントの `Edit`・`Write` の `PostToolUse` の入力（stdin の JSON）を読み、足した行のうち
コメントの行と、言い切りの語（`CLAIM_WORDS`）を含むコメントか `.md` の行、およびこの編集でコードから消えた識別子を
指すコメント・`.md` の行を `additionalContext` で知らせる。

拒否も停止もしない。同じ行（ファイルの絶対パスと、前後の空白を除いた字。消えた名前の指す行は名前も）は
`agent_id` ごとに1回だけ出す。
知らせることが無い・入力やファイルが読めない・印を残せないときは何も出さない。終了コードはいつも0。
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
from typing import IO, NamedTuple

import agent_scope
import comment_lines
import gitcmd
import gitinfo
import handback_guard
import ledger

EDIT_TOOLS = ("Edit", "Write")
CLAIM_WORDS = ("だけ", "すべて", "全部", "必ず", "常に", "どれも", "以外")
MAX_LINES = 20
MAX_LINE_CHARS = 160
PROSE_EXT = ".md"
RECORD_DIRS = ("/docs/history/", "/docs/research/")

IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:-[A-Za-z0-9_]+)*")
MIN_NAME_CHARS = 5
GONE_MAX_LINES = 5
GONE_HEADER = "この編集でコードから消えた名前を指す行（path:行 と名前）:"
GONE_PATHSPECS = (":(top)", ":(top,exclude)docs/history", ":(top,exclude)docs/research", ":(top,exclude)*.json")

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


class Pointer(NamedTuple):
    path: str
    number: int
    text: str
    name: str


def _names_in(line: str) -> set[str]:
    """`line` の識別子のうち、5字以上で、小文字の直後の大文字か `_`・`-` を含むもの（ありふれた1語を除く）。"""
    return {
        name for name in IDENT.findall(line)
        if len(name) >= MIN_NAME_CHARS and ("_" in name or "-" in name or re.search("[a-z][A-Z]", name))
    }


def gone_names(tool_response: dict, lines: list[str], ext: str) -> set[str]:
    """この編集で、消したコードの行にあって足したコードの行に無い識別子。`lines` は編集後のファイル。

    ほかの行に残っているかは見ない（`pointers` が見る）。
    """
    if ext not in comment_lines.LINE_MARKS or tool_response.get("type") == "create":
        return set()
    removed: set[str] = set()
    for hunk in tool_response["structuredPatch"]:
        # 消した行がコメントかは、ファイルの頭から組んだ編集前の行で決める（複数行コメントは差分の外で始まる）。
        old = lines[:max(hunk["newStart"] - 1, 0)]
        dropped = []
        for raw in hunk["lines"]:
            if not raw.startswith(("+", "\\")):
                old.append(raw[1:])
                if raw.startswith("-"):
                    dropped.append(len(old))
        comments = comment_lines.comment_line_numbers(old, ext)
        for number in dropped:
            if number not in comments:
                removed |= _names_in(old[number - 1])
    comments = comment_lines.comment_line_numbers(lines, ext)
    for number in added_numbers(tool_response, lines) - comments:
        removed -= _names_in(lines[number - 1])
    return removed


def pointers(repo_root: str, names: set[str], edited: str, added: set[int]) -> list[Pointer]:
    """`repo_root` の中で `names` を指すコメント・`.md` の行。コードの行にも残る名前は丸ごと除く。

    `edited`（絶対パス）の `added` の行は含めない（足した行の知らせが出す）。git が失敗したら例外。
    """
    patterns = [arg for name in sorted(names) for arg in ("-e", name)]
    r = gitcmd.run(
        ["grep", "--untracked", "-z", "-n", "-I", "-F", "-w", "--full-name", *patterns, "--", *GONE_PATHSPECS],
        cwd=repo_root, errors="replace",
    )
    if r.returncode == 1:
        return []
    if r.returncode != 0:
        raise gitcmd.GitCommandError(f"git grep が失敗（{r.returncode}）: {r.stderr.strip()}")
    numbers: dict[str, list[int]] = {}
    for record in r.stdout.split("\n"):
        if record:
            rel, number, _ = record.split("\0", 2)
            numbers.setdefault(rel, []).append(int(number))
    words = {name: re.compile(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])") for name in names}
    found: list[Pointer] = []
    in_code: set[str] = set()
    for rel, hit_numbers in numbers.items():
        path = os.path.join(repo_root, rel)
        with open(path, "rb") as f:
            lines = f.read().decode("utf-8", errors="replace").split("\n")
        ext = os.path.splitext(rel)[1]
        comments = comment_lines.comment_line_numbers(lines, ext)
        for number in hit_numbers:
            text = lines[number - 1].strip()
            matched = [name for name, word in words.items() if word.search(text)]
            if ext != PROSE_EXT and number not in comments:
                in_code.update(matched)
            elif path != edited or number not in added:
                found.extend(Pointer(path, number, text, name) for name in matched)
    return [pointer for pointer in found if pointer.name not in in_code]


def gone_notice(found: list[Pointer]) -> str:
    """指す行の少ない名前から並べ、同じ行は1回だけ出す。"""
    counts: dict[str, int] = {}
    for pointer in found:
        counts[pointer.name] = counts.get(pointer.name, 0) + 1
    rows: dict[tuple[str, int], str] = {}
    for p in sorted(found, key=lambda p: (counts[p.name], p.name, p.path, p.number)):
        rows.setdefault((p.path, p.number), f"{p.path}:{p.number}\t{p.name}")
    out = [GONE_HEADER, *list(rows.values())[:GONE_MAX_LINES]]
    if len(rows) > GONE_MAX_LINES:
        out.append(f"ほか {len(rows) - GONE_MAX_LINES} 行")
    return "\n".join(out)


def _unshown(path: str, found: list[Hit], agent_id: str, cwd: str) -> list[Hit]:
    """`found` のうち、この `agent_id` にまだ出していない行。同じ字の行は最初の1つだけ残す。"""
    by_key: dict[str, Hit] = {}
    for hit in found:
        by_key.setdefault(hashlib.sha1(f"{path}\0{hit.text}".encode("utf-8")).hexdigest(), hit)
    unshown = ledger.take_unshown_lines(agent_id, list(by_key), cwd=cwd)
    return [hit for key, hit in by_key.items() if key in unshown]


def _unshown_pointers(found: list[Pointer], agent_id: str, cwd: str) -> list[Pointer]:
    """`found` のうち、この `agent_id` にまだ出していないもの。同じ名前を指す同じ字の行は最初の1つだけ残す。"""
    by_key: dict[str, Pointer] = {}
    for p in found:
        by_key.setdefault(hashlib.sha1(f"gone\0{p.name}\0{p.path}\0{p.text}".encode("utf-8")).hexdigest(), p)
    unshown = ledger.take_unshown_lines(agent_id, list(by_key), cwd=cwd)
    return [p for key, p in by_key.items() if key in unshown]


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
    added = added_numbers(payload["tool_response"], lines)
    found = hits(str(target), lines, added)
    names = gone_names(payload["tool_response"], lines, target.suffix)
    if not (found or names) or not ledger.open_claims(cwd=cwd) or handback_guard.writes_outside_work(payload, cwd):
        return None

    def shown(path: str) -> str:
        p = pathlib.Path(path)
        return str(p.relative_to(root) if p.is_relative_to(root) else p)

    pointed = pointers(gitinfo.git_toplevel(str(target.parent)), names, str(target), added) if names else []
    out = []
    unshown = _unshown(str(target), found, agent_id, cwd) if found else []
    if unshown:
        out.append(notice(shown(str(target)), unshown))
    unshown_pointers = _unshown_pointers(pointed, agent_id, cwd) if pointed else []
    if unshown_pointers:
        out.append(gone_notice([pointer._replace(path=shown(pointer.path)) for pointer in unshown_pointers]))
    return "\n".join(out) or None


def run(stdin: IO[str], stdout: IO[str], agent_scoped: bool = False) -> None:
    try:
        context = _context(json.loads(stdin.read()), agent_scoped)
        if context is not None:
            output = {"hookEventName": "PostToolUse", "additionalContext": context}
            stdout.write(json.dumps({"hookSpecificOutput": output}, ensure_ascii=False) + "\n")
    except Exception:
        return
