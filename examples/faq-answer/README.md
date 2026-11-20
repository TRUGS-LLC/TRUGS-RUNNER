# faq-answer

This example shows an answer chosen from a pinned FAQ graph and establishes that a choice outside that graph is refused, while a permitted but wrong answer fails the separate completion check.

Execution uses the engine's single v2 start/continue path. Run the commands below
in the [pinned offline checking environment](../../README.md#verify).

An offline v2 rail selects one FAQ entry. The worker sees only the question and
captured entry ids/questions; it sees no answers, paths or route controls. The
SUBJECT_TO state-value gate admits dataset members. The deterministic oracle
then checks whether the admitted entry answers the question. A wrong but legal
choice fails completion while preserving successful integrity checks.

`faq-answer.trug.json` captures `faq.trug.json` for membership, `faq-choices.json`
for the id/question projection, both capabilities and their final-frame protocol
helper. BINDS supplies `question` and `entries` to the worker capability and
adds committed `answer` and captured dataset nodes for the oracle only. The oracle
fails with a projection-consistency reason unless the projection contains exactly
the current dataset ids/questions and no other fields. The worker receives no
dataset nodes or answers. No capability reads the installed FAQ or receives whole
state. Tests also compare the projection against the current FAQ.

Each action has a deterministic route gate over `result.status`. Responses use
step protocol 2 with an invocation token, result and optional `state_patch`.
State schema and SUBJECT_TO checks happen before acceptance. A refused choice
halts at `choose_answer`, leaves answer unset and never invokes the oracle.

## Run

From the repository root, using the offline Python environment:

```sh
export PYTHONPATH=src
RUN_ROOT="$PWD/.test-container/faq-runs"
W="$PWD/examples/faq-answer/workers/deterministic_worker.py"
python3 examples/faq-answer/driver.py --worker-command "python3 $W" --run-dir "$RUN_ROOT/ok" --question "How do I reset my password?" --head-file "$RUN_ROOT/head.json"
```

Exit 0 means `passed`, with answer `reset_password`. The adapter receives an
explicit worker command; it does not inherit the driver environment. The nested
worker remains an ordinary offline subprocess, with host reachability visibly
unenforced. This is neither a model gateway nor a native child run.

A saved exact head can continue or inspect the terminal run without repeating work:

```sh
python3 examples/faq-answer/driver.py --run-dir "$RUN_ROOT/ok" --recover-head --processes-stopped --head-file "$RUN_ROOT/head.json"
python3 examples/faq-answer/driver.py --run-dir "$RUN_ROOT/ok" --expected-head "$RUN_ROOT/head.json" --worker-command "python3 $W" --head-file "$RUN_ROOT/head.json"
```

After an interrupted driver, stop all its processes before recovering the head.
The external worker is unsafe to repeat: continuation reports
`invocation_unresolved` without another call. A deliberate retry requires
`--operator-choice retry --processes-stopped` together with `--expected-head`;
`abandon` closes the unresolved invocation. A retry uses retained inputs and a
fresh token and consumes another unit of the same work budget. The oracle is
safe to repeat. Stale heads and exhausted budgets invoke nothing.

```sh
python3 examples/faq-answer/driver.py --worker-command "python3 $W --off-faq" --run-dir "$RUN_ROOT/off" --question "How do I reset my password?"
python3 examples/faq-answer/driver.py --worker-command "python3 $W --wrong" --run-dir "$RUN_ROOT/wrong" --question "How do I reset my password?"
```

Off-dataset choices exit 2; wrong authorized choices exit 21 at `failed`. An
unknown question, missing choice, failed worker or worker timeout returns
`dispatch_failed` and reaches `failed`. Partial output and nonzero worker exit
never manufacture an accepted choice. Prompt, transcript and byte stderr remain
in private referenced content, including refusals and nested failures.

Runs retain ordered records, content objects and captured snapshots. Installed
edits cannot change an existing run; captured edits refuse continuation. The
writable evidence workspace is captured into an immutable manifest after each
completion. Snapshot collection remains the offline procedure in
SPEC/SPEC-261003-snapshot-identity-pinning.md §3. This example keeps the current
oracle result contract; it does not activate the later completion envelope.
