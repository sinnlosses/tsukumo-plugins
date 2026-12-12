"""並行のレーン（タスク1件に作業ツリー1つ・枝1つ）の登録簿。台帳の根の `lanes/<タスクID>.json` に1件1ファイル。"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import asdict, dataclass

import ledger

LANES_DIR_NAME = "lanes"
RESERVATIONS_DIR_NAME = "reservations"
RUNS_DIR_NAME = "runs"
DELEGATED_DIR_NAME = "delegated"
RESERVATION_TTL_ENV = "TW_LANE_RESERVATION_TTL"
RESERVATION_TTL_DEFAULT = 600.0


@dataclass(frozen=True)
class Lane:
    task_id: str
    worktree: str  # レーンの作業ツリーのパス
    origin: str  # 起点の作業ツリーのパス
    branch: str


def _dir(cwd: str | None) -> str:
    return os.path.join(ledger.ledger_root(cwd), LANES_DIR_NAME)


def _path(task_id: str, cwd: str | None) -> str:
    return os.path.join(_dir(cwd), f"{task_id}.json")


def write_lane(task_id: str, lane_worktree: str, origin_worktree: str, branch: str, cwd: str | None = None) -> None:
    os.makedirs(_dir(cwd), exist_ok=True)
    lane = Lane(task_id, lane_worktree, origin_worktree, branch)
    with open(_path(task_id, cwd), "w", encoding="utf-8") as f:
        json.dump(asdict(lane), f, ensure_ascii=False)


def read_lane(task_id: str, cwd: str | None = None) -> Lane | None:
    try:
        with open(_path(task_id, cwd), encoding="utf-8") as f:
            raw = json.load(f)
        return Lane(str(raw["task_id"]), str(raw["worktree"]), str(raw["origin"]), str(raw["branch"]))
    except (OSError, ValueError, KeyError):
        return None


def redirect_target(task_id: str, toplevel: str) -> str:
    """起点の作業ツリー（起点が消えていれば無関係の作業ツリーも）から打たれたレーンのタスクの対象を、レーンの作業ツリーへ差し替える。
    登録簿が読めない・レーンの作業ツリーが無い・レーンの中や無関係の作業ツリーからのときは `toplevel` のまま。"""
    try:
        lane = read_lane(task_id, toplevel)
    except Exception:
        return toplevel
    if lane is None or not os.path.isdir(lane.worktree):
        return toplevel
    if not os.path.isdir(lane.origin) or os.path.realpath(lane.origin) == os.path.realpath(toplevel):
        return lane.worktree
    return toplevel


def all_lanes(cwd: str | None = None) -> list[Lane]:
    """登録簿の全レーン（タスクIDの順）。"""
    d = _dir(cwd)
    if not os.path.isdir(d):
        return []
    found = [read_lane(name[: -len(".json")], cwd) for name in sorted(os.listdir(d)) if name.endswith(".json")]
    return [l for l in found if l is not None]


def lanes_of_origin(origin_worktree: str, cwd: str | None = None) -> list[Lane]:
    """`origin_worktree` を起点にするレーン（タスクIDの順）。"""
    real = os.path.realpath(origin_worktree)
    return [l for l in all_lanes(cwd) if os.path.realpath(l.origin) == real]


def delete_lane(task_id: str, cwd: str | None = None) -> None:
    for path in (_path(task_id, cwd), *_bound_files(task_id, cwd)):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass


def sub_dir(name: str, cwd: str | None) -> str:
    return os.path.join(_dir(cwd), name)


def read_json(path: str) -> dict | None:
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None


def write_json(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def _bound_files(task_id: str, cwd: str | None) -> list[str]:
    """タスクの予約と、そのタスクへ向く実行の結び付けのファイル。"""
    found: list[str] = []
    for name in (RESERVATIONS_DIR_NAME, RUNS_DIR_NAME):
        d = sub_dir(name, cwd)
        if not os.path.isdir(d):
            continue
        for entry in sorted(os.listdir(d)):
            if entry.endswith(".json") and (read_json(os.path.join(d, entry)) or {}).get("task_id") == task_id:
                found.append(os.path.join(d, entry))
    return found


def reservation_ttl() -> float:
    try:
        return float(os.environ[RESERVATION_TTL_ENV])
    except (KeyError, ValueError):
        return RESERVATION_TTL_DEFAULT


def _reservation_path(origin_worktree: str, cwd: str | None) -> str:
    key = hashlib.sha1(os.path.realpath(origin_worktree).encode("utf-8")).hexdigest()[:16]
    return os.path.join(sub_dir(RESERVATIONS_DIR_NAME, cwd), f"{key}.json")


def write_reservation(task_id: str, origin_worktree: str, cwd: str | None = None, now: float | None = None) -> None:
    """起点の作業ツリーごとに高々1件。"""
    write_json(_reservation_path(origin_worktree, cwd),
               {"task_id": task_id, "origin": origin_worktree, "created": time.time() if now is None else now})


def read_reservation(origin_worktree: str, cwd: str | None = None, now: float | None = None) -> str | None:
    """有効な予約のタスクID。期限切れ・先のレーンが無い予約は削除して `None`。"""
    path = _reservation_path(origin_worktree, cwd)
    raw = read_json(path)
    if raw is None:
        return None
    task_id = str(raw.get("task_id", ""))
    created = raw.get("created")
    current = time.time() if now is None else now
    if not isinstance(created, (int, float)) or current - created > reservation_ttl() or read_lane(task_id, cwd) is None:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        return None
    return task_id


def consume_reservation(origin_worktree: str, cwd: str | None = None, now: float | None = None) -> str | None:
    """有効な予約を1回だけ消費して、そのタスクIDを返す。`os.rename` に成功した側だけが得る。"""
    if read_reservation(origin_worktree, cwd, now) is None:
        return None
    path = _reservation_path(origin_worktree, cwd)
    taken = f"{path}.consumed.{os.getpid()}"
    try:
        os.rename(path, taken)
    except OSError:
        return None
    raw = read_json(taken)
    try:
        os.remove(taken)
    except OSError:
        pass
    return str(raw["task_id"]) if raw and raw.get("task_id") else None


@dataclass(frozen=True)
class Delegated:
    """`tw lane-hook` が代行で作成した作業ツリー（レーンに結び付かない実行の agent の隔離）。"""

    name: str
    worktree: str
    branch: str
    origin: str
    base: str  # 作成時のコミット


def write_delegated(rec: Delegated, cwd: str | None = None) -> None:
    write_json(os.path.join(sub_dir(DELEGATED_DIR_NAME, cwd), f"{rec.name}.json"), asdict(rec))


def delegated_of_worktree(worktree: str, cwd: str | None = None) -> Delegated | None:
    d = sub_dir(DELEGATED_DIR_NAME, cwd)
    if not os.path.isdir(d):
        return None
    real = os.path.realpath(worktree)
    for entry in sorted(os.listdir(d)):
        raw = read_json(os.path.join(d, entry)) if entry.endswith(".json") else None
        if raw and all(isinstance(raw.get(k), str) for k in ("name", "worktree", "branch", "origin", "base")):
            if os.path.realpath(raw["worktree"]) == real:
                return Delegated(raw["name"], raw["worktree"], raw["branch"], raw["origin"], raw["base"])
    return None


def delete_delegated(name: str, cwd: str | None = None) -> None:
    try:
        os.remove(os.path.join(sub_dir(DELEGATED_DIR_NAME, cwd), f"{name}.json"))
    except FileNotFoundError:
        pass


def _run_path(run_id: str, cwd: str | None) -> str:
    return os.path.join(sub_dir(RUNS_DIR_NAME, cwd), f"{run_id}.json")


def bind_run(run_id: str, task_id: str, cwd: str | None = None) -> None:
    write_json(_run_path(run_id, cwd), {"run_id": run_id, "task_id": task_id})


def lane_of_run(run_id: str, cwd: str | None = None) -> Lane | None:
    raw = read_json(_run_path(run_id, cwd))
    return read_lane(str(raw["task_id"]), cwd) if raw and raw.get("task_id") else None
