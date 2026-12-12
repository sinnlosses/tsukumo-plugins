"""並行のレーン（タスク1件に作業ツリー1つ・枝1つ）の登録簿。台帳の根の `lanes/<タスクID>.json` に1件1ファイル。

作業ツリーを作る・消す側は `tw_claim`。ここは記録の読み書きだけ（`gitinfo`・`ledger` にだけ依存する）。
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass

import ledger

LANES_DIR_NAME = "lanes"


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


def lanes_of_origin(origin_worktree: str, cwd: str | None = None) -> list[Lane]:
    """`origin_worktree` を起点にするレーン（タスクIDの順）。"""
    d = _dir(cwd)
    if not os.path.isdir(d):
        return []
    found = [read_lane(name[: -len(".json")], cwd) for name in sorted(os.listdir(d)) if name.endswith(".json")]
    real = os.path.realpath(origin_worktree)
    return [l for l in found if l is not None and os.path.realpath(l.origin) == real]


def delete_lane(task_id: str, cwd: str | None = None) -> None:
    try:
        os.remove(_path(task_id, cwd))
    except FileNotFoundError:
        pass
