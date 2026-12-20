"""`tw lap-hook`: Claude Code の hook の入力（stdin の JSON）から、オーケストレーターのフェーズの頭の `lap` を台帳に書く。

- `SubagentStart` で、`agent_type` の最後の `:` より後ろが `IMPLEMENTER_TYPES` のもの → フェーズ `delegate` の `start`
- `SubagentStart` で、`agent_type` の最後の `:` より後ろが `retrospector` のもの → フェーズ `retro` の `start`（ワークフロースクリプトの振り返りの agent）
- `SubagentStop` で、`agent_type` の最後の `:` より後ろが `acceptor` のもの → フェーズ `review` の `end`（開いているときだけ）
- `SubagentStop` で、`agent_type` の最後の `:` より後ろが `retrospector` のもの → フェーズ `retro` の `end`（開いているときだけ）

- `SubagentStop` で、入力の `agent_id` に `handback-guard` が残した書いた印があり、`agent_transcript_path` の歩数（`usage` を持つ
  assistant メッセージの id の種類数）が `LONG_DELEGATION_STEPS` を超えるもの → 件数の出来事 `long-delegation`（`steps`・`agent`）。
  上の `lap` を書くかとは別に判定する。matcher なしの `SubagentStop` で呼ばれ、agent の種類は問わない

書くのは入力の `cwd` の作業ツリーの着手の記録がちょうど1件で、そのフェーズが開いていないときだけ。`delegate` は `accept` が
開いているあいだは書かず、`retro` は `accept` の最後の端が `end` のときだけ書く。
ワークフローの run で `tw flow-result --transcript-dir` が `flow_stage` を書いた着手では、集計はここで書く `delegate`・`review`・`retro` の `lap` を読まない。

stdout には何も出さない（`SubagentStart` の stdout は委譲先の文脈に入りうる）。終了コードはいつも0。
"""

from __future__ import annotations

import json
import os
from typing import IO

import agent_scope
import gitinfo
import ledger
import metrics
import tw_base

# `no-delegate` は改名前の実装役の名前。vendor に古い版の `task-flow` が残るあいだ、その起動もフェーズ `delegate` に数える
IMPLEMENTER_TYPES = ("implementer", "no-delegate", "general-purpose")
ACCEPTOR_TYPE = "acceptor"
RETROSPECTOR_TYPE = "retrospector"
LONG_DELEGATION_STEPS = 100


def run(stdin: IO[str]) -> None:
    try:
        payload = json.loads(stdin.read())
    except ValueError:
        return
    if not isinstance(payload, dict):
        return
    cwd = payload.get("cwd")
    if not isinstance(cwd, str) or not os.path.isdir(cwd):
        return
    found = _stage(payload)
    try:
        if found is not None:
            _record(cwd, *found)
        _record_long_delegation(payload, cwd)
    except (gitinfo.GitCommandError, OSError):
        return


def _short_name(value: object) -> str | None:
    return value.rsplit(":", 1)[-1] if isinstance(value, str) else None


def _stage(payload: dict) -> tuple[str, str] | None:
    """`(フェーズ, 端)`。書くものが無ければ `None`。"""
    event = payload.get("hook_event_name")
    if event == "SubagentStart" and _short_name(payload.get("agent_type")) in IMPLEMENTER_TYPES:
        return "delegate", "start"
    if event == "SubagentStart" and _short_name(payload.get("agent_type")) == RETROSPECTOR_TYPE:
        return "retro", "start"
    if event == "SubagentStop" and _short_name(payload.get("agent_type")) == ACCEPTOR_TYPE:
        return "review", "end"
    if event == "SubagentStop" and _short_name(payload.get("agent_type")) == RETROSPECTOR_TYPE:
        return "retro", "end"
    return None


def _step_count(transcript_path: str) -> int:
    """委譲先の transcript の歩数（`usage` を持つ assistant メッセージの id の種類数）。中身は読み取らず数だけ返す。読めなければ 0。"""
    ids: set[str] = set()
    try:
        with open(transcript_path, encoding="utf-8") as f:
            for line in f:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(entry, dict) or entry.get("type") != "assistant":
                    continue
                message = entry.get("message")
                if not isinstance(message, dict) or not isinstance(message.get("usage"), dict):
                    continue
                step_id = message.get("id") or entry.get("uuid")
                if isinstance(step_id, str):
                    ids.add(step_id)
    except OSError:
        return 0
    return len(ids)


def _record_long_delegation(payload: dict, cwd: str) -> None:
    """書いた印のある委譲の停止で歩数が `LONG_DELEGATION_STEPS` を超えていたら、`long-delegation` を台帳へ件数として残す（記録だけ）。"""
    path = payload.get("agent_transcript_path")
    agent = agent_scope.agent_id(payload)
    if payload.get("hook_event_name") != "SubagentStop" or agent is None or not isinstance(path, str):
        return
    if not ledger.is_agent_writer(agent, cwd=cwd):
        return
    steps = _step_count(path)
    if steps <= LONG_DELEGATION_STEPS:
        return
    claims = ledger.open_claims(cwd=cwd)
    if len(claims) == 1:
        ledger.record_event(cwd, "long-delegation", claims[0], "", steps=steps, agent=agent)


def _record(cwd: str, stage: str, edge: str) -> None:
    claims = ledger.open_claims(cwd=cwd)
    if len(claims) != 1:
        return
    task_id = claims[0]
    events = metrics.read_events(ledger.ledger_root(cwd))[0]
    opened = metrics.open_stages(events, task_id)
    if edge == "end":
        if stage not in opened:
            return
    elif stage in opened or (stage == "delegate" and "accept" in opened):
        return
    if stage == "retro" and metrics.last_edge(events, task_id, "accept") != "end":
        return
    tw_base.record(gitinfo.git_toplevel(cwd), "lap", task_id, stage=stage, edge=edge)
