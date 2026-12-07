#!/usr/bin/env python3
"""architecture_map.py の自己テスト。架空の小さな入力だけを使う。

使い方: python3 architecture_map_selftest.py
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import architecture_map as am  # noqa: E402

COMMIT = "0123456789abcdef0123456789abcdef01234567"

DEFINITION = """
overview = "架空の店の注文サービス。API が注文を受け、領域の層が処理し、基盤の層が保存する。"
forbidden_prefixes = ["shop-edge:"]

[[boxes]]
id = "app"
summary = "外からの要求を受ける"
purpose = "外の形式を内側へ持ち込まないため"

  [[boxes.children]]
  id = "api"
  summary = "要求を受けて領域へ渡す"
  paths = ["src/api/**"]

[[boxes]]
id = "core"
summary = "注文の決まりを持つ"

  [[boxes.children]]
  id = "domain"
  summary = "注文を扱う"
  paths = ["src/domain/**"]

[[boxes]]
id = "platform"
summary = "保存を受け持つ"

  [[boxes.children]]
  id = "db"
  summary = "表へ書く"
  paths = ["src/infra/**"]

[[edges]]
from = "api"
to = "domain"
label = "import"
"""

LANE_TABLE = """[[lanes]]
id = "back"
title = "サーバー側"
kind = "runtime"

"""


def with_lanes(body, table=LANE_TABLE):
    return body.replace("[[boxes]]", table + "[[boxes]]", 1)

RULES = [
    {
        "name": "shop-edge:domain",
        "from": {"path": "^src/domain/"},
        "to": {"pathNot": "^src/(?:infra|domain)/"},
    },
    {"name": "other-rule", "from": {"path": "^src/api/"}, "to": {"pathNot": "^src/(?:domain)/"}},
]

FILES = {
    "src/api/routes/a.ts": ["src/domain/order/o.ts"],
    "src/api/routes/b.ts": [],
    "src/domain/order/o.ts": ["src/domain/order/p.ts", "src/infra/db/d.ts"],
    "src/domain/order/p.ts": [],
    "src/infra/db/d.ts": [],
    "src/infra/db/e.ts": [],
}


def depcruise(files, rules=RULES, extra_deps=None):
    modules = []
    for source, targets in files.items():
        deps = [{"resolved": t} for t in targets]
        deps += [{"resolved": "fs", "coreModule": True}, {"resolved": "node_modules/x/i.js"}]
        modules.append({"source": source, "dependencies": deps})
    return {"modules": modules, "summary": {"ruleSetUsed": {"forbidden": rules}}}


def definition(text=DEFINITION):
    return tomllib.loads(text)


def run(files, text=DEFINITION, rules=RULES, root=None):
    return am.build(definition(text), depcruise(files, rules), COMMIT, None, root)


def kinds(doc):
    return [f["kind"] for f in doc["findings"]]


def small_boxes(doc):
    return [s for big in doc["boxes"] for mid in big.get("children", []) for s in mid["children"]]


def read_bytes(path):
    with open(path, "rb") as handle:
        return handle.read()


def conserved(doc, files):
    """入力の全ファイルが小のモジュールに属し、入力の全依存が実際のエッジか閉じた本数に残る"""
    owner = {}
    for small in small_boxes(doc):
        for path in files:
            if any(am.glob_match(p, path) for p in small["paths"]):
                owner[path] = small["id"]
    if set(owner) != set(files):
        return False
    pairs = {(s, t) for s, targets in files.items() for t in targets if t in files}
    closed = sum(1 for s, t in pairs if owner[s] == owner[t])
    return sum(e["count"] for e in doc["edges"]["actual"]) + closed == len(pairs)


END = "2026-11-29T12:00:00+09:00"
API, DOM, DB = "src/api/routes/a.ts", "src/domain/order/o.ts", "src/infra/db/d.ts"
CYCLE_EDGE = '\n[[edges]]\nfrom = "domain"\nto = "api"\n'
CYCLE_FILES = {**FILES, "src/domain/order/p.ts": ["src/api/routes/b.ts"]}


def at(days_ago):
    return (datetime.fromisoformat(END) - timedelta(days=days_ago)).isoformat()


def repeat(count, paths, days_ago=1, subject=""):
    return [(at(days_ago), list(paths), subject) for _ in range(count)]


def history(commits, complete=True, end=END, shallow=False):
    return {"end": end, "complete": complete, "shallow": shallow, "commits": list(commits)}


def measures_table(days=30, max_boxes=2, cycle=3, co=3, dependents=1, base=3, gap=3, kinds=None):
    kinds_line = "" if kinds is None else f"kinds = {json.dumps(kinds)}\n"
    return (
        f"\n[measures]\ndays = {days}\nmax_commit_boxes = {max_boxes}\n{kinds_line}"
        f"[measures.cycle]\nmin_commits = {cycle}\n"
        f"[measures.hidden-coupling]\nmin_co_changes = {co}\n"
        f"[measures.unstable-base]\nmin_dependents = {dependents}\nmin_commits = {base}\n"
        f"[measures.reason-gap]\nmin_commits = {gap}\n"
    )


def measured_doc(commits, files=FILES, text=DEFINITION, table=None, complete=True, outcomes=None, shallow=False):
    text += measures_table() if table is None else table
    doc, _ = am.build(definition(text), depcruise(files), COMMIT, None, None, history(commits, complete, shallow=shallow), outcomes)
    return doc


TASK_PATTERN = r"^(T-\d+):"
LONG_AGO = "2026-01-01T00:00:00+09:00"


def outcome_table(min_tasks=1, percent=50, pattern=TASK_PATTERN, **kw):
    table = measures_table(**kw).replace("[measures]\n", f"[measures]\ntask_pattern = '{pattern}'\n", 1)
    return table + f"[measures.outcome]\nmin_tasks = {min_tasks}\nmin_rework_percent = {percent}\n"


def task_commits(first, count, paths, days_ago=1):
    return [(at(days_ago), list(paths), f"T-{first + i}: 作った題") for i in range(count)]


def outcome_input(rounds, since=LONG_AGO):
    return {"since": datetime.fromisoformat(since), "rounds": rounds}


def outcome_signs(commits, rounds, since=LONG_AGO, **kw):
    doc = measured_doc(commits, table=outcome_table(**kw), outcomes=outcome_input(rounds, since))
    return doc, signs_of(doc, "outcome")


def run_cli(tmp, definition_name, output, root, *extra):
    done = subprocess.run(
        [sys.executable, os.path.join(HERE, "architecture_map.py"), "--definition", os.path.join(tmp, definition_name),
         "--dependencies", os.path.join(tmp, "dep.json"), "--output", os.path.join(tmp, output), "--root", root, *extra],
        capture_output=True, text=True,
    )
    return done.returncode, done.stderr


def signs_of(doc, kind):
    return [s for s in doc["measures"]["signs"] if s["kind"] == kind]


def only_ints(value):
    if isinstance(value, bool) or isinstance(value, float):
        return False
    if isinstance(value, dict):
        return all(only_ints(v) for v in value.values())
    if isinstance(value, list):
        return all(only_ints(v) for v in value)
    return True


class ArchitectureMapTest(unittest.TestCase):
    def test_clean_input_has_no_findings_and_conserves_every_import(self):
        doc, stats = run(FILES)
        self.assertEqual(doc["findings"], [])
        self.assertEqual(
            doc["edges"]["actual"],
            [
                {"from": "src/api/routes", "to": "src/domain/order", "count": 1},
                {"from": "src/domain/order", "to": "src/infra/db", "count": 1},
            ],
        )
        self.assertEqual(stats["closed"], 1)
        self.assertEqual(stats["actual"] + stats["closed"] + stats["dropped"], stats["pairs"])
        self.assertTrue(conserved(doc, FILES))
        self.assertEqual(doc["boxes"][0]["children"][0]["children"][0]["paths"], ["src/api/routes/*"])
        self.assertEqual(doc["boxes"][0]["paths"], ["src/api/**"])
        self.assertEqual(doc["boxes"][0]["purpose"], "外の形式を内側へ持ち込まないため")
        self.assertTrue(doc["overview"].startswith("架空の店"))

    def test_conservation_check_fails_when_one_import_is_dropped(self):
        doc, _ = run(FILES)
        broken = copy.deepcopy(doc)
        broken["edges"]["actual"] = broken["edges"]["actual"][1:]
        self.assertFalse(conserved(broken, FILES))
        shortened = copy.deepcopy(doc)
        shortened["boxes"][0]["children"][0]["children"] = []
        self.assertFalse(conserved(shortened, FILES))

    def test_undeclared_import_is_an_error_at_the_declaring_level(self):
        files = {**FILES, "src/api/routes/b.ts": ["src/infra/db/e.ts"]}
        doc, _ = run(files)
        self.assertEqual(kinds(doc), ["undeclared-edge"])
        finding = doc["findings"][0]
        self.assertEqual((finding["from"], finding["to"], finding["count"]), ("app", "platform", 1))
        self.assertEqual(finding["sample"], {"from": "src/api/routes/b.ts", "to": "src/infra/db/e.ts"})
        self.assertEqual(finding["severity"], "error")

    def test_unmapped_file_is_an_error(self):
        doc, _ = run({**FILES, "src/misc/x.ts": []})
        self.assertEqual(kinds(doc), ["unmapped-file"])
        self.assertEqual(doc["findings"][0]["path"], "src/misc/x.ts")

    def test_intended_edge_is_read_from_the_named_rule_only(self):
        doc, _ = run(FILES)
        intended = {(e["from"], e["to"]): e for e in doc["edges"]["intended"]}
        self.assertEqual(intended[("src/domain/order", "src/infra/db")]["origin"], "shop-edge:domain")
        self.assertEqual(intended[("api", "domain")]["origin"], "definition")
        self.assertEqual(len(intended), 2)

    def test_intended_edge_carries_the_written_reason_only(self):
        reason = "注文の受け付けは領域の決まりを呼ぶ。逆向きは許さない"
        text = DEFINITION.replace('label = "import"', f'label = "import"\nreason = "{reason}"')
        doc, _ = run(FILES, text)
        intended = {(e["from"], e["to"]): e for e in doc["edges"]["intended"]}
        self.assertEqual(intended[("api", "domain")]["reason"], reason)
        self.assertEqual(intended[("api", "domain")]["label"], "import")
        self.assertNotIn("reason", intended[("src/domain/order", "src/infra/db")])
        self.assertEqual(doc["findings"], [])
        plain, _ = run(FILES)
        self.assertNotIn("reason", plain["edges"]["intended"][0])
        exact = DEFINITION.replace('label = "import"', 'reason = "' + "あ" * am.REASON_MAX + '"')
        doc, _ = run(FILES, exact)
        self.assertEqual(len(doc["edges"]["intended"][0]["reason"]), am.REASON_MAX)

    def test_malformed_reason_stops_the_definition(self):
        for value in ('"一行目\\n二行目"', '"' + "あ" * (am.REASON_MAX + 1) + '"', "3", '"  "'):
            with self.subTest(value=value):
                text = DEFINITION.replace('label = "import"', f"reason = {value}")
                with self.assertRaises(am.DefinitionError):
                    am.parse_definition(definition(text))

    def test_unused_intended_edge_is_a_warning(self):
        text = DEFINITION + '\n[[edges]]\nfrom = "api"\nto = "db"\n'
        doc, _ = run(FILES, text)
        self.assertEqual(kinds(doc), ["unused-intended-edge"])
        self.assertEqual(doc["findings"][0]["severity"], "warn")

    def test_hidden_file_needs_the_dot_path_in_the_medium_box(self):
        files = {**FILES, "src/domain/order/.hidden.ts": []}
        doc, _ = run(files)
        self.assertEqual([(f["kind"], f["path"]) for f in doc["findings"]], [("unmapped-file", "src/domain/order/.hidden.ts")])
        order = next(s for s in small_boxes(doc) if s["id"] == "src/domain/order")
        self.assertEqual(order["paths"], ["src/domain/order/*", "src/domain/order/.*"])
        fixed = DEFINITION.replace('paths = ["src/domain/**"]', 'paths = ["src/domain/**", "src/domain/*/.*"]')
        doc, _ = run(files, fixed)
        self.assertEqual(doc["findings"], [])

    def test_other_finding_kinds(self):
        overlapping = DEFINITION.replace('paths = ["src/infra/**"]', 'paths = ["src/infra/**", "src/api/**"]')
        doc, _ = run(FILES, overlapping)
        self.assertIn("overlapping-file", kinds(doc))
        split = DEFINITION.replace('paths = ["src/api/**"]', 'paths = ["src/api/**", "src/infra/db/d.ts"]').replace(
            'paths = ["src/infra/**"]', 'paths = ["src/infra/db/e.ts"]'
        )
        doc, _ = run(FILES, split)
        self.assertIn("split-directory", kinds(doc))
        empty = DEFINITION.replace('paths = ["src/infra/**"]', 'paths = ["src/nothing/**"]')
        doc, _ = run(FILES, empty)
        self.assertIn("empty-box", kinds(doc))
        linked = DEFINITION.replace('summary = "要求を受けて領域へ渡す"', 'summary = "要求を受けて領域へ渡す"\n  links = { adr = ["docs/nope.md"] }')
        with tempfile.TemporaryDirectory() as root:
            doc, _ = run(FILES, linked, root=root)
        self.assertIn("missing-link", kinds(doc))

    def test_cli_exit_codes_and_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = {name: os.path.join(tmp, name) for name in ("def.toml", "dep.json", "map.json", "bad.toml")}
            with open(paths["def.toml"], "w", encoding="utf-8") as handle:
                handle.write(DEFINITION)
            with open(paths["bad.toml"], "w", encoding="utf-8") as handle:
                handle.write(DEFINITION.replace('id = "api"', 'id = "a pi"'))
            paths["long.toml"] = os.path.join(tmp, "long.toml")
            with open(paths["long.toml"], "w", encoding="utf-8") as handle:
                handle.write(DEFINITION.replace('label = "import"', 'reason = "' + "あ" * (am.REASON_MAX + 1) + '"'))

            def cli(files, definition_path=paths["def.toml"]):
                with open(paths["dep.json"], "w", encoding="utf-8") as handle:
                    json.dump(depcruise(files), handle)
                return subprocess.run(
                    [sys.executable, os.path.join(HERE, "architecture_map.py"), "--definition", definition_path,
                     "--dependencies", paths["dep.json"], "--output", paths["map.json"], "--commit", COMMIT, "--root", tmp],
                    capture_output=True, text=True,
                ).returncode

            self.assertEqual(cli(FILES), 0)
            first = read_bytes(paths["map.json"])
            self.assertEqual(cli(FILES), 0)
            self.assertEqual(first, read_bytes(paths["map.json"]))
            self.assertEqual(cli({**FILES, "src/misc/x.ts": []}), 1)
            self.assertIn(b"unmapped-file", read_bytes(paths["map.json"]))
            before = read_bytes(paths["map.json"])
            self.assertEqual(cli(FILES, paths["bad.toml"]), 2)
            self.assertEqual(before, read_bytes(paths["map.json"]))
            self.assertEqual(cli(FILES, paths["long.toml"]), 2)
            self.assertEqual(before, read_bytes(paths["map.json"]))

    def test_lanes_are_written_at_their_positions(self):
        body = DEFINITION
        for name in ("app", "core", "platform"):
            body = body.replace(f'id = "{name}"', f'id = "{name}"\nlane = "back"')
        text = with_lanes(body)
        doc, _ = run(FILES, text)
        self.assertEqual(
            list(doc), ["version", "source", "overview", "lanes", "boxes", "edges", "findings"]
        )
        self.assertEqual(doc["lanes"], [{"id": "back", "kind": "runtime", "title": "サーバー側"}])
        self.assertEqual(list(doc["boxes"][0])[:2], ["id", "summary"])
        keys = list(doc["boxes"][0])
        self.assertEqual(doc["boxes"][0]["lane"], "back")
        self.assertLess(keys.index("lane"), keys.index("children"))
        text = text.replace(
            '[[edges]]',
            '[[boxes]]\nid = "ext"\nsummary = "外の店"\nexternal = true\nlane = "out"\n\n[[edges]]',
        ).replace("[[boxes]]", '[[lanes]]\nid = "out"\nkind = "external"\n\n[[boxes]]', 1)
        doc, _ = run(FILES, text)
        ext = doc["boxes"][-1]
        self.assertEqual(list(ext), ["id", "summary", "paths", "external", "lane"])
        self.assertEqual([lane["id"] for lane in doc["lanes"]], ["back", "out"])

    def test_definition_without_lanes_keeps_the_same_output(self):
        doc, _ = run(FILES)
        self.assertNotIn("lanes", doc)
        for big in doc["boxes"]:
            self.assertNotIn("lane", big)

    def test_broken_lanes_are_rejected(self):
        def lane_all(extra=""):
            body = DEFINITION
            for name in ("app", "core", "platform"):
                body = body.replace(f'id = "{name}"', f'id = "{name}"\nlane = "back"')
            return with_lanes(body, LANE_TABLE + extra)

        run(FILES, lane_all())
        for bad in (
            with_lanes(DEFINITION),
            DEFINITION.replace('id = "app"', 'id = "app"\nlane = "back"'),
            lane_all().replace('lane = "back"', 'lane = "ghost"', 1),
            lane_all().replace('id = "core"\nlane = "back"', 'id = "core"'),
            lane_all().replace('kind = "runtime"', 'kind = "weird"'),
            lane_all().replace('id = "back"', 'id = "a b"'),
            lane_all('[[lanes]]\nid = "back"\nkind = "crosscut"\n\n'),
            lane_all('[[lanes]]\nid = "empty"\nkind = "crosscut"\n\n'),
            lane_all().replace('summary = "保存を受け持つ"', 'summary = "保存を受け持つ"\nexternal = true'),
            lane_all().replace('id = "api"', 'id = "api"\nlane = "back"'),
        ):
            with self.assertRaises(am.DefinitionError):
                run(FILES, bad)

    def test_entrypoints_are_picked_by_name_order_and_human_wins(self):
        doc, _ = run(FILES)
        self.assertNotIn("entrypoints", json.dumps(doc))
        files = {
            **FILES,
            "src/api/main.ts": [],
            "src/api/api.ts": [],
            "src/domain/index.ts": [],
            "src/domain/domain.ts": [],
            "src/infra/infra.ts": [],
        }
        doc, _ = run(files)
        self.assertEqual(doc["findings"], [])
        self.assertEqual(doc["boxes"][0]["children"][0]["entrypoints"], ["src/api/api.ts"])
        self.assertEqual(doc["boxes"][0]["entrypoints"], ["src/api/api.ts"])
        self.assertEqual(doc["boxes"][1]["children"][0]["entrypoints"], ["src/domain/index.ts"])
        self.assertEqual(doc["boxes"][2]["children"][0]["entrypoints"], ["src/infra/infra.ts"])
        smalls = {s["id"]: s for s in small_boxes(doc)}
        self.assertEqual(smalls["src/api"]["entrypoints"], ["src/api/api.ts"])
        self.assertNotIn("entrypoints", smalls["src/api/routes"])
        written = DEFINITION.replace(
            'paths = ["src/api/**"]', 'paths = ["src/api/**"]\n  entrypoints = ["src/api/main.ts", "src/api/routes/a.ts"]'
        )
        doc, _ = run(files, written)
        self.assertEqual(doc["boxes"][0]["children"][0]["entrypoints"], ["src/api/main.ts", "src/api/routes/a.ts"])
        self.assertEqual(list(doc["boxes"][0]["children"][0])[:4], ["id", "summary", "paths", "entrypoints"])

    def test_broken_entrypoints_are_rejected(self):
        files = {**FILES, "src/api/main.ts": []}
        mid = 'paths = ["src/api/**"]'
        for bad in (
            DEFINITION.replace(mid, mid + '\n  entrypoints = []'),
            DEFINITION.replace(mid, mid + '\n  entrypoints = "src/api/main.ts"'),
            DEFINITION.replace(mid, mid + '\n  entrypoints = ["src/api/*.ts"]'),
            DEFINITION.replace(mid, mid + '\n  entrypoints = ["./src/api/main.ts"]'),
            DEFINITION.replace(mid, mid + '\n  entrypoints = ["src/domain/order/o.ts"]'),
            DEFINITION.replace(mid, mid + '\n  entrypoints = ["src/api/none.ts"]'),
            DEFINITION.replace('id = "app"', 'id = "app"\nentrypoints = ["src/domain/order/o.ts"]'),
        ):
            with self.assertRaises(am.DefinitionError):
                run(files, bad)
        external = with_lanes(DEFINITION.replace('id = "platform"', 'id = "platform"\nexternal = true\nentrypoints = ["a.ts"]'))
        with self.assertRaises(am.DefinitionError):
            run(files, external)

    def test_broken_definition_is_rejected(self):
        for bad in (
            DEFINITION.replace('paths = ["src/api/**"]', 'paths = ["./src/api/**"]'),
            DEFINITION.replace('paths = ["src/api/**"]', 'paths = ["src/{a,b}/**"]'),
            DEFINITION.replace('id = "db"', 'id = "api"'),
            DEFINITION.replace('to = "domain"', 'to = "ghost"'),
            "boxes = []",
            DEFINITION.replace('summary = "要求を受けて領域へ渡す"', 'summary = "要求を受けて領域へ渡す"\n  links = "docs/x.md"'),
            DEFINITION.replace('summary = "要求を受けて領域へ渡す"', 'summary = "要求を受けて領域へ渡す"\n  links = { adr = "docs/x.md" }'),
            DEFINITION.replace('summary = "要求を受けて領域へ渡す"', 'summary = "要求を受けて領域へ渡す"\n  links = { terms = "x" }'),
            DEFINITION.replace('summary = "要求を受けて領域へ渡す"', 'summary = "要求を受けて領域へ渡す"\n  aliases = "old"'),
            DEFINITION.replace('label = "import"', 'label = 3'),
        ):
            with self.assertRaises(am.DefinitionError):
                run(FILES, bad)

    def test_cycle_sign_appears_at_the_threshold_and_carries_its_edges(self):
        doc = measured_doc(repeat(3, [API]), CYCLE_FILES, DEFINITION + CYCLE_EDGE)
        self.assertEqual(
            signs_of(doc, "cycle"),
            [
                {
                    "kind": "cycle",
                    "boxes": ["api", "domain"],
                    "remedies": ["split-boundary", "invert-dependency", "fix-definition"],
                    "edges": [{"from": "api", "to": "domain", "count": 1}, {"from": "domain", "to": "api", "count": 1}],
                    "commits": 3,
                }
            ],
        )
        below = measured_doc(repeat(2, [API]), CYCLE_FILES, DEFINITION + CYCLE_EDGE)
        self.assertEqual(signs_of(below, "cycle"), [])
        acyclic = measured_doc(repeat(5, [API]))
        self.assertEqual(signs_of(acyclic, "cycle"), [])

    def test_hidden_coupling_ignores_wide_commits_but_counts_them_elsewhere(self):
        pair = [API, DB]
        wide = [API, DOM, DB]
        doc = measured_doc(repeat(3, pair) + repeat(4, wide))
        coupling = signs_of(doc, "hidden-coupling")
        self.assertEqual(
            coupling,
            [{"kind": "hidden-coupling", "boxes": ["api", "db"], "remedies": ["declare-contract", "merge-boxes"], "coChanges": 3}],
        )
        self.assertEqual(signs_of(measured_doc(repeat(2, pair) + repeat(4, wide)), "hidden-coupling"), [])
        base = signs_of(measured_doc(repeat(3, pair) + repeat(4, wide), table=measures_table(dependents=1, base=7)), "unstable-base")
        self.assertEqual([(s["boxes"], s["commits"]) for s in base], [(["db"], 7)])

    def test_hidden_coupling_needs_no_edge_in_either_direction(self):
        doc = measured_doc(repeat(5, [API, DOM]))
        self.assertEqual(signs_of(doc, "hidden-coupling"), [])

    def test_unstable_base_needs_both_thresholds(self):
        text = DEFINITION + '\n[[edges]]\nfrom = "api"\nto = "db"\n'
        files = {**FILES, "src/api/routes/b.ts": ["src/infra/db/e.ts"]}
        doc = measured_doc(repeat(3, [DB]), files, text, measures_table(dependents=2))
        self.assertEqual(
            signs_of(doc, "unstable-base"),
            [{"kind": "unstable-base", "boxes": ["db"], "remedies": ["separate-stable-part"], "dependents": 2, "commits": 3}],
        )
        self.assertEqual(signs_of(measured_doc(repeat(2, [DB]), files, text, measures_table(dependents=2)), "unstable-base"), [])
        self.assertEqual(signs_of(measured_doc(repeat(3, [DB]), files, text, measures_table(dependents=3)), "unstable-base"), [])

    def test_reason_gap_skips_boxes_with_an_adr_link(self):
        doc = measured_doc(repeat(3, [DOM]))
        self.assertEqual(
            signs_of(doc, "reason-gap"),
            [{"kind": "reason-gap", "boxes": ["domain"], "remedies": ["link-adr"], "commits": 3}],
        )
        linked = DEFINITION.replace('summary = "注文を扱う"', 'summary = "注文を扱う"\nlinks = { adr = ["docs/a.md"] }')
        self.assertEqual(signs_of(measured_doc(repeat(3, [DOM]), text=linked), "reason-gap"), [])
        self.assertEqual(signs_of(measured_doc(repeat(2, [DOM])), "reason-gap"), [])

    def test_window_excludes_start_and_includes_end(self):
        commits = repeat(1, [API], 0) + repeat(1, [API], 29) + repeat(1, [API], 30) + repeat(1, [API], 31)
        doc = measured_doc(commits)
        self.assertEqual(doc["measures"]["window"]["commits"], 2)
        self.assertEqual(doc["measures"]["window"]["start"], at(30))
        self.assertEqual(doc["measures"]["window"]["end"], END)
        self.assertEqual(doc["measures"]["window"]["days"], 30)

    def test_window_complete_mirrors_the_history(self):
        self.assertIs(measured_doc([], complete=False)["measures"]["window"]["complete"], False)
        self.assertIs(measured_doc([], complete=True)["measures"]["window"]["complete"], True)

    def test_measures_settings_fall_back_per_key_and_kinds_narrow_the_output(self):
        plain, _ = am.build(definition(), depcruise(FILES), COMMIT, None, None, history(repeat(3, [API, DB])))
        self.assertEqual(plain["measures"]["measured"], [k for k in am.MEASURE_KINDS if k != "outcome"])
        self.assertEqual(plain["measures"]["window"]["days"], 30)
        self.assertEqual(plain["measures"]["signs"], [])
        partial = measured_doc(repeat(3, [API, DB]), table="\n[measures]\ndays = 7\n")
        self.assertEqual(partial["measures"]["window"]["days"], 7)
        self.assertEqual(partial["measures"]["signs"], [])
        narrow = measured_doc(repeat(3, [DOM]), table=measures_table(kinds=["reason-gap", "cycle"]))
        self.assertEqual(narrow["measures"]["measured"], ["cycle", "reason-gap"])
        self.assertEqual([s["kind"] for s in narrow["measures"]["signs"]], ["reason-gap"])

    def test_measures_are_not_written_without_kinds_or_history(self):
        off = measured_doc(repeat(3, [DOM]), table=measures_table(kinds=[]))
        self.assertNotIn("measures", off)
        doc, _ = am.build(definition(), depcruise(FILES), COMMIT, None, None, None)
        self.assertNotIn("measures", doc)

    def test_broken_measures_stop_the_definition(self):
        for bad in (
            "[measures]\ndays = -1",
            "[measures]\ndays = 0",
            '[measures]\ndays = "30"',
            "[measures]\ndays = true",
            "[measures]\nmax_commit_boxes = 0",
            '[measures]\nkinds = ["ghost"]',
            '[measures]\nkinds = ["cycle", "cycle"]',
            '[measures]\nkinds = "cycle"',
            "[measures]\nweird = 1",
            "[measures.ghost]\nmin_commits = 1",
            "[measures.cycle]\nmin_co_changes = 1",
            "[measures.cycle]\nmin_commits = 0",
            "[measures.cycle]\nmin_commits = 1.5",
            '[measures]\ntask_pattern = "("',
            "[measures]\ntask_pattern = 1",
            "[measures.outcome]\nmin_rework_percent = 101",
            "[measures.outcome]\nmin_tasks = 0",
            "[measures.outcome]\nweird = 1",
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(am.DefinitionError):
                    am.parse_definition(definition(DEFINITION + "\n" + bad))

    def test_acknowledged_signs_move_out_of_signs_until_the_evidence_grows(self):
        commits = repeat(3, [API, DOM, DB])

        def doc_with(*acks):
            tables = "".join(
                f'\n[[measures.acknowledged]]\nkind = "{k}"\nboxes = {json.dumps(b)}\ncount = {n}\nreason = "{r}"\n'
                for k, b, n, r in acks
            )
            return measured_doc(commits, CYCLE_FILES, DEFINITION + CYCLE_EDGE, measures_table() + tables)

        base = measured_doc(commits, CYCLE_FILES, DEFINITION + CYCLE_EDGE)
        cycle = signs_of(base, "cycle")[0]
        total = sum(e["count"] for e in cycle["edges"])
        gap = signs_of(base, "reason-gap")[0]
        doc = doc_with(("cycle", ["domain", "api"], total, "意図した輪"), ("reason-gap", ["api"], gap["commits"], "ADR は後で"))
        moved = doc["measures"]["acknowledged"]
        self.assertEqual([(s["kind"], s["boxes"]) for s in moved], [("cycle", ["api", "domain"]), ("reason-gap", ["api"])])
        self.assertEqual(list(moved[0]), [*cycle, "reason", "acknowledgedCount"])
        self.assertEqual((moved[0]["reason"], moved[0]["acknowledgedCount"]), ("意図した輪", total))
        self.assertEqual(signs_of(doc, "cycle"), [])
        self.assertEqual(signs_of(doc, "reason-gap"), [s for s in signs_of(base, "reason-gap") if s["boxes"] != ["api"]])
        self.assertEqual(list(doc["measures"]), ["window", "measured", "signs", "acknowledged", "trend"])
        gone = {("cycle", ("api", "domain")), ("reason-gap", ("api",))}
        self.assertEqual(
            [(s["kind"], s["boxes"]) for s in doc["measures"]["signs"]],
            [(s["kind"], s["boxes"]) for s in base["measures"]["signs"] if (s["kind"], tuple(s["boxes"])) not in gone],
        )

        grown = doc_with(("cycle", ["api", "domain"], total - 1, "増えた"))
        self.assertEqual(signs_of(grown, "cycle"), [cycle])
        self.assertNotIn("acknowledged", grown["measures"])

    def test_acknowledgement_without_a_match_is_reported_and_changes_no_bytes(self):
        ack = '\n[[measures.acknowledged]]\nkind = "hidden-coupling"\nboxes = ["api", "domain"]\ncount = 9\nreason = "もう無い"\n'
        bad = '\n[[measures.acknowledged]]\nkind = "cycle"\nboxes = ["api"]\ncount = -1\nreason = "x"\n'
        with tempfile.TemporaryDirectory() as tmp:
            repo = build_repo(tmp)
            table = measures_table(days=60, max_boxes=3, cycle=1, co=1, dependents=1, base=1, gap=1)
            files = {"plain.toml": DEFINITION + table, "ack.toml": DEFINITION + table + ack, "bad.toml": DEFINITION + table + bad}
            for name, text in files.items():
                with open(os.path.join(tmp, name), "w", encoding="utf-8") as handle:
                    handle.write(text)
            with open(os.path.join(tmp, "dep.json"), "w", encoding="utf-8") as handle:
                json.dump(depcruise(FILES), handle)
            plain_code, plain_err = run_cli(tmp, "plain.toml", "plain.json", repo)
            code, err = run_cli(tmp, "ack.toml", "ack.json", repo)
            self.assertEqual((code, plain_err), (plain_code, ""))
            self.assertEqual(err.splitlines(), ["承知が兆候に引き当たらなかった: hidden-coupling api,domain"])
            self.assertEqual(read_bytes(os.path.join(tmp, "ack.json")), read_bytes(os.path.join(tmp, "plain.json")))
            code, _ = run_cli(tmp, "bad.toml", "bad.json", repo)
            self.assertEqual(code, 2)
            self.assertFalse(os.path.exists(os.path.join(tmp, "bad.json")))

    def test_trend_recounts_each_point_with_the_commits_up_to_it(self):
        commits = [(at(d), [API], "") for d in (1, 8, 15, 22)]
        doc = measured_doc(commits)
        trend = doc["measures"]["trend"]
        self.assertEqual([t["kind"] for t in trend], doc["measures"]["measured"])
        ends = [at(0), at(7), at(14), at(21), at(28)]
        self.assertEqual(ends[0], END)
        for entry in trend:
            self.assertEqual([p["end"] for p in entry["points"]], ends)
            self.assertEqual(list(entry["points"][0]), ["end", "count"])
        by_kind = {t["kind"]: [p["count"] for p in t["points"]] for t in trend}
        self.assertEqual(by_kind["reason-gap"], [1, 1, 0, 0, 0])
        self.assertEqual(by_kind["cycle"], [0, 0, 0, 0, 0])
        self.assertEqual(json.dumps(doc), json.dumps(measured_doc(commits)))

        acked = measured_doc(
            commits,
            table=measures_table() + '\n[[measures.acknowledged]]\nkind = "reason-gap"\nboxes = ["api"]\ncount = 9\nreason = "承知"\n',
        )
        self.assertEqual(signs_of(acked, "reason-gap"), [])
        self.assertEqual([t for t in acked["measures"]["trend"] if t["kind"] == "reason-gap"][0]["points"][0]["count"], 1)

        only = measured_doc(commits, table=measures_table(kinds=["cycle"]))
        self.assertEqual([t["kind"] for t in only["measures"]["trend"]], ["cycle"])

    def test_trend_skips_points_the_shallow_history_cannot_reach(self):
        commits = [(at(22), [API], ""), (at(1), [API], "")]
        deep = measured_doc(commits, table=measures_table(days=10))
        self.assertEqual(len(deep["measures"]["trend"][0]["points"]), 5)
        shallow = measured_doc(commits, table=measures_table(days=10), shallow=True)
        for entry in shallow["measures"]["trend"]:
            self.assertEqual([p["end"] for p in entry["points"]], [at(0), at(7)])
        none = measured_doc(commits, table=measures_table(days=10), shallow=True, complete=False)
        self.assertEqual([p["end"] for p in none["measures"]["trend"][0]["points"]], [at(7)])
        empty = measured_doc([], table=measures_table(days=10), shallow=True, complete=False)
        self.assertNotIn("trend", empty["measures"])

    def test_trend_of_outcome_skips_points_at_or_before_since(self):
        doc = measured_doc(
            task_commits(1, 1, [API]), table=outcome_table(), outcomes=outcome_input({"T-1": 2}, since=at(10))
        )
        by_kind = {t["kind"]: [p["end"] for p in t["points"]] for t in doc["measures"]["trend"]}
        self.assertEqual(by_kind["outcome"], [at(0), at(7)])
        self.assertEqual(by_kind["cycle"], [at(0), at(7), at(14), at(21), at(28)])
        edge = measured_doc(
            task_commits(1, 1, [API]), table=outcome_table(), outcomes=outcome_input({"T-1": 2}, since=at(7))
        )
        self.assertEqual({t["kind"]: [p["end"] for p in t["points"]] for t in edge["measures"]["trend"]}["outcome"], [at(0)])

    def test_broken_acknowledgements_stop_the_definition(self):
        def table(**over):
            fields = {"kind": '"cycle"', "boxes": '["api"]', "count": "1", "reason": '"理由"', **over}
            return "\n[[measures.acknowledged]]\n" + "".join(f"{k} = {v}\n" for k, v in fields.items() if v is not None)

        cases = [
            table(reason='"' + "あ" * 81 + '"'),
            table(reason='"a\\nb"'),
            table(reason='""'),
            table(kind='"ghost"'),
            table(count=None),
            table(reason=None),
            table(boxes=None),
            table(kind=None),
            table(count="-1"),
            table(count="true"),
            table(count="1.5"),
            table(boxes="[]"),
            table(boxes='["api", 1]'),
            table(weird="1"),
            table() + table(),
            table(boxes='["api", "db"]') + table(boxes='["db", "api"]'),
        ]
        for bad in cases:
            with self.subTest(bad=bad):
                with self.assertRaises(am.DefinitionError):
                    am.parse_definition(definition(DEFINITION + bad))
        with self.assertRaises(am.DefinitionError):
            am.parse_definition(definition(DEFINITION + "\n[measures]\nacknowledged = 1\n"))

    def test_signs_stay_out_of_findings_and_follow_the_contract_order(self):
        doc = measured_doc(
            repeat(3, [API, DOM, DB], subject="T-1: 作った題"),
            CYCLE_FILES,
            DEFINITION + CYCLE_EDGE,
            outcome_table(max_boxes=3),
            outcomes=outcome_input({"T-1": 2}),
        )
        self.assertEqual(doc["findings"], [])
        self.assertEqual(list(doc)[-2:], ["findings", "measures"])
        self.assertEqual(list(doc["measures"]), ["window", "measured", "signs", "trend"])
        self.assertEqual(list(doc["measures"]["window"]), ["days", "start", "end", "commits", "complete"])
        self.assertEqual(
            [(s["kind"], s["boxes"]) for s in doc["measures"]["signs"]],
            [
                ("cycle", ["api", "domain"]),
                ("hidden-coupling", ["api", "db"]),
                ("unstable-base", ["api"]),
                ("unstable-base", ["db"]),
                ("unstable-base", ["domain"]),
                ("reason-gap", ["api"]),
                ("reason-gap", ["db"]),
                ("reason-gap", ["domain"]),
                ("outcome", ["api"]),
                ("outcome", ["db"]),
                ("outcome", ["domain"]),
            ],
        )
        keys = {s["kind"]: list(s) for s in doc["measures"]["signs"]}
        self.assertEqual(keys["cycle"], ["kind", "boxes", "remedies", "edges", "commits"])
        self.assertEqual(keys["hidden-coupling"], ["kind", "boxes", "remedies", "coChanges"])
        self.assertEqual(keys["unstable-base"], ["kind", "boxes", "remedies", "dependents", "commits"])
        self.assertEqual(keys["reason-gap"], ["kind", "boxes", "remedies", "commits"])
        self.assertEqual(keys["outcome"], ["kind", "boxes", "remedies", "tasks", "reworked"])
        self.assertTrue(only_ints(doc["measures"]["signs"]))
        self.assertTrue(only_ints({k: v for k, v in doc["measures"]["window"].items() if k not in ("start", "end", "complete")}))

    def test_outcome_counts_each_changed_box_and_writes_only_ids_and_counts(self):
        commits = task_commits(1, 1, [API, DOM]) + task_commits(2, 1, [DOM])
        doc, signs = outcome_signs(commits, {"T-1": 2, "T-2": 1})
        self.assertEqual(
            signs,
            [
                {"kind": "outcome", "boxes": ["api"], "remedies": ["investigate-cause", "add-verification"], "tasks": 1, "reworked": 1},
                {"kind": "outcome", "boxes": ["domain"], "remedies": ["investigate-cause", "add-verification"], "tasks": 2, "reworked": 1},
            ],
        )
        self.assertEqual(list(signs[0]), ["kind", "boxes", "remedies", "tasks", "reworked"])
        self.assertTrue(only_ints(signs))
        self.assertEqual(doc["measures"]["measured"], list(am.MEASURE_KINDS))
        text = json.dumps(doc, ensure_ascii=False)
        for leaked in ("T-1", "T-2", "作った題"):
            self.assertNotIn(leaked, text)

    def test_outcome_threshold_edges_are_at_least(self):
        def sign_count(total, reworked_count):
            commits = task_commits(1, total, [DOM])
            rounds = {f"T-{i + 1}": 2 if i < reworked_count else 1 for i in range(total)}
            return len(outcome_signs(commits, rounds, min_tasks=10, percent=70)[1])

        self.assertEqual(sign_count(9, 9), 0)
        self.assertEqual(sign_count(10, 10), 1)
        self.assertEqual(sign_count(100, 69), 0)
        self.assertEqual(sign_count(100, 70), 1)

    def test_outcome_denominator_is_only_tasks_in_the_input_that_have_commits(self):
        commits = (
            task_commits(1, 2, [DOM])
            + task_commits(99, 1, [DOM])
            + [(at(1), [DOM], "題に ID が無い")]
            + task_commits(7, 1, [DOM], days_ago=40)
        )
        _, signs = outcome_signs(commits, {"T-1": 2, "T-5": 2, "T-7": 2})
        self.assertEqual([(s["boxes"], s["tasks"], s["reworked"]) for s in signs], [(["domain"], 1, 1)])

    def test_outcome_skips_tasks_wider_than_max_commit_boxes(self):
        commits = task_commits(1, 1, [API, DOM]) + task_commits(2, 1, [DOM])
        _, signs = outcome_signs(commits, {"T-1": 2, "T-2": 2}, max_boxes=1)
        self.assertEqual([(s["boxes"], s["tasks"]) for s in signs], [(["domain"], 1)])

    def test_outcome_since_is_written_only_when_later_than_the_window_start(self):
        commits = task_commits(1, 1, [DOM])
        late, _ = outcome_signs(commits, {"T-1": 2}, since="2026-11-20T00:00:00+00:00")
        self.assertEqual(late["measures"]["window"]["outcomeSince"], "2026-11-20T09:00:00+09:00")
        self.assertEqual(list(late["measures"]["window"])[-2:], ["complete", "outcomeSince"])
        self.assertIs(late["measures"]["window"]["complete"], True)
        early, _ = outcome_signs(commits, {"T-1": 2}, since=at(31))
        self.assertNotIn("outcomeSince", early["measures"]["window"])

    def test_outcome_stays_out_without_an_input_and_does_not_change_other_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = build_repo(tmp)
            plain = DEFINITION + measures_table(days=60)
            with_pattern = DEFINITION + outcome_table(days=60)
            for name, text in (("plain.toml", plain), ("pattern.toml", with_pattern)):
                with open(os.path.join(tmp, name), "w", encoding="utf-8") as handle:
                    handle.write(text)
            with open(os.path.join(tmp, "dep.json"), "w", encoding="utf-8") as handle:
                json.dump(depcruise(FILES), handle)
            self.assertEqual(run_cli(tmp, "plain.toml", "a.json", repo)[0], 0)
            self.assertEqual(run_cli(tmp, "pattern.toml", "b.json", repo)[0], 0)
            self.assertEqual(read_bytes(os.path.join(tmp, "a.json")), read_bytes(os.path.join(tmp, "b.json")))
            self.assertNotIn("outcome", json.loads(read_bytes(os.path.join(tmp, "b.json")))["measures"]["measured"])

    def test_outcome_with_a_wrong_input_is_left_out_but_the_map_is_still_written(self):
        good = {"since": LONG_AGO, "tasks": [{"id": "T-1", "rounds": 2}]}
        inputs = {
            "notjson.json": "not json",
            "notasks.json": json.dumps({"since": LONG_AGO}),
            "strrounds.json": json.dumps({"since": LONG_AGO, "tasks": [{"id": "T-1", "rounds": "2"}]}),
            "good.json": json.dumps(good),
        }
        with tempfile.TemporaryDirectory() as tmp:
            repo = build_repo(tmp)
            for name, text in {
                "pattern.toml": DEFINITION + outcome_table(days=60),
                "nopattern.toml": DEFINITION + measures_table(days=60),
                **inputs,
            }.items():
                with open(os.path.join(tmp, name), "w", encoding="utf-8") as handle:
                    handle.write(text)
            with open(os.path.join(tmp, "dep.json"), "w", encoding="utf-8") as handle:
                json.dump(depcruise(FILES), handle)
            baseline, _ = run_cli(tmp, "pattern.toml", "base.json", repo)
            cases = [("pattern.toml", n) for n in ("notjson.json", "notasks.json", "strrounds.json")]
            cases.append(("nopattern.toml", "good.json"))
            for definition_name, input_name in cases:
                with self.subTest(definition=definition_name, input=input_name):
                    code, err = run_cli(tmp, definition_name, "out.json", repo, "--outcomes", os.path.join(tmp, input_name))
                    self.assertEqual(code, baseline)
                    self.assertEqual(len(err.splitlines()), 1)
                    measures = json.loads(read_bytes(os.path.join(tmp, "out.json")))["measures"]
                    self.assertNotIn("outcome", measures["measured"])
                    self.assertNotIn("outcome", [s["kind"] for s in measures["signs"]])
            code, err = run_cli(tmp, "pattern.toml", "ok.json", repo, "--outcomes", os.path.join(tmp, "good.json"))
            self.assertEqual((code, err), (baseline, ""))
            self.assertIn("outcome", json.loads(read_bytes(os.path.join(tmp, "ok.json")))["measures"]["measured"])

    def test_read_outcomes_refuses_wrong_shapes_with_one_line_and_reads_a_right_one(self):
        good = {"since": "2026-11-10T00:00:00+09:00", "tasks": [{"id": "T-1", "rounds": 1}, {"id": "T-2", "rounds": 3}]}
        broken = [
            "not json",
            {"since": good["since"]},
            {"since": good["since"], "tasks": [{"id": "T-1", "rounds": "2"}]},
            {"since": good["since"], "tasks": [{"id": "T-1", "rounds": 0}]},
            {"since": "2026-11-10T00:00:00", "tasks": good["tasks"]},
            {"since": good["since"], "tasks": [{"id": "T-1", "rounds": 1}, {"id": "T-1", "rounds": 2}]},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "outcomes.json")

            def read(payload):
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(payload if isinstance(payload, str) else json.dumps(payload))
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    got = am.read_outcomes(path)
                return got, err.getvalue()

            for payload in broken:
                with self.subTest(payload=payload):
                    got, err = read(payload)
                    self.assertIsNone(got)
                    self.assertEqual(len(err.splitlines()), 1)
                    self.assertNotIn("T-1", err)
            got, err = read(good)
            self.assertEqual(err, "")
            self.assertEqual(got, {"since": datetime.fromisoformat(good["since"]), "rounds": {"T-1": 1, "T-2": 3}})
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertIsNone(am.read_outcomes(os.path.join(tmp, "missing.json")))
            self.assertEqual(len(err.getvalue().splitlines()), 1)

    def test_read_history_reads_dates_and_changed_paths_without_merges(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = build_repo(tmp)
            got = am.read_history(repo, git(repo, "rev-parse", "HEAD").strip(), 30)
            self.assertEqual(got["end"], "2026-11-24T10:00:00+09:00")
            self.assertTrue(got["complete"])
            by_stamp = {stamp: sorted(paths) for stamp, paths, _ in got["commits"]}
            self.assertEqual({subject for _, _, subject in got["commits"]}, {"c"})
            self.assertEqual(
                by_stamp,
                {
                    "2026-11-01T10:00:00+09:00": [API, DOM],
                    "2026-11-10T10:00:00+09:00": [API, "src/domain/order/p.ts"],
                    "2026-11-15T10:00:00+09:00": ["src/domain/order/p.ts"],
                    "2026-11-20T10:00:00+09:00": [DOM, "src/domain/order/o2.ts"],
                    "2026-11-21T10:00:00+09:00": [DB],
                    "2026-11-22T10:00:00+09:00": ["src/api/routes/b.ts"],
                    "2026-11-24T10:00:00+09:00": ["src/api/routes/c.ts"],
                },
            )
            self.assertEqual(len(got["commits"]), 7)

    def test_read_history_is_none_without_git_or_without_the_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(am.read_history(tmp, COMMIT, 30))
            repo = build_repo(tmp)
            self.assertIsNone(am.read_history(repo, COMMIT, 30))
            self.assertIsNone(am.read_history(repo, "no-such-ref", 30))

    def test_shallow_history_is_marked_incomplete(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = build_repo(tmp)
            clone = os.path.join(tmp, "clone")
            git(tmp, "clone", "--quiet", "--depth", "1", "file://" + repo, clone)
            head = git(repo, "rev-parse", "HEAD").strip()
            shallow = am.read_history(clone, head, 30)
            self.assertEqual(len(shallow["commits"]), 1)
            self.assertIs(shallow["complete"], False)
            self.assertIs(am.read_history(repo, head, 30)["complete"], True)
            self.assertIs(shallow["shallow"], True)
            self.assertIs(am.read_history(repo, head, 30)["shallow"], False)
            doc, _ = am.build(definition(), depcruise(FILES), COMMIT, None, None, shallow)
            self.assertIs(doc["measures"]["window"]["complete"], False)

    def test_cli_writes_measures_from_git_with_identical_bytes_and_keeps_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = build_repo(tmp)
            table = measures_table(days=60, max_boxes=3, cycle=1, co=1, dependents=1, base=1, gap=1)
            files = {
                "def.toml": DEFINITION + table,
                "plain.toml": DEFINITION,
                "off.toml": DEFINITION + measures_table(kinds=[]),
            }
            for name, text in files.items():
                with open(os.path.join(tmp, name), "w", encoding="utf-8") as handle:
                    handle.write(text)
            with open(os.path.join(tmp, "dep.json"), "w", encoding="utf-8") as handle:
                json.dump(depcruise(FILES), handle)

            def cli(name, out, root, commit=None):
                extra = ["--commit", commit] if commit else []
                done = subprocess.run(
                    [sys.executable, os.path.join(HERE, "architecture_map.py"), "--definition", os.path.join(tmp, name),
                     "--dependencies", os.path.join(tmp, "dep.json"), "--output", os.path.join(tmp, out), "--root", root, *extra],
                    capture_output=True, text=True,
                )
                return done.returncode

            self.assertEqual(cli("def.toml", "one.json", repo), 0)
            self.assertEqual(cli("def.toml", "two.json", repo), 0)
            first = read_bytes(os.path.join(tmp, "one.json"))
            self.assertEqual(first, read_bytes(os.path.join(tmp, "two.json")))
            written = json.loads(first)
            self.assertEqual(written["findings"], [])
            self.assertGreater(len(written["measures"]["signs"]), 0)
            self.assertEqual(cli("plain.toml", "plain.json", tmp, commit=COMMIT), 0)
            self.assertNotIn("measures", json.loads(read_bytes(os.path.join(tmp, "plain.json"))))
            self.assertEqual(cli("plain.toml", "plain.json", repo), 0)
            self.assertIn("measures", json.loads(read_bytes(os.path.join(tmp, "plain.json"))))
            self.assertEqual(cli("off.toml", "off.json", repo), 0)
            self.assertNotIn("measures", json.loads(read_bytes(os.path.join(tmp, "off.json"))))


SCALA_SOURCES = {
    "src/shop/Root.scala": "package shop\n\nobject Root\n",
    "src/shop/money/Price.scala": "package shop.money\n\nfinal case class Price(amount: Int)\n",
    "src/shop/money/Coin.scala": "package shop.money\n\nsealed trait Coin\n",
    "src/shop/stock/Item.scala": "package shop.stock\n\nclass Item\n",
    "src/shop/stock/Shelf.scala": "package shop.stock\n\nobject Shelf\n",
    "src/shop/stock/Unused.scala": "package shop.stock\n\nclass Unused\n",
    "src/shop/order/Order.scala": (
        "package shop.order\n\n"
        "import shop.money.{Price, Coin => Token}\n"
        "import shop.stock._\n\n"
        "case class Order(price: Price, token: Token, item: Item, shelf: Shelf.type)\n"
    ),
    "src/shop/order/Token.scala": "package shop.order\n\nobject Token\n",
    "src/shop/order/Tax.scala": (
        "package shop.order\n\n"
        "import shop.money.Coin as Cash\n\n"
        "object Tax:\n"
        "  def of(order: Order, cash: Cash): Int = 0\n"
    ),
    "src/shop/order/Note.scala": r'''package shop.order

import shop.stock._
import shop.money.*

/* Order /* Item */ Shelf */
// Unused
class Note:
  val a = """Order "Item" Shelf"""
  val b = s"Order ${Tax.hashCode} Item"
  val c = "Shelf \" Unused"
  val d = ('"', "Item")
  val e = s"$$Item $Price"
''',
    "src/shop/api/Api.scala": (
        "package shop\n"
        "package api\n\n"
        "import order.Order\n"
        "import shop.stock.{Unused => _}\n\n"
        "class Api(root: Root.type, order: Order)\n"
    ),
    "src/shop/util/Util.scala": (
        "package shop {\n"
        "  package util {\n"
        "    object Util {\n"
        "      class Hidden\n"
        "    }\n"
        "  }\n"
        "}\n"
    ),
    "src/shop/util/Use.scala": "package shop.util\n\nclass Use(u: Util.type)\n",
    "src/shop/util/Peek.scala": "package shop.util\n\nclass Peek(h: Hidden)\n",
    "src/shop/tools/package.scala": "package shop\n\npackage object tools {\n  def toolHelp: Int = 1\n}\n",
    "src/shop/tools/Hammer.scala": (
        "package shop.tools\n\n"
        "import _root_.shop.Root\n"
        "import shop.money.Price.apply\n\n"
        "class Hammer {\n"
        "  val n = toolHelp\n"
        "}\n"
    ),
    "src/shop/line/Line.scala": (
        "package shop.line\n\n"
        "trait Line:\n"
        "  def nested: Int\n"
        "  val inner = 1\n\n"
        "def topDef: Int = 2\n"
    ),
    "src/shop/line/UseTop.scala": "package shop.line\n\nval usesTop = topDef\n",
    "src/shop/line/UseNested.scala": "package shop.line\n\nclass UseNested(l: Any):\n  def total = nested + inner\n",
}

SCALA_IGNORED = {
    "src/target/Gen.scala": "package shop.order\n\nobject Gen { val o: Order = null }\n",
    ".metals/Cache.scala": "package shop.order\n\nobject Cache { val o: Order = null }\n",
    "src/shop/README.md": "Order\n",
}

PRICE, COIN = "src/shop/money/Price.scala", "src/shop/money/Coin.scala"
ITEM, SHELF = "src/shop/stock/Item.scala", "src/shop/stock/Shelf.scala"
ROOT, ORDER, TAX = "src/shop/Root.scala", "src/shop/order/Order.scala", "src/shop/order/Tax.scala"

SCALA_EXPECTED = {
    ROOT: [],
    PRICE: [],
    COIN: [],
    ITEM: [],
    SHELF: [],
    "src/shop/stock/Unused.scala": [],
    ORDER: [PRICE, COIN, ITEM, SHELF],
    "src/shop/order/Token.scala": [],
    TAX: [COIN, ORDER],
    "src/shop/order/Note.scala": [TAX, PRICE],
    "src/shop/api/Api.scala": [ORDER, ROOT],
    "src/shop/util/Util.scala": [],
    "src/shop/util/Use.scala": ["src/shop/util/Util.scala"],
    "src/shop/util/Peek.scala": [],
    "src/shop/tools/package.scala": [],
    "src/shop/tools/Hammer.scala": ["src/shop/tools/package.scala", ROOT, PRICE],
    "src/shop/line/Line.scala": [],
    "src/shop/line/UseTop.scala": ["src/shop/line/Line.scala"],
    "src/shop/line/UseNested.scala": [],
}


SCALA_DEFINITION = """
overview = "架空の店の Scala のサービス。API が注文を受け、注文の層が商品と金額を読む。"

[[boxes]]
id = "front"
summary = "外からの要求と道具"

  [[boxes.children]]
  id = "api"
  summary = "要求を受ける"
  paths = ["src/shop/api/**"]

  [[boxes.children]]
  id = "kit"
  summary = "道具と補助"
  paths = ["src/shop/tools/**", "src/shop/util/**"]

[[boxes]]
id = "core"
summary = "注文の決まりを持つ"

  [[boxes.children]]
  id = "order"
  summary = "注文を扱う"
  paths = ["src/shop/order/**"]

  [[boxes.children]]
  id = "catalog"
  summary = "商品と金額"
  paths = ["src/shop/*.scala", "src/shop/money/**", "src/shop/stock/**", "src/shop/line/**"]

[[edges]]
from = "front"
to = "core"

[[edges]]
from = "order"
to = "catalog"
"""


def write_tree(root, files):
    for name, text in files.items():
        path = os.path.join(root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)


def scala_cli(cwd, *directories):
    done = subprocess.run(
        [sys.executable, os.path.join(HERE, "scala_dependencies.py"), *directories],
        cwd=cwd, capture_output=True, text=True,
    )
    return done.returncode, done.stdout, done.stderr


def depcruise_shape(edges):
    return {
        "modules": [
            {"source": source, "dependencies": [{"resolved": t} for t in sorted(targets)]}
            for source, targets in sorted(edges.items())
        ]
    }


class ScalaDependenciesTest(unittest.TestCase):
    def test_edges_follow_imports_and_package_names_outside_comments_and_strings(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_tree(tmp, {**SCALA_SOURCES, **SCALA_IGNORED})
            code, out, err = scala_cli(tmp, "src")
            self.assertEqual((code, err), (0, ""))
            self.assertEqual(json.loads(out), depcruise_shape(SCALA_EXPECTED))
            self.assertEqual(scala_cli(tmp), (0, out, ""))

    def test_extracted_json_writes_the_map_in_the_contract_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_tree(tmp, SCALA_SOURCES)
            _, out, _ = scala_cli(tmp, "src")
        dep = json.loads(out)
        doc, _ = am.build(definition(SCALA_DEFINITION), dep, COMMIT)
        self.assertEqual(doc["findings"], [])
        self.assertTrue(conserved(doc, SCALA_EXPECTED))
        self.assertEqual(
            sorted(s["id"] for s in small_boxes(doc)),
            ["src/shop", "src/shop/api", "src/shop/line", "src/shop/money", "src/shop/order", "src/shop/stock", "src/shop/tools", "src/shop/util"],
        )
        self.assertEqual(
            doc["edges"]["actual"],
            [
                {"from": "src/shop/api", "to": "src/shop", "count": 1},
                {"from": "src/shop/api", "to": "src/shop/order", "count": 1},
                {"from": "src/shop/order", "to": "src/shop/money", "count": 4},
                {"from": "src/shop/order", "to": "src/shop/stock", "count": 2},
                {"from": "src/shop/tools", "to": "src/shop", "count": 1},
                {"from": "src/shop/tools", "to": "src/shop/money", "count": 1},
            ],
        )
        self.assertEqual({e["origin"] for e in doc["edges"]["intended"]}, {"definition"})

    def test_missing_directory_stops_with_one_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out, err = scala_cli(tmp, "src")
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(len(err.splitlines()), 1)


def git(cwd, *args, date=None):
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
    }
    if date:
        env["GIT_COMMITTER_DATE"] = env["GIT_AUTHOR_DATE"] = date
    done = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, env=env, check=True)
    return done.stdout


def build_repo(parent):
    repo = os.path.join(parent, "repo")
    os.makedirs(repo)
    git(repo, "init", "--quiet", "-b", "main")

    def write(name, text="x\n"):
        path = os.path.join(repo, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)

    def commit(day, message="c"):
        git(repo, "add", "-A")
        git(repo, "commit", "--quiet", "-m", message, date=f"2026-11-{day:02d}T10:00:00+09:00")

    write(API)
    write(DOM, "export const a = 1\n" * 40)
    commit(1)
    write(API, "y\n")
    write("src/domain/order/p.ts")
    commit(10)
    git(repo, "rm", "--quiet", "src/domain/order/p.ts")
    commit(15)
    git(repo, "mv", DOM, "src/domain/order/o2.ts")
    commit(20)
    git(repo, "checkout", "--quiet", "-b", "side")
    write(DB)
    commit(21)
    git(repo, "checkout", "--quiet", "main")
    write("src/api/routes/b.ts")
    commit(22)
    git(repo, "merge", "--quiet", "--no-ff", "-m", "merge", "side", date="2026-11-23T10:00:00+09:00")
    write("src/api/routes/c.ts")
    commit(24)
    return repo


if __name__ == "__main__":
    unittest.main(verbosity=1)
