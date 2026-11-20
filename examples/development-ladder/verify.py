"""Verify ladder flow using retained record/content and captured definitions."""

import argparse
import ast
import base64
import json
import re

from protocol import candidate_guard, equal, feasibility_report

from executable_trug.actions_record import NAMESPACE
from executable_trug.bindings import select_inputs
from executable_trug.gates import GateError, evaluate_gate, json_equal
from executable_trug.person import retained_person_value
from executable_trug.record import read_record
from executable_trug.runner import readmit_binding
from executable_trug.views import action_presentations


# AGENT developer SHALL IMPLEMENT FUNCTION value.
def value(record, ref):
    return retained_person_value(record.values, ref)


# AGENT developer SHALL IMPLEMENT FUNCTION check_evidence.
def check_evidence(report, evidence, wrapper, request, executable):
    if type(evidence) is not dict or set(evidence) != {
        "stdout",
        "stderr",
        "interpreter",
        "command",
        "returncode",
    }:
        raise ValueError("missing retained audit evidence")
    try:
        stdout = json.loads(evidence["stdout"])
        interpreter = evidence["interpreter"]
        expected = {key: report[key] for key in ("summary", "test_ids", "outcomes")}
        expected["interpreter"] = interpreter
        if not json_equal(stdout, expected):
            raise ValueError("retained test report mismatch")
        if not json_equal(evidence["returncode"], report["summary"]["exit_code"]):
            raise ValueError("retained process status mismatch")
        if (
            type(interpreter) is not dict
            or set(interpreter)
            != {"executable", "version", "substituted_launches", "launches"}
            or interpreter["executable"] != executable
            or type(interpreter["version"]) is not str
            or re.fullmatch(
                r"[0-9]+\.[0-9]+\.[0-9]+[a-zA-Z0-9.+-]*", interpreter["version"]
            )
            is None
            or type(interpreter["substituted_launches"]) is not int
            or type(interpreter["launches"]) is not list
            or interpreter["substituted_launches"] != len(interpreter["launches"])
            or len(interpreter["launches"]) != 8
        ):
            raise ValueError("retained interpreter details mismatch")
        candidate_path = (
            request["evidence_workspace_ref"]["evidence_dir"]
            + "/"
            + request["invocation_token"]
            + "/tictactoe.py"
        )
        if not all(
            json_equal(argv, [executable, candidate_path])
            for argv in interpreter["launches"]
        ):
            raise ValueError("retained command-line launches mismatch")
        if not json_equal(evidence["command"], [executable, "-c", wrapper]):
            raise ValueError("retained audit command mismatch")
        transcript = evidence["stderr"]
        if type(transcript) is not str or not transcript:
            raise ValueError("missing retained transcript")
        statuses = re.findall(
            r"^test_tt_\w+ \(([^)]+)\) \.\.\. (ok|FAIL|ERROR)$",
            transcript,
            re.MULTILINE,
        )
        if not json_equal(
            [identity for identity, _ in statuses], report["test_ids"]
        ) or not json_equal([status for _, status in statuses], report["outcomes"]):
            raise ValueError("retained transcript test status mismatch")
        summary = report["summary"]
        final = (
            "OK"
            if summary["exit_code"] == 0
            else "FAILED ("
            + ", ".join(
                key + "=" + str(len(summary[key]))
                for key in ("failures", "errors")
                if summary[key]
            )
            + ")"
        )
        if (
            re.findall(r"^(?:OK|FAILED \([^\n]*\))$", transcript, re.MULTILINE)
            != [final]
            or transcript.rstrip().splitlines()[-1] != final
        ):
            raise ValueError("retained transcript final status mismatch")
        counts = re.findall(
            r"^Ran ([0-9]+) tests? in [^\n]+$", transcript, re.MULTILINE
        )
        if counts != [str(summary["tests_run"])]:
            raise ValueError("retained transcript test count mismatch")
    except (KeyError, TypeError, IndexError, json.JSONDecodeError) as error:
        raise ValueError("missing or malformed retained audit evidence") from error


# AGENT developer SHALL IMPLEMENT FUNCTION human_presentation.
def human_presentation(program, record, state):
    # Reconstruct the pause from captured definitions and retained state. The
    # head is transport metadata; the review packet is independent of it.
    presentation = action_presentations(
        program, program.nodes["human"], record.position, record.input, state
    )["person"]
    presentation.pop("head")
    return presentation


# AGENT developer SHALL IMPLEMENT FUNCTION verify.
def verify(run):
    record = read_record(run)
    program = readmit_binding(record.entries[0]["data"]["program"], actions_v2=True)
    reports = []
    feasibility_steps = 0
    human = None
    outputs = {}
    for observation in (e for e in record.entries if e["kind"] == "observation"):
        node = program.nodes[observation["data"]["node"]]
        if node.id == "feasibility":
            feasibility_steps += 1
        member = observation["extensions"][NAMESPACE]
        supplied = value(record, member["input_ref"])
        pre_state = value(record, member["pre_state_ref"])
        post_state = value(record, member["post_state_ref"])
        output = value(record, member["output_ref"])
        outputs[node.id] = output
        selected = select_inputs(node.action, record.input, pre_state)
        if not json_equal(selected, supplied):
            raise ValueError("retained binding mismatch")
        sources = {
            "input": supplied,
            "result": output,
            "pre_state": pre_state,
            "post_state": post_state,
            "person_input": output if node.action.kind == "person" else None,
            "runner_evidence": value(record, member["runner_evidence_ref"]),
        }
        authored = {c["edge"] for c in node.action.gate["cases"]}
        try:
            selection = evaluate_gate(node.action, sources, authored, authored)
        except GateError as error:
            transitions = [
                e
                for e in record.entries
                if e["kind"] == "transition"
                and e["data"]["observation_digest"] == observation["digest"]
            ]
            if (
                error.reason != "gate_result_invalid"
                or record.position["phase"] != "halted"
                or record.position["halt_reason"] != error.reason
                or record.position["cursor"] != node.id
                or transitions
            ):
                raise
            continue
        transition = next(
            e
            for e in record.entries
            if e["kind"] == "transition"
            and e["data"]["observation_digest"] == observation["digest"]
        )
        actual = transition["extensions"][NAMESPACE]
        if (
            actual["selected_edge"],
            actual["matched_case"],
            actual["route_outcome"],
        ) != (selection.selected_edge, selection.matched_case, selection.route_outcome):
            raise ValueError("retained gate mismatch")
        if (
            node.id == "feasibility"
            and selection.route_outcome == "done"
            and not equal(output, feasibility_report(supplied))
        ):
            raise ValueError("retained feasibility report mismatch")
        if node.id == "human":
            intent = next(
                e
                for e in record.entries
                if e["digest"] == observation["data"]["intent_digest"]
            )
            content = value(record, intent["data"]["request_ref"])
            request = content["invocation_request"]
            presentation = human_presentation(program, record, pre_state)
            if (
                not json_equal(request["input"], presentation["input"])
                or not json_equal(
                    request["response_contract"], presentation["response_contract"]
                )
                or not json_equal(content["person_submission"]["value"], output)
            ):
                raise ValueError("retained human input mismatch")
            human = {
                "shown": presentation,
                "input_recorded": True,
                "input": output,
                "exit": selection.route_outcome,
                "terminal": transition["data"]["to"],
            }
        if node.id.startswith("audit"):
            report = output["report"]
            pack = json.loads(node.action.definitions["fixtures"])
            catalogue = json.loads(node.action.definitions["catalogue"])
            candidate_guard(output["candidate"], supplied["cycle"], catalogue)
            if (report["spec_sha256"], report["checks_sha256"]) != (
                pack["files"]["ThreeToe-plan.txt"]["sha256"],
                pack["files"]["tests/test_threetoe.py"]["sha256"],
            ):
                raise ValueError("retained fixture identity mismatch")
            tests = ast.parse(
                base64.b64decode(pack["files"]["tests/test_threetoe.py"]["base64"])
            )
            expected_ids = sorted(
                "test_threetoe.ThreeToeAcceptanceTests." + n.name
                for n in ast.walk(tests)
                if isinstance(n, ast.FunctionDef) and n.name.startswith("test_tt_")
            )
            if (
                not json_equal(report["test_ids"], expected_ids)
                or len(expected_ids) != 18
            ):
                raise ValueError("retained test ids mismatch")
            response = value(record, observation["data"]["response_ref"])
            if set(response["evidence_refs"]) != {"checks"}:
                raise ValueError("missing retained audit evidence reference")
            try:
                evidence = json.loads(
                    value(record, response["evidence_refs"]["checks"])
                )
            except (KeyError, TypeError, ValueError) as error:
                raise ValueError(
                    "missing or malformed retained audit evidence"
                ) from error
            intent = next(
                e
                for e in record.entries
                if e["digest"] == observation["data"]["intent_digest"]
            )
            request = value(record, intent["data"]["request_ref"])
            launch = value(record, intent["extensions"][NAMESPACE]["environment_ref"])
            audit = ast.parse(node.action.definitions["audit-endpoint"])
            wrapper = next(
                n.value.value
                for n in audit.body
                if isinstance(n, ast.Assign)
                and any(
                    isinstance(t, ast.Name) and t.id == "WRAPPER" for t in n.targets
                )
            )
            check_evidence(report, evidence, wrapper, request, launch["argv"][0])
            reports.append({"node": node.id, "summary": report["summary"]})
    if record.position["cursor"] == "human" and record.position["phase"] == "running":
        if any(
            e["kind"] == "step_intent" and e["data"]["node"] == "human"
            for e in record.entries
        ):
            raise ValueError("human has an unresolved submission")
        human = {
            "shown": human_presentation(program, record, record.state),
            "input_recorded": False,
        }
    if human is not None:
        transitions = [e["data"] for e in record.entries if e["kind"] == "transition"]
        for i in range(1, 7):
            name = f"audit{i}"
            if not any(
                t["from"] == name and t["outcome"] == "not_accepted"
                for t in transitions
            ):
                raise ValueError("human requires six recorded rejections")
            if not json_equal(human["shown"]["input"][name], outputs[name]["report"]):
                raise ValueError("human audit source mismatch")
        if (
            feasibility_steps != 1
            or not json_equal(
                human["shown"]["input"]["feasibility"],
                outputs["feasibility"]["findings"],
            )
            or not json_equal(human["shown"]["input"]["candidate6"], outputs["code6"])
        ):
            raise ValueError("human feasibility or candidate source mismatch")
    if record.position["returns"]:
        raise ValueError("unexpected return counter")
    return {
        "terminal": record.position["cursor"],
        "phase": record.position["phase"],
        "halt_reason": record.position.get("halt_reason"),
        "feasibility_steps": feasibility_steps,
        "head": record.head,
        "audits": reports,
        "human": human,
    }


# AGENT developer SHALL IMPLEMENT FUNCTION main.
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-dir", required=True)
    args = parser.parse_args()
    print(json.dumps(verify(args.run_dir)))


if __name__ == "__main__":
    main()
