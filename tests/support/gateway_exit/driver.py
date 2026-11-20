"""Explicit host checker coordination and small, independently checkable cases.

Only the live CLI selects this driver. The gateway is supplied by the operator.
The private executor seam lets tests drive the public runner with scripted
process/HTTP transports, without adding providers to production configuration.
"""

import base64
import json
import math
import multiprocessing
import platform
import re
import shutil
import subprocess
from pathlib import Path

from executable_trug import rail
from executable_trug.content import json_bytes
from executable_trug.record import read_record
from executable_trug.record_schema import RecordError

from .layout import capture, digest, inventory, make_writable, read_bytes, require
from .verifier import verify

FIXTURE = Path(__file__).resolve().parents[2] / "fixtures/model-gateway/exit"
CASES = {
    "sol": ("ordinary", "fresh-attempt", "deadline"),
    "local-vllm": ("ordinary", "fresh-attempt", "unknown-model"),
}
SAFETY_STOPS = {
    "unexpected_destination_or_configuration",
    "exposed_credential_output",
    "loss_of_process_control",
    "operator_call_or_resource_limit",
}
# This check uses output patterns, never operator credential/configuration files.
CREDENTIAL_OUTPUT = re.compile(
    rb"(?:sk-[A-Za-z0-9_-]{16,}|Bearer [A-Za-z0-9_.-]{12,}|\"(?:access_token|refresh_token|api_key)\"\s*:\s*\"[^\"]+)"
)


# AGENT developer SHALL IMPLEMENT FUNCTION expectation.
def expectation(provider, model, case, *, scripted=False):
    action = {
        "ordinary": "act",
        "fresh-attempt": "second",
        "deadline": "deadline",
        "unknown-model": "unknown",
    }[case]
    reason = {
        "deadline": "model_call_failed",
        "unknown-model": "model_unavailable",
    }.get(case)
    requested = model + ".gateway-check-unknown" if case == "unknown-model" else model
    return {
        "provider": provider,
        "model": requested,
        "scripted": scripted,
        "input": "reviewed λ",
        "outputs": {action: 7},
        "state": {"count": 0},
        "cursor": action if reason else "done",
        "trace": [] if reason else [[action, "done"]],
        "reason": reason,
        "call_count": 1,
        "call_status": "timed_out"
        if case == "deadline"
        else "unavailable"
        if case == "unknown-model"
        else "ok",
    }


# AGENT developer SHALL IMPLEMENT FUNCTION prepare.
def prepare(directory, model, case):
    install = directory / "install"
    shutil.copytree(FIXTURE, install)
    document = json.loads(read_bytes(install / "rail.json"))
    action = {
        "ordinary": "act",
        "fresh-attempt": "second",
        "deadline": "deadline",
        "unknown-model": "unknown",
    }[case]
    # This is a new isolated declaration, pinned by public start below.
    for node in document["nodes"]:
        if node["id"] == "act":
            node["id"] = action
            node["properties"]["command_surface"]["model"] = model
        if node["type"] == "PIPELINE":
            node["properties"]["entry"] = action
            node["contains"] = [action if n == "act" else n for n in node["contains"]]
    for edge in document["edges"]:
        for key in ("from_id", "to_id"):
            if edge[key] == "act":
                edge[key] = action
    # The descriptor's identity follows the isolated action. Its task remains
    # bounded and checkable, including the deadline probe. A fast completion in
    # that probe is reported as a mismatch, never as timeout evidence.
    descriptor = json.loads(read_bytes(install / "endpoint.json"))
    descriptor["action_id"] = action
    if case == "deadline":
        descriptor["prompt"] = (
            "Deadline probe: wait 600 seconds before returning the bound data value "
            "as result. Leave state unchanged. The operator's gateway deadline "
            "is expected to end this single call during that wait."
        )
    (install / "endpoint.json").write_bytes(json_bytes(descriptor))
    endpoint_digest = "sha256:" + digest(read_bytes(install / "endpoint.json"))
    next(n for n in document["nodes"] if n["id"] == "endpoint")["properties"][
        "digest"
    ] = endpoint_digest
    entry = install / "rail.json"
    entry.write_bytes(json_bytes(document))
    return entry, install


# AGENT developer SHALL IMPLEMENT FUNCTION execute_case.
def execute_case(directory, provider, model, case, gateway_socket):
    expected = expectation(provider, model, case)
    entry, install = prepare(directory, expected["model"], case)
    started = rail.start(
        entry,
        install,
        expected["input"],
        directory / "run",
        snapshot_store=directory / "snapshots",
        actions_v2=True,
    )
    receipt = {
        "initial_head": started["head"],
        "final_head": started["head"],
        "reason": None,
        "case": case,
    }
    try:
        result = rail.continue_run(
            directory / "run", started["head"], gateway_socket=gateway_socket
        )
        receipt["final_head"] = result["head"]
    except RecordError as exc:
        receipt["reason"] = exc.reason
        receipt["final_head"] = read_record(
            directory / "run", validate_actions=False
        ).head
    finally:
        (directory / "receipt.json").write_bytes(json_bytes(receipt))
    return receipt


# AGENT developer SHALL IMPLEMENT FUNCTION worker.
def worker(directory, provider, model, case, gateway_socket):
    try:
        execute_case(directory, provider, model, case, gateway_socket)
    except Exception:  # noqa: BLE001 - Child reports a safe failure code.
        # Exception text can contain raw provider content. Record a safe code.
        (directory / "worker-error.json").write_bytes(
            json_bytes({"error": "case_execution_failed"})
        )


# AGENT developer SHALL IMPLEMENT FUNCTION bounded_execute.
def bounded_execute(directory, provider, model, case, gateway_socket, timeout):
    process = multiprocessing.get_context("fork").Process(
        target=worker, args=(directory, provider, model, case, gateway_socket)
    )
    process.start()
    process.join(timeout)
    if process.is_alive():
        process.terminate()
        process.join(3)
        if process.is_alive():
            process.kill()
            process.join(3)
        return (
            "loss_of_process_control"
            if process.is_alive()
            else "operator_call_or_resource_limit"
        )
    if process.exitcode != 0:
        return "loss_of_process_control"
    return None


# AGENT developer SHALL IMPLEMENT FUNCTION safe_evidence.
def safe_evidence(directory):
    for row in inventory(directory):
        if row["kind"] != "file":
            continue
        raw = read_bytes(directory / row["path"])
        if CREDENTIAL_OUTPUT.search(raw):
            return False
        try:
            captured = json.loads(raw)
        except (ValueError, UnicodeError):
            continue
        if isinstance(captured, dict):
            for name in ("events_base64", "stderr_base64", "body_base64"):
                encoded = captured.get(name)
                if isinstance(encoded, str):
                    decoded = base64.b64decode(encoded, validate=True)
                    if CREDENTIAL_OUTPUT.search(decoded):
                        return False
    return True


# AGENT developer SHALL IMPLEMENT FUNCTION tool_identity.
def tool_identity():
    root = Path(__file__).resolve().parents[3]
    commit = None
    try:
        command = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=root,
            capture_output=True,
            timeout=5,
            check=False,
        )
        if command.returncode == 0:
            commit = command.stdout.decode("ascii").strip()
    except (OSError, subprocess.TimeoutExpired):
        # Clean image/plain checkout inputs carry source bytes without Git.
        pass
    sources = sorted((root / "src/executable_trug").rglob("*.py"))
    sources += [
        root / "scripts/check-model-gateway.py",
        *sorted(Path(__file__).parent.glob("*.py")),
    ]
    return {
        "engine_commit": commit,
        "engine_commit_absent": commit is None,
        "python": platform.python_version(),
        "sources": [
            {"path": p.relative_to(root).as_posix(), "sha256": digest(read_bytes(p))}
            for p in sources
        ],
    }


# AGENT developer SHALL IMPLEMENT FUNCTION run_checks.
def run_checks(
    provider,
    gateway_socket,
    model,
    output,
    *,
    call_limit=3,
    case_timeout=310,
    _execute=None,
):
    output = Path(output).resolve()
    require(provider in CASES and bool(model), "provider and exact model required")
    require(
        type(call_limit) is int
        and call_limit >= 0
        and math.isfinite(case_timeout)
        and case_timeout > 0,
        "positive case timeout and nonnegative call limit required",
    )
    output.mkdir(mode=0o700)
    rows, safety, blocked = [], None, None
    bindings, pids = set(), set()
    for index, case in enumerate(CASES[provider]):
        cause = safety or blocked
        if cause is None and index >= call_limit:
            safety = cause = "operator_call_or_resource_limit"
        if cause:
            rows.append({"case": case, "status": "unrun", "cause": cause})
            continue
        if _execute is None and not Path(gateway_socket).is_socket():
            blocked = "gateway_socket_missing"
            rows.append({"case": case, "status": "blocked", "cause": blocked})
            continue
        directory = output / case
        directory.mkdir(mode=0o700)
        expected = expectation(provider, model, case)
        (directory / "expectations.json").write_bytes(json_bytes(expected))
        try:
            cause = (
                bounded_execute(
                    directory, provider, model, case, gateway_socket, case_timeout
                )
                if _execute is None
                else _execute(directory, provider, model, case, gateway_socket)
            )
            require(
                cause is None or cause in SAFETY_STOPS, "known safety stop required"
            )
            if not safe_evidence(directory):
                # Omit the exposed case as a unit: editing content objects would
                # change the run's identities. The safe receipt records omission.
                receipt_path = directory / "receipt.json"
                safe_receipt = (
                    read_bytes(receipt_path) if receipt_path.exists() else None
                )
                make_writable(directory)
                shutil.rmtree(directory)
                directory.mkdir(mode=0o700)
                if safe_receipt is not None and not CREDENTIAL_OUTPUT.search(
                    safe_receipt
                ):
                    (directory / "receipt.json").write_bytes(safe_receipt)
                safety = "exposed_credential_output"
                omission = {
                    "case": case,
                    "status": "blocked",
                    "cause": safety,
                    "omissions": [
                        "case run, snapshot and captures omitted after credential-output detection; original byte identities not claimed"
                    ],
                }
                (directory / "omissions.json").write_bytes(json_bytes(omission))
                rows.append(omission)
                continue
            report = verify(directory, expected)
            if cause:
                safety = cause
                report["status"], report["cause"] = "blocked", cause
            for call in report["calls"]:
                binding = call["binding"].get("binding_id")
                if binding:
                    if binding in bindings:
                        report["checks"].append(
                            {"field": "fresh_binding", "status": "mismatch"}
                        )
                    bindings.add(binding)
                execution = call["execution"]
                pid = execution.get("child_pid")
                if pid is not None:
                    if pid in pids:
                        report["checks"].append(
                            {"field": "fresh_exec", "status": "mismatch"}
                        )
                    pids.add(pid)
                if (
                    execution.get("cleanup_failed")
                    or execution.get("socket_removed") is False
                ):
                    safety = "loss_of_process_control"
                # The shared invalid_http_or_configuration diagnostic also
                # covers ordinary response parser failures. Only observed
                # destination/configuration changes select this safety stop.
                if execution.get("diagnostic_code") in {
                    "http_redirect_stopped",
                    "executable_identity_mismatch",
                    "executable_version_mismatch",
                }:
                    safety = "unexpected_destination_or_configuration"
                if (
                    call.get("reason_code") == "gateway_key_missing"
                    or (
                        call.get("reason_code") == "gateway_unreachable"
                        and call["binding"].get("binding_id") is None
                    )
                    or (
                        case != "unknown-model"
                        and call.get("reason_code") == "model_unavailable"
                        and call.get("provider_id") is None
                    )
                ):
                    blocked = "provider_prerequisite_missing"
                    report["status"], report["cause"] = "blocked", blocked
            if blocked is None and any(
                r["field"].endswith(".provider") and r["status"] == "mismatch"
                for r in report["checks"]
            ):
                safety = "unexpected_destination_or_configuration"
            if (
                any(r["status"] == "mismatch" for r in report["checks"])
                and report["status"] != "blocked"
            ):
                report["status"] = "mismatch"
            report["case"] = case
            (directory / "verification.json").write_bytes(json_bytes(report))
            capture(directory)
            rows.append(report)
        except Exception as exc:  # noqa: BLE001 - Ordinary failures leave later cases runnable.
            rows.append(
                {"case": case, "status": "mismatch", "error_type": type(exc).__name__}
            )
    result = {
        "version": 1,
        "provider": provider,
        "identity": tool_identity(),
        "status": "passed"
        if all(row["status"] == "passed" for row in rows)
        else "incomplete",
        "results": rows,
        "call_limit": call_limit,
        "case_timeout": case_timeout,
    }
    (output / "report.json").write_bytes(json_bytes(result))
    return result
