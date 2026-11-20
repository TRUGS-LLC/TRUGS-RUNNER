# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Single v2 execution, retained versions and the PR18 migration inventory."""

import json
from pathlib import Path

import pytest
from test_actions_v2 import action_fixture, action_properties, write_action
from test_continue_v2 import continue_fixture, effect_path
from test_record_erasure import store_bytes

from executable_trug import cli, rail, runner, snapshot
from executable_trug.record import read_record
from executable_trug.record_schema import RecordError

ROOT = Path(__file__).resolve().parents[1]


# AGENT SHALL VALIDATE RECORD test_only_start_continue_can_advance_v2_run.
def test_only_start_continue_can_advance_v2_run(tmp_path, capsys):
    assert set(rail.__all__) == {"RailError", "start", "continue_run", "read_state"}
    with pytest.raises(SystemExit) as help_result:
        cli.main(["--help"])
    assert help_result.value.code == 0
    assert "{create,check,run,test,start,pin,continue}" in capsys.readouterr().out
    run, head, _ = continue_fixture(tmp_path)
    beginning = read_record(run, head)
    assert beginning.entries[0]["data"]["step_protocol_version"] == 2
    assert beginning.position["steps"] == 0
    assert not effect_path(run).exists()
    for module in (rail, runner, cli):
        for name in (
            "execute",
            "transition",
            "surface",
            "resume",
            "drive",
            "drive_candidate",
        ):
            assert not hasattr(module, name)
    for args in (
        [verb, "--run-dir", str(run)]
        for verb in ("execute", "transition", "surface", "resume")
    ):
        with pytest.raises(SystemExit) as refusal:
            cli.main(args)
        assert refusal.value.code == 2
    for args in (
        ["--actions-v2", "start"],
        ["continue", "--run-dir", str(run), "--outcome", "done"],
    ):
        with pytest.raises(SystemExit) as refusal:
            cli.main(args)
        assert refusal.value.code == 2
    capsys.readouterr()
    assert read_record(run).entries == beginning.entries
    result = rail.continue_run(run, head)
    final = read_record(run, result["head"])
    assert [entry["kind"] for entry in final.entries] == [
        "start",
        "step_intent",
        "observation",
        "transition",
    ]
    assert final.position["steps"] == 1 and final.position["cursor"] == "done"
    assert effect_path(run).read_text() == "effect\n"


@pytest.mark.parametrize("ambiguous", [False, True])
# AGENT SHALL VALIDATE RECORD legacy_layout SUBJECT_TO DATA retained_bytes.
def test_legacy_and_ambiguous_layout_refusals(tmp_path, capsys, ambiguous):
    from record_compare import verified_fixture

    files = verified_fixture(ROOT / "tests/fixtures/phase1-exit")
    run = tmp_path / "run"
    run.mkdir()
    (run / "run.json").write_bytes(files["no-plugin/question-1/run.json"])
    if ambiguous:
        (run / "record").mkdir()
    before = store_bytes(run)
    reason = (
        "ambiguous_record_layout"
        if ambiguous
        else "legacy_record_requires_original_runner"
    )
    head = tmp_path / "head.json"
    head.write_text("null")
    assert (
        cli.main(["continue", "--run-dir", str(run), "--expected-head", str(head)]) == 2
    )
    result = json.loads(capsys.readouterr().out)
    assert result["error"] == reason
    for operation in (read_record, rail.read_state, cli.inspect):
        with pytest.raises(RecordError, match=reason):
            operation(run)
    assert store_bytes(run) == before


@pytest.mark.parametrize(
    "feature",
    ["gateway", "container", "child", "fan_out", "hooks", "memory", "completion"],
)
# AGENT SHALL VALIDATE RECORD test_later_stage_boundary_still_refused_after_cutover.
def test_later_stage_boundary_still_refused_after_cutover(tmp_path, feature):
    if feature == "gateway":
        from test_model_v2 import model_fixture, retained

        from executable_trug.actions_record import NAMESPACE

        run, head, stub, _ = model_fixture(tmp_path)
        with pytest.raises(RecordError) as refused:
            rail.continue_run(run, head)
        assert refused.value.reason == "gateway_unreachable"
        view = read_record(run, refused.value.evidence["head"])
        calls = retained(
            view, view.entries[-1]["extensions"][NAMESPACE]["model_calls_ref"]
        )
        assert calls["gateway"]["binding_id"] is None
        assert calls["provenance"] == "model-gateway"
        assert stub.row == 0
        assert [e["kind"] for e in view.entries] == ["start", "step_intent", "halt"]
        return
    entry, root, document = action_fixture(tmp_path / "install")
    props = action_properties(document)
    if feature in {"child", "fan_out"}:
        props["action_kind"] = feature
    elif feature in {"container", "memory", "hooks"}:
        surface = props["command_surface"]
        if feature == "container":
            surface["environment"] = "container"
        elif feature == "memory":
            surface["memory"] = ["memory"]
        else:
            surface["hooks"] = []
    else:
        document["nodes"][0]["properties"]["completion"] = {}
    write_action(entry, document)
    run = tmp_path / "run"
    with pytest.raises(RecordError) as refused:
        rail.start(entry, root, "input", run, snapshot_store=tmp_path / "store")
    view = read_record(run, refused.value.evidence["head"])
    assert view.status == "failed_start"
    assert [e["kind"] for e in view.entries] == ["failed_start"]
    assert not list((run / "content/evidence").iterdir())
    assert refused.value.evidence["detail"]["check"]


@pytest.mark.parametrize("keyword", [{}, {"actions_v2": True}])
# AGENT SHALL VALIDATE RECORD keyword SUBJECT_TO DATA v2_only.
def test_actions_v2_true_and_absent_use_one_path(tmp_path, keyword):
    from executable_trug import authoring

    draft = tmp_path / "draft"
    graph = authoring.create(draft)["graph"]
    run = tmp_path / "run"
    result = rail.start(
        graph,
        draft,
        {"task": "same"},
        run,
        snapshot_store=tmp_path / "store",
        **keyword,
    )
    view = read_record(run, result["head"])
    assert view.entries[0]["data"]["step_protocol_version"] == 2
    binding = view.entries[0]["data"]["program"]
    published = snapshot.readmit_snapshot(
        binding["snapshot_store"], binding["snapshot_id"], **keyword
    )
    assert published.programs[Path(graph).name].step_protocol_version == 2
    advanced = rail.continue_run(run, result["head"])
    verified = read_record(run, advanced["head"])
    assert [e["kind"] for e in verified.entries] == [
        "start",
        "step_intent",
        "observation",
        "transition",
    ]
    assert verified.position["cursor"] == "review"
    assert verified.entries[-1]["data"]["outcome"] == "review"


@pytest.mark.parametrize("value", [False, None, 0, 1, "True", [], {}])
# AGENT SHALL VALIDATE RECORD keyword SUBJECT_TO DATA reported_refusal.
def test_actions_v2_other_values_report_error(tmp_path, value):
    run = tmp_path / "run"
    with pytest.raises(RecordError) as refused:
        rail.start(tmp_path / "absent.json", tmp_path, None, run, actions_v2=value)
    assert refused.value.reason == "invalid_actions_v2"
    assert refused.value.evidence == {
        "expected": True,
        "observed": value,
        "recorded": False,
    }
    assert not run.exists()
    with pytest.raises(snapshot.SnapshotError) as refused:
        snapshot.readmit_snapshot(tmp_path, "absent", actions_v2=value)
    assert refused.value.check == "invalid_actions_v2"
    assert refused.value.expected is True and refused.value.observed == value


# AGENT SHALL VALIDATE RECORD test_migration_ledger_accounts_for_every_original_assertion.
def test_migration_ledger_accounts_for_every_original_assertion():
    import ast
    import hashlib

    ledger = json.loads((ROOT / "tests/baseline/v2-classes.json").read_text())
    definitions = {}
    for row in ledger["assertions"]:
        assert row["disposition"] in {"implemented", "replaced", "deferred"}
        assert row["reason"] and row["spec"]
        assert row["coverage"]
        for target in row["coverage"]:
            path, _, name = target.partition("::")
            if path not in definitions:
                definitions[path] = {
                    n.name
                    for n in ast.parse((ROOT / path).read_text()).body
                    if isinstance(n, ast.FunctionDef)
                }
            if name:
                assert name in definitions[path], target
    for row in ledger["retained_tests"]:
        raw = (ROOT / row["path"]).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == row["sha256"]
