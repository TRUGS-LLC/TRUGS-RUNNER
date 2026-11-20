"""Offline executable fixture; installed only at a test's configured path."""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

root = Path(__file__).parent
scenario = json.loads((root / "scenario.json").read_text())
if sys.argv[1:] == ["--version"]:
    with (root / "launches.jsonl").open("a") as output:
        output.write(json.dumps({"version_check": True}) + "\n")
    print(scenario.get("version", "codex-cli 0.163.0"))
    if scenario.get("change_after_version"):
        with Path(__file__).open("a") as executable:
            executable.write("\n# next executable revision\n")
    sys.exit(0)

arguments = sys.argv[1:]
prompt = sys.stdin.buffer.read()
schema = Path(arguments[arguments.index("--output-schema") + 1])
with (root / "launches.jsonl").open("a") as output:
    output.write(
        json.dumps(
            {
                "argv": arguments,
                "cwd": os.getcwd(),
                "initial_files": sorted(os.listdir()),
                "environment": dict(os.environ),
                "schema_path": str(schema),
                "schema": schema.read_text(),
                "stdin": prompt.decode(),
                "pid": os.getpid(),
            }
        )
        + "\n"
    )
mode = scenario.get("mode", "normal")
if mode in {"timeout", "stubborn", "cancel"}:
    if mode == "stubborn":
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        # A group child shares the pipes and ignores TERM too. The collector
        # must signal the group, rather than just its leader.
        subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    print('{"type":"turn.started"}', flush=True)
    print(
        '{"type":"item.completed","item":{"id":"partial","type":"agent_message","text":"{\\"result\\":"}}',
        flush=True,
    )
    sys.stdout.write('{"type":"item.updated"')
    sys.stdout.flush()
    sys.stderr.write("partial stderr\n")
    sys.stderr.flush()
    (root / "ready").touch()
    time.sleep(30)
elif mode == "signal":
    sys.stderr.write("signal stderr\n")
    sys.stderr.flush()
    os.kill(os.getpid(), signal.SIGTERM)
elif mode == "flood":
    # More than a pipe buffer on each stream exercises concurrent draining.
    sys.stderr.buffer.write(b"e" * 131072)
    sys.stderr.flush()
    sys.stdout.buffer.write(b"x" * 131072)
else:
    sys.stdout.buffer.write((root / "events.jsonl").read_bytes())
    sys.stderr.buffer.write(scenario.get("stderr", "fixture stderr\n").encode())
sys.exit(scenario.get("exit_code", 0))
