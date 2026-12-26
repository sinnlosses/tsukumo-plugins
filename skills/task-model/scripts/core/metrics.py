"""`tw metrics`: 台帳の `flow/` の記録（`ledger.record_event`）から、期間ごとの流れの数を出す。

出力は TSV で、行頭が数の名前、2列目が今の期間、3列目が前の同じ長さの期間。
"""

from __future__ import annotations

import json
import os
import re
import statistics
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import beads
import flow_journal
import gitcmd
import gitinfo
import hook_rules
import layout
import ledger

DAYS_DEFAULT = 7
VERIFY_FAILED_RESULTS = ("FORMAT_FAILED", "VERIFY_NOT_PASSED")
VERIFY_PASSED_RESULTS = ("VERIFIED", "VERIFIED_UNSTAMPED")
HIGHER_IS_WORSE = (
    "lead_median_seconds",
    "lead_max_seconds",
    "verify_per_task",
    "verify_failed",
    "verify_real",
    "verify_flaky",
    "verify_infra",
    "verify_unobserved",
    "verify_blocked",
    "ship_verify_failed",
    "reclaim",
    "fix_within_7d",
    "revert_within_7d",
    "long_delegation",
    "long_handback",
)
FINDING_COLUMNS = {
    "finding_correctness": "正しさ",
    "finding_criteria": "完了条件",
    "finding_convention": "規約",
    "finding_simplify": "簡素化",
}
HIGHER_IS_WORSE += tuple(FINDING_COLUMNS)
OPEN_LIMIT = 5
FIX_WINDOW = timedelta(days=7)
ELAPSED_BUDGET_WINDOW = timedelta(days=28)
ELAPSED_BUDGET_MIN_SAMPLES = 5
LOWER_IS_WORSE = ("shipped", "reflection_none_ratio")
STAGE_ORDER = ("計画", "直し", "委譲", "検証", "レビュー", "レビュー役", "振り返り", "合流", "マージ", "反映")
ROUTES = ("direct", "normal")
LAP_STAGE_NAMES = {"direct": "直し", "delegate": "委譲", "accept": "レビュー", "review": "レビュー役", "retro": "振り返り", "land": "合流", "sync": "反映"}
KIND_STAGE_NAMES = {"claim": "計画", "step": "委譲", "verify": "検証", "done": "マージ"}
JOURNAL_LAP_STAGES = ("delegate", "review", "retro")


@dataclass(frozen=True, eq=False)
class Event:
    at: datetime
    kind: str
    task: str
    fields: dict


def _parse_row(line: str) -> Event | None:
    try:
        row = json.loads(line)
        at = datetime.fromisoformat(row["t"])
        if at.tzinfo is None:
            return None
        return Event(at, str(row["event"]), str(row["task"]), row)
    except (ValueError, KeyError, TypeError):
        return None


def read_events(root: str) -> tuple[list[Event], int]:
    """`(出来事を時刻順に, 読み飛ばした壊れた行の数)`。"""
    d = ledger.flow_dir(root)
    if not os.path.isdir(d):
        return [], 0
    events: list[Event] = []
    skipped = 0
    for name in sorted(os.listdir(d)):
        if not name.endswith(".jsonl"):
            continue
        with open(os.path.join(d, name), encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.strip() == "":
                    continue
                event = _parse_row(line)
                if event is None:
                    skipped += 1
                else:
                    events.append(event)
    return sorted(events, key=lambda e: e.at), skipped


def leading_number(value: str) -> float | None:
    """`12`・`2.0`・`50% (1/2)` の先頭の数。`-` は `None`。"""
    head = value.split("%")[0].strip()
    try:
        return float(head)
    except ValueError:
        return None


def lead_seconds(events: list[Event], shipped: Event) -> float | None:
    claims = [e for e in events if e.kind == "claim" and e.task == shipped.task and e.at <= shipped.at]
    return (shipped.at - claims[-1].at).total_seconds() if claims else None


def shipped_run(events: list[Event], ship: Event) -> list[Event] | None:
    """`ship` までの、そのタスクの最後の `claim` 以降の出来事（`ship` を含む）。`claim` が無ければ `None`。"""
    own = [e for e in events if e.task == ship.task and e.at <= ship.at]
    claims = [i for i, e in enumerate(own) if e.kind == "claim"]
    if not claims:
        return None
    return [e for e in own[claims[-1] :] if e.kind != "ship" or e is ship]


def fix_tasks(events: list[Event], shipped: list[Event]) -> set[str]:
    """`shipped` のどれかを、マージから7日以内に `fixes` で結んだ直しのタスク。1本の直しは複数の元を指しても1本。"""
    return {
        n.task
        for n in events
        if n.kind == "new"
        for s in shipped
        if s.task in str(n.fields.get("fixes", "")).split(",") and s.at <= n.at <= s.at + FIX_WINDOW
    }


@dataclass(frozen=True)
class Revert:
    task: str
    sha: str
    at: datetime


REVERT_LINE = re.compile(r"This reverts commit ([0-9a-f]{40})")
TASK_SUBJECT = re.compile(r"([A-Z]+-[0-9]+)[:,]")


def read_reverts(cwd: str, base: str) -> list[Revert]:
    """主ブランチ `base` の revert のコミットと、元のコミットの件名の先頭の課題の ID。件名から引けない revert は読み飛ばす。"""
    r = gitcmd.run(["log", base, "-E", "--grep=^This reverts commit", "--format=%H%x1f%cI%x1f%B%x1e"], cwd)
    if r.returncode != 0:
        return []
    reverts: list[Revert] = []
    for record in r.stdout.split("\x1e"):
        parts = record.strip().split("\x1f", 2)
        if len(parts) != 3:
            continue
        sha, committed, body = parts
        origin = REVERT_LINE.search(body)
        if origin is None:
            continue
        subject = gitcmd.run(["log", "-1", "--format=%s", origin.group(1)], cwd)
        match = TASK_SUBJECT.match(subject.stdout.strip()) if subject.returncode == 0 else None
        try:
            at = datetime.fromisoformat(committed)
        except ValueError:
            continue
        if match:
            reverts.append(Revert(match.group(1), sha, at))
    return reverts


def reverts_of(cwd: str) -> list[Revert] | None:
    """`cwd` のリポジトリの主ブランチの revert。主ブランチが決まらなければ `None`（`revert_within_7d` は `-`）。"""
    try:
        return read_reverts(cwd, gitinfo.base_branch(cwd))
    except (gitinfo.NoBaseBranch, gitinfo.GitCommandError):
        return None


def revert_tasks(shipped: list[Event], reverts: list[Revert]) -> set[str]:
    """`shipped` のうち、マージから7日以内に revert されたタスク。1つの元が何度 revert されても1本。"""
    return {
        s.task for s in shipped for r in reverts if r.task == s.task and s.at <= r.at <= s.at + FIX_WINDOW
    }


def linked_pairs(events: list[Event]) -> set[tuple[str, str]]:
    """台帳の `new` の `fixes` で結ばれた `(直しのタスク, 元のタスク)`。"""
    return {
        (n.task, origin)
        for n in events
        if n.kind == "new"
        for origin in str(n.fields.get("fixes", "")).split(",")
        if origin
    }


def escape_candidates(
    events: list[Event],
    files_of: Callable[[str], set[str]],
    kind_of: Callable[[str], str | None],
    linked: set[tuple[str, str]],
    days: int,
    reverts: list[Revert] | None = None,
    now: datetime | None = None,
) -> list[str]:
    """直近 `days` 日にマージした元ごとの、`fixes` の候補の `ESCAPE` の行。結ぶかは決めない。

    `ESCAPE\trevert\t<元>\t<SHA>`（7日以内の revert）と
    `ESCAPE\tbug\t<元>\t<bug>\t<共通のファイル,…>`（元のマージのあと7日以内に送った、
    元と同じファイルを変えた種類 `bug` のタスクで、まだ元と結ばれていないもの）。
    """
    now = now or datetime.now(timezone.utc)
    ships = [e for e in events if e.kind == "ship" and e.fields.get("result") == "SHIPPED"]
    lines: list[str] = []
    for origin in ships:
        if not now - timedelta(days=days) <= origin.at <= now:
            continue
        for r in reverts or []:
            if r.task == origin.task and origin.at <= r.at <= origin.at + FIX_WINDOW:
                lines.append(f"ESCAPE\trevert\t{origin.task}\t{r.sha}")
        origin_files = files_of(origin.task)
        for later in ships:
            if later.task == origin.task or not origin.at < later.at <= origin.at + FIX_WINDOW:
                continue
            if (later.task, origin.task) in linked or kind_of(later.task) != "bug":
                continue
            common = sorted(origin_files & files_of(later.task))
            if common:
                lines.append(f"ESCAPE\tbug\t{origin.task}\t{later.task}\t{','.join(common)}")
    return list(dict.fromkeys(lines))


def verify_cause(events: list[Event], failed: Event) -> str:
    """落ちた `verify` の内訳（`real`・`flaky`・`infra`）。書かれた `cause` が `infra` ならそれ、
    同じタスクの次の `claim` までに同じ `key` で通った回があれば `flaky`、ほかは `real`。"""
    if failed.fields.get("cause") == "infra":
        return "infra"
    key = failed.fields.get("key")
    if not key:
        return "real"
    for later in events[events.index(failed) + 1 :]:
        if later.task != failed.task:
            continue
        if later.kind == "claim":
            break
        if later.kind == "verify" and later.fields.get("key") == key and later.fields.get("result") in VERIFY_PASSED_RESULTS:
            return "flaky"
    return "real"


def flaky_tests(events: list[Event], start: datetime, end: datetime) -> dict[str, int]:
    """`[start, end)` に `flaky` と数えた落ちた `verify` の `tests` に載るテスト名ごとの回数（多い順）。"""
    counts: dict[str, int] = {}
    for e in events:
        if e.kind != "verify" or not start <= e.at < end or e.fields.get("result") not in VERIFY_FAILED_RESULTS:
            continue
        tests = e.fields.get("tests")
        if isinstance(tests, dict) and verify_cause(events, e) == "flaky":
            for name in tests:
                counts[str(name)] = counts.get(str(name), 0) + 1
    return dict(sorted(counts.items(), key=lambda item: (-item[1], item[0])))


def _reviews(events: list[Event], start: datetime, end: datetime) -> list[Event]:
    return [e for e in events if e.kind == "flow_stage" and e.fields.get("stage") == "review" and start <= e.at < end]


def _finding_counts(reviews: list[Event]) -> dict[str, int]:
    """指摘の種類（`不明` を含む）ごとの件数。`kinds` の欄が無い旧い行は数えない。"""
    counts = {kind: 0 for kind in (*flow_journal.FINDING_KINDS, flow_journal.UNKNOWN_KIND)}
    for e in reviews:
        kinds = e.fields.get("kinds")
        if not isinstance(kinds, dict):
            continue
        for kind, n in kinds.items():
            if kind in counts and str(n).isdigit():
                counts[kind] += int(n)
    return counts


def _finding_columns(events: list[Event], start: datetime, end: datetime) -> dict[str, str]:
    """指摘の種類ごとの件数の列。レビュー役の行が無いか、差し戻しがあるのにどれにも `kinds` の欄が無ければ `-`。"""
    reviews = _reviews(events, start, end)
    rejects = [e for e in reviews if e.fields.get("verdict") == "reject"]
    if not reviews or (rejects and not any(isinstance(e.fields.get("kinds"), dict) for e in rejects)):
        return dict.fromkeys(FINDING_COLUMNS, "-")
    counts = _finding_counts(reviews)
    return {name: str(counts[kind]) for name, kind in FINDING_COLUMNS.items()}


def finding_kind_lines(events: list[Event], start: datetime, end: datetime) -> list[str]:
    """`[start, end)` のレビュー役の `flow_stage` から、差し戻しのあった着手の数と、指摘の種類ごとの件数の行を返す。

    `kinds` の欄が無い旧い `flow_stage` は種類の件数に数えない。レビュー役の `flow_stage` が無ければ空の一覧。
    """
    reviews = _reviews(events, start, end)
    if not reviews:
        return []
    rejected = {e.task for e in reviews if e.fields.get("verdict") == "reject"}
    lines = [f"REJECTED_RUNS\t{len(rejected)}\t{len({e.task for e in reviews})}"]
    lines.extend(f"FINDING_KIND\t{kind}\t{n}" for kind, n in _finding_counts(reviews).items())
    return lines


def _has_stage_value(verify: Event, value: str) -> bool:
    """`verify` の記録の `stages`（段名→4値）に `value` の段があるか。欄の無い旧い行・形の違う欄は偽。"""
    stages = verify.fields.get("stages")
    return isinstance(stages, dict) and value in stages.values()


def _failed_stage_names(ship_event: Event) -> list[str]:
    """`ship` の記録の `stages` のうち `fail` の段名。欄の無い旧い行・形の違う欄は空。"""
    stages = ship_event.fields.get("stages")
    if not isinstance(stages, dict):
        return []
    return [name for name, value in stages.items() if value == "fail"]


def _ship_failed_stages_text(failed: list[Event]) -> str:
    """`<段名>=<回数>` を多い順に `,` でつなぐ。`fail` の段の無い記録は `-` として数える。"""
    if not failed:
        return "-"
    counts: dict[str, int] = {}
    for e in failed:
        for name in _failed_stage_names(e) or ["-"]:
            counts[name] = counts.get(name, 0) + 1
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ",".join(f"{name}={count}" for name, count in ordered)


def _ship_failed_without_tests(failed: list[Event]) -> str:
    """`fail` の段があるのに `tests` が空の回の数。`ship` の `VERIFY_FAILED` が無ければ `-`。"""
    if not failed:
        return "-"
    return str(sum(1 for e in failed if _failed_stage_names(e) and not e.fields.get("tests")))


def column_between(
    events: list[Event], start: datetime, end: datetime, reverts: list[Revert] | None = None
) -> dict[str, str]:
    """`[start, end)` の流れの数（`tw metrics` の1列）。`reverts` が `None` なら `revert_within_7d` は `-`。"""
    inside = [e for e in events if start <= e.at < end]
    shipped = [e for e in inside if e.kind == "ship" and e.fields.get("result") == "SHIPPED"]
    leads = [s for s in (lead_seconds(events, e) for e in shipped) if s is not None]
    verifies = [e for e in inside if e.kind == "verify"]
    ship_failed = [e for e in inside if e.kind == "ship" and e.fields.get("result") == "VERIFY_FAILED"]
    verify_tasks = {e.task for e in verifies}
    reclaims = [
        e
        for e in inside
        if e.kind == "claim"
        and any(r.kind == "release" and r.task == e.task for r in events[: events.index(e)])
    ]
    dones = [
        e for e in inside if e.kind == "done" and not e.fields.get("dropped") and e.fields.get("reflection") != "skipped"
    ]
    clean = [e for e in dones if e.fields.get("reflection") == "none"]
    fixes = fix_tasks(events, shipped)
    causes = [verify_cause(events, e) for e in verifies if e.fields.get("result") in VERIFY_FAILED_RESULTS]
    return {
        "shipped": str(len(shipped)),
        "lead_median_seconds": str(round(statistics.median(leads))) if leads else "-",
        "lead_max_seconds": str(round(max(leads))) if leads else "-",
        "verify_per_task": f"{len(verifies) / len(verify_tasks):.1f}" if verifies else "-",
        "verify_failed": str(sum(1 for e in verifies if e.fields.get("result") in VERIFY_FAILED_RESULTS)),
        "verify_real": str(causes.count("real")),
        "verify_flaky": str(causes.count("flaky")),
        "verify_infra": str(causes.count("infra")),
        "verify_unobserved": str(sum(1 for e in verifies if _has_stage_value(e, "unobserved"))),
        "verify_blocked": str(sum(1 for e in verifies if _has_stage_value(e, "blocked"))),
        "ship_verify_failed": str(len(ship_failed)),
        "ship_verify_failed_stages": _ship_failed_stages_text(ship_failed),
        "ship_verify_failed_without_tests": _ship_failed_without_tests(ship_failed),
        "reclaim": str(len(reclaims)),
        "reflection_none_ratio": f"{round(100 * len(clean) / len(dones))}% ({len(clean)}/{len(dones)})" if dones else "-",
        "fix_within_7d": f"{round(100 * len(fixes) / len(shipped))}% ({len(fixes)}/{len(shipped)})" if shipped else "-",
        "revert_within_7d": "-" if reverts is None else str(len(revert_tasks(shipped, reverts))),
        **_finding_columns(events, start, end),
        "long_delegation": str(sum(1 for e in inside if e.kind == "long-delegation")),
        "long_handback": str(sum(1 for e in inside if e.kind == "long-handback")),    }


def _stage_of(event: Event) -> str | None:
    if event.kind == "lap":
        return LAP_STAGE_NAMES.get(str(event.fields.get("stage")))
    return KIND_STAGE_NAMES.get(event.kind)


def route_of(run: list[Event]) -> str:
    """`direct`（`lap direct` があり `lap delegate` が無い）・`normal`。"""
    stages = {e.fields.get("stage") for e in run if e.kind == "lap"}
    return "direct" if "direct" in stages and "delegate" not in stages else "normal"


def _verify_spans(run: list[Event]) -> list[tuple[datetime, datetime]]:
    """`verify` の区間を、重なりを繋いだ和集合にして時刻順に。"""
    spans = sorted(
        (e.at - timedelta(seconds=e.fields["seconds"]), e.at)
        for e in run
        if e.kind == "verify" and isinstance(e.fields.get("seconds"), (int, float))
    )
    merged: list[tuple[datetime, datetime]] = []
    for start, end in spans:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _overlap_seconds(spans: list[tuple[datetime, datetime]], start: datetime, end: datetime) -> float:
    return sum(max(0.0, (min(end, e) - max(start, s)).total_seconds()) for s, e in spans)


def _closing_index(run: list[Event], start: Event, after: int) -> int | None:
    """`start` と同じフェーズの、`run[after:]` にある最初の `edge: end` の `lap` の位置。"""
    return next(
        (
            j
            for j in range(after, len(run))
            if run[j].kind == "lap" and run[j].fields.get("edge") == "end" and run[j].fields.get("stage") == start.fields.get("stage")
        ),
        None,
    )


def _since_last_claim(events: list[Event], task_id: str) -> list[Event]:
    """そのタスクの最後の `claim` 以降の出来事。`claim` が無ければ空。"""
    own = [e for e in events if e.task == task_id]
    claims = [i for i, e in enumerate(own) if e.kind == "claim"]
    return own[claims[-1] :] if claims else []


def flow_of(events: list[Event], task_id: str) -> str:
    """そのタスクの最後の `claim` の欄 `flow`。欄が無い・値が外の旧い出来事は `script`。"""
    claims = [e for e in events if e.task == task_id and e.kind == "claim"]
    value = claims[-1].fields.get("flow") if claims else None
    return value if value in layout.FLOW_VALUES else layout.FLOW_SCRIPT


def last_lap_stage(events: list[Event], task_id: str) -> str | None:
    """そのタスクの最後の `claim` 以降の最後の `lap` のフェーズ。`lap` が無ければ `None`。"""
    stages = [e.fields.get("stage") for e in _since_last_claim(events, task_id) if e.kind == "lap"]
    return str(stages[-1]) if stages and stages[-1] else None


def last_edge(events: list[Event], task_id: str, stage: str) -> str | None:
    """そのタスクの最後の `claim` 以降で、フェーズ `stage` の `edge` 付きの最後の `lap` の `edge`。無ければ `None`。"""
    edges = [
        e.fields.get("edge")
        for e in _since_last_claim(events, task_id)
        if e.kind == "lap" and e.fields.get("stage") == stage and e.fields.get("edge") in ("start", "end")
    ]
    return str(edges[-1]) if edges else None


def open_stages(events: list[Event], task_id: str) -> list[str]:
    """そのタスクの最後の `claim` 以降で、`edge: start` の `lap` に `edge: end` が続かないフェーズ（出現順、重複なし）。"""
    run = _since_last_claim(events, task_id)
    stages: list[str] = []
    for i, e in enumerate(run):
        if e.kind != "lap" or e.fields.get("edge") != "start":
            continue
        stage = str(e.fields.get("stage"))
        if _closing_index(run, e, i + 1) is None and stage not in stages:
            stages.append(stage)
    return stages


@dataclass(frozen=True)
class StepElapsed:
    since_claim: int
    since_previous: int
    budget: int | None


def step_elapsed(events: list[Event], task_id: str, step: int, now: datetime) -> StepElapsed | None:
    """フェーズ `step` を済ませた `now` までの経過秒。そのタスクの `claim` が無ければ `None`。

    前の区切りは、最後の `claim`・そのあとの委譲の開始・別の番号の `step` のうち最も新しいもの
    （同じ番号の打ち直しは起点にしない）。
    """
    run = _since_last_claim(events, task_id)
    if not run:
        return None
    claim = run[0]
    previous = max(
        e.at
        for e in run
        if e is claim
        or (e.kind == "lap" and e.fields.get("stage") == "delegate" and e.fields.get("edge") == "start")
        or (e.kind == "step" and e.fields.get("step") != step)
    )
    return StepElapsed(
        round((now - claim.at).total_seconds()),
        round((now - previous).total_seconds()),
        _lead_median(events, claim.fields.get("difficulty"), now),
    )


def _lead_median(events: list[Event], difficulty: str | None, now: datetime) -> int | None:
    """直近にマージした同じ `difficulty` のタスクの、着手からマージまでの中央値。件数が下限未満なら `None`。

    `tw step` のたびに呼ぶので、`lead_seconds` を `ship` ごとに呼ばず、時刻順の `events` を1回だけ走査する。
    """
    claimed: dict[str, datetime] = {}
    leads: list[float] = []
    for e in events:
        if e.kind == "claim":
            claimed[e.task] = e.at
        elif (
            e.kind == "ship"
            and e.fields.get("result") == "SHIPPED"
            and e.fields.get("difficulty") == difficulty
            and e.at >= now - ELAPSED_BUDGET_WINDOW
            and e.task in claimed
        ):
            leads.append((e.at - claimed[e.task]).total_seconds())
    return round(statistics.median(leads)) if len(leads) >= ELAPSED_BUDGET_MIN_SAMPLES else None


def _flow_stage_span(event: Event) -> tuple[str, str, datetime, datetime, float] | None:
    stage = LAP_STAGE_NAMES.get(str(event.fields.get("stage")))
    seconds = event.fields.get("seconds")
    begin = flow_journal.parse_time(event.fields.get("start"))
    if stage is None or not isinstance(seconds, (int, float)) or begin is None or flow_journal.parse_time(event.fields.get("end")) is None:
        return None
    # 欄 seconds は秒未満を切り捨てた値なので、終わりを始め＋seconds に揃え、task_stage_spans が verify で割らないようにする
    return stage, str(event.fields.get("difficulty", "?")), begin, begin + timedelta(seconds=seconds), float(seconds)


def _run_spans(run: list[Event]) -> tuple[list[tuple[str, str, datetime, datetime, float]], list[str]]:
    """`run`（1回の着手以降の出来事）から `(フェーズ, difficulty, 始め, 終わり, 所要秒)` の並びと、終わりの無い `start` のフェーズ名の並びを拾う。

    最後の出来事は次の出来事が無いので拾わない。同じフェーズの前の `start` がまだ閉じていない `start`（手打ちと hook が重ねた lap）は数えない。
    `flow_stage`（ワークフローの run の journal から写した区間）があれば、フェーズ `delegate`・`review`・`retro` の `lap` は
    区間にも閉じ残りにも数えず（ほかのフェーズの区間の終わりとしては読む）、`flow_stage` の区間を数える。
    """
    spans: list[tuple[str, str, datetime, datetime, float]] = []
    opens: list[str] = []
    flows = [e for e in run if e.kind == "flow_stage"]
    if flows:
        run = [e for e in run if e.kind != "flow_stage"]
        spans.extend(span for span in map(_flow_stage_span, flows) if span is not None)
    verifying = _verify_spans(run)
    covered: dict[str, int | None] = {}
    for i, e in enumerate(run[:-1]):
        stage = _stage_of(e)
        if stage is None:
            continue
        if flows and e.kind == "lap" and e.fields.get("stage") in JOURNAL_LAP_STAGES:
            continue
        edge = e.fields.get("edge") if e.kind == "lap" else None
        if edge == "end":
            continue
        if edge == "start":
            lap_stage = str(e.fields.get("stage"))
            if lap_stage in covered:
                until = covered[lap_stage]
                if until is None or until > i:
                    continue
            closing_at = _closing_index(run, e, i + 1)
            covered[lap_stage] = closing_at
            if closing_at is None:
                opens.append(stage)
                continue
            begin, end = e.at, run[closing_at].at
            seconds = (end - begin).total_seconds()
        elif e.kind == "verify":
            recorded = e.fields.get("seconds")
            if not isinstance(recorded, (int, float)):
                continue
            begin, end = e.at - timedelta(seconds=recorded), e.at
            seconds = recorded
        else:
            begin = e.at
            following = next((n.at for n in run[i + 1 :] if n.kind != "verify"), None)
            if following is None:
                continue
            end = following
            seconds = (end - begin).total_seconds() - _overlap_seconds(verifying, begin, end)
        spans.append((stage, str(e.fields.get("difficulty", "?")), begin, end, float(seconds)))
    return spans, opens


def task_stage_spans(
    events: list[Event], task_id: str
) -> tuple[list[tuple[str, datetime, datetime]], list[str], datetime, datetime] | None:
    """そのタスクの最後の `claim` 以降の `(フェーズ, 始め, 終わり)` の並び・終わりの無いフェーズ名の並び・着手の時刻・最後の出来事の時刻。`claim` が無ければ `None`。

    `edge` の対でない区間は `stage_durations` と同じく `verify` の区間を除いた断片に割る。同じフェーズの区間は重なりうる。
    `ship` 前でも使える。最後の出来事の所要は拾わない。
    """
    run = _since_last_claim(events, task_id)
    if not run:
        return None
    spans, opens = _run_spans(run)
    verifying = _verify_spans(run)
    pieces: list[tuple[str, datetime, datetime]] = []
    for stage, _difficulty, begin, end, seconds in spans:
        if seconds == (end - begin).total_seconds():
            pieces.append((stage, begin, end))
            continue
        cursor = begin
        for v_start, v_end in verifying:
            if v_end <= cursor or v_start >= end:
                continue
            if v_start > cursor:
                pieces.append((stage, cursor, v_start))
            cursor = max(cursor, v_end)
        if cursor < end:
            pieces.append((stage, cursor, end))
    return pieces, opens, run[0].at, run[-1].at


def stage_durations(
    events: list[Event], days: int
) -> tuple[dict[tuple[str, str, str], list[float]], dict[str, int]]:
    """`((フェーズ, difficulty, 道) → 所要秒の並び, フェーズ → 終わりの無い start の数)`。対象は直近 days 日に `ship` が `SHIPPED` か `NOTHING` のタスク。

    `verify` は記録された所要秒で、区間は `[記録の時刻 − 所要秒, 記録の時刻]`。`edge: start` の `lap` は同じフェーズの `edge: end` までの差。
    ほかのフェーズの所要時間は、その出来事から同じタスクの次の `verify` でない出来事までの差から、`verify` の区間と重なった秒を引いたもの。
    """
    now = datetime.now(timezone.utc)
    start = now - timedelta(days=days)
    durations: dict[tuple[str, str, str], list[float]] = {}
    opens: dict[str, int] = {}
    shipped = [
        e
        for e in events
        if e.kind == "ship" and e.fields.get("result") in ("SHIPPED", "NOTHING") and start <= e.at <= now
    ]
    for ship in shipped:
        run = shipped_run(events, ship)
        if run is None:
            continue
        route = route_of(run)
        spans, run_opens = _run_spans(run)
        for stage, difficulty, _begin, _end, seconds in spans:
            durations.setdefault((stage, difficulty, route), []).append(seconds)
        for stage in run_opens:
            opens[stage] = opens.get(stage, 0) + 1
    return durations, opens


def stage_lines(events: list[Event], days: int) -> list[str]:
    durations, opens = stage_durations(events, days)
    stage_rows = [
        f"STAGE\t{stage}\t{difficulty}\t{route}\t{len(values)}\t{round(statistics.median(values))}\t{round(max(values))}"
        for (stage, difficulty, route), values in sorted(
            durations.items(), key=lambda kv: (STAGE_ORDER.index(kv[0][0]), kv[0][1], ROUTES.index(kv[0][2]))
        )
    ]
    open_rows = [f"OPEN\t{stage}\t{opens[stage]}" for stage in STAGE_ORDER if stage in opens]
    if not stage_rows and not open_rows:
        return []
    return open_total_lines(opens) + stage_rows + open_rows


def open_total_lines(opens: dict[str, int]) -> list[str]:
    """`OPEN_TOTAL` の行と、合計が `OPEN_LIMIT` を超えたときの `INTEGRITY\tWARN\t<フェーズ>=<件数>,…` の行。"""
    total = sum(opens.values())
    lines = [f"OPEN_TOTAL\t{total}"]
    if total > OPEN_LIMIT:
        lines.append("INTEGRITY\tWARN\t" + ",".join(f"{s}={opens[s]}" for s in STAGE_ORDER if s in opens))
    return lines


def columns(
    events: list[Event], days: int, reverts: list[Revert] | None = None
) -> tuple[dict[str, str], dict[str, str]]:
    """`(直近 days 日の数, その前の同じ長さの期間の数)`。"""
    now = datetime.now(timezone.utc)
    span = timedelta(days=days)
    return (
        column_between(events, now - span, now + timedelta(seconds=1), reverts),
        column_between(events, now - 2 * span, now - span, reverts),
    )


def worse(name: str, current: str, previous: str) -> bool:
    """前の期間より悪くなったか。どちらかが `-` なら比べない。"""
    now, before = leading_number(current), leading_number(previous)
    if now is None or before is None:
        return False
    if name in LOWER_IS_WORSE:
        return now < before
    return name in HIGHER_IS_WORSE and now > before


def _read_for_days(toplevel: str, days: int) -> tuple[list[Event], int]:
    if days < 1:
        print("usage: --days は1以上", file=sys.stderr)
        raise SystemExit(2)
    return read_events(ledger.ledger_root(cwd=toplevel))


def filter_by_flow(events: list[Event], flow: str | None) -> list[Event]:
    """`flow` が `None` なら `events` そのまま。そうでなければ、`flow_of` がその値のタスクの出来事だけ。"""
    if flow is None:
        return events
    tasks = {e.task for e in events}
    wanted = {t for t in tasks if flow_of(events, t) == flow}
    return [e for e in events if e.task in wanted]


def lane_origin_of(events: list[Event], task_id: str) -> str | None:
    """そのタスクの最後の `claim` の欄 `lane_origin`。欄が無い・空・`claim` が無いなら `None`。"""
    claims = [e for e in events if e.task == task_id and e.kind == "claim"]
    value = claims[-1].fields.get("lane_origin") if claims else None
    return value if isinstance(value, str) and value else None


def filter_by_lane(events: list[Event], lane: str | None) -> list[Event]:
    """`lane` が `None` なら `events` そのまま。`yes` は印のあるタスクの出来事だけ、`no` は印の無い（`claim` の無いものも含む）タスクの出来事だけ。"""
    if lane is None:
        return events
    marked = {t for t in {e.task for e in events} if lane_origin_of(events, t) is not None}
    return [e for e in events if (e.task in marked) == (lane == "yes")]


def _lane_intervals(
    events: list[Event], start: datetime, end: datetime
) -> list[tuple[str, datetime, datetime, bool]]:
    """レーンで着手したタスクの `(印, 最後の claim の時刻, 区間の終わり, マージしたか)`。終わりは期間内の最初の `SHIPPED`、マージに至らなければ期間内の `release`。"""
    intervals = []
    for task in dict.fromkeys(e.task for e in events):
        origin = lane_origin_of(events, task)
        run = _since_last_claim(events, task)
        if origin is None or not run:
            continue
        ships = [e for e in run if e.kind == "ship" and e.fields.get("result") == "SHIPPED"]
        if ships:
            if start <= ships[0].at < end:
                intervals.append((origin, run[0].at, ships[0].at, True))
            continue
        releases = [e for e in run if e.kind == "release"]
        if releases and start <= releases[0].at < end:
            intervals.append((origin, run[0].at, releases[0].at, False))
    return intervals


def lane_groups(events: list[Event], start: datetime, end: datetime) -> list[tuple[str, datetime, datetime, int]]:
    """同じ印で区間が重なるタスクを重なりでつなぎ、マージしたタスクが2件以上の組だけ `(印, 最初の着手, 最後のマージ, マージした件数)` で返す。"""
    groups = []
    for origin in dict.fromkeys(i[0] for i in _lane_intervals(events, start, end)):
        chain: list[tuple[str, datetime, datetime, bool]] = []
        chain_end = None
        for item in sorted((i for i in _lane_intervals(events, start, end) if i[0] == origin), key=lambda i: i[1]):
            if chain and chain_end is not None and item[1] >= chain_end:
                groups.append(_close_lane_group(origin, chain))
                chain = []
                chain_end = None
            chain.append(item)
            chain_end = item[2] if chain_end is None else max(chain_end, item[2])
        if chain:
            groups.append(_close_lane_group(origin, chain))
    return [g for g in groups if g[3] >= 2]


def _close_lane_group(origin: str, chain: list[tuple[str, datetime, datetime, bool]]) -> tuple[str, datetime, datetime, int]:
    merged = [i for i in chain if i[3]]
    return (origin, min(i[1] for i in chain), max((i[2] for i in merged), default=chain[0][2]), len(merged))


def lane_summary_lines(events: list[Event], days: int) -> list[str]:
    """並行の組の行（`lane_groups`・`lane_group_median_seconds`・`lane_ratio`）。値は今の期間だけ。"""
    now = datetime.now(timezone.utc)
    start, end = now - timedelta(days=days), now + timedelta(seconds=1)
    groups = lane_groups(events, start, end)
    if not groups:
        return ["lane_groups\t0"]
    durations = [(last - first).total_seconds() for _origin, first, last, _count in groups]
    lines = [f"lane_groups\t{len(groups)}", f"lane_group_median_seconds\t{round(statistics.median(durations))}"]
    plain = filter_by_lane(events, "no")
    leads = [
        s
        for s in (
            lead_seconds(plain, e)
            for e in plain
            if e.kind == "ship"
            and e.fields.get("result") == "SHIPPED"
            and start <= e.at < end
            and flow_of(plain, e.task) == layout.FLOW_SCRIPT
        )
        if s is not None
    ]
    if leads and statistics.median(leads) > 0:
        base = statistics.median(leads)
        ratios = [duration / (base * group[3]) for duration, group in zip(durations, groups)]
        lines.append(f"lane_ratio\t{statistics.median(ratios):.2f}")
    return lines


def cmd_metrics(toplevel: str, days: int, flow: str | None = None, lane: str | None = None) -> None:
    events, skipped = _read_for_days(toplevel, days)
    events = filter_by_lane(filter_by_flow(events, flow), lane)
    if not events:
        print("EMPTY")
        if skipped:
            print(f"SKIPPED\t{skipped}")
        return
    current, previous = columns(events, days, reverts_of(toplevel))
    print(f"PERIOD\t{days}d\tcurrent\tprevious")
    for name, value in current.items():
        print(f"{name}\t{value}\t{previous[name]}")
    if lane is None:
        print("\n".join(lane_summary_lines(events, days)))
    if skipped:
        print(f"SKIPPED\t{skipped}")


def cmd_metrics_stages(toplevel: str, days: int, flow: str | None = None, lane: str | None = None) -> None:
    events, skipped = _read_for_days(toplevel, days)
    events = filter_by_lane(filter_by_flow(events, flow), lane)
    print("\n".join(stage_lines(events, days)) or "EMPTY")
    if skipped:
        print(f"SKIPPED\t{skipped}")


def cmd_metrics_rules(toplevel: str, days: int) -> None:
    now = datetime.now(timezone.utc)
    rows = hook_rules.denial_rows(toplevel)
    print("\n".join(hook_rules.rule_lines(rows, now - timedelta(days=days), now + timedelta(seconds=1))))


def cmd_metrics_escapes(toplevel: str, days: int) -> None:
    events, skipped = _read_for_days(toplevel, days)
    issues: dict[str, beads.Issue | None] = {}

    def issue_of(task: str) -> beads.Issue | None:
        if task not in issues:
            issues[task] = beads.show(toplevel, beads.to_bd_id(task))
        return issues[task]

    def files_of(task: str) -> set[str]:
        issue = issue_of(task)
        shipped = beads.shipped_range(issue) if issue else None
        if shipped is None:
            return set()
        r = gitcmd.run(["diff", "--name-only", f"{shipped[0]}..{shipped[1]}"], toplevel)
        return set(r.stdout.split("\n")) - {""} if r.returncode == 0 else set()

    def kind_of(task: str) -> str | None:
        issue = issue_of(task)
        return beads.kind_of(issue) if issue else None

    lines = escape_candidates(events, files_of, kind_of, linked_pairs(events), days, reverts_of(toplevel))
    print("\n".join(lines) or "NOTHING")
    if skipped:
        print(f"SKIPPED\t{skipped}")
