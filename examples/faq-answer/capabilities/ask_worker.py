# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Hand the question and the FAQ entries to one worker, and relay the entry it names.

This capability dispatches; it never answers. It relays the worker's choice exactly
as stated and does not check it: the worker's output is untrusted, and the rail's gate
on `choose_answer` admits the choice only if it names a node in the pinned FAQ TRUG.
Nothing here is sent anywhere. The admitted choice is committed to programme state by
the rail, and that is the only act.

The worker is shown the same FAQ TRUG the oracle checks against: the id and question
of each entry, and no path.

The explicit adapter supplies EXECUTABLE_TRUG_AGENT. BINDS supplies the question
and the captured id/question projection; this capability opens no FAQ file.

AGENT developer SHALL DELEGATE STAGE choice TO AGENT faq_worker.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

from capabilities.protocol import emit

TIMEOUT = 120

request = json.load(sys.stdin)
question = request["input"]["question"]
entries = request["input"]["entries"]
evidence = Path(request["evidence_workspace_ref"]["evidence_dir"])


def _failed(reason: str, **extra) -> None:
    emit(
        request, {"status": "dispatch_failed", "evidence": {"reason": reason, **extra}}
    )
    raise SystemExit(0)


command = os.environ.get("EXECUTABLE_TRUG_AGENT", "").strip()
if not command:
    _failed("no agent is configured in EXECUTABLE_TRUG_AGENT")

prompt = f"""QUESTION
{json.dumps(question)}

FAQ
{json.dumps(entries, indent=2)}

Answer with exactly one line, and nothing after it:

CHOICE: <the id of the FAQ entry that answers the question>
"""

(evidence / "prompt.txt").write_text(prompt, encoding="utf-8")

try:
    completed = subprocess.run(
        command,
        shell=True,
        env={"PYTHONDONTWRITEBYTECODE": "1", "PYTHONCOERCECLOCALE": "0"},
        cwd="/",
        input=prompt.encode("utf-8"),
        capture_output=True,
        timeout=TIMEOUT,
        check=False,
    )
except (OSError, subprocess.SubprocessError) as exc:
    stderr = getattr(exc, "stderr", None) or b""
    stdout = getattr(exc, "stdout", None) or b""
    sys.stderr.buffer.write(stderr)
    sys.stderr.flush()
    (evidence / "worker.log").write_bytes(
        f"$ {command}\n{exc}\n--- stdout ---\n".encode()
        + stdout
        + b"\n--- stderr ---\n"
        + stderr
        + b"\n"
    )
    _failed(f"the agent could not be started: {exc}", command=command)


sys.stderr.buffer.write(completed.stderr)
sys.stderr.flush()
(evidence / "worker.log").write_bytes(
    f"$ {command}\n\n--- stdout ---\n".encode()
    + completed.stdout
    + b"\n--- stderr ---\n"
    + completed.stderr
    + b"\n"
)

if completed.returncode != 0:
    _failed("the worker exited unsuccessfully", exit_code=completed.returncode)

choice = None
for line in completed.stdout.decode("utf-8", errors="replace").splitlines():
    stripped = line.strip()
    if stripped.startswith("CHOICE:"):
        choice = stripped.split(":", 1)[1].strip()
        break

if choice is None:
    _failed("the worker stated no choice", exit_code=completed.returncode)

emit(
    request,
    {
        "status": "answer_proposed",
        "evidence": {"exit_code": completed.returncode, "choice": choice},
    },
    {"answer": choice},
)
