"""Run the unchanged accepted checks against the bound candidate."""

import json
import subprocess
import sys
from pathlib import Path

from protocol import candidate_guard, check_sources, cycle, decode, emit, equal

from executable_trug.content import content_reference

WRAPPER = """import json, platform, subprocess, sys, unittest
launches = []
substituted_launches = 0
original_popen = subprocess.Popen
class AuditPopen(original_popen):
    def __init__(self, args, *positional, **options):
        global substituted_launches
        if isinstance(args, (list, tuple)) and args and args[0] == '/usr/bin/python3':
            args = [sys.executable, *args[1:]]
            substituted_launches += 1
        launches.append(list(args) if isinstance(args, (list, tuple)) else args)
        super().__init__(args, *positional, **options)
subprocess.Popen = AuditPopen
suite = unittest.defaultTestLoader.discover('tests', pattern='test_threetoe.py')
class Retained(unittest.TextTestResult):
    def startTest(self, test):
        self.ids.append(test.id())
        super().startTest(test)
    def __init__(self, *args):
        super().__init__(*args)
        self.ids = []
result = unittest.TextTestRunner(verbosity=2, resultclass=Retained).run(suite)
summary = {'tests_run':result.testsRun, 'exit_code':0 if result.wasSuccessful() else 1,
           'failures':[t.id() for t, _ in result.failures], 'errors':[t.id() for t, _ in result.errors]}
outcomes = ['FAIL' if identity in summary['failures'] else 'ERROR' if identity in summary['errors'] else 'ok' for identity in result.ids]
print(json.dumps({'summary':summary, 'test_ids':result.ids, 'outcomes':outcomes, 'interpreter': {'executable':sys.executable, 'version':platform.python_version(), 'substituted_launches':substituted_launches, 'launches':launches}}))
sys.exit(summary['exit_code'])
"""


# AGENT developer SHALL IMPLEMENT FUNCTION measure.
def measure(candidate, pack, workspace, timeout):
    workspace = Path(workspace)
    (workspace / "tests").mkdir(parents=True, exist_ok=False)
    (workspace / "tictactoe.py").write_bytes(decode(candidate))
    (workspace / "tests/test_threetoe.py").write_bytes(
        decode(pack["files"]["tests/test_threetoe.py"])
    )
    command = [sys.executable, "-c", WRAPPER]
    completed = subprocess.run(
        command,
        cwd=workspace,
        env={"PYTHONDONTWRITEBYTECODE": "1", "PYTHONCOERCECLOCALE": "0"},
        text=True,
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    report = json.loads(completed.stdout)
    if (
        type(report["summary"]["exit_code"]) is not int
        or report["summary"]["exit_code"] != completed.returncode
    ):
        raise ValueError("check process exit mismatch")
    return dict(
        report,
        stdout=completed.stdout,
        stderr=completed.stderr,
        command=command,
        returncode=completed.returncode,
    )


# AGENT developer SHALL IMPLEMENT FUNCTION run.
def run(request):
    supplied = request["input"]
    pack, catalogue = check_sources(Path(__file__).parent)
    if not equal(pack, supplied["fixtures"]) or not equal(
        catalogue, supplied["catalogue"]
    ):
        raise ValueError("captured source mismatch")
    number = cycle(supplied["cycle"])
    candidate_guard(supplied["candidate"], number, catalogue)
    report = measure(
        supplied["candidate"],
        pack,
        Path(request["evidence_workspace_ref"]["evidence_dir"])
        / request["invocation_token"],
        supplied["limits"]["audit_seconds"],
    )
    result = {
        "cycle": number,
        "candidate": supplied["candidate"],
        "report": dict(
            {key: supplied["candidate"][key] for key in ("name", "sha256", "length")},
            **{key: report[key] for key in ("summary", "test_ids", "outcomes")},
            spec_sha256=pack["files"]["ThreeToe-plan.txt"]["sha256"],
            checks_sha256=pack["files"]["tests/test_threetoe.py"]["sha256"],
        ),
    }
    evidence = {
        key: report[key]
        for key in ("stdout", "stderr", "interpreter", "command", "returncode")
    }
    evidence_bytes = json.dumps(evidence).encode("utf-8")
    workspace = Path(request["evidence_workspace_ref"]["evidence_dir"])
    (workspace / request["invocation_token"] / "audit-evidence.json").write_bytes(
        evidence_bytes
    )
    emit(request, result, {f"audit_{number}": result}, evidence_refs={"checks": content_reference(evidence_bytes)})  # fmt: skip


if __name__ == "__main__":
    run(json.load(sys.stdin))
