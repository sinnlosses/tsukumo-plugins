"""自己テストが使う、タスク本文の組み立て。

正しい本文はここで組み、`## やること` や `### 名指すファイル` を自己テストに直書きしない。
壊れた本文を作るテストは、ここで組んだ本文を変形して作る。
"""

from __future__ import annotations

from collections.abc import Sequence

import taskfile


def task_body(
    steps: Sequence[tuple[str, str]] = (),
    files: Sequence[str] = (),
    work_repo: str | None = None,
    *,
    purpose: str = "x",
    acceptance: str = "x",
    caution: str = "",
    question: str = "なし",
    unlock: str = "",
    intervention: str = "",
) -> str:
    """7つの見出しを正典の順に並べた本文。`steps` は（フェーズの見出し, 本文）の並びで、`### 1.` から番号を振る。

    `steps`・`files` が空なら空の `## やること`（`--hold` 用。`work_repo` があれば `### 作業先` だけで、ドラフト用）になる。`unlock` に中身があれば後ろに `## 解除の条件` を、
    `intervention` に中身があればその後ろに `## 介入` を足す。
    """
    plan = [f"### {n}. {title}\n" + (f"{text}\n" if text else "") for n, (title, text) in enumerate(steps, 1)]
    if work_repo is not None:
        plan.append(f"{taskfile.PLAN_WORK_REPO_HEADING}\n- `{work_repo}`\n")
    if files:
        listed = "".join(f"- `{path}`\n" for path in files)
        plan.append(f"{taskfile.PLAN_FILES_HEADING}\n{listed}")
    contents = {
        taskfile.PURPOSE_HEADING: f"{purpose}\n",
        taskfile.QUESTION_HEADING: f"{question}\n",
        taskfile.PLAN_HEADING: "\n".join(plan),
        taskfile.ACCEPTANCE_HEADING: f"{acceptance}\n",
        taskfile.CAUTION_HEADING: f"{caution}\n" if caution else "",
    }
    body = "\n".join(f"{heading}\n{contents.get(heading, '')}" for heading in taskfile.SECTION_HEADINGS)
    return (
        body
        + (f"\n{taskfile.UNLOCK_HEADING}\n{unlock}\n" if unlock else "")
        + (f"\n{taskfile.INTERVENTION_HEADING}\n{intervention}\n" if intervention else "")
    )


UNLOCK = "- 利用者が方針 A か B かを決めたら todo に戻す"


INTERVENTION = (
    "- 狙う兆候: 検証の打ち直し\n"
    "- 基準線: 直近28日で12回\n"
    "- 出し先の種類: hook\n"
    "- 判定の期日: マージから14日\n"
    "- やめる条件: 打ち直しが減らなければ外す\n"
    "- 規則のキー: GIT_COMMIT"
)
