"""共有の `.git` の中（か `TW_STATE_DIR`）に置く台帳の流れの記録（`flow/`）、`tw sync` の錠、作業ツリーごとの着手の一覧。

台帳はクローンに1つ（`git rev-parse --path-format=absolute --git-common-dir` の下）で、コミットしないので主ブランチを動かさない。
git の情報は `gitinfo.py`、作業ツリーごとの記録の保存先は `stamps.py`。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import sys
from collections.abc import Iterator
from datetime import datetime, timezone

import gitinfo
import stamps

LEDGER_DIR_NAME = "task-workflow"
STATE_DIR_ENV = "TW_STATE_DIR"
AGENT_WRITERS_DIR_NAME = "task-agent-writers"
AGENT_TASKS_DIR_NAME = "task-agent-tasks"
AGENT_DENIED_DIR_NAME = "task-agent-denied"
AGENT_SHOWN_DIR_NAME = "task-agent-shown-lines"


def ledger_root(cwd: str | None = None) -> str:
    """流れの記録（`flow/`）を置く台帳の保存先。`TW_STATE_DIR` があればその下の台帳（`_state_ledger_root`）、
    無ければ共有の git dir の `task-workflow/`。"""
    state = _state_ledger_root(cwd)
    return state if state is not None else os.path.join(gitinfo.git_common_dir(cwd), LEDGER_DIR_NAME)


def _state_ledger_root(cwd: str | None) -> str | None:
    """`$TW_STATE_DIR/<本体の作業ツリーの名前>-<共有の git dir の realpath の sha1 の先頭12桁>`
    （環境変数は全リポジトリに掛かるのでクローンごとに分ける）。`TW_STATE_DIR` が無ければ `None`。"""
    state = os.environ.get(STATE_DIR_ENV)
    if not state:
        return None
    real = os.path.realpath(gitinfo.git_common_dir(cwd))
    digest = hashlib.sha1(real.encode("utf-8")).hexdigest()[:12]
    name = os.path.basename(os.path.dirname(real))
    return os.path.join(os.path.abspath(os.path.expanduser(state)), f"{name}-{digest}")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --- flow（着手・検証・マージ・完了の出来事。月ごとの JSONL）-------------

FLOW_DIR_NAME = "flow"


def flow_dir(root: str) -> str:
    return os.path.join(root, FLOW_DIR_NAME)


def record_event(
    cwd: str | None, event: str, task_id: str, difficulty: str, **fields: str | int | bool | dict[str, str]
) -> None:
    """1出来事を `flow/<YYYY-MM>.jsonl` に1行足す。会話・コマンド・パスは入れない。

    失敗しても例外を外へ出さない（呼ぶサブコマンドの出力と終了コードを変えない）。標準エラーに1行だけ出す。
    """
    try:
        at = now_iso()
        row = {"t": at, "event": event, "task": task_id, "difficulty": difficulty, **fields}
        d = flow_dir(ledger_root(cwd))
        os.makedirs(d, exist_ok=True)
        line = json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
        with open(os.path.join(d, f"{at[:7]}.jsonl"), "a", encoding="utf-8") as f:
            f.write(line)
    except (OSError, gitinfo.GitCommandError) as e:
        print(f"flow: 記録を書けなかった（{type(e).__name__}）", file=sys.stderr)


# --- hook の拒否の記録（共有の git dir の `hook-denials/<年-月>.jsonl`。tsukumo の記録と同じ形）-------

DENIALS_DIR_NAME = "hook-denials"
DENIAL_RECORD_ENV = "TSUKUMO_HOOK_DENIAL_RECORD"
# 拒まれた委譲先の `agent_id`（トランスクリプト `agent-<agent_id>.jsonl` の名前と同じ）。委譲先の行にだけ置く。
DENIAL_AGENT_KEY = "agent"
DENIAL_MODE_KEY = "mode"
DENIAL_LOG_ONLY = "log-only"


def record_denial(
    cwd: str | None, hook: str, rule: str, actor: str, agent: str | None = None, mode: str | None = None
) -> None:
    """関門の拒否を1行足す（`at`・`hook`・`rule`・`actor`、渡せば `agent`・`mode`）。コマンド・パス・会話は入れない。

    失敗しても例外を外へ出さず、何も出さない（関門の出力と終了コードを変えない）。
    """
    if os.environ.get(DENIAL_RECORD_ENV) == "off":
        return
    try:
        at = now_iso()
        d = os.path.join(gitinfo.git_common_dir(cwd), DENIALS_DIR_NAME)
        os.makedirs(d, exist_ok=True)
        row = {"at": at, "hook": hook, "rule": rule, "actor": actor}
        if agent:
            row[DENIAL_AGENT_KEY] = agent
        if mode:
            row[DENIAL_MODE_KEY] = mode
        line = json.dumps(row, ensure_ascii=False) + "\n"
        with open(os.path.join(d, f"{at[:7]}.jsonl"), "a", encoding="utf-8") as f:
            f.write(line)
    except (OSError, gitinfo.GitCommandError):
        return


# --- sync の錠（台帳に1つ。作業ツリーをまたいで `tw sync` を1本にする）------------

SYNC_LOCK_NAME = "sync.lock"


class SyncBusy(RuntimeError):
    """別の `tw sync` が錠を持っている。文面は `BUSY` の行の持ち主の情報（古い錠なら、その旨を添える）。"""


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


@contextlib.contextmanager
def sync_lock(cwd: str | None = None) -> Iterator[None]:
    """`tw sync` の錠（台帳の `sync.lock`。作成に失敗した側が負け）。待たずに `SyncBusy` を上げる。
    持ち主のプロセスが消えた古い錠は壊さず、`SyncBusy` の文面に添えて人に委譲する。"""
    root = ledger_root(cwd)
    os.makedirs(root, exist_ok=True)
    path = os.path.join(root, SYNC_LOCK_NAME)
    owner = f"{os.getpid()}\t{gitinfo.git_toplevel(cwd)}\t{now_iso()}"
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        try:
            with open(path, encoding="utf-8") as f:
                held = f.read().strip()
        except OSError:
            held = "(読めない)"
        pid_text = held.split("\t", 1)[0]
        stale = pid_text.isdigit() and not _pid_alive(int(pid_text))
        note = f"\t古い錠（持ち主のプロセスが無い。確かめて {path} を消す）" if stale else ""
        raise SyncBusy(f"{held}{note}") from None
    try:
        os.write(fd, owner.encode())
        os.close(fd)
        yield
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(path)


# --- open-claim（`claim` から `done` までの作業ツリー固有の記録）------------


def mark_open_claim(task_id: str, cwd: str | None = None) -> None:
    """**作業ツリーごと**に置く（共有の台帳に置くと、別の作業ツリーのコミットまで拒む）。"""
    d = os.path.join(stamps.worktree_state_dir(cwd), stamps.OPEN_CLAIMS_DIR_NAME)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, task_id), "w", encoding="utf-8"):
        pass


def clear_open_claim(task_id: str, cwd: str | None = None) -> None:
    """記録が1つも残らなければ、サブエージェントごとの印（`AGENT_*_DIR_NAME`）も消す。"""
    path = os.path.join(stamps.worktree_state_dir(cwd), stamps.OPEN_CLAIMS_DIR_NAME, task_id)
    if os.path.exists(path):
        os.remove(path)
    if not open_claims(cwd):
        for name in (AGENT_WRITERS_DIR_NAME, AGENT_TASKS_DIR_NAME, AGENT_DENIED_DIR_NAME, AGENT_SHOWN_DIR_NAME):
            shutil.rmtree(os.path.join(stamps.worktree_state_dir(cwd), name), ignore_errors=True)


def open_claims(cwd: str | None = None) -> list[str]:
    d = os.path.join(stamps.worktree_state_read_dir(cwd), stamps.OPEN_CLAIMS_DIR_NAME)
    if not os.path.isdir(d):
        return []
    return sorted(os.listdir(d))


# --- agent-writers（作業ツリーを書き換える道具を使ったサブエージェントの印）------------


def mark_agent_writer(agent_id: str, cwd: str | None = None) -> None:
    """`agent_id` はファイル名に使える文字だけのもの（`agent_scope.agent_id`）を渡す。"""
    d = os.path.join(stamps.worktree_state_dir(cwd), AGENT_WRITERS_DIR_NAME)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, agent_id), "w", encoding="utf-8"):
        pass


def record_agent_task(agent_id: str, session_id: str, cwd: str | None = None) -> bool:
    """着手の記録がちょうど1件の作業ツリーで、サブエージェントの最初の呼び出しに `agent` の出来事を台帳へ1回だけ残す。

    `agent_id`・`session_id` はファイル名に使える文字だけのものを渡す。残したら `True`。
    """
    claims = open_claims(cwd)
    if len(claims) != 1:
        return False
    d = os.path.join(stamps.worktree_state_dir(cwd), AGENT_TASKS_DIR_NAME)
    mark = os.path.join(d, agent_id)
    if os.path.exists(mark):
        return False
    os.makedirs(d, exist_ok=True)
    with open(mark, "w", encoding="utf-8"):
        pass
    record_event(cwd, "agent", claims[0], "", agent=agent_id, session=session_id)
    return True


def is_agent_writer(agent_id: str, cwd: str | None = None) -> bool:
    return os.path.isfile(os.path.join(stamps.worktree_state_read_dir(cwd), AGENT_WRITERS_DIR_NAME, agent_id))


def mark_handback_denied(agent_id: str, cwd: str | None = None) -> None:
    """返却を拒否した印。`agent_id` の条件は `mark_agent_writer` と同じ。"""
    d = os.path.join(stamps.worktree_state_dir(cwd), AGENT_DENIED_DIR_NAME)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, agent_id), "w", encoding="utf-8"):
        pass


def is_handback_denied(agent_id: str, cwd: str | None = None) -> bool:
    return os.path.isfile(os.path.join(stamps.worktree_state_read_dir(cwd), AGENT_DENIED_DIR_NAME, agent_id))


def take_unshown_lines(agent_id: str, keys: list[str], cwd: str | None = None) -> set[str]:
    """`keys`（空白を含まない鍵）のうち、この `agent_id` にまだ出していないものを、出した印を残してから返す。

    印を残せなければ例外を上げる。`agent_id` の条件は `mark_agent_writer` と同じ。
    """
    d = os.path.join(stamps.worktree_state_dir(cwd), AGENT_SHOWN_DIR_NAME)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, agent_id), "a+", encoding="utf-8") as f:
        f.seek(0)
        unshown = set(keys) - set(f.read().split())
        f.writelines(f"{key}\n" for key in sorted(unshown))
    return unshown
