"""Required container gateway checks, measured from pytest collection/reports."""

import os

import pytest

# Register through conftest so reports preceding this module are available.
COLLECTED = set()
REPORTS = {}
REQUIRED = (
    {
        "tests/test_test_container.py::test_python313_closure_is_additive_and_hash_complete",
        "tests/test_test_container.py::test_python313_committed_closure_is_hash_complete",
        "tests/test_test_container.py::test_python313_prepare_build_run_use_selected_lock",
        "tests/test_test_container.py::test_container_commands_inherit_16gib_address_limit",
        "tests/test_scripted_model.py::test_scripted_adapter_remains_test_only_in_installed_package",
        "tests/test_gateway_checks.py::test_gateway_exit_checks_recorded_task_gate_and_call_evidence[socket]",
        "tests/test_gateway_runner.py::test_gateway_requests_only_requested_model",
        "tests/test_gateway_lifecycle.py::test_gateway_attempt_socket_binds_run_action_attempt",
        "tests/test_gateway_lifecycle.py::test_gateway_missing_and_lost_connection_report_invocation_state",
        "tests/test_gateway_lifecycle.py::test_gateway_deadline_cancels_and_retains_partial_capture",
        "tests/test_gateway_commands.py::test_documented_gateway_commands_reach_same_runner_path[socket]",
        "tests/test_gateway_commands.py::test_documented_gateway_daemon_start_and_stop[socket]",
    }
    | {
        f"tests/test_gateway_runner.py::test_model_gateway_call_observation_gate_and_retained_replay[{result}]"
        for result in (7, 8)
    }
    | {
        f"tests/test_gateway_runner.py::test_gateway_stops_preserve_refusal_evidence[{fault}]"
        for fault in (
            "unavailable",
            "key_missing",
            "provider_failed",
            "timeout",
            "cancelled",
            "signal",
            "mismatch",
            "absent_telemetry",
            "missing_final",
            "invalid",
            "control",
            "state_invalid",
            "lost",
        )
    }
    | {
        f"tests/test_gateway_lifecycle.py::test_gateway_socket_is_fresh_and_removed_for_each_exit[{mode}]"
        for mode in (
            "ok",
            "failed",
            "unavailable",
            "cancelled",
            "control_lost",
            "timed_out",
            "idle",
        )
    }
)


@pytest.hookimpl(trylast=True)
# AGENT developer SHALL IMPLEMENT FUNCTION pytest_collection_modifyitems.
def pytest_collection_modifyitems(items):
    COLLECTED.clear()
    REPORTS.clear()
    COLLECTED.update(item.nodeid for item in items)
    # The sentinel consumes reports of the preceding tests in this invocation.
    items.sort(
        key=lambda item: item.name == "test_container_required_gateway_checks_execute"
    )


# AGENT developer SHALL IMPLEMENT FUNCTION pytest_runtest_logreport.
def pytest_runtest_logreport(report):
    REPORTS.setdefault(report.nodeid, {})[report.when] = report.outcome


@pytest.mark.skipif(
    os.environ.get("TRUGS_CONTAINER_CHECK") != "1",
    reason="required gateway execution sentinel needs the clean container; host supplies no container result",
)
# AGENT SHALL VALIDATE RECORD test_container_required_gateway_checks_execute.
def test_container_required_gateway_checks_execute():
    assert not REQUIRED - COLLECTED, (
        f"required container nodes absent: {sorted(REQUIRED - COLLECTED)}"
    )
    for nodeid in sorted(REQUIRED):
        assert REPORTS.get(nodeid) == {
            "setup": "passed",
            "call": "passed",
            "teardown": "passed",
        }, (
            f"required container check did not execute successfully: {nodeid}: {REPORTS.get(nodeid)}"
        )
