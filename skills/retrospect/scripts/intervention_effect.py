"""期日を過ぎた介入（課題の `## 介入`）を、効きの証拠で束ねた群ごとに数で判定する。

介入に数えるのは、`## 介入` を持ち、閉じて label `cancelled` の無い課題。マージは `closed_at`、登録は `created_at`。
状態を問わずどれかの課題の metadata `reverts`（`tw new --reverts`）に名指された介入と、`reverts` を持つ課題そのものは数えない。
期日はマージに `- 判定の期日:` の `<数>日`（無ければ `DEFAULT_DUE_DAYS`）を足した時刻で、判定するのは期日が `(今 − days, 今]` に入ったもの。

証拠は介入ごとに1つ:

- 規則（`規則:<キー>`）: 出し先の種類が `hook`・`検査` で、`- 規則のキー:` の値（バッククォートがあれば最初の語）。
  欄の無い旧い介入は `- 狙う兆候:` の語のうち、tw の関門の規則のキー（`hook_rules.RULES`）か拒否の記録の `rule`・`hook` に当たるもの
- 兆候（`兆候:<名前>`）: 規則でなく、`- 狙う兆候:` の行のバッククォートの語のうち表の名前に当たる最初の語（無ければ行頭の名前）
- 測れない（`測れない:<出し先の種類>`）: どちらも無い

兆候の表と取り方:

- `tw metrics` の数: 集計期間の `metrics.column_between` の値。分母は集計期間の `shipped`。件数の数（`COUNT_METRICS`）は
  集計期間の `shipped` で割った割合にし、割合・秒・1件あたりの数と、分母そのものの `shipped` は割らない
- 判定の口の SIGNAL の種類（`material.SIGNAL_KINDS`）: 集計期間の中の `gate` の出来事を持つタスク（同じタスクは最後の1件）を分母、
  その種類を含むタスクを分子にした割合
- hook の規則のキー（拒否の記録に出た `rule`）: 集計期間の中のその `rule` の拒否（log-only を除く）の数を、集計期間の `shipped` で割った割合

同じ証拠の介入を1つの群にし、群ごとに判定する:

- 規則: 発火は拒否の記録の行（log-only を含む。`rule` か `hook` がキー。流れは `agent`、無ければ `actor`）と、落ちた `verify` の
  `tests` のうちファイル（`test: <ファイル> > <題>`）がキーのもの（流れはタスク）。`[最初のマージ, 最後の期日)` の発火が0なら
  `REVERT`（`発火0`）。同じ流れの次の発火が `REFIRE_WINDOW` 以内に無い発火を「通った」とし、通った割合が `PASS_RATE_MIN` 未満なら
  `REVERT`（`通過<0.8`）、ほかは `KEEP`
- 兆候: 基準線 `[最初の登録 − WINDOW_DAYS, 最初の登録)` といま `[最後の期日 − WINDOW_DAYS, 最後の期日)` を比べ、良い向きへの相対の変化が
  `EFFECT_MARGIN` 以上（`helped`）なら `KEEP`、悪い向きに以上（`hurt`）と間（`no observed effect`）は `REVERT`。
  どちらかの分母が `MIN_DENOMINATOR` 未満なら、効きを示せないので `REVERT`（`分母<10`）
- 測れない: 効きを示せないので `REVERT`（`測れない兆候`）

出す行（群の最初の期日の順、群の中は期日の順）: `INTERVENTION\t<ID>\t<群>\t<値1>\t<値2>\t<KEEP|REVERT>\t<理由>`
（値は規則が `発火=<数>`・`通過=<割合>`、兆候が基準線・いまの `<値>(n=<分母>)`、測れなければ `-`）、
続けて `REVERT` の群ごとに `REVERT\t<群>\t<ID,…>\t<理由>\t<出し先の種類,…>\t<観点|->`（観点は群の介入でそろうときだけ）。
該当が無ければ `EMPTY`。会話の中身は読まない。データの不備で traceback を出さない。
"""

from __future__ import annotations

import bisect
import os
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta

_TASK_MODEL_SCRIPTS = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "task-model", "scripts", "core")
)
if _TASK_MODEL_SCRIPTS not in sys.path:
    sys.path.insert(0, _TASK_MODEL_SCRIPTS)

import beads  # noqa: E402
import draft_fate  # noqa: E402
import gitinfo  # noqa: E402
import hook_rules  # noqa: E402
import ledger  # noqa: E402
import material  # noqa: E402
import metrics  # noqa: E402
import taskfile  # noqa: E402

WINDOW_DAYS = 28
MIN_DENOMINATOR = 10
DEFAULT_DUE_DAYS = 14
EFFECT_MARGIN = 0.2
REFIRE_WINDOW = timedelta(minutes=15)
PASS_RATE_MIN = 0.8
SECTION_TITLE = "期日を過ぎた介入（期間の中に期日が来たもの）"

RULE = "規則"
SIGNAL = "兆候"
UNMEASURED = "測れない"

KEEP = "KEEP"
REVERT = "REVERT"

HELPED = "helped"
HURT = "hurt"
NO_EFFECT = "no observed effect"
NO_FIRING = "発火0"
LOW_PASS = f"通過<{PASS_RATE_MIN:g}"
UNMEASURABLE = "測れない兆候"
TOO_FEW = f"分母<{MIN_DENOMINATOR}"

METRIC_NAMES = metrics.HIGHER_IS_WORSE + metrics.LOWER_IS_WORSE
COUNT_METRICS = (
    "verify_failed",
    "verify_real",
    "verify_flaky",
    "verify_infra",
    "ship_verify_failed",
    "reclaim",
    "long_delegation",
    "long_handback",
    *metrics.FINDING_COLUMNS,
)
_TEST_FILE = re.compile(r"test(?::[\w-]+)?: (.+?)(?: > |$)")


@dataclass(frozen=True)
class Denial:
    at: datetime
    hook: str
    rule: str
    stream: str
    log_only: bool


@dataclass(frozen=True)
class Firing:
    at: datetime
    stream: str


@dataclass(frozen=True)
class Measure:
    value: float
    denominator: int

    def shown(self) -> str:
        return f"{round(self.value, 3):g}(n={self.denominator})"


@dataclass(frozen=True)
class Evidence:
    kind: str
    name: str

    @property
    def label(self) -> str:
        return f"{self.kind}:{self.name}"


@dataclass(frozen=True)
class Intervention:
    task_id: str
    evidence: Evidence
    registered: datetime
    shipped: datetime
    due: datetime
    viewpoint: str
    target: str


@dataclass(frozen=True)
class Judgement:
    evidence: Evidence
    members: tuple[Intervention, ...]
    value1: str
    value2: str
    outcome: str
    reason: str


def _first_name(line: str, names: set[str]) -> str | None:
    """`line` のバッククォートの語のうち `names` に当たる最初の語。無ければ `line` の頭に当たる最も長い名前。"""
    for quoted in re.findall(r"`([^`]+)`", line):
        if quoted.strip() in names:
            return quoted.strip()
    heads = [n for n in names if line.strip().startswith(n)]
    return max(heads, key=len) if heads else None


def resolve_signal(line: str, rule_keys: set[str]) -> str | None:
    """`- 狙う兆候:` の値から測る名前。表に当たらなければ `None`。"""
    return _first_name(line, set(METRIC_NAMES) | set(material.SIGNAL_KINDS) | rule_keys)


def _rule_key(value: str) -> str | None:
    quoted = re.findall(r"`([^`]+)`", value)
    key = (quoted[0] if quoted else value).strip()
    return key or None


def evidence_of(fields: dict[str, str], rule_names: set[str], signal_rules: set[str]) -> Evidence:
    target = fields.get(taskfile.INTERVENTION_TARGET, "") or "-"
    signal_line = fields.get(taskfile.INTERVENTION_SIGNAL, "")
    if target in taskfile.INTERVENTION_RULED:
        key = _rule_key(fields.get(taskfile.INTERVENTION_RULE_KEY, "")) or _first_name(signal_line, rule_names)
        if key is not None:
            return Evidence(RULE, key)
    name = resolve_signal(signal_line, signal_rules)
    return Evidence(SIGNAL, name) if name is not None else Evidence(UNMEASURED, target)


def _due_days(line: str) -> int:
    m = re.search(r"(\d+)\s*日", line)
    return int(m.group(1)) if m else DEFAULT_DUE_DAYS


def interventions(issues: list[beads.Issue], rule_names: set[str], signal_rules: set[str]) -> list[Intervention]:
    found: list[Intervention] = []
    for issue in issues:
        if issue.status != "closed" or beads.CANCELLED_LABEL in issue.labels:
            continue
        description = str(issue.raw.get("description") or "")
        fields = taskfile.intervention(description)
        registered = beads.parse_time(issue.raw.get("created_at"))
        shipped = beads.parse_time(issue.raw.get("closed_at"))
        if fields is None or registered is None or shipped is None:
            continue
        metadata = issue.raw.get("metadata")
        metadata = metadata if isinstance(metadata, dict) else {}
        viewpoint = str(metadata.get(beads.FROM_DRAFT_KEY) or "") or taskfile.draft_viewpoint(description) or "-"
        found.append(
            Intervention(
                beads.to_task_id(issue.bd_id),
                evidence_of(fields, rule_names, signal_rules),
                registered,
                shipped,
                shipped + timedelta(days=_due_days(fields.get(taskfile.INTERVENTION_DUE, ""))),
                viewpoint,
                fields.get(taskfile.INTERVENTION_TARGET, "") or "-",
            )
        )
    return found


def _shipped(events: list[metrics.Event], start: datetime, end: datetime) -> int:
    return sum(1 for e in events if e.kind == "ship" and e.fields.get("result") == "SHIPPED" and start <= e.at < end)


def measure(
    name: str, events: list[metrics.Event], denials: list[Denial], start: datetime, end: datetime
) -> Measure | None:
    """集計期間 `[start, end)` の値。値が読めなければ `None`。"""
    if name in METRIC_NAMES:
        value = metrics.leading_number(metrics.column_between(events, start, end)[name])
        shipped = _shipped(events, start, end)
        if value is None:
            return None
        if name in COUNT_METRICS:
            value = value / shipped if shipped else 0.0
        return Measure(value, shipped)
    if name in material.SIGNAL_KINDS:
        latest: dict[str, str] = {}
        for e in events:
            if e.kind == material.GATE_EVENT and start <= e.at < end:
                latest[e.task] = str(e.fields.get("signals") or "")
        hits = sum(1 for s in latest.values() if name in s.split("・"))
        return Measure(hits / len(latest) if latest else 0.0, len(latest))
    shipped = _shipped(events, start, end)
    count = sum(1 for d in denials if d.rule == name and not d.log_only and start <= d.at < end)
    return Measure(count / shipped if shipped else 0.0, shipped)


def _lower_is_better(name: str) -> bool:
    return name not in metrics.LOWER_IS_WORSE


def compare(name: str, baseline: Measure, current: Measure) -> str:
    better = (baseline.value - current.value) if _lower_is_better(name) else (current.value - baseline.value)
    if baseline.value == 0:
        return NO_EFFECT if better == 0 else (HELPED if better > 0 else HURT)
    change = better / baseline.value
    if change >= EFFECT_MARGIN:
        return HELPED
    if change <= -EFFECT_MARGIN:
        return HURT
    return NO_EFFECT


def _test_file(name: str) -> str | None:
    m = _TEST_FILE.match(name)
    return m.group(1).strip() if m else None


def firings(key: str, denials: list[Denial], events: list[metrics.Event]) -> list[Firing]:
    """規則のキー `key` の発火（時刻の順）。"""
    found = [Firing(d.at, d.stream) for d in denials if key in (d.rule, d.hook)]
    for e in events:
        tests = e.fields.get("tests")
        if e.kind != "verify" or e.fields.get("result") not in metrics.VERIFY_FAILED_RESULTS or not isinstance(tests, dict):
            continue
        if any(_test_file(str(name)) == key for name in tests):
            found.append(Firing(e.at, e.task))
    return sorted(found, key=lambda f: f.at)


def passed_count(fired: list[Firing], every: list[Firing]) -> int:
    """`fired` のうち、`every` に同じ流れの次の発火が `REFIRE_WINDOW` 以内に無いものの数。"""
    times: dict[str, list[datetime]] = {}
    for f in every:
        times.setdefault(f.stream, []).append(f.at)
    passed = 0
    for f in fired:
        stream = times.get(f.stream, [])
        i = bisect.bisect_right(stream, f.at)
        if i == len(stream) or stream[i] > f.at + REFIRE_WINDOW:
            passed += 1
    return passed


def _judge_rule(evidence: Evidence, members: tuple[Intervention, ...], every: list[Firing]) -> Judgement:
    start = min(m.shipped for m in members)
    end = max(m.due for m in members)
    fired = [f for f in every if start <= f.at < end]
    if not fired:
        return Judgement(evidence, members, "発火=0", "通過=-", REVERT, NO_FIRING)
    rate = passed_count(fired, every) / len(fired)
    outcome, reason = (KEEP, "-") if rate >= PASS_RATE_MIN else (REVERT, LOW_PASS)
    return Judgement(evidence, members, f"発火={len(fired)}", f"通過={round(rate, 3):g}", outcome, reason)


def _judge_signal(
    evidence: Evidence, members: tuple[Intervention, ...], events: list[metrics.Event], denials: list[Denial]
) -> Judgement:
    window = timedelta(days=WINDOW_DAYS)
    first = min(m.registered for m in members)
    last = max(m.due for m in members)
    baseline = measure(evidence.name, events, denials, first - window, first)
    current = measure(evidence.name, events, denials, last - window, last)
    shown = (baseline.shown() if baseline else "-", current.shown() if current else "-")
    if baseline is None or current is None or min(baseline.denominator, current.denominator) < MIN_DENOMINATOR:
        return Judgement(evidence, members, *shown, REVERT, TOO_FEW)
    verdict = compare(evidence.name, baseline, current)
    return Judgement(evidence, members, *shown, KEEP if verdict == HELPED else REVERT, verdict)


def judge(
    issues: list[beads.Issue], events: list[metrics.Event], denials: list[Denial], now: datetime, days: int
) -> list[Judgement]:
    signal_rules = {d.rule for d in denials}
    rule_names = {r for rules in hook_rules.RULES.values() for r in rules} | set(hook_rules.RULES)
    rule_names |= signal_rules | {d.hook for d in denials}
    skipped = reverts_named(issues)
    due = sorted(
        (
            i
            for i in interventions(issues, rule_names, signal_rules)
            if now - timedelta(days=days) < i.due <= now and i.task_id not in skipped
        ),
        key=lambda i: (i.due, i.task_id),
    )
    groups: dict[Evidence, list[Intervention]] = {}
    for i in due:
        groups.setdefault(i.evidence, []).append(i)
    judged: list[Judgement] = []
    for evidence, listed in groups.items():
        members = tuple(listed)
        if evidence.kind == RULE:
            judged.append(_judge_rule(evidence, members, firings(evidence.name, denials, events)))
        elif evidence.kind == SIGNAL:
            judged.append(_judge_signal(evidence, members, events, denials))
        else:
            judged.append(Judgement(evidence, members, "-", "-", REVERT, UNMEASURABLE))
    return judged


def reverts_named(issues: list[beads.Issue]) -> set[str]:
    """どれかの課題の metadata `reverts` に名指された ID と、`reverts` を持つ課題の ID（状態を問わない）。"""
    found: set[str] = set()
    for issue in issues:
        metadata = issue.raw.get("metadata")
        value = metadata.get(beads.REVERTS_KEY) if isinstance(metadata, dict) else None
        if value:
            found.add(beads.to_task_id(issue.bd_id))
            found |= {x.strip().upper() for x in str(value).split(",") if x.strip()}
    return found


def read_denials(root: str) -> list[Denial]:
    """共有の git dir の hook の拒否の記録のうち、時刻と `rule` の読める行（log-only の行も印つきで含める）。"""
    found: list[Denial] = []
    for row in hook_rules.denial_rows(root):
        at = beads.parse_time(row.get("at"))
        rule = row.get("rule")
        if at is None or at.tzinfo is None or not isinstance(rule, str):
            continue
        agent = row.get(ledger.DENIAL_AGENT_KEY)
        stream = agent if isinstance(agent, str) and agent else str(row.get("actor") or "-")
        log_only = row.get(ledger.DENIAL_MODE_KEY) == ledger.DENIAL_LOG_ONLY
        found.append(Denial(at, str(row.get("hook") or ""), rule, stream, log_only))
    return found


def print_section(root: str, now: datetime, days: int) -> None:
    print()
    print(f"===== {SECTION_TITLE} =====")
    issues = draft_fate.read_issues(root)
    if issues is None:
        return
    try:
        events, _ = metrics.read_events(ledger.ledger_root(cwd=root))
    except (gitinfo.GitCommandError, OSError):
        events = []
    print("\n".join(section_lines(judge(issues, events, read_denials(root), now, days))))


def section_lines(judged: list[Judgement]) -> list[str]:
    if not judged:
        return ["EMPTY"]
    lines = [
        f"INTERVENTION\t{m.task_id}\t{j.evidence.label}\t{j.value1}\t{j.value2}\t{j.outcome}\t{j.reason}"
        for j in judged
        for m in j.members
    ]
    for j in judged:
        if j.outcome != REVERT:
            continue
        ids = ",".join(m.task_id for m in j.members)
        targets = ",".join(dict.fromkeys(m.target for m in j.members))
        viewpoints = {m.viewpoint for m in j.members}
        viewpoint = viewpoints.pop() if len(viewpoints) == 1 else "-"
        lines.append(f"REVERT\t{j.evidence.label}\t{ids}\t{j.reason}\t{targets}\t{viewpoint}")
    return lines
