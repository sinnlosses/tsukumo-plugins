from __future__ import annotations

import glob
import importlib
import json
import os
import shutil
import sys
import tempfile
import types
import unicodedata
from datetime import datetime, timedelta, timezone

from selftest_support import RESULT_FULL, check, copy_beads, git, refuse_direct_run, say, weight, write  # noqa: E402
import beads  # noqa: E402
import flow_journal  # noqa: E402
import hook_rules  # noqa: E402
import lanes  # noqa: E402
import layout  # noqa: E402
import ledger  # noqa: E402
import metrics  # noqa: E402
import taskfile  # noqa: E402
import tw_base  # noqa: E402
from selftest_fixtures import BODY, PLANNED_BODY, commit_task, flow_rows, make_repo, run_task  # noqa: E402


def _make_config_doctor_repo(tmp: str, name: str, with_config: bool = True) -> str:
    """`task config-doctor`・`task config` のフィクスチャ用の最小リポジトリ（`.beads` 付き）。
    `with_config` が偽なら `.tw/config.toml` を置かず、CLAUDE.md の旧い節だけを置く。"""
    repo = os.path.join(tmp, name)
    os.makedirs(repo)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "test@example.com")
    git(repo, "config", "user.name", "test")
    git(repo, "config", "beads.role", "maintainer")
    copy_beads(repo, beads.PREFIX_LOCAL)
    write(os.path.join(repo, "docs", "history", "tasks.md"), "# 完了タスクのアーカイブ\n")
    if with_config:
        write(os.path.join(repo, ".tw", "config.toml"), 'verify = "なし"\nbranch = "既定"\n')
    else:
        write(
            os.path.join(repo, "CLAUDE.md"),
            "# x\n\n## タスク運用\n\n- 検証コマンド: なし\n- 整形コマンド: なし\n- ブランチ: 既定\n",
        )
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    return repo


def _compact_json_array(items: list[str]) -> str:
    return json.dumps(items, ensure_ascii=False, separators=(",", ":"))


READONLY_KEYS = ("store", "tracker", "github_project", "backup", "base_branch", "loop_max_ships", "lanes")


def _entry_skill(root: str, name: str, mark: str, title: str | None = None) -> str:
    meta = f'  workflow-entry: "{mark}"\n'
    if title is not None:
        meta += f'  workflow-entry-title: "{title}"\n'
    return write(
        os.path.join(root, name, "SKILL.md"),
        f"---\nname: {name}\ndescription: 入口の説明\nmetadata:\n{meta}---\n本文\n",
    )


def _step_skill(root: str, name: str, mark: str | None, title: str | None = None) -> str:
    meta = f'  workflow-step: "{mark}"\n' if mark is not None else '  other: "true"\n'
    if title is not None:
        meta += f'  workflow-step-title: "{title}"\n'
    return write(
        os.path.join(root, name, "SKILL.md"),
        f"---\nname: {name}\ndescription: フェーズの説明\nmetadata:\n{meta}---\n本文\n",
    )


def unregistered_tests(module: types.ModuleType) -> list[str]:
    registered = set(getattr(module, "TESTS", ()))
    return [n for n, f in vars(module).items() if n.startswith("test_") and callable(f) and f not in registered]


def test_unregistered_tests_named() -> None:
    say("自己テスト: TESTS に載っていない test_ 関数は関数名で返り、載っていれば・TESTS が無くても返り方が決まっている")
    fake = types.ModuleType("fake_selftest")
    fake.test_listed = lambda: None
    fake.test_unlisted = lambda: None
    fake.helper = lambda: None
    fake.TESTS = (fake.test_listed,)
    check("載っていない test_ 関数だけを名前で返す（test_ で始まらない名前は返さない）",
          unregistered_tests(fake) == ["test_unlisted"], repr(unregistered_tests(fake)))
    fake.TESTS = (fake.test_listed, fake.test_unlisted)
    check("全部載っていれば空", unregistered_tests(fake) == [], repr(unregistered_tests(fake)))
    bare = types.ModuleType("fake_bare")
    bare.test_orphan = lambda: None
    check("TESTS が無いモジュールは test_ 関数がすべて未登録として返る",
          unregistered_tests(bare) == ["test_orphan"], repr(unregistered_tests(bare)))


def test_all_tests_registered() -> None:
    say("自己テスト: selftest_t_*・selftest_b_* の test_ 関数は全部 TESTS に載っている（載っていなければ関数名を出して落ちる）")
    here = os.path.dirname(os.path.abspath(__file__))
    missing: list[str] = []
    for path in sorted(glob.glob(os.path.join(here, "selftest_[tb]_*.py"))):
        module = importlib.import_module(os.path.basename(path)[: -len(".py")])
        missing += [f"{module.__name__}.{n}" for n in unregistered_tests(module)]
    check("並びに載っていない test_ 関数が無い", not missing, "並びに載っていない: " + ", ".join(missing))


def _schema_key(repo: str, key: str) -> dict:
    out = run_task(repo, "config", "--schema")
    return next(k for k in json.loads(out.stdout)["keys"] if k["key"] == key)


def _config_rows(repo: str) -> dict[str, list[str]]:
    return {r.split("\t")[0]: r.split("\t") for r in run_task(repo, "config").stdout.splitlines() if "\t" in r}


def test_config_flow_values() -> None:
    say("自己テスト: 設定の欄 flow の既定は script・値は script と pstack と by-difficulty で、skills は script として読み、set は拒む。steps の候補は常にワークフロースクリプトのフェーズ")
    with tempfile.TemporaryDirectory() as tmp:
        repo = _make_config_doctor_repo(tmp, "flow")
        flow = _schema_key(repo, "flow")
        check("flow の既定は script で、選択肢は script・pstack・by-difficulty",
              flow["default"] == "script"
              and [v["value"] for v in flow["values"]] == ["script", "pstack", "by-difficulty"], repr(flow))
        by_difficulty = flow["values"][-1]
        check("by-difficulty の名前と説明は 難しさで分ける・difficulty が opus は pstack 流、ほかは script 流",
              (by_difficulty["label"], by_difficulty["description"])
              == ("難しさで分ける", "difficulty が opus は pstack 流、ほかは script 流"), repr(by_difficulty))
        steps = _schema_key(repo, "steps")
        check("steps の候補は implement・accept・retrospect で、既定は implement・accept",
              [v["value"] for v in steps["values"]] == ["implement", "accept", "retrospect"]
              and steps["default"] == ["implement", "accept"], repr(steps))
        check("tw config の flow の行は script・default", _config_rows(repo)["flow"][1:] == ["script", "default"])
        check("tw config の steps の行は既定の implement・accept", json.loads(_config_rows(repo)["steps"][1]) == ["implement", "accept"])
        done = run_task(repo, "config", "set", "flow", "script")
        check("flow を script にできる", done.returncode == 0 and done.stdout.strip() == "SET\tflow\tscript",
              done.stdout + done.stderr)
        pstack = run_task(repo, "config", "set", "flow", "pstack")
        check("flow を pstack にできる", pstack.returncode == 0 and pstack.stdout.strip() == "SET\tflow\tpstack",
              pstack.stdout + pstack.stderr)
        check("tw config --schema の flow の候補に pstack が出る",
              "pstack" in [v["value"] for v in _schema_key(repo, "flow")["values"]])
        by_difficulty_set = run_task(repo, "config", "set", "flow", "by-difficulty")
        check("flow を by-difficulty にできる",
              by_difficulty_set.returncode == 0 and by_difficulty_set.stdout.strip() == "SET\tflow\tby-difficulty",
              by_difficulty_set.stdout + by_difficulty_set.stderr)
        check("そのときの tw config の flow の行は by-difficulty",
              _config_rows(repo)["flow"][1] == "by-difficulty", repr(_config_rows(repo).get("flow")))
        run_task(repo, "config", "set", "flow", "script")
        set_steps = run_task(repo, "config", "set", "steps", '["implement","accept"]')
        check("steps にワークフロースクリプトのフェーズの名前を書ける", set_steps.returncode == 0, set_steps.stdout + set_steps.stderr)
        check("tw config の steps の行はワークフロースクリプトのフェーズの名前の配列", _config_rows(repo)["steps"][1] == '["implement","accept"]')
        run_task(repo, "config", "set", "steps", '["implement","accept","retrospect"]')
        check("retrospect を明示した並びは tw config の steps の行に残る",
              _config_rows(repo)["steps"][1] == '["implement","accept","retrospect"]', repr(_config_rows(repo).get("steps")))
        for value in ("skills", "workflow"):
            bad = run_task(repo, "config", "set", "flow", value)
            check(f"flow を {value} にする set は終了コード2", bad.returncode == 2, bad.stdout + bad.stderr)
        config_path = os.path.join(repo, ".tw", "config.toml")
        with open(config_path, encoding="utf-8") as f:
            text = f.read()
        write(config_path, text.replace('flow = "script"', 'flow = "skills"'))
        legacy = layout.read_config(repo)
        check("設定に flow = \"skills\" が残っていても script として読む", legacy.flow == "script", repr(legacy.flow))
        check("そのときの tw config も落ちず、flow の行は script",
              _config_rows(repo)["flow"][1] == "script", repr(_config_rows(repo).get("flow")))
        old_name = lambda step: "tsukumo-workflow:" + step + "-step"
        check("旧いスキルの全名で書いた steps もワークフロースクリプトのフェーズの名前に読み替えられ、マージは落ちる",
              layout.script_steps([old_name("implement"), old_name("ship"), "retrospect"]) == ["implement", "retrospect"])


def test_config_schema_step_candidates() -> None:
    say("自己テスト: config --schema の steps の候補は、組み込みの3フェーズの後ろに workflow-step の印のあるスキルを足す（title は workflow-step-title、無ければ name）")
    with tempfile.TemporaryDirectory() as tmp:
        repo = _make_config_doctor_repo(tmp, "step-candidates")
        skills = os.path.join(repo, ".claude", "skills")
        _step_skill(skills, "lint", "true", title="静的検査")
        _step_skill(skills, "note", "true")
        _step_skill(skills, "off", "false")
        _step_skill(skills, "plain", None)
        steps = _schema_key(repo, "steps")
        values = [(v["value"], v["title"]) for v in steps["values"]]
        check("候補は3フェーズの後ろに印のあるスキルが並び、印が false・印の無いスキルは出ない",
              values == [("implement", "実装"), ("accept", "レビュー"), ("retrospect", "振り返り"), ("lint", "静的検査"), ("note", "note")],
              repr(values))
        check("候補を足しても既定の並びは implement・accept", steps["default"] == ["implement", "accept"], repr(steps["default"]))


def test_config_set_steps_custom_order() -> None:
    say("自己テスト: config set steps は独自のフェーズを implement より後ろにだけ置け、前に置くと終了コード2。tw config の steps の行に独自のフェーズの値が残る")
    with tempfile.TemporaryDirectory() as tmp:
        repo = _make_config_doctor_repo(tmp, "custom-order")
        _step_skill(os.path.join(repo, ".claude", "skills"), "lint", "true")
        done = run_task(repo, "config", "set", "steps", '["implement","lint","accept"]')
        check("implement の後ろの独自のフェーズは書ける", done.returncode == 0, done.stdout + done.stderr)
        check("tw config の steps の行に独自のフェーズの値が残る",
              json.loads(_config_rows(repo)["steps"][1]) == ["implement", "lint", "accept"], repr(_config_rows(repo).get("steps")))
        for value in ('["lint","implement"]', '["lint","accept"]'):
            bad = run_task(repo, "config", "set", "steps", value)
            check(f"{value} は終了コード2で、設定は変わらない",
                  bad.returncode == 2 and "implement より前に置けないフェーズ: lint" in bad.stderr
                  and json.loads(_config_rows(repo)["steps"][1]) == ["implement", "lint", "accept"], bad.stdout + bad.stderr)


def test_config_doctor_unknown_step() -> None:
    say("自己テスト: config-doctor は設定の steps の候補に無い値を steps MISSING の行で出して終了コード1、候補だけなら行を出さない")
    with tempfile.TemporaryDirectory() as tmp:
        repo = _make_config_doctor_repo(tmp, "doctor-step")
        _step_skill(os.path.join(repo, ".claude", "skills"), "lint", "true")
        config_path = os.path.join(repo, ".tw", "config.toml")
        write(config_path, 'verify = "なし"\nbranch = "既定"\nsteps = ["implement", "lint", "accept"]\n')
        ok = run_task(repo, "config-doctor")
        check("候補だけの並びに steps の行は出ず、終了コード0", "\nsteps\t" not in "\n" + ok.stdout and ok.returncode == 0,
              f"{ok.returncode} {ok.stdout}")
        write(config_path, 'verify = "なし"\nbranch = "既定"\nsteps = ["implement", "lint", "gone", "accept"]\n')
        bad = run_task(repo, "config-doctor")
        rows = [r for r in bad.stdout.splitlines() if r.startswith("steps\t")]
        check("候補に無い値は steps MISSING の行と終了コード1",
              rows == ["steps\tMISSING\tgone\t候補に無いフェーズ（tw plan-phases はフェーズにしない）"] and bad.returncode == 1,
              f"{bad.returncode} {bad.stdout}")


def test_config_commit_task_id() -> None:
    say("自己テスト: 設定の欄 commit_task_id の既定は 付ける で、set は 付ける・付けない だけを書ける")
    with tempfile.TemporaryDirectory() as tmp:
        repo = _make_config_doctor_repo(tmp, "commit-task-id")
        field = _schema_key(repo, "commit_task_id")
        check("commit_task_id の既定は 付ける で、選択肢は 付ける・付けない",
              field["default"] == "付ける" and [v["value"] for v in field["values"]] == ["付ける", "付けない"], repr(field))
        check("tw config の commit_task_id の行は 付ける・default", _config_rows(repo)["commit_task_id"][1:] == ["付ける", "default"])
        done = run_task(repo, "config", "set", "commit_task_id", "付けない")
        check("commit_task_id を 付けない にできる", done.returncode == 0 and done.stdout.strip() == "SET\tcommit_task_id\t付けない",
              done.stdout + done.stderr)
        check("tw config の commit_task_id の行は 付けない・config", _config_rows(repo)["commit_task_id"][1:] == ["付けない", "config"])
        bad = run_task(repo, "config", "set", "commit_task_id", "off")
        check("語彙の外の値を書く set は終了コード2", bad.returncode == 2, bad.stdout + bad.stderr)


def test_config_lanes() -> None:
    say("自己テスト: 設定の欄 lanes は 1 以上の整数の文字列（既定 1）で画面から変えられない値、lane_setup は打たない値を持つコマンドの欄")
    with tempfile.TemporaryDirectory() as tmp:
        repo = _make_config_doctor_repo(tmp, "lanes")
        check("lanes の既定は 1・default、lane_setup は なし・default",
              _config_rows(repo)["lanes"][1:] == ["1", "default"] and _config_rows(repo)["lane_setup"][1:] == ["なし", "default"])
        check("lanes は readonly で lane_setup は off が なし のコマンド",
              _schema_key(repo, "lanes")["kind"] == "readonly" and _schema_key(repo, "lane_setup")["off"] == layout.NO_COMMAND)
        write(os.path.join(repo, ".tw", "config.toml"), 'verify = "なし"\nbranch = "既定"\nlanes = "2"\nlane_setup = "pnpm install"\n')
        config = layout.read_config(repo)
        check("lanes と lane_setup を書いても読め、lanes は整数・lane_setup は文字列",
              config.lanes == 2 and config.lane_setup == "pnpm install", repr((config.lanes, config.lane_setup)))
        check("tw config の lanes の行は 2・config", _config_rows(repo)["lanes"][1:] == ["2", "config"])
        for bad_value in ("0", "many", "-1"):
            write(os.path.join(repo, ".tw", "config.toml"), f'verify = "なし"\nlanes = "{bad_value}"\n')
            bad = run_task(repo, "config")
            check(f"lanes = {bad_value!r} は INVALID・終了コード3",
                  bad.returncode == 3 and bad.stdout.startswith("INVALID") and "lanes" in bad.stdout, bad.stdout + bad.stderr)


def test_config_weekly_material() -> None:
    say("自己テスト: 設定の欄 weekly_material はコマンド型で、未設定は なし。set で書いたコマンドが tw config に出て、--schema に欄がある")
    with tempfile.TemporaryDirectory() as tmp:
        repo = _make_config_doctor_repo(tmp, "weekly-material")
        check("未設定の tw config の weekly_material の行は なし・default",
              _config_rows(repo).get("weekly_material", [])[1:] == ["なし", "default"], repr(_config_rows(repo).get("weekly_material")))
        command = "sh scripts/weekly-tally.sh --days 7"
        done = run_task(repo, "config", "set", "weekly_material", command)
        check("weekly_material にコマンドを書ける", done.returncode == 0 and done.stdout.strip() == f"SET\tweekly_material\t{command}",
              done.stdout + done.stderr)
        check("tw config の weekly_material の行は書いたコマンド・config",
              _config_rows(repo).get("weekly_material", [])[1:] == [command, "config"], repr(_config_rows(repo).get("weekly_material")))
        keys = json.loads(run_task(repo, "config", "--schema").stdout)["keys"]
        field = next((k for k in keys if k["key"] == "weekly_material"), {})
        check("--schema の weekly_material はコマンド型・既定は なし・名前は プロジェクトの集計",
              (field.get("kind"), field.get("default"), field.get("label")) == ("command", "なし", "プロジェクトの集計"), repr(field))


def _land_schema_problem(schema: dict) -> str | None:
    """`repos.keys` の `land` の値が `layout.LAND_VALUES` と同じ並びで、どれも説明を持つか。欠けがあれば理由。"""
    field = next((k for k in schema.get("repos", {}).get("keys", []) if k.get("key") == "land"), None)
    if field is None:
        return "land の欄が無い"
    values = field.get("values", [])
    if [v.get("value") for v in values] != list(layout.LAND_VALUES):
        return "values が LAND_VALUES と違う"
    if any(not v.get("description") for v in values):
        return "説明の無い値がある"
    return None


def test_config_schema_repos_land() -> None:
    say("自己テスト: config --schema の repos の land は LAND_VALUES の全値と説明を持つ")
    with tempfile.TemporaryDirectory() as tmp:
        repo = _make_config_doctor_repo(tmp, "schema-land")
        schema = json.loads(run_task(repo, "config", "--schema").stdout)
        check("出力の repos.land が LAND_VALUES の全値を説明つきで持つ", _land_schema_problem(schema) is None, str(_land_schema_problem(schema)))
        check("land の既定は ff", schema["repos"]["keys"][0]["default"] == layout.LAND_FF)
        dropped = json.loads(json.dumps(schema))
        dropped["repos"]["keys"][0]["values"].pop()
        check("values を1つ欠かした版は検査が落とす", _land_schema_problem(dropped) is not None)
        blank = json.loads(json.dumps(schema))
        blank["repos"]["keys"][0]["values"][0]["description"] = ""
        check("説明を空にした版は検査が落とす", _land_schema_problem(blank) is not None)


_SCHEMA_GROUPS = (
    ("progress", ("flow", "steps")),
    ("checks", ("format", "step_check", "verify", "verify_before_ship")),
    ("branch", ("branch", "shell_write_guard", "commit_task_id", "lane_setup")),
    ("material", ("size_budget", "hook_tally", "weekly_material")),
    ("fixed", ("store", "tracker", "github_project", "backup", "base_branch", "loop_max_ships", "lanes")),
)


def _groups_schema_problem(schema: dict) -> str | None:
    """`groups` が決まった5群をこの順で名前と注つきで持ち、`keys` が群ごとに決まった並びで続き、`steps` に `when`、コマンドの欄に `off` があるか。欠けがあれば理由。"""
    groups = schema.get("groups", [])
    if [g.get("id") for g in groups] != [gid for gid, _ in _SCHEMA_GROUPS]:
        return "groups の id の並びが決まった5群と違う"
    if any(not g.get("label") or not g.get("note") for g in groups):
        return "名前か注の無い群がある"
    keys = schema.get("keys", [])
    stray = [k.get("key") for k in keys if k.get("group") not in {gid for gid, _ in _SCHEMA_GROUPS}]
    if stray:
        return f"表に無い群を持つ欄: {', '.join(map(str, stray))}"
    if [(k["group"], k["key"]) for k in keys] != [(gid, key) for gid, group_keys in _SCHEMA_GROUPS for key in group_keys]:
        return "欄が群ごとに決まった並びで続いていない"
    if {k["key"] for k in keys} != {*layout.SETTABLE_KEYS, *layout.READONLY_FIELDS}:
        return "欄の集合が SETTABLE_KEYS と READONLY_FIELDS の和と違う"
    if next(k for k in keys if k["key"] == "steps").get("when") != {
        "key": "flow", "values": [layout.FLOW_SCRIPT, layout.FLOW_BY_DIFFICULTY]
    }:
        return "steps の when が flow の script と by-difficulty を指さない"
    if any(k.get("off") != layout.NO_COMMAND for k in keys if k.get("kind") == "command"):
        return "off が なし でないコマンドの欄がある"
    return None


def _display_width(text: str) -> float:
    return sum(1 if unicodedata.east_asian_width(c) in "FW" else 0.5 for c in text)


def _descriptions_problem(schema: dict) -> str | None:
    """欄の説明が決まり文句（「なし は」「画面からは書けない」）を持たず表示幅（全角1・半角0.5）36 以下で、決まり文句の役目を checks・material・fixed の注が1回ずつ持つか。外れがあれば理由。"""
    for k in schema.get("keys", []):
        description = k.get("description", "")
        if "なし は" in description or "画面からは書けない" in description:
            return f"{k.get('key')} の説明に決まり文句が残る"
        if _display_width(description) > 36:
            return f"{k.get('key')} の説明の表示幅が 36 を超える"
    notes = {g.get("id"): g.get("note", "") for g in schema.get("groups", [])}
    if {gid: n for gid, note in notes.items() if (n := note.count("「なし」と書く"))} != {"checks": 1, "material": 1}:
        return "「なし」と書く を持つ注が checks と material の1回ずつでない"
    if ".tw/config.toml を直接書き換える" not in notes.get("fixed", ""):
        return "fixed の注が .tw/config.toml を直接書き換える を持たない"
    return None


def test_config_schema_groups() -> None:
    say("自己テスト: config --schema は欄を決まった5群に分けて群の表の順・群の中の決まった並びで出し、steps は流れが script と by-difficulty のときだけ使い、コマンドの欄は なし を打たない値に持つ。欄の説明は決まり文句を群の注へ移して表示幅 36 以下")
    with tempfile.TemporaryDirectory() as tmp:
        repo = _make_config_doctor_repo(tmp, "schema-groups")
        schema = json.loads(run_task(repo, "config", "--schema").stdout)
        check("出力の groups と keys が決まった群・並び・when・off を持つ", _groups_schema_problem(schema) is None, str(_groups_schema_problem(schema)))
        stray = json.loads(json.dumps(schema))
        stray["keys"][0]["group"] = "gone"
        check("欄の group を表に無い id にした版は検査が落とす", _groups_schema_problem(stray) is not None)
        dropped = json.loads(json.dumps(schema))
        dropped["groups"].pop()
        check("groups から1群を消した版は検査が落とす", _groups_schema_problem(dropped) is not None)
        check("出力の欄の説明に決まり文句が無く表示幅 36 以下で、注が決まり文句の役目を1回ずつ持つ",
              _descriptions_problem(schema) is None, str(_descriptions_problem(schema)))
        for key, suffix, what in (("format", "。なし は打たない", "決まり文句を説明へ戻した"),
                                  ("store", "。外部の保存先が変わるので画面からは書けない", "決まり文句を説明へ戻した"),
                                  ("verify", "。主ブランチへ入れる前にもう一度だけ打ち直す全体の検証", "表示幅を 36 より伸ばした")):
            grown = json.loads(json.dumps(schema))
            field = next(k for k in grown["keys"] if k["key"] == key)
            field["description"] += suffix
            check(f"{key} の{what}版は検査が落とす", _descriptions_problem(grown) is not None)
        bare = json.loads(json.dumps(schema))
        next(g for g in bare["groups"] if g["id"] == "material")["note"] = "計画の検査と振り返りが読む集計のコマンド"
        check("material の注から「なし」と書く を外した版は検査が落とす", _descriptions_problem(bare) is not None)


def test_config_repos_table() -> None:
    say("自己テスト: 設定は [repos.<名前>] の表を登録簿として読み、ほかの表・表の中の知らないキー・表の後ろの最上位キーは INVALID。config set は最初の表より前に書く")
    with tempfile.TemporaryDirectory() as tmp:
        repo = _make_config_doctor_repo(tmp, "repos")
        config_path = os.path.join(repo, ".tw", "config.toml")
        plain = run_task(repo, "config")
        plain_json = run_task(repo, "config", "--json")
        check("登録簿の無い設定の tw config に REPO の行は無い", "REPO\t" not in plain.stdout, plain.stdout)
        check("登録簿の無い設定の tw config --json に repos の欄は無い", "repos" not in json.loads(plain_json.stdout), plain_json.stdout)
        write(
            config_path,
            'verify = "なし"\nbranch = "既定"\n\n# 作業先\n[repos.plugins]\nbase_branch = "develop"\nland = "pr"\nverify = "make test"\n\n[repos.web-2]\n',
        )
        rows = [r.split("\t") for r in run_task(repo, "config").stdout.splitlines() if r.startswith("REPO\t")]
        check("tw config は登録簿の順に REPO の行を出し、書いていない欄は - と既定の ff",
              rows == [["REPO", "plugins", "develop", "pr", "make test"], ["REPO", "web-2", "-", "ff", "-"]], repr(rows))
        repos_json = json.loads(run_task(repo, "config", "--json").stdout).get("repos")
        check("tw config --json の repos の欄は名前と3つのキー（書いていなければ null）",
              repos_json == [
                  {"name": "plugins", "base_branch": "develop", "land": "pr", "verify": "make test"},
                  {"name": "web-2", "base_branch": None, "land": None, "verify": None},
              ], repr(repos_json))
        other_rows = {r.split("\t")[0]: r for r in run_task(repo, "config").stdout.splitlines() if not r.startswith(("REPO\t", "CONFIG\t"))}
        plain_rows = {r.split("\t")[0]: r for r in plain.stdout.splitlines() if not r.startswith("CONFIG\t")}
        check("表の中の verify・base_branch は最上位の欄の値にならない", other_rows == plain_rows, repr(other_rows))
        done = run_task(repo, "config", "set", "verify", "make check")
        check("verify の set は通る", done.returncode == 0, done.stdout + done.stderr)
        set_new = run_task(repo, "config", "set", "format", "make fmt")
        check("format の set は通る", set_new.returncode == 0, set_new.stdout + set_new.stderr)
        with open(config_path, encoding="utf-8") as f:
            text = f.read()
        check("set は最上位の verify を差し替え、表の中の verify は残し、新しいキーは最初の表より前（最後の最上位キーの次）に足す",
              text.startswith('verify = "make check"\nbranch = "既定"\nformat = "make fmt"\n\n# 作業先\n[repos.plugins]\n')
              and 'verify = "make test"' in text, text)
        no_key = layout.config_text_with('[repos.only]\nland = "ff"\n', "verify", "なし")
        check("最上位のキーが無ければ set は先頭に足す", no_key == 'verify = "なし"\n[repos.only]\nland = "ff"\n', no_key)
        for label, body in (
            ("廃止した [parts]", '[parts]\n'),
            ("知らない表 [foo]", '[foo]\n'),
            ("名前の形でない [repos.Plugins]", '[repos.Plugins]\n'),
            ("表の中の知らないキー", '[repos.x]\nformat = "a"\n'),
            ("表の後ろの最上位キー", '[repos.x]\nbranch = "既定"\n'),
            ("land の語彙の外", '[repos.x]\nland = "merge"\n'),
            ("同じ表が2つ", '[repos.x]\n[repos.x]\n'),
        ):
            write(config_path, 'verify = "なし"\n' + body)
            bad = run_task(repo, "config")
            check(f"{label} は INVALID・終了コード3", bad.returncode == 3 and bad.stdout.startswith("INVALID"), bad.stdout + bad.stderr)


def _relay_out(wt: str, task_id: str, key: str) -> str:
    return run_task(wt, "relay", task_id, key).stdout


def _flow_passed(accept: bool = True) -> dict:
    result: dict = {"stopped": False, "implement": {"ok": True}}
    if accept:
        result["accept"] = {
            "rounds": 1,
            "kind": "ok",
            "closed": True,
            "judgment": {
                "verdict": "ok",
                "findings": ["画面が狭い", "- 指摘: 余白が足りない"],
                "visual": "撮った画は崩れていない",
                "friction": "なし",
                "human": "不要",
                "delegations": ["見出しの語は人が決める", "- 委譲すること: 色は人が決める"],
                "notes": "- 補足: 一行目\n- 補足: 二行目",
            },
        }
        result["retrospect"] = {"signal": "none", "line": "- 振り返り: 兆候なし", "draftIds": []}
    return result


def test_flow_result_writes_relays_and_releases() -> None:
    say("tw flow-result: 通れば受け入れ・振り返りを書いて FINISH_READY、止まれば 再開 を書いて release し RELEASED にフェーズと理由を足す")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, wt2 = make_repo(tmp)
        for n in range(100, 107):
            commit_task(main_path, taskfile.Task(f"T-{n}", f"既存タスク{n}", "todo", "sonnet", "Y", (), BODY))

        def flow(wt: str, task_id: str, payload: object, *extra: str):
            text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
            return run_task(wt, "flow-result", task_id, "--json-file", "-", *extra, stdin=text)

        run_task(wt1, "claim", "T-100")
        r = flow(wt1, "T-100", _flow_passed())
        check("通った戻り値は終了コード0で最後の行が FINISH_READY",
              r.returncode == 0 and r.stdout.splitlines()[-1] == "FINISH_READY\tT-100", r.stdout + r.stderr)
        accepted = _relay_out(wt1, "T-100", "受け入れ")
        check("受け入れに判定・材料・指摘2行・目視・notes が書かれる",
              accepted.startswith("RELAY\tT-100\t受け入れ\n判定: 受け入れ\n- 材料: friction=なし human=不要\n")
              and "- 指摘: 画面が狭い\n- 指摘: 余白が足りない\n" in accepted
              and "- 目視: 撮った画は崩れていない\n- 委譲すること: 見出しの語は人が決める\n- 委譲すること: 色は人が決める\n- 補足: 一行目" in accepted
              and accepted.rstrip().endswith("- 補足: 一行目\n- 補足: 二行目"), accepted)
        check("振り返りに retrospect.line が書かれる",
              _relay_out(wt1, "T-100", "振り返り") == "RELAY\tT-100\t振り返り\n- 振り返り: 兆候なし\n",
              _relay_out(wt1, "T-100", "振り返り"))
        check("実装・再開は書かれない",
              _relay_out(wt1, "T-100", "実装").startswith("NONE") and _relay_out(wt1, "T-100", "再開").startswith("NONE"))
        again = run_task(wt1, "relay", "T-100", "受け入れ", "--body-file", "-", stdin="x")
        check("通ったあとも着手の登録は残る", again.stdout.startswith("RELAYED\tT-100"), again.stdout + again.stderr)
        run_task(wt1, "release", "T-100")

        run_task(wt1, "claim", "T-101")
        r = flow(wt1, "T-101", _flow_passed(accept=False))
        check("accept・retrospect が無い戻り値も FINISH_READY",
              r.returncode == 0 and r.stdout.splitlines()[-1] == "FINISH_READY\tT-101", r.stdout)
        check("走らなかったフェーズの鍵は書かない",
              _relay_out(wt1, "T-101", "受け入れ").startswith("NONE") and _relay_out(wt1, "T-101", "振り返り").startswith("NONE"))
        run_task(wt1, "release", "T-101")

        run_task(wt1, "claim", "T-102")
        patch = os.path.join(tmp, "stopped.patch")
        r = flow(wt1, "T-102", {"stopped": True, "phase": "accept", "reason": "差し戻し\t3回"}, "--patch", patch)
        check("レビューで止まると最後の行がフェーズと理由つきの RELEASED",
              r.returncode == 0 and r.stdout.splitlines()[-1] == "RELEASED\tT-102\taccept\t差し戻し 3回", r.stdout + r.stderr)
        check("再開は1行目がフェーズ、2行目が patch のパス",
              _relay_out(wt1, "T-102", "再開") == f"RELAY\tT-102\t再開\naccept\n- patch: {patch}\n",
              _relay_out(wt1, "T-102", "再開"))
        check("止まった戻り値は受け入れを書かない", _relay_out(wt1, "T-102", "受け入れ").startswith("NONE"))
        released = run_task(wt1, "release", "T-102")
        check("止まったあとは release 済みで、もう一度の release は NOT_CLAIMED",
              released.stdout.startswith("NOT_CLAIMED\tT-102"), released.stdout)
        releases = {r["task"]: r for r in flow_rows(wt1) if r.get("event") == "release"}
        check("止まった release の台帳の行には stuck が真で入る", releases.get("T-102", {}).get("stuck") is True, str(releases.get("T-102")))
        check("手で外した release の行には stuck が無い", "T-100" in releases and "stuck" not in releases["T-100"], str(releases.get("T-100")))

        run_task(wt1, "claim", "T-103")
        r = flow(wt1, "T-103", {"stopped": True, "phase": "implement", "reason": "判断が要る"})
        check("実装で止まると RELEASED に implement と理由",
              r.stdout.splitlines()[-1] == "RELEASED\tT-103\timplement\t判断が要る", r.stdout + r.stderr)
        check("patch が無ければ再開はフェーズの1行だけ",
              _relay_out(wt1, "T-103", "再開") == "RELAY\tT-103\t再開\nimplement\n", _relay_out(wt1, "T-103", "再開"))

        run_task(wt1, "claim", "T-104")
        write(os.path.join(wt1, "shared.txt"), "line1\nedited\n")
        write(os.path.join(wt1, "leftover.txt"), "leftover\n")
        r = flow(wt1, "T-104", {"stopped": True, "phase": "retrospect", "reason": "r"})
        rows = r.stdout.splitlines()
        patch_row = next((row.split("\t") for row in rows if row.startswith("STOPPED_PATCH\t")), None)
        patch_path = patch_row[2] if patch_row is not None and len(patch_row) == 3 else ""
        check("未コミットの変更があれば RELEASED の前に STOPPED_PATCH が出て LEFTOVER は出ず、最後の行は RELEASED",
              patch_row is not None and patch_row[1] == "T-104" and not any(row.startswith("LEFTOVER") for row in rows)
              and rows[-1] == "RELEASED\tT-104\tretrospect\tr"
              and os.path.dirname(patch_path) == os.path.join(ledger.ledger_root(wt1), "stopped-patches"), r.stdout + r.stderr)
        check("退避のあと作業ツリーは空で、再開に patch のパスが入る",
              git(wt1, "status", "--short", "--untracked-files=all").stdout.strip() == ""
              and _relay_out(wt1, "T-104", "再開") == f"RELAY\tT-104\t再開\nretrospect\n- patch: {patch_path}\n",
              git(wt1, "status", "--short").stdout + _relay_out(wt1, "T-104", "再開"))
        git(wt1, "apply", patch_path)
        check("patch を git apply すると変更が戻る",
              open(os.path.join(wt1, "shared.txt"), encoding="utf-8").read() == "line1\nedited\n"
              and os.path.isfile(os.path.join(wt1, "leftover.txt")))
        git(wt1, "checkout", "--", "shared.txt")
        os.remove(os.path.join(wt1, "leftover.txt"))

        run_task(wt1, "claim", "T-105")
        r = flow(wt1, "T-105", "{ここは JSON でない")
        check("壊れた JSON は終了コード2で何も書かない",
              r.returncode == 2 and _relay_out(wt1, "T-105", "再開").startswith("NONE")
              and _relay_out(wt1, "T-105", "受け入れ").startswith("NONE"), r.stdout + r.stderr)
        check("壊れた JSON のあとも着手の登録は残る",
              run_task(wt1, "relay", "T-105", "受け入れ", "--body-file", "-", stdin="x").stdout.startswith("RELAYED"))
        r = flow(wt2, "T-105", _flow_passed())
        check("着手を登録していない作業ツリーは NOT_OWNER・終了コード4で何も書かない",
              r.returncode == 4 and r.stdout.strip() == "NOT_OWNER\tT-105"
              and _relay_out(wt1, "T-105", "振り返り").startswith("NONE"), r.stdout + r.stderr)


def test_flow_result_stop_retires_lane() -> None:
    say("tw flow-result: レーンのタスクが止まると、変更を1回だけ patch に退避して 再開 に書き、レーンを消す")

    def flow(wt: str, payload: dict, *extra: str):
        return run_task(wt, "flow-result", "T-100", "--json-file", "-", *extra, stdin=json.dumps(payload))

    stopped = {"stopped": True, "phase": "implement", "reason": "判断が要る"}
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _ = make_repo(os.path.join(tmp, "a"), branch="切らない")
        commit_task(main_path, taskfile.Task("T-100", "並行で進める", "todo", "sonnet", "Y", (), BODY))
        git(wt1, "merge", "-q", "--ff-only", "main")
        lane = run_task(wt1, "claim", "T-100", "--lane").stdout.splitlines()[0].rsplit("lane=", 1)[1]
        write(os.path.join(lane, "work.txt"), "x\n")
        r = flow(wt1, stopped)
        lines = r.stdout.splitlines()
        patch_lines = [l for l in lines if l.startswith("LANE_PATCH\tT-100\t")]
        patch = patch_lines[0].split("\t")[2] if patch_lines else ""
        check("LANE_PATCH・LANE_REMOVED・RELEASED が出る",
              r.returncode == 0 and len(patch_lines) == 1 and f"LANE_REMOVED\tT-100\t{lane}" in lines
              and any(l.startswith("RELEASED\tT-100\timplement") for l in lines), r.stdout + r.stderr)
        check("再開の引き継ぎに patch のパスが入る",
              _relay_out(wt1, "T-100", "再開") == f"RELAY\tT-100\t再開\nimplement\n- patch: {patch}\n", _relay_out(wt1, "T-100", "再開"))
        patches = glob.glob(os.path.join(ledger.ledger_root(wt1), "lane-patches", "*.patch"))
        check("lane-patches の下の patch は1つだけで、レーンは残らない",
              patches == [patch] and not os.path.exists(lane) and lanes.read_lane("T-100", wt1) is None, str(patches))

    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _ = make_repo(os.path.join(tmp, "a"), branch="切らない")
        commit_task(main_path, taskfile.Task("T-100", "並行で進める", "todo", "sonnet", "Y", (), BODY))
        git(wt1, "merge", "-q", "--ff-only", "main")
        lane = run_task(wt1, "claim", "T-100", "--lane").stdout.splitlines()[0].rsplit("lane=", 1)[1]
        write(os.path.join(lane, "work.txt"), "x\n")
        given = os.path.join(tmp, "given.patch")
        r = flow(wt1, stopped, "--patch", given)
        check("--patch を渡せば新しい patch は作らず、渡したパスを書いて削除だけ行う",
              r.returncode == 0 and "LANE_PATCH" not in r.stdout and f"LANE_REMOVED\tT-100\t{lane}" in r.stdout
              and _relay_out(wt1, "T-100", "再開") == f"RELAY\tT-100\t再開\nimplement\n- patch: {given}\n"
              and not glob.glob(os.path.join(ledger.ledger_root(wt1), "lane-patches", "*")) and not os.path.exists(lane),
              r.stdout + r.stderr)


def test_claim_holds_task_stopped_twice() -> None:
    say("tw claim: 再開 つきで2回止まったタスクは掴まず hold にして HELD_STUCK・終了コード4。手で外すだけの release は数えない")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _wt2 = make_repo(tmp)
        for n in (107, 108):
            commit_task(main_path, taskfile.Task(f"T-{n}", f"既存タスク{n}", "todo", "sonnet", "Y", (), BODY))

        def stop(task_id: str, phase: str) -> None:
            text = json.dumps({"stopped": True, "phase": phase, "reason": "r"}, ensure_ascii=False)
            run_task(wt1, "flow-result", task_id, "--json-file", "-", stdin=text)

        r = run_task(wt1, "claim", "T-107")
        stop("T-107", "implement")
        r = run_task(wt1, "claim", "T-107")
        check("1回止まったタスクは CLAIMED で掴める", r.stdout.startswith("CLAIMED\tT-107"), r.stdout + r.stderr)
        stop("T-107", "accept")
        r = run_task(wt1, "claim", "T-107")
        check("2回止まったあとは HELD_STUCK\\tT-107\\t2・終了コード4",
              r.returncode == 4 and r.stdout.startswith("HELD_STUCK\tT-107\t2\n"), r.stdout + r.stderr)
        shown = run_task(wt1, "show", "T-107").stdout
        check("status が hold で、解除の条件と最後の止まりの 再開 が書かれる",
              "status: hold" in shown and "止まった理由を人が読み、計画を直すか分けたら `todo` に戻す" in shown
              and "accept" in shown.split("## 注意")[-1], shown)
        check("着手は登録されない",run_task(wt1, "release", "T-107").stdout.startswith("NOT_CLAIMED\tT-107"))
        run_task(wt1, "edit", "T-107", "--status", "todo")
        r = run_task(wt1, "claim", "T-107")
        check("todo に戻したあとは数え直して CLAIMED", r.stdout.startswith("CLAIMED\tT-107"), r.stdout + r.stderr)

        for _ in range(3):
            r = run_task(wt1, "claim", "T-108")
            run_task(wt1, "release", "T-108")
        check("止まらず release だけを繰り返したタスクは3回目も CLAIMED", r.stdout.startswith("CLAIMED\tT-108"), r.stdout + r.stderr)


_RUN_START = datetime(2026, 11, 8, 1, 0, 0, tzinfo=timezone.utc)


def _iso(seconds: float, base: datetime = _RUN_START) -> str:
    return (base + timedelta(seconds=seconds)).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _write_run(root: str, agents: list[tuple[str, str, object, tuple[float, float] | None]], noise: bool = False) -> str:
    """作り物の run の記録。`agents` は `(agentId, label, result, (始めの秒, 終わりの秒))`。
    `result` が `None` なら `started` だけ、時刻が `None` なら transcript を置かない。"""
    os.makedirs(root)
    lines = [json.dumps({"type": "launched"})]
    for agent_id, label, result, span in agents:
        phase = "accept" if label.startswith(("accept", "fix")) else label
        lines.append(json.dumps({"type": "started", "key": agent_id, "agentId": agent_id, "label": label, "phase": phase}))
        if noise:
            lines.append("{壊れた行")
        if result is not None:
            lines.append(json.dumps({"type": "result", "key": agent_id, "agentId": agent_id, "result": result,
                                     "toolsUsed": []}, ensure_ascii=False))
        if span is not None:
            write(os.path.join(root, f"agent-{agent_id}.jsonl"),
                  "".join(json.dumps({"timestamp": _iso(t), "message": "秘密の会話ABC"}, ensure_ascii=False) + "\n"
                          for t in span))
    write(os.path.join(root, "journal.jsonl"), "\n".join(lines) + "\n")
    return root


_PASSED_RUN = [
    ("a1", "実装", {"stopped": False}, (0, 120.5)),
    ("a3", "レビュー 1",{"verdict": "reject", "notes": "秘密の本文XYZ", "findings": ["秘密の指摘P", "秘密の指摘Q"],
                          "findingKinds": ["正しさ", "規約"]}, (150, 210)),
    ("a4", "直し 1", {"stopped": False}, (220, 250)),
    ("a5", "受け入れ 2", {"verdict": "accept"}, (260, 300)),
    ("a6", "振り返り", {"line": "- 振り返り: x"}, (310, 325)),
]


def test_flow_result_writes_journal_stages() -> None:
    say("tw flow-result --transcript-dir: run の journal からフェーズの区間・差し戻し・止まったフェーズを台帳に書き、本文は写さない")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _wt2 = make_repo(tmp)
        for n in range(110, 115):
            commit_task(main_path, taskfile.Task(f"T-{n}", f"既存タスク{n}", "todo", "sonnet", "Y", (), BODY))

        def flow(task_id: str, payload: dict, *extra: str):
            return run_task(wt1, "flow-result", task_id, "--json-file", "-", *extra, stdin=json.dumps(payload))

        def stages_of(task_id: str) -> list[dict]:
            return [r for r in flow_rows(wt1) if r.get("event") == "flow_stage" and r.get("task") == task_id]

        run_task(wt1, "claim", "T-110")
        passed = _write_run(os.path.join(tmp, "run-passed"), _PASSED_RUN)
        r = flow("T-110", {"stopped": False}, "--transcript-dir", passed)
        check("通った戻り値は FINISH_READY", r.returncode == 0 and r.stdout.splitlines()[-1] == "FINISH_READY\tT-110",
              r.stdout + r.stderr)
        rows = stages_of("T-110")
        check("flow_stage は journal の順に delegate・review・delegate・review・retro",
              [(row["stage"], row["label"]) for row in rows]
              == [("delegate", "実装"), ("review", "レビュー 1"), ("delegate", "直し 1"), ("review", "受け入れ 2"),
                  ("retro", "振り返り")], repr(rows))
        check("seconds は transcript の先頭行と末尾行の時刻の差（秒未満は切り捨て）",
              [row["seconds"] for row in rows] == [120, 60, 30, 40, 15], repr(rows))
        check("start・end は transcript の時刻、source は journal",
              rows[0]["start"] == _iso(0) and rows[0]["end"] == _iso(120.5) and all(row["source"] == "journal" for row in rows),
              repr(rows[0]))
        check("verdict はレビュー役の行だけで reject・accept（差し戻し1回）",
              [row.get("verdict") for row in rows] == [None, "reject", None, "accept", None], repr(rows))
        check("差し戻しの行だけ findings（件数）と kinds（種類ごとの件数）を持ち、accept などは持たない",
              [(row.get("findings"), row.get("kinds")) for row in rows]
              == [(None, None), (2, {"正しさ": "1", "規約": "1"}), (None, None), (None, None), (None, None)], repr(rows))
        ledger_text = json.dumps(flow_rows(wt1), ensure_ascii=False)
        check("台帳に agent の戻り値の本文も指摘の文も transcript の本文も出ない",
              all(secret not in ledger_text for secret in ("秘密の本文XYZ", "秘密の指摘P", "秘密の指摘Q", "秘密の会話ABC")),
              ledger_text)
        run_task(wt1, "release", "T-110")

        run_task(wt1, "claim", "T-111")
        stopped = _write_run(os.path.join(tmp, "run-stopped"), _PASSED_RUN[:3] + [
            ("a5", "acceptor-2", {"verdict": "reject"}, (260, 300)),
            ("a6", "fix-2", None, (310, 320)),
        ])
        r = flow("T-111", {"stopped": True, "phase": "accept", "reason": "差し戻し"}, "--transcript-dir", stopped)
        check("止まった戻り値は RELEASED", r.stdout.splitlines()[-1] == "RELEASED\tT-111\taccept\t差し戻し", r.stdout + r.stderr)
        stops = [row for row in flow_rows(wt1) if row.get("event") == "flow_stopped" and row.get("task") == "T-111"]
        check("flow_stopped に phase と result の無い最後の agent の label",
              [(row["phase"], row["label"]) for row in stops] == [("accept", "fix-2")], repr(stops))
        check("止まっても届いたフェーズは書き、result の無い fix-2 は区間にしない",
              [row["label"] for row in stages_of("T-111")] == ["実装", "レビュー 1", "直し 1", "acceptor-2"],
              repr(stages_of("T-111")))

        run_task(wt1, "claim", "T-114")
        odd = _write_run(os.path.join(tmp, "run-odd-kinds"), [
            ("b1", "acceptor-1", {"verdict": "reject", "findings": ["x", "y", "z"],
                                  "findingKinds": ["正しさ", "謎の種類"]}, (0, 10)),
            ("b2", "acceptor-2", {"verdict": "reject", "findings": ["x", "y"], "findingKinds": ["規約", "簡素化", "完了条件"]},
             (20, 30)),
            ("b3", "acceptor-3", {"verdict": "reject", "findings": ["x", "y"]}, (40, 50)),
            ("b4", "acceptor-4", {"verdict": "reject"}, (60, 70)),
        ])
        flow("T-114", {"stopped": False}, "--transcript-dir", odd)
        odd_rows = stages_of("T-114")
        check("語彙外・足りない種類は不明に入り、超えた種類は数えず、kinds の合計は findings に等しい",
              [(row["findings"], row["kinds"]) for row in odd_rows[:2]]
              == [(3, {"正しさ": "1", "不明": "2"}), (2, {"規約": "1", "簡素化": "1"})], repr(odd_rows))
        check("findingKinds の無い差し戻しは件数がすべて不明、findings も無ければ 0 件と空の kinds",
              [(row["findings"], row["kinds"]) for row in odd_rows[2:]] == [(2, {"不明": "2"}), (0, {})], repr(odd_rows))
        run_task(wt1, "release", "T-114")

        run_task(wt1, "claim", "T-112")
        before = len(flow_rows(wt1))
        r = flow("T-112", {"stopped": False}, "--transcript-dir", os.path.join(tmp, "無いディレクトリ"))
        check("--transcript-dir のディレクトリが無ければ終了コード2で台帳に何も書かない",
              r.returncode == 2 and len(flow_rows(wt1)) == before, r.stdout + r.stderr)
        r = flow("T-112", {"stopped": False})
        check("--transcript-dir の無い旧い呼び方は flow_stage を書かない",
              r.returncode == 0 and stages_of("T-112") == [], r.stdout + r.stderr)
        run_task(wt1, "release", "T-112")

        run_task(wt1, "claim", "T-113")
        noisy = _write_run(os.path.join(tmp, "run-noisy"), [
            ("a1", "implement", {"stopped": False}, (0, 10)),
            ("a2", "acceptor-1", {"verdict": "accept"}, None),
            ("a3", "acceptor-2", "文字列の戻り値", (20, 30)),
            ("a4", "retrospect", {}, (40, 45)),
        ], noise=True)
        write(os.path.join(noisy, "agent-a4.jsonl"), "{壊れた行\n")
        r = flow("T-113", {"stopped": False}, "--transcript-dir", noisy)
        check("壊れた行・transcript の無い agent・時刻の読めない transcript を混ぜても落ちず、読めたフェーズだけ書く",
              r.returncode == 0 and [(row["label"], row.get("verdict")) for row in stages_of("T-113")]
              == [("implement", None), ("acceptor-2", "other")], r.stdout + r.stderr + repr(stages_of("T-113")))


def test_flow_journal_pstack_labels() -> None:
    say("tw flow-result: pstack のラベル 設計 は delegate、検証 <n> は review に写り、PASS は accept・FAIL は reject、壊れた結果は other")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _wt2 = make_repo(tmp)
        commit_task(main_path, taskfile.Task("T-130", "既存タスク130", "todo", "sonnet", "Y", (), BODY))
        run_task(wt1, "claim", "T-130")
        run = _write_run(os.path.join(tmp, "run-pstack"), [
            ("p1", "設計", {"stopped": False}, (0, 100)),
            ("p2", "検証 1", {"verdict": "PASS"}, (110, 150)),
            ("p3", "検証 2", {"verdict": "FAIL"}, (160, 200)),
            ("p4", "直し 1", {"stopped": False}, (210, 240)),
            ("p5", "検証 3", "壊れた文字列の戻り値", (250, 270)),
        ])
        r = run_task(wt1, "flow-result", "T-130", "--json-file", "-", "--transcript-dir", run,
                     stdin=json.dumps({"stopped": False}))
        rows = [x for x in flow_rows(wt1) if x.get("event") == "flow_stage" and x.get("task") == "T-130"]
        check("flow-result が通る", r.returncode == 0, r.stdout + r.stderr)
        check("設計は delegate、検証 n は review、直し n は今のまま delegate",
              [(x["stage"], x["label"]) for x in rows]
              == [("delegate", "設計"), ("review", "検証 1"), ("review", "検証 2"), ("delegate", "直し 1"),
                  ("review", "検証 3")], repr(rows))
        check("verdict は PASS が accept・FAIL が reject・壊れた結果は other（落ちない）",
              [x.get("verdict") for x in rows] == [None, "accept", "reject", None, "other"], repr(rows))
        run_task(wt1, "release", "T-130")
    now = datetime.now(timezone.utc).replace(microsecond=0)
    fail = metrics.Event(now - timedelta(days=1), "flow_stage", "T-130", {"stage": "review", "verdict": "reject"})
    lines = metrics.finding_kind_lines([fail], now - timedelta(days=28), now + timedelta(seconds=1))
    check("FAIL 由来の reject は REJECTED_RUNS が差し戻しの着手 1 を数える",
          lines and lines[0] == "REJECTED_RUNS\t1\t1", repr(lines))


def _claimed_last_column(stdout: str) -> str | None:
    line = next((l for l in stdout.splitlines() if l.startswith("CLAIMED\t")), None)
    return line.split("\t")[-1] if line is not None else None


def _phase_ids(stdout: str) -> list[str]:
    line = next((l for l in stdout.splitlines() if l.startswith("PHASES\t")), None)
    phases = json.loads(line.split("\t", 2)[2])["phases"] if line is not None else []
    return [p["id"] for entry in phases for p in (entry if isinstance(entry, list) else [entry])]


_OUT_OF_VOCABULARY_DIFFICULTY = "gpt"
_RESOLVED_FLOWS = {
    "script": {"haiku": "script", "sonnet": "script", "opus": "script", None: "script", "gpt": "script"},
    "pstack": {"haiku": "pstack", "sonnet": "pstack", "opus": "pstack", None: "pstack", "gpt": "pstack"},
    "by-difficulty": {"haiku": "script", "sonnet": "script", "opus": "pstack", None: "script", "gpt": "script"},
}


def test_resolve_task_flow_table() -> None:
    say("layout.resolve_task_flow: script・pstack は difficulty によらずそのまま、by-difficulty は opus だけ pstack で、ほか・無い・語彙の外は script")
    check("表の行は設定に書ける flow の値のすべて", set(_RESOLVED_FLOWS) == set(layout.FLOW_SETTING_VALUES), repr(layout.FLOW_SETTING_VALUES))
    columns = {*taskfile.DIFFICULTY_VALUES, None, _OUT_OF_VOCABULARY_DIFFICULTY}
    for config_flow, row in _RESOLVED_FLOWS.items():
        check(f"{config_flow} の行の列は difficulty の語彙・None・語彙の外", set(row) == columns, repr(sorted(map(str, row))))
        for difficulty, want in row.items():
            got = layout.resolve_task_flow(config_flow, difficulty)
            check(f"{config_flow} × {difficulty!r} は {want}", got == want, repr(got))


def test_by_difficulty_claim_and_plan_phases() -> None:
    say("flow = by-difficulty: opus のタスクは claim の記録と CLAIMED の flow= が pstack で plan-phases は設計・検証の並び、sonnet・haiku は script でレビューの並び。steps に retrospect を書けば振り返りも出る")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _wt2 = make_repo(tmp, branch="切らない", extra=f'flow = "{layout.FLOW_BY_DIFFICULTY}"\n')
        tasks = {"T-140": ("opus", "pstack"), "T-141": ("sonnet", "script"), "T-142": ("haiku", "script")}
        for task_id, (difficulty, _flow) in tasks.items():
            commit_task(main_path, taskfile.Task(task_id, f"難しさ {difficulty}", "todo", difficulty, "Y", (), PLANNED_BODY))
        pstack_ids = {taskfile.ID_ARCHITECT, taskfile.ID_VERIFY}
        script_ids = {taskfile.ID_ACCEPT}
        for task_id, (difficulty, flow) in tasks.items():
            claimed = run_task(wt1, "claim", task_id)
            recorded = [r.get("flow") for r in flow_rows(wt1) if r.get("event") == "claim" and r.get("task") == task_id]
            check(f"{difficulty} のタスクの claim は台帳の flow が {flow}", recorded == [flow], repr(recorded))
            check(f"{difficulty} のタスクの CLAIMED の行の最後の列は flow={flow}",
                  _claimed_last_column(claimed.stdout) == f"flow={flow}", claimed.stdout + claimed.stderr)
            phases = run_task(wt1, "plan-phases", task_id)
            ids = set(_phase_ids(phases.stdout))
            want, absent = (pstack_ids, script_ids) if flow == "pstack" else (script_ids, pstack_ids)
            absent = absent | {taskfile.ID_RETRO}
            check(f"{difficulty} のタスクの plan-phases は {sorted(want)} を持ち {sorted(absent)} を持たない",
                  want <= ids and not ids & absent, phases.stdout + phases.stderr)
            run_task(wt1, "release", task_id)
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _wt2 = make_repo(tmp, branch="切らない", extra='steps = ["implement","accept","retrospect"]\n')
        commit_task(main_path, taskfile.Task("T-143", "振り返りを明示", "todo", "sonnet", "Y", (), PLANNED_BODY))
        run_task(wt1, "claim", "T-143")
        phases = run_task(wt1, "plan-phases", "T-143")
        check("steps に retrospect を明示した設定の plan-phases は振り返りを持つ",
              taskfile.ID_RETRO in _phase_ids(phases.stdout), phases.stdout + phases.stderr)
        run_task(wt1, "release", "T-143")


def test_plan_phases_lanes() -> None:
    say("tw plan-phases --lanes: 組を並列の群1つで出し、2つ未満・重複・無い ID・ID との併用は何も出さず終了コード2、単件の出力は変わらない")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _wt2 = make_repo(tmp, branch="切らない")
        for task_id, summary in (("T-150", "一つ目"), ("T-151", "二つ目")):
            commit_task(main_path, taskfile.Task(task_id, summary, "todo", "sonnet", "Y", (), PLANNED_BODY))
        pair = run_task(wt1, "plan-phases", "--lanes", "T-151,T-150")
        line = next((l for l in pair.stdout.splitlines() if l.startswith("PHASES\t")), "")
        want = {"phases": [[{"id": "T-151", "name": "二つ目"}, {"id": "T-150", "name": "一つ目"}]], "current": 0, "finishedInGroup": []}
        got = json.loads(line.split("\t", 2)[2]) if line else None
        check("2件の組は並列の群1つで引数の順", pair.returncode == 0 and got == want, pair.stdout + pair.stderr)
        for label, args in (
            ("1件", ("--lanes", "T-150")),
            ("重複", ("--lanes", "T-150,T-150")),
            ("Beads に無い ID", ("--lanes", "T-150,T-999")),
            ("ID との併用", ("T-150", "--lanes", "T-150,T-151")),
        ):
            bad = run_task(wt1, "plan-phases", *args)
            check(f"{label}は何も出さず終了コード2", bad.returncode == 2 and bad.stdout == "", bad.stdout + bad.stderr)
        run_task(wt1, "claim", "T-150")
        single = run_task(wt1, "plan-phases", "T-150")
        check("単件の出力は PHASES T-150 のまま", single.stdout.startswith("PHASES\tT-150\t") and '"delegatedRange"' in single.stdout and "--lanes" not in single.stdout, single.stdout + single.stderr)
        run_task(wt1, "release", "T-150")


def test_claim_records_flow_and_old_claim_reads_script() -> None:
    say("tw claim: 着手の出来事に解いた flow を欄 flow で残して CLAIMED の行の末尾に flow= を出し、欄の無い旧い claim は metrics.flow_of が script と読む")
    with tempfile.TemporaryDirectory() as tmp:
        main_path, wt1, _wt2 = make_repo(tmp)
        for n in (120, 121):
            commit_task(main_path, taskfile.Task(f"T-{n}", f"既存タスク{n}", "todo", "sonnet", "Y", (), BODY))

        def claims_of(task_id: str) -> list[dict]:
            return [r for r in flow_rows(wt1) if r.get("event") == "claim" and r.get("task") == task_id]

        def set_flow(value: str) -> None:
            run_task(main_path, "config", "set", "flow", value)
            git(main_path, "add", "-A")
            git(main_path, "commit", "-q", "-m", f"flow={value}")
            git(wt1, "merge", "-q", "--ff-only", "main")

        set_flow("pstack")
        claimed = run_task(wt1, "claim", "T-120")
        check("flow = pstack の設定で claim の行に flow が pstack",
              [r.get("flow") for r in claims_of("T-120")] == ["pstack"], repr(claims_of("T-120")))
        check("flow = pstack の設定で CLAIMED の行の最後の列は flow=pstack",
              _claimed_last_column(claimed.stdout) == "flow=pstack", claimed.stdout + claimed.stderr)
        run_task(wt1, "release", "T-120")
        set_flow("script")
        claimed = run_task(wt1, "claim", "T-120")
        check("同じタスクの2回目の claim は script（flow の違う2回）",
              [r.get("flow") for r in claims_of("T-120")] == ["pstack", "script"], repr(claims_of("T-120")))
        check("flow = script の設定で CLAIMED の行の最後の列は flow=script",
              _claimed_last_column(claimed.stdout) == "flow=script", claimed.stdout + claimed.stderr)
        run_task(wt1, "release", "T-120")
        claimed = run_task(wt1, "claim", "T-121")
        check("flow = script の設定で別のタスクを claim しても行は flow が script",
              [r.get("flow") for r in claims_of("T-121")] == ["script"], repr(claims_of("T-121")))
        check("そのときの CLAIMED の行の最後の列も flow=script",
              _claimed_last_column(claimed.stdout) == "flow=script", claimed.stdout + claimed.stderr)
        run_task(wt1, "release", "T-121")

    base = datetime.now(timezone.utc).replace(microsecond=0)

    def _event(offset: float, kind: str, task: str, **fields: object) -> metrics.Event:
        return metrics.Event(base + timedelta(seconds=offset), kind, task, fields)

    old = [_event(0, "claim", "T-1")]
    check("欄 flow の無い旧い claim は script", metrics.flow_of(old, "T-1") == "script")
    check("claim の無いタスクも script", metrics.flow_of(old, "T-9") == "script")
    check("値が範囲外の claim は script", metrics.flow_of([_event(0, "claim", "T-1", flow="x")], "T-1") == "script")
    twice = [_event(0, "claim", "T-2", flow="script"), _event(5, "release", "T-2"), _event(10, "claim", "T-2", flow="pstack")]
    check("flow の違う2回の claim は最後の値", metrics.flow_of(twice, "T-2") == "pstack")


def test_metrics_flow_filter() -> None:
    say("tw metrics --flow: その流れで着手した件だけで同じ形の数を出し、付けなければ絞らず、値が外なら終了コード2")
    base = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=1)

    def _event(offset: float, kind: str, task: str, **fields: object) -> metrics.Event:
        return metrics.Event(base + timedelta(seconds=offset), kind, task, {"difficulty": "opus", **fields})

    events = [
        _event(0, "claim", "T-1"),
        _event(10, "lap", "T-1", stage="delegate", edge="start"),
        _event(70, "lap", "T-1", stage="delegate", edge="end"),
        _event(200, "ship", "T-1", result="SHIPPED"),
        _event(300, "claim", "T-2", flow="pstack"),
        _event(310, "lap", "T-2", stage="delegate", edge="start"),
        _event(910, "lap", "T-2", stage="delegate", edge="end"),
        _event(1000, "ship", "T-2", result="SHIPPED"),
        _event(1100, "verify", "T-3", result="VERIFIED"),
    ]
    script_only = metrics.filter_by_flow(events, "script")
    pstack_only = metrics.filter_by_flow(events, "pstack")
    check("旧い claim の T-1 と claim の無い T-3 は script、flow=pstack の T-2 は pstack",
          {e.task for e in script_only} == {"T-1", "T-3"} and {e.task for e in pstack_only} == {"T-2"})
    now = datetime.now(timezone.utc)
    end = now + timedelta(seconds=1)
    check("--flow script は T-1 だけ（shipped 1）",
          metrics.column_between(script_only, now - timedelta(days=7), end)["shipped"] == "1")
    check("--flow pstack は T-2 だけ（shipped 1）",
          metrics.column_between(pstack_only, now - timedelta(days=7), end)["shipped"] == "1")
    check("flow を付けない（None）は絞らず、全体の数と同じ",
          metrics.filter_by_flow(events, None) is events
          and metrics.column_between(events, now - timedelta(days=7), end)["shipped"] == "2")
    lines = metrics.stage_lines(pstack_only, 7)
    check("--stages --flow pstack の STAGE の行は T-2 の区間だけ（委譲 1件・中央値 600 秒）",
          any(row.startswith("STAGE\t委譲\topus\tnormal\t1\t600\t") for row in lines), repr(lines))
    with tempfile.TemporaryDirectory() as tmp:
        _main, wt1, _wt2 = make_repo(tmp)
        bogus = run_task(wt1, "metrics", "--flow", "bogus")
        check("--flow bogus は終了コード2", bogus.returncode == 2, bogus.stdout + bogus.stderr)
        both = run_task(wt1, "metrics", "--escapes", "--flow", "pstack")
        check("--escapes と --flow の同時指定は終了コード2", both.returncode == 2, both.stdout + both.stderr)
        plain = run_task(wt1, "metrics")
        flowed = run_task(wt1, "metrics", "--flow", "script")
        check("flow を付けない metrics は通る", plain.returncode == 0, plain.stdout + plain.stderr)
        check("--flow script も通る", flowed.returncode == 0, flowed.stdout + flowed.stderr)


def test_metrics_lane_filter() -> None:
    say("tw metrics --lane: claim の欄 lane_origin のあるタスクだけ（yes）・無いタスクだけ（no）で数え、付けなければ絞らず、値が外なら終了コード2")
    base = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=1)

    def _event(offset: float, kind: str, task: str, **fields: object) -> metrics.Event:
        return metrics.Event(base + timedelta(seconds=offset), kind, task, {"difficulty": "opus", **fields})

    events = [
        _event(0, "claim", "T-1", lane_origin="wt1"),
        _event(200, "ship", "T-1", result="SHIPPED"),
        _event(300, "claim", "T-2"),
        _event(1000, "ship", "T-2", result="SHIPPED"),
        _event(1100, "verify", "T-3", result="VERIFIED"),
    ]
    yes = metrics.filter_by_lane(events, "yes")
    no = metrics.filter_by_lane(events, "no")
    check("lane yes は印のある T-1 だけ", {e.task for e in yes} == {"T-1"})
    check("lane no は印の無い T-2 と claim の無い T-3", {e.task for e in no} == {"T-2", "T-3"})
    check("lane を付けない（None）は同じ list そのもの", metrics.filter_by_lane(events, None) is events)
    check("空文字の印は印なし", metrics.lane_origin_of([_event(0, "claim", "T-4", lane_origin="")], "T-4") is None)
    now = datetime.now(timezone.utc)
    end = now + timedelta(seconds=1)
    shipped = lambda evs: metrics.column_between(evs, now - timedelta(days=7), end)["shipped"]  # noqa: E731
    check("shipped は yes で1・no で1・None で2", (shipped(yes), shipped(no), shipped(events)) == ("1", "1", "2"))
    mixed = [
        _event(0, "claim", "T-1", flow="pstack", lane_origin="wt1"),
        _event(10, "claim", "T-2", flow="pstack"),
        _event(20, "claim", "T-3", lane_origin="wt1"),
    ]
    both = metrics.filter_by_lane(metrics.filter_by_flow(mixed, "pstack"), "yes")
    check("--flow pstack と --lane yes の併用は flow=pstack かつ印ありの T-1 だけ", {e.task for e in both} == {"T-1"})
    with tempfile.TemporaryDirectory() as tmp:
        _main, wt1, _wt2 = make_repo(tmp)
        bogus = run_task(wt1, "metrics", "--lane", "bogus")
        check("--lane bogus は終了コード2", bogus.returncode == 2, bogus.stdout + bogus.stderr)
        both_args = run_task(wt1, "metrics", "--escapes", "--lane", "yes")
        check("--escapes と --lane の同時指定は終了コード2", both_args.returncode == 2, both_args.stdout + both_args.stderr)
        for value in ("yes", "no"):
            ran = run_task(wt1, "metrics", "--lane", value)
            check(f"--lane {value} は通る", ran.returncode == 0, ran.stdout + ran.stderr)


def test_metrics_lane_groups() -> None:
    say("tw metrics: 同じ起点で区間の重なるタスクを組にし、マージが2件以上の組だけ lane_groups・lane_group_median_seconds・lane_ratio に出す")
    base = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=2)

    def _event(offset: float, kind: str, task: str, **fields: object) -> metrics.Event:
        return metrics.Event(base + timedelta(seconds=offset), kind, task, {"difficulty": "opus", **fields})

    def _lane_task(task: str, origin: str, first: float, last: float) -> list[metrics.Event]:
        return [_event(first, "claim", task, lane_origin=origin), _event(last, "ship", task, result="SHIPPED")]

    def _plain_task(task: str, first: float, last: float) -> list[metrics.Event]:
        return [_event(first, "claim", task), _event(last, "ship", task, result="SHIPPED")]

    now = datetime.now(timezone.utc)
    start, end = now - timedelta(days=7), now + timedelta(seconds=1)

    pair = sorted(_lane_task("T-1", "wt1", 0, 400) + _lane_task("T-2", "wt1", 100, 600), key=lambda e: e.at)
    groups = metrics.lane_groups(pair, start, end)
    check("同じ印で重なる2件は1組（マージ2件・最初の着手から最後のマージまで 600 秒）",
          len(groups) == 1 and groups[0][3] == 2 and (groups[0][2] - groups[0][1]).total_seconds() == 600, repr(groups))
    apart = sorted(_lane_task("T-1", "wt1", 0, 100) + _lane_task("T-2", "wt1", 200, 300), key=lambda e: e.at)
    check("区間の重ならない2件は組にならない", metrics.lane_groups(apart, start, end) == [])
    mixed = sorted(_lane_task("T-1", "wt1", 0, 400) + _lane_task("T-2", "wt2", 100, 600), key=lambda e: e.at)
    check("印の違う2件は組にならない", metrics.lane_groups(mixed, start, end) == [])
    lone = sorted(_lane_task("T-1", "wt1", 0, 400) + [_event(100, "claim", "T-2", lane_origin="wt1"), _event(200, "release", "T-2")],
                  key=lambda e: e.at)
    check("マージが1件だけ（もう1件は解放）の印は組にならない", metrics.lane_groups(lone, start, end) == [])
    chained = sorted(
        _lane_task("T-1", "wt1", 0, 300) + _lane_task("T-2", "wt1", 200, 500) + _lane_task("T-3", "wt1", 400, 700),
        key=lambda e: e.at,
    )
    groups = metrics.lane_groups(chained, start, end)
    check("重なりでつながる3件は1組（マージ3件）", len(groups) == 1 and groups[0][3] == 3, repr(groups))

    plain = _plain_task("T-9", 3000, 3500)
    events = sorted(pair + plain, key=lambda e: e.at)
    check("組の所要 600 秒・レーンでない script の中央値 500 秒・組2件なら lane_ratio は 0.60",
          metrics.lane_summary_lines(events, 7) == ["lane_groups\t1", "lane_group_median_seconds\t600", "lane_ratio\t0.60"],
          repr(metrics.lane_summary_lines(events, 7)))
    second = _lane_task("T-3", "wt3", 5000, 5500) + _lane_task("T-4", "wt3", 5100, 6000)
    events = sorted(pair + second + plain, key=lambda e: e.at)
    lines = metrics.lane_summary_lines(events, 7)
    check("中央値の違う2組（所要 600・1000 秒）で lane_ratio は 組の所要の中央値 ÷ 1件ずつの中央値の2倍（800÷1000）と同じ 0.80",
          lines == ["lane_groups\t2", "lane_group_median_seconds\t800", "lane_ratio\t0.80"], repr(lines))
    check("組が無ければ lane_groups\t0 の1行だけ", metrics.lane_summary_lines(apart + plain, 7) == ["lane_groups\t0"])
    lines = metrics.lane_summary_lines(pair, 7)
    check("レーンでないタスクが期間に無ければ lane_ratio の行は無い",
          lines == ["lane_groups\t1", "lane_group_median_seconds\t600"], repr(lines))

    with tempfile.TemporaryDirectory() as tmp:
        _main, wt1, _wt2 = make_repo(tmp)
        flow_dir = ledger.flow_dir(ledger.ledger_root(wt1))
        os.makedirs(flow_dir, exist_ok=True)
        with open(os.path.join(flow_dir, "lane-groups.jsonl"), "w", encoding="utf-8") as f:
            for e in events:
                f.write(json.dumps({"t": e.at.isoformat(), "event": e.kind, "task": e.task, **e.fields}) + "\n")
        out = run_task(wt1, "metrics").stdout.splitlines()
        names = [line.split("\t")[0] for line in out]
        check("metrics の出力は既存の行の名前と順のまま、末尾に新しい3行が付く",
              names[:3] == ["PERIOD", "shipped", "lead_median_seconds"]
              and names[-4:-3] == ["long_handback"] and names[-3:] == ["lane_groups", "lane_group_median_seconds", "lane_ratio"],
              repr(out))
        check("--lane yes は並行の組の行を出さない",
              not any(n.startswith("lane_") for n in (l.split("\t")[0] for l in run_task(wt1, "metrics", "--lane", "yes").stdout.splitlines())))


def test_metrics_counts_flow_stage_once() -> None:
    say("tw metrics --stages: flow_stage のある着手は委譲・レビューを flow_stage だけから1回ずつ数え、旧い着手は lap から数える")
    base = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=1)

    def _event(offset: float, kind: str, task: str, **fields: object) -> metrics.Event:
        return metrics.Event(base + timedelta(seconds=offset), kind, task, {"difficulty": "opus", **fields})

    new_run = [
        _event(0, "claim", "T-1"),
        _event(10, "lap", "T-1", stage="delegate", edge="start"),
        _event(100, "lap", "T-1", stage="delegate", edge="end"),
        _event(110, "lap", "T-1", stage="review", edge="start"),
        _event(300, "flow_stage", "T-1", stage="delegate", start=_iso(10, base), end=_iso(95.5, base), seconds=85),
        _event(301, "flow_stage", "T-1", stage="review", start=_iso(120, base), end=_iso(180, base), seconds=60,
               verdict="accept"),
        _event(400, "ship", "T-1", result="SHIPPED"),
    ]
    old_run = [
        _event(0, "claim", "T-2"),
        _event(10, "lap", "T-2", stage="delegate", edge="start"),
        _event(70, "lap", "T-2", stage="delegate", edge="end"),
        _event(80, "lap", "T-2", stage="review", edge="start"),
        _event(200, "ship", "T-2", result="SHIPPED"),
    ]
    durations, opens = metrics.stage_durations(new_run, 7)
    check("新しい着手の委譲は flow_stage の1回だけ（lap と足して2回にならない）",
          durations.get(("委譲", "opus", "normal")) == [85.0], repr(durations))
    check("新しい着手のレビュー役の回は flow_stage の1回だけ", durations.get(("レビュー役", "opus", "normal")) == [60.0], repr(durations))
    check("新しい着手の計画は claim から最初の lap までのまま", durations.get(("計画", "opus", "normal")) == [10.0], repr(durations))
    check("新しい着手では lap の閉じ残り（review の start）を OPEN に数えない", opens == {}, repr(opens))
    durations, opens = metrics.stage_durations(old_run, 7)
    check("flow_stage の無い旧い着手は lap の対から委譲を数える", durations.get(("委譲", "opus", "normal")) == [60.0], repr(durations))
    check("旧い着手は lap の閉じ残りを OPEN に数える", opens == {"レビュー役": 1}, repr(opens))
    spans = metrics.task_stage_spans(new_run, "T-1")
    check("task_stage_spans も委譲の区間を flow_stage の1つだけ返す",
          spans is not None and [p for p in spans[0] if p[0] == "委譲"] == [
              ("委譲", base + timedelta(seconds=10), base + timedelta(seconds=95))], repr(spans))


def test_metrics_counts_finding_kinds() -> None:
    say("finding_kind_lines: 期間内のレビュー役の flow_stage から差し戻しの着手の数と種類ごとの件数を出し、旧い行・期間外は種類に数えない")
    now = datetime.now(timezone.utc).replace(microsecond=0)
    start, end = now - timedelta(days=28), now + timedelta(seconds=1)

    def _review(days_ago: float, task: str, verdict: str, **fields: object) -> metrics.Event:
        return metrics.Event(now - timedelta(days=days_ago), "flow_stage", task, {"stage": "review", "verdict": verdict, **fields})

    events = [
        _review(1, "T-1", "reject", findings=3, kinds={"正しさ": "2", "規約": "1"}),
        _review(1, "T-1", "reject", findings=1, kinds={"不明": "1"}),
        _review(1, "T-1", "accept"),
        _review(2, "T-2", "accept"),
        _review(3, "T-3", "reject"),
        _review(40, "T-4", "reject", findings=5, kinds={"簡素化": "5"}),
        metrics.Event(now - timedelta(days=1), "flow_stage", "T-5", {"stage": "delegate", "kinds": {"規約": "9"}}),
    ]
    check("差し戻しの着手の数と届いた着手の数、種類は4種類と不明の順で0の行も出す",
          metrics.finding_kind_lines(events, start, end) == [
              "REJECTED_RUNS\t2\t3", "FINDING_KIND\t完了条件\t0", "FINDING_KIND\t正しさ\t2", "FINDING_KIND\t規約\t1",
              "FINDING_KIND\t簡素化\t0", "FINDING_KIND\t不明\t1"], repr(metrics.finding_kind_lines(events, start, end)))
    check("flow_stage が無い・期間にレビュー役の行が無ければ空の一覧",
          metrics.finding_kind_lines([], start, end) == [] and metrics.finding_kind_lines(events[5:], start, end) == [])

    def _columns(rows: list[metrics.Event]) -> list[str]:
        column = metrics.column_between(rows, start, end)
        return [column[n] for n in ("finding_correctness", "finding_criteria", "finding_convention", "finding_simplify")]

    by_kind = dict(line.split("\t")[1:] for line in metrics.finding_kind_lines(events, start, end)[1:])
    check("tw metrics の4列は同じ期間の finding_kind_lines の件数と一致する",
          _columns(events) == [by_kind[k] for k in ("正しさ", "完了条件", "規約", "簡素化")], repr(_columns(events)))
    old_reject = [events[4]]
    check("kinds の欄の無い旧い差し戻しだけの期間・レビュー役の行が無い期間は -",
          _columns(old_reject) == ["-"] * 4 and _columns([]) == ["-"] * 4, repr(_columns(old_reject)))
    check("差し戻しの無い期間は 0 件", _columns([events[3]]) == ["0"] * 4, repr(_columns([events[3]])))
    check("4列は増えると悪い", metrics.worse("finding_convention", "2", "1") and not metrics.worse("finding_convention", "0", "-"))


def test_intervention_effect_judges_finding_kinds() -> None:
    say("intervention_effect: 指摘の種類の4列を狙う兆候に書くと、件数を shipped で割った割合で KEEP・REVERT を出す")
    sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "retrospect", "scripts"))
    effect = importlib.import_module("intervention_effect")
    now = datetime.now(timezone.utc).replace(microsecond=0)
    registered, shipped, due = now - timedelta(days=60), now - timedelta(days=59), now - timedelta(days=1)

    def _ships(at: datetime, count: int) -> list[metrics.Event]:
        return [metrics.Event(at, "ship", f"T-{i}", {"result": "SHIPPED"}) for i in range(count)]

    def _reject(at: datetime, count: int) -> metrics.Event:
        kinds = {kind: str(count) for kind in flow_journal.FINDING_KINDS}
        return metrics.Event(at, "flow_stage", "T-0", {"stage": "review", "verdict": "reject", "kinds": kinds})

    before, after = registered - timedelta(days=1), due - timedelta(days=1)
    for name in ("finding_correctness", "finding_criteria", "finding_convention", "finding_simplify"):
        evidence = effect.evidence_of({taskfile.INTERVENTION_SIGNAL: f"`{name}`"}, set(), set())
        member = effect.Intervention("T-100", evidence, registered, shipped, due, "-", "-")
        # 件数は 10→10 で同じでも、shipped が 10→20 なので割合は半分
        helped = [*_ships(before, 10), _reject(before, 10), *_ships(after, 20), _reject(after, 10)]
        flat = [*_ships(before, 10), _reject(before, 5), *_ships(after, 20), _reject(after, 10)]
        got = effect._judge_signal(evidence, (member,), helped, [])
        check(f"{name}: 割合が下がれば KEEP",
              (evidence.name, got.value1, got.value2, got.outcome) == (name, "1(n=10)", "0.5(n=20)", "KEEP"), repr(got))
        got = effect._judge_signal(evidence, (member,), flat, [])
        check(f"{name}: 件数が増えても割合が同じなら REVERT", got.outcome == "REVERT", repr(got))


def test_metrics_counts_reverts() -> None:
    say("tw metrics: revert_within_7d はマージから7日以内に revert されたタスクを1本ずつ数え、reverts が無ければ - を返す")
    tmp = tempfile.mkdtemp()
    try:
        repo = os.path.join(tmp, "repo")
        os.makedirs(repo)
        git(repo, "init", "-q", "-b", "main")
        git(repo, "config", "user.email", "test@example.com")
        git(repo, "config", "user.name", "test")
        for name, subject in (("a", "T-1: a"), ("b", "no task id here"), ("c", "T-3, c")):
            write(os.path.join(repo, name), name)
            git(repo, "add", name)
            git(repo, "commit", "-q", "-m", subject)
        shas = git(repo, "log", "--format=%H", "--reverse").stdout.split()
        for sha in shas:
            git(repo, "revert", "--no-edit", sha)
        reverts = metrics.read_reverts(repo, "main")
        check("revert の元の件名の先頭の課題の ID を引く（引けない件名は読み飛ばす）",
              sorted(r.task for r in reverts) == ["T-1", "T-3"] and all(len(r.sha) == 40 for r in reverts),
              repr(reverts))
    finally:
        shutil.rmtree(tmp)

    base = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=30)

    def _ship(task: str, days: float) -> metrics.Event:
        return metrics.Event(base + timedelta(days=days), "ship", task, {"result": "SHIPPED"})

    def _revert(task: str, days: float) -> metrics.Revert:
        return metrics.Revert(task, "0" * 40, base + timedelta(days=days))

    shipped = [_ship("T-1", 0), _ship("T-2", 0), _ship("T-3", 1)]
    got = metrics.revert_tasks(
        shipped, [_revert("T-1", 2), _revert("T-1", 3), _revert("T-2", 8), _revert("T-9", 1)]
    )
    check("7日以内の revert だけ数え、何度 revert されても1本で、送っていないタスクは数えない", got == {"T-1"}, repr(got))
    start, end = base - timedelta(days=1), base + timedelta(days=5)
    check("column_between は reverts が None なら revert_within_7d を - にする",
          metrics.column_between(list(shipped), start, end)["revert_within_7d"] == "-")
    check("column_between は reverts があれば revert_within_7d に本数を出す",
          metrics.column_between(list(shipped), start, end, [_revert("T-1", 2)])["revert_within_7d"] == "1")

    def _ship_failed(task: str, **fields: object) -> metrics.Event:
        return metrics.Event(base + timedelta(days=1), "ship", task, {"result": "VERIFY_FAILED", **fields})

    none_col = metrics.column_between(list(shipped), start, end)
    check("ship の VERIFY_FAILED が無ければ内訳の2行は -",
          none_col["ship_verify_failed_stages"] == "-" and none_col["ship_verify_failed_without_tests"] == "-")
    failed = [
        _ship_failed("T-1", stages={"test": "fail", "lint": "pass"}, tests={"test: a > b": "fail"}, rc=1),
        _ship_failed("T-2", stages={"test": "fail"}, rc=134),
        _ship_failed("T-3", stages={"test:e2e": "fail"}, rc=1),
        _ship_failed("T-4", rc=1),
    ]
    col = metrics.column_between(list(shipped) + failed, start, end)
    check("ship_verify_failed_stages は fail の段名ごとの回数を多い順に並べ、段の無い記録は -",
          col["ship_verify_failed_stages"] == "test=2,-=1,test:e2e=1",
          col["ship_verify_failed_stages"])
    check("ship_verify_failed_without_tests は fail の段があって tests が空の回の数",
          col["ship_verify_failed_without_tests"] == "2", col["ship_verify_failed_without_tests"])
    check("内訳の2行は WORSE の判定に入らない",
          not metrics.worse("ship_verify_failed_stages", "test=5", "test=1")
          and not metrics.worse("ship_verify_failed_without_tests", "5", "1"))


def test_metrics_escapes_lists_candidates() -> None:
    say("tw metrics --escapes: 元のマージから7日以内の bug で同じファイルを変えたもの・revert を候補に出し、結び済みなどは出さない")
    now = datetime.now(timezone.utc).replace(microsecond=0)
    base = now - timedelta(days=20)

    def _ship(task: str, days: float) -> metrics.Event:
        return metrics.Event(base + timedelta(days=days), "ship", task, {"result": "SHIPPED"})

    files = {
        "T-1": {"a.py", "b.py"},
        "T-2": {"b.py", "z.py"},
        "T-3": {"b.py"},
        "T-4": {"y.py"},
        "T-5": {"a.py"},
        "T-6": {"a.py"},
    }
    kinds = {"T-2": "bug", "T-3": "feature", "T-4": "bug", "T-5": "bug", "T-6": "bug"}
    events = [_ship("T-1", 0), _ship("T-2", 1), _ship("T-3", 2), _ship("T-4", 3), _ship("T-5", 4), _ship("T-6", 14)]

    def run(linked: set[tuple[str, str]], reverts: list[metrics.Revert] | None = None, days: int = 28) -> list[str]:
        return metrics.escape_candidates(
            events, lambda t: files.get(t, set()), lambda t: kinds.get(t), linked, days, reverts, now
        )

    got = run({("T-5", "T-1")})
    check("同じファイルを変えた7日以内の bug だけ出す（7日超・bug でない・ファイルが重ならない・結び済みは出さない）",
          got == ["ESCAPE\tbug\tT-1\tT-2\tb.py"], repr(got))
    check("結ばれていなければ別の bug の候補も出る", "ESCAPE\tbug\tT-1\tT-5\ta.py" in run(set()), repr(run(set())))
    revert = metrics.Revert("T-1", "f" * 40, base + timedelta(days=2))
    check("7日以内の revert を ESCAPE revert で出す",
          f"ESCAPE\trevert\tT-1\t{'f' * 40}" in run({("T-5", "T-1")}, [revert]), repr(run(set(), [revert])))
    check("何も無ければ空（呼ぶ側が NOTHING を出す）", metrics.escape_candidates([], lambda t: set(), lambda t: None, set(), 28, [], now) == [])
    check("期間の外の元は候補にしない", run(set(), days=1) == [], repr(run(set(), days=1)))


def test_metrics_rules_lists_every_rule() -> None:
    say("tw metrics --rules: 関門の規則のキーの全行を拒否と log-only に分けて数え、発火0件の規則も出す")
    now = datetime(2026, 12, 20, tzinfo=timezone.utc)
    rows = [
        {"at": "2026-12-19T00:00:00Z", "hook": hook_rules.COMMIT_GUARD, "rule": hook_rules.GIT_COMMIT, "actor": "main"},
        {"at": "2026-12-19T00:00:00.123456789Z", "hook": hook_rules.HANDBACK_GUARD,
         "rule": hook_rules.FRICTION_LOG_MISSING, "actor": "subagent", "mode": ledger.DENIAL_LOG_ONLY},
        {"at": "2026-10-01T00:00:00Z", "hook": hook_rules.COMMIT_GUARD, "rule": hook_rules.GIT_COMMIT, "actor": "main"},
        {"at": "2026-12-19T00:00:00Z", "hook": "deny-sed-in-place", "rule": "sed-in-place", "actor": "main"},
    ]
    lines = hook_rules.rule_lines(rows, now - timedelta(days=30), now)
    check("RULES の全行を1行ずつ出す",
          len(lines) == sum(len(rules) for rules in hook_rules.RULES.values()), repr(lines))
    check("期間の中の拒否だけを数える", f"RULE\t{hook_rules.COMMIT_GUARD}\t{hook_rules.GIT_COMMIT}\t1\t0" in lines, repr(lines))
    check("log-only は5列目に数える",
          f"RULE\t{hook_rules.HANDBACK_GUARD}\t{hook_rules.FRICTION_LOG_MISSING}\t0\t1" in lines, repr(lines))
    check("発火0件の規則も 0・0 で出す", f"RULE\t{hook_rules.COMMIT_GUARD}\t{hook_rules.GIT_PUSH}\t0\t0" in lines, repr(lines))
    check("RULES に無い hook の行は出さない", not any("sed-in-place" in line for line in lines), repr(lines))


TESTS = (
    test_unregistered_tests_named,
    test_all_tests_registered,
    test_config_flow_values,
    test_config_schema_step_candidates,
    test_config_set_steps_custom_order,
    test_config_doctor_unknown_step,
    test_config_commit_task_id,
    test_config_lanes,
    test_config_weekly_material,
    test_config_schema_repos_land,
    test_config_schema_groups,
    test_config_repos_table,
    test_flow_result_writes_relays_and_releases,
    test_flow_result_stop_retires_lane,
    test_flow_result_writes_journal_stages,
    test_flow_journal_pstack_labels,
    test_resolve_task_flow_table,
    test_by_difficulty_claim_and_plan_phases,
    test_plan_phases_lanes,
    test_claim_records_flow_and_old_claim_reads_script,
    test_metrics_flow_filter,
    test_metrics_lane_filter,
    test_metrics_lane_groups,
    test_metrics_counts_flow_stage_once,
    test_metrics_counts_finding_kinds,
    test_intervention_effect_judges_finding_kinds,
    test_metrics_counts_reverts,
    test_metrics_escapes_lists_candidates,
    test_metrics_rules_lists_every_rule,
    test_claim_holds_task_stopped_twice,
)


if __name__ == "__main__":
    refuse_direct_run()

