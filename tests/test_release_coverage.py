# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Release coverage derived from verified runs of the shipped, unchanged rails."""

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
from support.scripted_model import ScriptedModel

from executable_trug import rail
from executable_trug.actions_record import NAMESPACE
from executable_trug.discussion import view_recorded
from executable_trug.person import retained_person_value
from executable_trug.record import read_record
from executable_trug.record_schema import RecordError
from executable_trug.runner import readmit_binding
from executable_trug.views import action_presentations

ROOT = Path(__file__).resolve().parents[1]
KINDS = {"program", "person", "tool", "model"}
EXAMPLE_RAILS = {
    "letter-classification",
    "faq-answer",
    "development-ladder",
    "development-orchestration",
}
FIXTURES = ROOT / "tests/fixtures/release-coverage"


# AGENT developer SHALL IMPLEMENT FUNCTION read_json.
def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


# AGENT developer SHALL IMPLEMENT FUNCTION write_json.
def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False) + "\n", encoding="utf-8")
    return str(path)


# AGENT developer SHALL DEFINE RECORD coverage.
class Coverage:
    # AGENT developer SHALL IMPLEMENT FUNCTION __init__.
    def __init__(self, name):
        self.name = name
        self.identity = None
        self.terminals = set()
        self.expected_terminals = set()
        self.cases = set()
        self.expected_cases = set()
        self.kinds = set()
        self.declared_kinds = set()
        self.person_pauses = []
        self.resumes = []
        self.runs = {}

    # AGENT developer SHALL IMPLEMENT FUNCTION observe.
    def observe(self, run, head):
        view = read_record(run, head)
        assert view.head == head
        start = view.entries[0]
        assert start["kind"] == "start"
        program = readmit_binding(start["data"]["program"], actions_v2=True)
        identity = (program.rail_id, program.rail_bytes_sha256)
        if self.identity is not None:
            assert self.identity == identity, "Coverage mixed different captured rails"
        self.identity = identity
        assert start["data"]["position"]["cursor"] == program.entry
        actions = {n.id: n.action for n in program.nodes.values() if n.action}
        self.expected_terminals.update(
            n.id for n in program.nodes.values() if n.is_terminal()
        )
        self.expected_cases.update(
            (node, case["outcome"])
            for node, action in actions.items()
            for case in action.gate["cases"]
        )
        self.declared_kinds.update(action.kind for action in actions.values())
        for entry in view.entries:
            data = entry["data"]
            if entry["kind"] == "terminal":
                self.terminals.add(data["node"])
            elif entry["kind"] == "transition":
                self.cases.add((data["from"], data["outcome"]))
                # V2 records completion on the transition itself. Historical
                # terminal entries and v2 terminal positions are both retained
                # record evidence, checked against the captured graph below.
                if data["position"]["phase"] == "terminal":
                    assert program.nodes[data["to"]].is_terminal()
                    self.terminals.add(data["to"])
            elif entry["kind"] == "step_intent":
                action = actions[data["node"]]
                self.kinds.add(action.kind)
        self.runs[str(run)] = {"head": view.head, "binding": start["data"]["program"]}
        return view

    # AGENT developer SHALL IMPLEMENT FUNCTION resumed.
    def resumed(self, before, after, first_pid, later_pid, returned=None):
        assert first_pid != later_pid
        assert after.entries[: len(before.entries)] == before.entries
        assert len(after.entries) > len(before.entries)
        assert before.position["phase"] == "running"
        assert before.position["pending_intent"] is None
        assert before.position["pending_observation"] is None
        program = readmit_binding(before.entries[0]["data"]["program"], actions_v2=True)
        node = before.position["cursor"]
        action = program.nodes[node].action
        assert action.kind == "person"
        # An ordinary person wait has no intent yet. Its durable evidence is
        # the running cursor and captured declaration at the returned head.
        # Reconstruct the presentation from that verified prefix, then require
        # the later process to submit and observe precisely this next action.
        presentation = action_presentations(
            program,
            program.nodes[node],
            before.position,
            before.input,
            before.state,
            driver={"head": before.head},
            recorded=view_recorded(action, before),
        )
        if returned is not None:
            assert returned["head"] == before.head
            assert returned["pending_person"] == presentation["person"]
        suffix = after.entries[len(before.entries) :]
        intent = suffix[0]
        assert intent["kind"] == "step_intent" and intent["data"]["node"] == node
        assert (
            intent["data"]["attempt"] == before.position["invocations"].get(node, 0) + 1
        )
        request = retained_person_value(after.values, intent["data"]["request_ref"])
        assert request["invocation_request"]["input"] == presentation["person"]["input"]
        submission = request["person_submission"]
        assert submission["source"] == "person"
        observation = next(
            e
            for e in suffix
            if e["kind"] == "observation"
            and e["data"]["intent_digest"] == intent["digest"]
        )
        assert observation["data"]["node"] == node
        result = retained_person_value(
            after.values, observation["extensions"][NAMESPACE]["output_ref"]
        )
        assert result == submission["value"]
        evidence = {
            "retained_head": before.head,
            "continued_head": after.head,
            "first_pid": first_pid,
            "later_pid": later_pid,
            "person_node": node,
            "position": before.position,
            "presentation": presentation["person"],
            "intent": intent["digest"],
            "observation": observation["digest"],
        }
        self.person_pauses.append(evidence)
        self.resumes.append(evidence)

    # AGENT developer SHALL IMPLEMENT FUNCTION report.
    def report(self):
        return {
            "rail": self.name,
            "identity": self.identity,
            "terminals": sorted(self.terminals),
            "expected_terminals": sorted(self.expected_terminals),
            "cases": sorted(self.cases),
            "expected_cases": sorted(self.expected_cases),
            "kinds": sorted(self.kinds),
            "declared_kinds": sorted(self.declared_kinds),
            "person_pauses": self.person_pauses,
            "resumes": self.resumes,
            "runs": self.runs,
        }


# AGENT developer SHALL IMPLEMENT FUNCTION command.
def command(arguments, root, allowed=(0, 2, 3, 21)):
    environment = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    environment["PYTHONPATH"] = os.pathsep.join(
        (str(ROOT / "src"), str(ROOT / "examples/development-orchestration"))
    )
    process = subprocess.Popen(
        [str(a) for a in arguments],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=environment,
    )
    try:
        stdout, stderr = process.communicate(timeout=180)
    except BaseException:
        process.kill()
        process.communicate()
        raise
    with (root / "processes.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(
            json.dumps(
                {
                    "pid": process.pid,
                    "argv": list(map(str, arguments)),
                    "returncode": process.returncode,
                    "stdout": stdout,
                    "stderr": stderr,
                }
            )
            + "\n"
        )
    assert process.returncode in allowed, stdout + stderr
    return json.loads(stdout), process.pid


# AGENT developer SHALL IMPLEMENT FUNCTION drive.
def drive(coverage, run, status, persons=(), adapter=None, adapter_values=None):
    supplied = iter(persons)
    for _ in range(100):
        if status["position"]["phase"] != "running":
            break
        options = {}
        if status.get("pending_person"):
            coverage.observe(run, status["head"])
            person = next(supplied, None)
            if person is None:
                break
            options["person_input"] = person
        try:
            status = rail.continue_run(
                run,
                status["head"],
                _model_adapter=adapter,
                adapter_values=adapter_values,
                **options,
            )
        except RecordError as exc:
            # Malformed-input samples deliberately retain a runner halt. Read its
            # actual head and position; the sample's expected reason is checked
            # by pattern_runs, rather than treating any exception as coverage.
            if not exc.evidence.get("recorded"):
                raise
            view = coverage.observe(run, exc.evidence["head"])
            assert view.position["phase"] == "halted"
            status = {"head": view.head, "position": view.position}
            break
    else:
        raise AssertionError("Rail exceeded the coverage driver's operation limit")
    assert next(supplied, None) is None
    coverage.observe(run, status["head"])
    return status


# AGENT developer SHALL IMPLEMENT FUNCTION pattern_runs.
def pattern_runs(root, name):
    coverage = Coverage(name)
    folder = ROOT / "patterns" / name
    samples = read_json(folder / "samples.json")
    for index, sample in enumerate(samples):
        work = root / f"{name}-{index}"
        run = work / "run"
        adapter = None
        if name == "evaluator-optimizer":
            scenario = read_json(folder / "offline/scenarios.json")["sample_names"][
                index
            ]
            adapters = {
                node: ScriptedModel(script=scenario + "-" + node + "-script")
                for node in ("draft", "summary")
            }

            # AGENT developer SHALL IMPLEMENT FUNCTION adapter.
            def adapter(requested, request, token, action, adapters=adapters):
                return adapters[action.id](requested, request, token, action)

        status = rail.start(
            folder / "rail.trug.json",
            folder,
            sample["input"],
            run,
            snapshot_store=work / "store",
        )
        status = drive(coverage, run, status, sample["person_inputs"], adapter)
        view = read_record(run, status["head"])
        assert view.position["cursor"] == sample["expected_cursor"]
        assert [
            e["data"]["outcome"] for e in view.entries if e["kind"] == "transition"
        ] == sample["expected_routes"]
        stop = (
            "person_input_required"
            if status.get("pending_person")
            else view.position["halt_reason"]
        )
        assert stop == sample["expected_stop_reason"]
    return coverage


# AGENT developer SHALL IMPLEMENT FUNCTION worker_command.
def worker_command(name, *flags):
    return shlex.join(
        (
            sys.executable,
            str(ROOT / "examples" / name / "workers/deterministic_worker.py"),
            *flags,
        )
    )


# AGENT developer SHALL IMPLEMENT FUNCTION letter_runs.
def letter_runs(root):
    coverage = Coverage("letter-classification")
    driver = [sys.executable, ROOT / "examples/letter-classification/driver.py"]
    scenarios = [
        ("", worker_command(coverage.name), []),
        ("RrX", worker_command(coverage.name), []),
        ("Blueberry", worker_command(coverage.name, "--always-record-r"), []),
        ("R", "", ["give_up"]),
        ("R", "", ["retry"] * 4),
    ]
    for index, (word, worker, persons) in enumerate(scenarios):
        work = root / f"letter-{index}"
        work.mkdir()
        run, head = work / "run", work / "head.json"
        status, _ = command(
            [
                *driver,
                "--word",
                word,
                "--worker-command",
                worker,
                "--run-dir",
                run,
                "--snapshot-store",
                work / "store",
                "--head-file",
                head,
            ],
            root,
        )
        coverage.observe(run, status["head"])
        for person in persons:
            status, _ = command(
                [
                    *driver,
                    "--run-dir",
                    run,
                    "--expected-head",
                    head,
                    "--head-file",
                    head,
                    "--person-input-file",
                    write_json(
                        work / "person.json", {"source": "person", "value": person}
                    ),
                ],
                root,
            )
            coverage.observe(run, status["head"])
    # A returned person pause has no running driver or worker descendants. Recover
    # its verified head, then use that exact head in a separately launched driver.
    work = root / "letter-resume"
    work.mkdir()
    run, head = work / "run", work / "head.json"
    status, first_pid = command(
        [
            *driver,
            "--word",
            "R",
            "--run-dir",
            run,
            "--snapshot-store",
            work / "store",
            "--head-file",
            head,
        ],
        root,
    )
    before = coverage.observe(run, status["head"])
    assert status.get("pending_person")
    paused = status
    recovered, _ = command(
        [
            *driver,
            "--run-dir",
            run,
            "--recover-head",
            "--processes-stopped",
            "--head-file",
            head,
        ],
        root,
    )
    assert recovered["head"] == read_json(head) == before.head
    status, later_pid = command(
        [
            *driver,
            "--run-dir",
            run,
            "--expected-head",
            head,
            "--head-file",
            head,
            "--processes-stopped",
            "--worker-command",
            worker_command(coverage.name),
            "--person-input-file",
            write_json(work / "person.json", {"source": "person", "value": "retry"}),
        ],
        root,
    )
    after = coverage.observe(run, status["head"])
    coverage.resumed(before, after, first_pid, later_pid, paused)
    return coverage


# AGENT developer SHALL IMPLEMENT FUNCTION faq_runs.
def faq_runs(root):
    coverage = Coverage("faq-answer")
    folder = ROOT / "examples" / coverage.name
    scenarios = [
        (entry["question"], ()) for entry in read_json(folder / "faq-choices.json")
    ]
    scenarios.extend(
        [
            ("How do I reset my password?", ("--wrong",)),
            ("How do I reset my password?", ("--off-faq",)),
            ("A question absent from the FAQ", ()),
        ]
    )
    for index, (question, flags) in enumerate(scenarios):
        work = root / f"faq-{index}"
        work.mkdir()
        run = work / "run"
        status, _ = command(
            [
                sys.executable,
                folder / "driver.py",
                "--question",
                question,
                "--worker-command",
                worker_command(coverage.name, *flags),
                "--run-dir",
                run,
                "--snapshot-store",
                work / "store",
            ],
            root,
        )
        coverage.observe(run, status["head"])
    return coverage


# AGENT developer SHALL IMPLEMENT FUNCTION ladder_runs.
def ladder_runs(root):
    coverage = Coverage("development-ladder")
    folder = ROOT / "examples" / coverage.name
    schedules = read_json(folder / "candidates.json")["schedules"]
    scenarios = [(name, None) for name in schedules if name != "human"]
    scenarios.extend(("human", value) for value in ("DISCUSS", "STOP", "other"))
    for index, (schedule, person) in enumerate(scenarios):
        work = root / f"ladder-{index}"
        work.mkdir()
        run, head = work / "run", work / "head.json"
        driver = [
            sys.executable,
            folder / "driver.py",
            "--run-dir",
            run,
            "--head-file",
            head,
        ]
        status, _ = command(
            [*driver, "--schedule", schedule, "--snapshot-store", work / "store"],
            root,
        )
        for _ in range(16):
            if status["position"]["phase"] != "running":
                break
            options = []
            if status.get("pending_person"):
                coverage.observe(run, status["head"])
                options = ["--person-input", write_json(work / "person.json", person)]
            status, _ = command([*driver, "--expected-head", head, *options], root)
        else:
            raise AssertionError("Ladder did not finish within its declared work")
        coverage.observe(run, status["head"])
    return coverage


# AGENT developer SHALL IMPLEMENT FUNCTION orchestration_runs.
def orchestration_runs(root):
    coverage = Coverage("development-orchestration")
    folder = ROOT / "examples" / coverage.name
    # Input variants exercise the existing fixture's public driver. No definition,
    # endpoint, captured snapshot or record is edited to obtain another route.
    scenarios = [
        ("accept", "accept"),
        ("accept", "repair"),
        ("accept", "stop"),
        ("repair", "repair"),
        ("repair", "stop"),
        ("replan", "replan"),
        ("replan", "stop"),
        ("failure", None),
    ]
    for index, (scenario, person) in enumerate(scenarios):
        work = root / f"development-{index}"
        work.mkdir()
        project = read_json(folder / "fixtures/project-valid.json")
        if scenario != "accept":
            project["explore"] = False
        if scenario == "repair":
            project["fixture_changes"][0]["content"] = "A different proposed file"
        elif scenario == "replan":
            project["environment"]["authority"] = []
        elif scenario == "failure":
            project["discussion"] = {}
            project["explore"] = True
        run = work / "run"
        driver = [
            sys.executable,
            "-m",
            "development_orchestration",
            "orchestrate",
            "--input",
            write_json(work / "project.json", project),
            "--run-dir",
            run,
        ]
        status, first_pid = command(driver, root)
        before = coverage.observe(run, status["head"])
        if person is not None:
            assert status["status"] == "awaiting_human"
            status, later_pid = command([*driver, "--owner-decision", person], root)
            after = coverage.observe(run, status["head"])
            coverage.resumed(before, after, first_pid, later_pid)
    return coverage


# AGENT developer SHALL IMPLEMENT FUNCTION additional_example_runs.
def additional_example_runs(root, coverages):
    """Try external inputs against the original pinned example definitions.

    A stopped prefix never counts as a terminal. Only the separately declared
    example requirements may remain unreached without failing the proof.
    """
    by_name = {coverage.name: coverage for coverage in coverages}
    attempts = []
    for sample in read_json(FIXTURES / "attempts.json")["scenarios"]:
        name = sample["rail"]
        folder = ROOT / "examples" / name
        work = root / sample["name"]
        work.mkdir()
        run = work / "run"
        adapter_values = None
        if name == "development-orchestration":
            project = read_json(folder / "fixtures/project-valid.json")
            if "buildability" in sample:
                supplied = read_json(
                    folder / "fixtures/buildability" / sample["buildability"]
                )["input"]
                project["specifications"] = supplied["contract"]["items"]
                project["environment"] = supplied["environment"]
                project["fixture_changes"] = supplied["fixture_changes"]
            for path, value in sample.get("updates", []):
                target = project
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = value
            write_json(work / "project.json", project)
            value = {"document": json.dumps(project), "application_root": str(run)}
            graph = folder / "development-orchestration.trug.json"
        elif name == "development-ladder":
            value = {"schedule": sample["schedule"]}
            graph = folder / "ladder.trug.json"
        else:
            value = sample["input"]
            if "repeat" in sample:
                value *= sample["repeat"]
            graph = folder / (name + ".trug.json")
            worker = (
                shlex.join((sys.executable, str(FIXTURES / "worker.py")))
                if sample.get("worker") == "no-choice"
                else worker_command(name)
            )
            adapter_values = {"EXECUTABLE_TRUG_AGENT": worker}
        status = rail.start(graph, folder, value, run, snapshot_store=work / "store")
        coverage = by_name[name]
        if "prefix_steps" in sample:
            for _ in range(sample["prefix_steps"]):
                status = rail.continue_run(
                    run, status["head"], adapter_values=adapter_values
                )
            coverage.observe(run, status["head"])
        else:
            status = drive(coverage, run, status, adapter_values=adapter_values)
        view = read_record(run, status["head"])
        taken = [
            (e["data"]["from"], e["data"]["outcome"])
            for e in view.entries
            if e["kind"] == "transition"
        ]
        attempts.append(
            {
                "scenario": sample["name"],
                "run": str(run),
                "head": view.head,
                "position": view.position,
                "cases": taken,
            }
        )
    write_json(root / "additional-attempts.json", attempts)


# AGENT developer SHALL IMPLEMENT FUNCTION collect_coverage.
def collect_coverage(root):
    root = root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    rows = [
        letter_runs(root),
        faq_runs(root),
        ladder_runs(root),
        orchestration_runs(root),
    ]
    additional_example_runs(root, rows)
    rows.extend(
        pattern_runs(root, name)
        for name in (
            "approve-and-record",
            "router",
            "bounded-tool-loop",
            "evaluator-optimizer",
        )
    )
    return [row.report() for row in rows]


# AGENT developer SHALL IMPLEMENT FUNCTION declared_unreached.
def declared_unreached(rows):
    by_name = {row["rail"]: row for row in rows}
    declarations = []
    for entry in read_json(FIXTURES / "declared-unreached.json"):
        row = by_name.get(entry["rail"])
        field = "terminals" if entry["kind"] == "terminal" else "cases"
        target = (
            entry["name"]
            if field == "terminals"
            else tuple(entry["name"].split("/", 1))
        )
        expected = () if row is None else row["expected_" + field]
        reached = () if row is None else row[field]
        if field == "cases":
            expected = set(map(tuple, expected))
            reached = set(map(tuple, reached))
        declarations.append(
            {
                **entry,
                "declared": entry["rail"] in EXAMPLE_RAILS and target in expected,
                "reached": target in reached,
            }
        )
    return declarations


# AGENT developer SHALL IMPLEMENT FUNCTION coverage_findings.
def coverage_findings(rows):
    findings = []
    explanations = read_json(FIXTURES / "attempts.json")["unreached_explanations"]
    listed = set()
    for entry in declared_unreached(rows):
        key = f"{entry['rail']}: missing {entry['kind']} {entry['name']}"
        if entry["declared"]:
            listed.add(key)
        else:
            findings.append("invalid declared unreached entry: " + key)
    for row in rows:
        for terminal in sorted(set(row["expected_terminals"]) - set(row["terminals"])):
            key = f"{row['rail']}: missing terminal {terminal}"
            if key not in listed:
                findings.append(key + ": " + explanations.get(key, "no run reached it"))
        for node, outcome in sorted(
            set(map(tuple, row["expected_cases"])) - set(map(tuple, row["cases"]))
        ):
            key = f"{row['rail']}: missing gate case {node}/{outcome}"
            if key not in listed:
                findings.append(key + ": " + explanations.get(key, "no run took it"))
    exercised = set().union(*(set(row["kinds"]) for row in rows))
    declared = set().union(*(set(row["declared_kinds"]) for row in rows))
    for kind in sorted((KINDS | declared) - exercised):
        findings.append(f"missing action kind {kind}")
    if not any(row["person_pauses"] for row in rows):
        findings.append("missing person pause followed by a recorded observation")
    if not any(row["resumes"] for row in rows):
        findings.append("missing stopped run continued under a later process")
    return findings


# AGENT developer SHALL IMPLEMENT FUNCTION coverage_table.
def coverage_table(rows):
    lines = [
        "rail | terminals reached/declared | gate cases taken/declared | program | person | tool | model | pause | resume"
    ]
    for row in rows:
        values = [
            row["rail"],
            f"{len(row['terminals'])}/{len(row['expected_terminals'])}",
            f"{len(row['cases'])}/{len(row['expected_cases'])}",
            *(
                "yes" if kind in row["kinds"] else "-"
                for kind in ("program", "person", "tool", "model")
            ),
            "yes" if row["person_pauses"] else "-",
            "yes" if row["resumes"] else "-",
        ]
        lines.append(" | ".join(values))
        lines.append(
            "  terminals: "
            + ", ".join(
                terminal + ("=yes" if terminal in row["terminals"] else "=MISSING")
                for terminal in row["expected_terminals"]
            )
        )
        for node in sorted({pair[0] for pair in row["expected_cases"]}):
            lines.append(
                "  "
                + node
                + ": "
                + ", ".join(
                    outcome
                    + (
                        "=yes"
                        if (source, outcome) in set(map(tuple, row["cases"]))
                        else "=MISSING"
                    )
                    for source, outcome in row["expected_cases"]
                    if source == node
                )
            )
    declarations = declared_unreached(rows)
    lines.append(f"Declared unreached example requirements ({len(declarations)}):")
    for entry in declarations:
        status = (
            "UNDECLARED"
            if not entry["declared"]
            else "REACHED"
            if entry["reached"]
            else "unreached"
        )
        lines.append(
            f"  {entry['rail']}: {entry['kind']} {entry['name']}={status}: "
            + entry["reason"]
        )
    return "\n".join(lines)


# AGENT developer SHALL IMPLEMENT FUNCTION release_records.
@pytest.fixture(scope="module")
def release_records(tmp_path_factory):
    root = tmp_path_factory.mktemp("release-coverage")
    rows = collect_coverage(root)
    write_json(root / "coverage.json", rows)
    print(coverage_table(rows))
    return rows


# AGENT SHALL VALIDATE RECORD test_release_terminals_from_records.
def test_release_terminals_from_records(release_records):
    declarations = declared_unreached(release_records)
    assert all(entry["declared"] for entry in declarations), "\n".join(
        coverage_findings(release_records)
    )
    for row in release_records:
        listed = {
            entry["name"]
            for entry in declarations
            if entry["rail"] == row["rail"] and entry["kind"] == "terminal"
        }
        assert (
            set(row["expected_terminals"]) - listed
            <= set(row["terminals"])
            <= set(row["expected_terminals"])
        ), (
            "\n".join(coverage_findings(release_records))
            + "\n"
            + coverage_table(release_records)
        )


# AGENT SHALL VALIDATE RECORD test_release_gate_cases_from_records.
def test_release_gate_cases_from_records(release_records):
    declarations = declared_unreached(release_records)
    for row in release_records:
        listed = {
            tuple(entry["name"].split("/", 1))
            for entry in declarations
            if entry["declared"]
            and entry["rail"] == row["rail"]
            and entry["kind"] == "gate case"
        }
        assert (
            set(map(tuple, row["expected_cases"])) - listed
            <= set(map(tuple, row["cases"]))
            <= set(map(tuple, row["expected_cases"]))
        ), (
            "\n".join(coverage_findings(release_records))
            + "\n"
            + coverage_table(release_records)
        )


# AGENT SHALL VALIDATE RECORD test_release_collective_evidence_from_records.
def test_release_collective_evidence_from_records(release_records):
    exercised = set().union(*(set(row["kinds"]) for row in release_records))
    declared = set().union(*(set(row["declared_kinds"]) for row in release_records))
    assert KINDS | declared <= exercised, coverage_table(release_records)
    assert any(row["resumes"] for row in release_records), coverage_table(
        release_records
    )
    assert any(row["person_pauses"] for row in release_records), (
        "No returned person cursor was followed by its linked submission and "
        "observation under a later process from the retained head.\n"
        + coverage_table(release_records)
    )
